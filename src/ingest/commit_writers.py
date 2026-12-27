"""Who wrote a commit, where that is certain.

A repository is read into the graph from one folder, so every commit it holds, on every branch,
is credited to whoever holds that folder: the one who joins the work, not the ones who wrote it.
The commit itself knows better. A message ends with the link of the conversation it was written
in, and picking a commit onto another branch keeps that line and the time it was written.

Such a link is no session of ours by itself. It is tied to one by the words: the transcript in
which an agent, at that time, wrote this title together with this link. One such commit ties the
link for all of its commits; two transcripts that both fit tie nothing. A commit without a link is
looked for by its `git commit` alone. Whoever worked in that session at that time wrote it.

Each commit is worked out once and kept, for all pages together (`WRITERS`). The transcripts are
read in a process of their own (reader_apart.py), beside whoever waits for a page."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import asyncpg

from src.ingest.agent_sessions import HARNESS, _find_file, _lines_between, _match, _norm
from src.ingest.reader_apart import Apart

_log = logging.getLogger(__name__)

SHORT = 12                  # the graph's own length of a commit's name
KEPT_MOST = 60_000
GIT_SECS = 20.0
LOOK_AGAIN_SECS = 20.0      # a commit comes every few minutes, a page asks every few seconds
TRIES = 6                   # commits of one link that are looked for before it is left alone
_BEFORE, _AFTER = timedelta(minutes=20), timedelta(minutes=2)
_LINK = "https://claude.ai/code/session_"
_OWN_LINK = re.compile(
    rb'"type":"remote_session_change","url":"(https://claude\.ai/code/session_\w{1,80})"')
OWN_LINK_MOST = 200         # longer than such a record's beginning, for one cut by two pieces
PIECE = 512 * 1024
_FORMAT = "%h%x1f%at%x1f%P%x1f%(trailers:key=Claude-Session,valueonly,separator=%x2C)%x1f%s"


@dataclass(frozen=True)
class Written:
    """`agent` wrote it, or None where that is not certain; `joined`: it is part of what the
    project's own folder has checked out."""
    agent: str | None
    joined: bool


@dataclass(frozen=True)
class _Commit:
    ref: str
    at: datetime
    merge: bool
    link: str
    title: str


async def _git(path: str, *args: str, given: str = "") -> str | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", path, *args, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(given.encode()), timeout=GIT_SECS)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        _log.warning("git %s took more than %d seconds in %s", args[0], GIT_SECS, path)
        return None
    if proc.returncode != 0:
        _log.warning("git %s ended with %s in %s", args[0], proc.returncode, path)
        return None
    return out.decode("utf-8", "replace")


def _read(out: str) -> list[_Commit]:
    found = []
    for line in out.splitlines():
        parts = line.split("\x1f", 4)
        if len(parts) == 5 and parts[1].isdigit():
            link = parts[3].strip()
            found.append(_Commit(
                f"commit:{parts[0]}", datetime.fromtimestamp(int(parts[1]), UTC),
                " " in parts[2], link if link.startswith(_LINK) and "," not in link else "",
                parts[4]))
    return found


def _says(path: str, c: _Commit) -> bool:
    """This transcript holds, at that time, a call of a tool that writes this commit."""
    try:
        lines = _lines_between(path, c.at - _BEFORE, c.at + _AFTER)
    except OSError:
        return False
    if c.link:
        lines = [x for x in lines if c.link.encode() in x[1]]
        hit = _match(lines, c.title)
    else:
        hit = _match(lines, c.title, "git commit")
    return hit is not None and hit[0] == "exact"


def _own_links(path: str, seen: tuple[int, frozenset[str]]) -> tuple[int, frozenset[str]]:
    """The links this conversation records as its own: the line the harness writes when the
    session is connected to the service, not a word that merely mentions a link. `seen` is what
    an earlier reading came to; only what was written after it is read.

    In pieces: one search over a file of hundreds of megabytes holds every other thread of the
    server until it is through, and it stood still for 11 seconds."""
    at, links = seen
    found = set(links)
    try:
        with open(path, "rb") as f:
            if f.seek(0, 2) < at:       # shorter than before: another file
                at, found = 0, set()
            f.seek(at)
            tail = b""
            while piece := f.read(PIECE):
                text = tail + piece
                found.update(m.group(1).decode() for m in _OWN_LINK.finditer(text))
                at += len(piece)
                tail = text[-OWN_LINK_MOST:]
    except OSError:
        return seen
    return max(0, at - OWN_LINK_MOST), frozenset(found)


def _says_apart(path: str, at: str, link: str, title: str) -> bool:
    return _says(path, _Commit("", datetime.fromisoformat(at), False, link, title))


def _own_links_apart(path: str, at: int, links: list[str]) -> tuple[int, list[str]]:
    to, found = _own_links(path, (at, frozenset(links)))
    return to, sorted(found)


# what the process apart is asked, in words that go through a line of text
ANSWERS: dict[str, Callable[..., Any]] = {"says": _says_apart, "own_links": _own_links_apart}


class Writers:
    """What was worked out so far. `of` answers at once; `learn` works out what is missing."""

    def __init__(self, root: Path | None = None) -> None:
        self.of: dict[str, Written] = {}
        self.learned = 0            # goes up when an answer changed: a picture made before is old
        self._root = root
        self._changed = False
        self._links: dict[str, str] = {}
        self._own: dict[str, tuple[int, frozenset[str]]] = {}   # per file: read to, its links
        self._left: set[str] = set()        # refs already asked for in vain
        self._task: asyncio.Task[None] | None = None
        self._apart = Apart()
        self._looked = (0.0, datetime.max.replace(tzinfo=UTC))

    def warm(self, pool: asyncpg.Pool, since: datetime) -> None:
        """Work out what came since then, behind the reader; one such work at a time."""
        at, reach = self._looked
        task = self._task
        if task is not None and not task.done() and not task.get_loop().is_closed():
            return
        if time.monotonic() - at < LOOK_AGAIN_SECS and reach <= since + timedelta(hours=1):
            return
        self._looked = (time.monotonic(), min(since, reach))
        self._task = asyncio.create_task(self.learn(pool, since))
        self._task.add_done_callback(_say_failed)

    async def learn(self, pool: asyncpg.Pool, since: datetime) -> None:
        self._changed = False
        try:
            await self._learn(pool, since)
        finally:
            self.learned += self._changed
            self._apart.close()

    async def _learn(self, pool: asyncpg.Pool, since: datetime) -> None:
        if len(self.of) > KEPT_MOST:
            self.of, self._left = {}, set()
        rows = await pool.fetch(
            "SELECT c.canonical AS ref, s.id AS project, p.value #>> '{}' AS path "
            "FROM objects c JOIN links l ON l.from_id = c.id AND l.type = 'in_repo' "
            "JOIN objects s ON s.id = l.to_id JOIN current_assertions p ON p.object_id = s.id "
            "AND p.name = 'on_disk_path' WHERE c.type = 'Commit' AND c.created_at >= $1 "
            "ORDER BY c.created_at DESC", since)
        folders: dict[str, list[str]] = defaultdict(list)
        for r in rows:
            if r["path"]:
                folders[r["path"]].append(r["ref"])
        for path, refs in folders.items():
            await self._folder(pool, path, list(dict.fromkeys(refs)), since)

    async def _folder(
        self, pool: asyncpg.Pool, path: str, refs: list[str], since: datetime,
    ) -> None:
        here = await _git(path, "rev-list", f"--abbrev={SHORT}", "--abbrev-commit",
                          f"--since={(since - timedelta(days=1)).isoformat()}", "HEAD")
        if here is None:
            self._looked = (0.0, self._looked[1])
            return                  # not known is not the same as not joined: asked again
        joined = {f"commit:{h}" for h in here.split()}
        for ref in refs:
            old = self.of.get(ref)
            if old is not None and old.joined != (ref in joined):
                self._keep(ref, Written(old.agent, ref in joined))
        new = [r for r in refs if r not in self.of and r not in self._left]
        if not new:
            return
        out = await _git(path, "log", "--no-walk=unsorted", "--ignore-missing", "--stdin",
                         f"--abbrev={SHORT}", f"--format={_FORMAT}",
                         given="\n".join(r.removeprefix("commit:") for r in new))
        if out is None:
            self._looked = (0.0, self._looked[1])
            return
        groups: dict[str, list[_Commit]] = defaultdict(list)
        for c in _read(out):
            groups[c.link or c.ref].append(c)
        for made in groups.values():
            session = await self._session(pool, made)
            for c in made:
                agent = await self._agent(pool, session, c.at) if session else None
                self._keep(c.ref, Written(agent, c.ref in joined))
            await asyncio.sleep(0)
        self._left.update(r for r in new if r not in self.of)

    def _keep(self, ref: str, w: Written) -> None:
        if self.of.get(ref) != w:
            self.of[ref] = w
            self._changed = True

    async def _session(self, pool: asyncpg.Pool, made: list[_Commit]) -> str | None:
        """The one session these commits of one link were written in."""
        link = made[0].link
        if link in self._links:
            return self._links[link]
        # a merge's title is git's own, and a short one may be anybody's
        for c in [c for c in made if not c.merge and len(_norm(c.title)) >= 12][:TRIES]:
            rows = await pool.fetch(
                "SELECT session_id, max(source_path) AS path FROM agent_sessions "
                "WHERE harness = $1 AND from_at <= $3 AND coalesce(to_at, $3) >= $2 "
                "GROUP BY session_id", HARNESS, c.at - _BEFORE, c.at + _AFTER)
            fits = []
            for r in rows:
                file = await asyncio.to_thread(_find_file, r["session_id"], r["path"], self._root)
                if file is None:
                    continue
                said = await self._apart.ask(
                    "says", [file, c.at.isoformat(), c.link, c.title], partial(_says, file, c))
                if said:
                    fits.append(str(r["session_id"]))
            if len(fits) == 1:
                if link:
                    self._links[link] = fits[0]
                return fits[0]
        # a commit made by a program that ran in the background of a session (the words came
        # from a file, no tool call holds them): the link of the conversation itself names it.
        # Every conversation records the link it has with the service once, in a line of its own;
        # the one transcript that holds this link, among those open then, is the session.
        if link and made:
            c = made[0]
            rows = await pool.fetch(
                "SELECT session_id, max(source_path) AS path FROM agent_sessions "
                "WHERE harness = $1 AND from_at <= $3 AND coalesce(to_at, $3) >= $2 "
                "GROUP BY session_id", HARNESS, c.at - _BEFORE, c.at + _AFTER)
            holders = []
            for r in rows:
                file = await asyncio.to_thread(_find_file, r["session_id"], r["path"], self._root)
                if file is None:
                    continue
                old = self._own.get(file, (0, frozenset()))
                to, links = await self._apart.ask(
                    "own_links", [file, old[0], sorted(old[1])], partial(_own_links, file, old))
                seen = self._own[file] = (to, frozenset(links))
                if link in seen[1]:
                    holders.append(str(r["session_id"]))
            if len(holders) == 1:
                self._links[link] = holders[0]
                return holders[0]
        return None

    async def _agent(self, pool: asyncpg.Pool, session: str, at: datetime) -> str | None:
        """Who worked in that session then: the last one that had begun by that time."""
        return await pool.fetchval(  # type: ignore[no-any-return]
            "SELECT agent_id FROM agent_sessions WHERE harness = $1 AND session_id = $2 "
            "AND from_at <= $3 ORDER BY from_at DESC LIMIT 1", HARNESS, session, at)


WRITERS = Writers()         # the pages' own: what one of them had worked out serves all


def _say_failed(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        _log.warning("working out who wrote the commits failed", exc_info=task.exception())
