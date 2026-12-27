"""The inside of one project as a picture: who works in it, and what each of them made lately.

Everything comes from what the graph states. A thing is in the project `filing.py` says it is in.
Who made it is a link that says so, the sender kept with the message, or else who wrote the thing
into the graph; where that was a program, the thing stands apart as nobody's. A commit stands with
who wrote it where that is certain (`commit_writers.py`), and says who joined it. Lines between two
things are the links somebody made on purpose (`SURE`); what was only found alike is never read.

A project nobody touched in the span asked for is shown as it was when somebody last did
(`ended` says when): the same number of days up to then, and further back until there are `FEW`.
`ALL_DAYS` asks for all there is.

Nothing is left out in silence: the answer says how many things the project holds in all, and how
many of the span it could not carry (`left_out`), which is none until a span holds `MOST`."""
from __future__ import annotations

import asyncio
import gc
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from src.ingest.commit_writers import WRITERS, Writers
from src.ontology.labels import fetch_label_props, resolve_label
from src.orchestrator.conversations import keys_of
from src.orchestrator.filing import maybe_of, projects_of
from src.orchestrator.global_map import Counted
from src.orchestrator.mailbox import OPERATOR_ADDR
from src.orchestrator.object_kinds import DEFINITION_KIND, GROUPS, kind_of
from src.orchestrator.story import tells

_log = logging.getLogger(__name__)

USUAL_DAYS = 4
ALL_DAYS = 0
FEW = 12
EVER_DAYS = 3650
MOST = 20_000
FRESH_SECS = 20.0       # a kept picture is given as it is for this long,
KEPT_SECS = 600.0       # and for this long while a new one is read behind the reader
KEPT_SPANS = 16
AHEAD = 4               # the busiest projects are read before anybody presses them,
AHEAD_SECS = 240.0      # and again after this long, while somebody looks at all projects
FILED_SECS = 900.0      # where a thing is filed is taken as it is for this long,
FILED_OLD_SECS = 3600.0 # and for this long while all of it is asked again behind the reader
FILED_MOST = 60_000
AT_ONCE = 2_000            # ids in one question: a long answer is unpacked in one go
TITLE = 110
NOBODY = "nobody"           # made by a program, or not known by whom
_OPERATOR = frozenset({"operator", "analyst:operator", "console"})
NAMELESS = "nameless"       # agents that never had a name or a place of their own

# who or where, not what was made: agents are the middles of the picture, the rest is its frame
_APART = ("SoftwareProject", "Proposal", "Worktree", DEFINITION_KIND)
_MADE_BY = ("sent_by", "recorded_by", "committed_by")
SURE = ("replies_to", "answers", "decided_in", "resolved_by", "supersedes", "implements",
        "narrows", "rediscovers", "grounded_by", "noted_in", "cites", "witnesses", "refuted_by")

_THINGS = """
SELECT o.id, o.type, o.canonical, CASE WHEN c.authored ~ '^\\d{4}-\\d\\d-\\d\\dT'
    THEN c.authored::timestamptz ELSE o.created_at END AS at,
  CASE WHEN m.event THEN NULL ELSE coalesce(m.from_agent, b.canonical, e.actor) END AS maker,
  c.subject
FROM objects o
LEFT JOIN fleet_messages m ON m.id = CASE WHEN o.type = 'Message'
  AND o.canonical ~ '^message:\\d{1,18}$' THEN substr(o.canonical, 9)::bigint END
LEFT JOIN LATERAL (SELECT t.canonical FROM links l JOIN objects t ON t.id = l.to_id
  WHERE l.from_id = o.id AND l.type = ANY($2::text[]) ORDER BY l.id LIMIT 1) b ON true
LEFT JOIN LATERAL (SELECT v.actor FROM object_events v
  WHERE v.object_id = o.id AND v.event_type = 'create' ORDER BY v.id LIMIT 1) e ON true
LEFT JOIN LATERAL (SELECT
    max(a.value #>> '{}') FILTER (WHERE a.name = 'subject') AS subject,
    max(a.value #>> '{}') FILTER (WHERE a.name = 'authored_date') AS authored
  FROM current_assertions a WHERE o.type = 'Commit' AND a.object_id = o.id
    AND a.name IN ('subject', 'authored_date')) c ON true
WHERE o.id = ANY($1::uuid[])"""

_LINKS = """
SELECT DISTINCT from_id, to_id, type FROM links
WHERE from_id = ANY($1::uuid[]) AND from_id <> to_id
  AND type = ANY($2::text[]) AND (valid_until IS NULL OR valid_until > now())"""


# only when each was made, to choose what is drawn before the rest of it is read
_WHEN = """
SELECT o.id, o.canonical, o.type = ANY($2::text[]) AS work,
  CASE WHEN c.authored ~ '^\\d{4}-\\d\\d-\\d\\dT' THEN c.authored::timestamptz
    ELSE o.created_at END AS at
FROM objects o LEFT JOIN LATERAL (SELECT max(a.value #>> '{}') AS authored
  FROM current_assertions a WHERE o.type = 'Commit' AND a.object_id = o.id
    AND a.name = 'authored_date') c ON true
WHERE o.id = ANY($1::uuid[])"""
# somebody did these at that time; a file is as old as the day its folder was read in
_WORK = ("Commit", "Decision", "Thread", "Message")


async def _parts(
    read: Callable[[list[uuid.UUID]], Awaitable[list[Any]]], ids: list[uuid.UUID],
) -> list[Any]:
    """`read` for all of these, some at a time and a few beside each other."""
    gate, out = asyncio.Semaphore(3), []

    async def one(some: list[uuid.UUID]) -> list[Any]:
        async with gate:
            return await read(some)

    for got in await asyncio.gather(*(
            one(ids[i:i + AT_ONCE]) for i in range(0, len(ids), AT_ONCE))):
        out.extend(got)
        await asyncio.sleep(0)
    return out


_paused = 0


@contextmanager
def _no_cleaning() -> Iterator[None]:
    """Python looks through all new objects once there are many of them, and nobody is answered
    meanwhile. The tens of thousands of a picture are gone when it is read, so that waits."""
    global _paused
    if _paused == 0 and not gc.isenabled():     # somebody else has a reason, and ends it
        yield
        return
    _paused += 1
    gc.disable()
    try:
        yield
    finally:
        _paused -= 1
        if _paused == 0:
            gc.enable()


def _newest(rows: list[Any]) -> list[Any]:
    """The newest first; of two made at once, always the same one."""
    return sorted(rows, key=lambda r: (r["at"], r["canonical"]), reverse=True)


def _text(out: dict[str, Any]) -> bytes:
    """What is sent. The long lists are written a piece at a time: one call for all of them would
    keep every other thread, and so everybody else's answer, waiting until it is through."""
    def words(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

    fields = []
    for name, x in out.items():
        if isinstance(x, list) and len(x) > AT_ONCE:
            x = "[" + ",".join(words(x[i:i + AT_ONCE])[1:-1]
                               for i in range(0, len(x), AT_ONCE)) + "]"
        else:
            x = words(x)
        fields.append(f"{words(name)}:{x}")
    return ("{" + ",".join(fields) + "}").encode()


def _short(words: str) -> str:
    """The first line, cut between two words."""
    line = next((s.strip() for s in words.splitlines() if s.strip()), "")
    if len(line) <= TITLE:
        return line
    cut = line.rfind(" ", 0, TITLE)
    return line[:cut if cut > 0 else TITLE].rstrip() + "…"


class Filed:
    """Which project each recent thing is in, as `filing.py` says, asked once per thing: that is
    the slow part of a picture and hardly ever changes. All of it is asked again after a while,
    behind the reader, who is given the older answers once more."""

    def __init__(self) -> None:
        self._of: dict[uuid.UUID, uuid.UUID | None] = {}
        self._since = 0.0
        self._task: asyncio.Task[Any] | None = None
        self._again: asyncio.Task[None] | None = None

    async def mine(
        self, pool: asyncpg.Pool, project: uuid.UUID | None, since: datetime,
    ) -> tuple[list[uuid.UUID], dict[str, int]]:
        """What was written into the graph since then and is filed to this project; and how many
        people and the like came besides."""
        rows = await pool.fetch(
            "SELECT id, type FROM objects WHERE created_at >= $1 "
            "AND status NOT IN ('archived','merged','retired') AND NOT type = ANY($2::text[])",
            since, list(_APART))
        return await self._sort(pool, project, rows)

    async def every(
        self, pool: asyncpg.Pool, project: uuid.UUID,
    ) -> tuple[list[uuid.UUID], dict[str, int]]:
        """The same for all that was ever filed to this project."""
        rows = await _parts(lambda some: pool.fetch(
            "SELECT id, type FROM objects WHERE id = ANY($1::uuid[]) "
            "AND status NOT IN ('archived','merged','retired') AND NOT type = ANY($2::text[])",
            some, list(_APART)), await maybe_of(pool, project))
        return await self._sort(pool, project, rows)

    async def _sort(
        self, pool: asyncpg.Pool, project: uuid.UUID | None, rows: list[Any],
    ) -> tuple[list[uuid.UUID], dict[str, int]]:
        age = time.monotonic() - self._since
        if age > FILED_OLD_SECS or len(self._of) > FILED_MOST:
            self._of, self._since = {}, time.monotonic()
        elif age > FILED_SECS and (self._again is None or self._again.done()):
            self._again = asyncio.create_task(self._renew(pool))
            self._again.add_done_callback(_say_failed)
        filed = self._of
        filed.update(await self._ask(pool, [r["id"] for r in rows if r["id"] not in filed]))
        things: list[uuid.UUID] = []
        people: dict[str, int] = {}
        for i, r in enumerate(rows):
            if i % 3000 == 2999:
                await asyncio.sleep(0)
            if project is None or filed[r["id"]] != project:
                continue
            if kind_of(r["type"]).group == "people":
                people[r["type"]] = people.get(r["type"], 0) + 1
            else:
                things.append(r["id"])
        return things, people

    async def _ask(
        self, pool: asyncpg.Pool, ids: list[uuid.UUID],
    ) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
        async def some_of(some: list[uuid.UUID]) -> list[tuple[uuid.UUID, uuid.UUID | None]]:
            found = await projects_of(pool, some)
            return [(x, found.get(x)) for x in some]

        return await _parts(some_of, ids)

    async def _renew(self, pool: asyncpg.Pool) -> None:
        """All that is known, asked again; what others asked meanwhile stays."""
        old, begun = self._of, time.monotonic()
        new = dict(await self._ask(pool, list(old)))
        if self._of is old:
            self._of, self._since = {**old, **new}, begun

    def warm(self, pool: asyncpg.Pool) -> None:
        """Somebody looks at all projects: the one they press next should not wait for this."""
        fresh = time.monotonic() - self._since <= FILED_SECS and self._of
        if not fresh and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(
                self.mine(pool, None, datetime.now(UTC) - timedelta(days=USUAL_DAYS)))
            self._task.add_done_callback(_say_failed)


def _say_failed(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        _log.warning("reading for a project's map failed", exc_info=task.exception())


async def _things(pool: asyncpg.Pool, ids: list[uuid.UUID], since: datetime) -> list[Any]:
    """What is known of these, the newest first. A commit brought in late was made when it was
    made, not when the graph heard of it."""
    rows = await _parts(
        lambda some: pool.fetch(_THINGS, some, list(_MADE_BY), timeout=60), ids)
    return await asyncio.to_thread(lambda: _newest([r for r in rows if r["at"] >= since]))


async def inside(
    pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]], name: str, days: int,
    filed: Filed | None = None, writers: Writers | None = None,
) -> dict[str, Any] | None:
    """The picture of one project over the last `days`, or None where there is no such project.
    `sessions` are Home's, each with its person (`global_map.sessions_as_people`)."""
    project = await pool.fetchval(
        "SELECT id FROM objects WHERE type = 'SoftwareProject' AND canonical = 'repo:' || $1", name)
    if project is None:
        return None
    now = datetime.now(UTC)
    filed = filed or Filed()
    since, ended = now - timedelta(days=days), None
    ids: list[uuid.UUID] = []
    people: dict[str, int] = {}
    if days != ALL_DAYS:
        ids, people = await filed.mine(pool, project, since)
    rows = await _things(pool, ids, since)
    left_out = 0
    if not rows:                        # all of it, or as it was when somebody last worked here
        ids, everybody = await filed.every(pool, project)
        when = await _parts(lambda some: pool.fetch(_WHEN, some, list(_WORK), timeout=60), ids)
        when = await asyncio.to_thread(_newest, when)
        last = next((r["at"] for r in when if r["work"]), when[0]["at"] if when else None)
        if last is not None and last < now - timedelta(days=days or USUAL_DAYS):
            ended = last
        if days == ALL_DAYS:
            people = everybody
        elif last is not None:
            when = [r for r in when if r["at"] <= last]
            since = min(last - timedelta(days=days), when[:FEW][-1]["at"])
            when = [r for r in when if r["at"] >= since]
        left_out = max(0, len(when) - MOST)
        when = when[:MOST]
        if when and days == ALL_DAYS:
            since = when[-1]["at"]
        rows = await _things(pool, [r["id"] for r in when], since)
    left_out += max(0, len(rows) - MOST)
    rows = rows[:MOST]
    drawn = [r["id"] for r in rows]

    async def words_of(some: list[uuid.UUID]) -> list[Any]:
        return list((await fetch_label_props(pool, some)).items())

    links, named_so = await asyncio.gather(
        _parts(lambda some: pool.fetch(_LINKS, some, list(SURE), timeout=60), drawn),
        _parts(words_of, drawn))
    props = dict(named_so)

    keys = got.keys
    written = writers.of if writers is not None else {}
    wrote = {r["id"]: w for r in rows if r["type"] == "Commit"
             and (w := written.get(r["canonical"])) is not None and w.agent}
    named = {r["maker"] for r in rows if r["maker"]} | {w.agent for w in wrote.values() if w.agent}
    if new := named - keys.keys():
        keys.update(await keys_of(pool, new))
    here = {s["person"]: s for s in sessions if s.get("person")}
    await asyncio.sleep(0)

    def who(maker: str | None) -> str:
        key = OPERATOR_ADDR if maker in _OPERATOR else keys.get(maker or "", "")
        if key == OPERATOR_ADDR or key in here or key in got.people:
            return key
        return NAMELESS if key.startswith(("agent:", "seat:")) else NOBODY

    kinds: dict[str, int] = {}
    makers: dict[str, int] = {}
    place: dict[uuid.UUID, int] = {}
    things: list[list[Any]] = []
    joined: list[list[Any]] = []
    for i, r in enumerate(rows):
        if i % 500 == 499:
            await asyncio.sleep(0)      # the server answers others in between
        label = r["subject"] or resolve_label(
            r["type"], props.get(r["id"], {}), r["canonical"]).label
        place[r["id"]] = i
        maker = who(r["maker"])
        if (w := wrote.get(r["id"])) is not None:
            by, maker = maker, who(w.agent)
            if w.joined and by != maker and (
                    name_of := (here.get(by) or got.people.get(by) or {}).get("name")):
                joined.append([i, name_of])
        elif r["type"] == "Commit" and r["canonical"] in written:
            maker = NOBODY      # looked at, no writer proved: the folder's holder is not it
        things.append([r["canonical"], kinds.setdefault(r["type"], len(kinds)),
                       int(r["at"].timestamp()), makers.setdefault(maker, len(makers)),
                       _short(label)])

    await asyncio.sleep(0)
    between = await asyncio.to_thread(lambda: [
        [place[r["from_id"]], place[r["to_id"]], r["type"]] for r in links if r["to_id"] in place])
    low = name.lower()
    for s in sessions:                  # at work here, with nothing made in the span yet
        if s.get("person") and str(s.get("project") or "").lower() == low \
                and s["state"] not in ("finished", "stopped"):
            makers.setdefault(s["person"], len(makers))
    start, lines = since.timestamp(), []
    for (a, b), series in got.lines.items():
        if a in makers and b in makers and (
                n := series.until(now.timestamp() + 3600) - series.until(start)):
            lines.append([a, b, n])
    agents = []
    for key in makers:
        s, known = here.get(key, {}), got.people.get(key, {})
        agents.append({"id": key, "name": s.get("name") or known.get("name"),
                       "state": s.get("state"), "session": s.get("id"),
                       "sessions": [x["id"] for x in sessions if x.get("person") == key],
                       "project": s.get("project") or known.get("project")})
    return {
        "project": name, "days": days, "since": since.isoformat(timespec="seconds"),
        "until": now.isoformat(timespec="seconds"),
        "ended": ended.isoformat(timespec="seconds") if ended else None,
        "all": sum(x.total[-1] for x in got.projects.get(name, {}).values()),
        "people": people, "left_out": left_out, "agents": agents,
        "kinds": [{"type": t, "name": kind_of(t).plural, "group": kind_of(t).group,
                   "story": tells(t)} for t in kinds],
        "groups": [{"key": g.key, "name": g.name} for g in GROUPS],
        "things": things, "lines": lines, "joined": joined,
        "links": between}


class Insides:
    """The last few pictures as the text that is sent, so several windows and a return to a
    project cost no waiting: a kept one is given at once and read anew behind the reader."""

    def __init__(self) -> None:
        self.filed = Filed()
        self.writers: Writers = WRITERS
        self._learned = 0
        self._ahead: asyncio.Task[None] | None = None
        self._kept: dict[tuple[str, int], tuple[float, bytes]] = {}
        self._reading: dict[tuple[str, int], asyncio.Task[bytes | None]] = {}

    async def get(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]], name: str,
        days: int,
    ) -> bytes | None:
        key = (name, days)
        self.writers.warm(pool, datetime.now(UTC) - timedelta(days=days or EVER_DAYS))
        if self._learned != self.writers.learned:       # what is kept has an older answer in it
            self._learned, old = self.writers.learned, time.monotonic() - FRESH_SECS
            self._kept = {k: (min(t, old), x) for k, (t, x) in self._kept.items()}
        at, text = self._kept.get(key, (0.0, None))
        age = time.monotonic() - at
        if text is not None and age < FRESH_SECS:
            return text
        task = self._start(pool, got, sessions, key)
        if text is not None and age < KEPT_SECS:
            return text
        return await asyncio.shield(task)

    def _start(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]],
        key: tuple[str, int],
    ) -> asyncio.Task[bytes | None]:
        """The reading of this picture: the one that is under way, or a new one."""
        task = self._reading.get(key)
        if task is None:
            task = self._reading[key] = asyncio.create_task(self._read(pool, got, sessions, key))
            task.add_done_callback(lambda _t: self._reading.pop(key, None))
            task.add_done_callback(_say_failed)
        return task

    def warm(self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]]) -> None:
        """Somebody looks at all projects: what the next press needs is made ready."""
        self.filed.warm(pool)
        self.writers.warm(pool, datetime.now(UTC) - timedelta(days=USUAL_DAYS))
        if self._ahead is None or self._ahead.done():
            self._ahead = asyncio.create_task(self._read_ahead(pool, got, sessions))
            self._ahead.add_done_callback(_say_failed)

    async def _read_ahead(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]],
    ) -> None:
        """The pictures of the busiest projects, one after the other: they take longest to read,
        and a press on one then costs no reading. The small ones are quick as they are."""
        since = (datetime.now(UTC) - timedelta(days=USUAL_DAYS)).timestamp()
        new = {name: sum(x.total[-1] - x.until(since) for x in kinds.values() if x.total)
               for name, kinds in got.projects.items()}
        for name in sorted((n for n in new if new[n]), key=lambda n: -new[n])[:AHEAD]:
            at, text = self._kept.get((name, USUAL_DAYS), (0.0, None))
            if text is None or time.monotonic() - at > AHEAD_SECS:
                if self.filed._task is not None:
                    await asyncio.wait([self.filed._task], timeout=60)   # not asked twice
                await asyncio.shield(self._start(pool, got, sessions, (name, USUAL_DAYS)))
                await asyncio.sleep(0.05)

    async def _read(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]],
        key: tuple[str, int],
    ) -> bytes | None:
        with _no_cleaning():
            out = await inside(pool, got, sessions, *key, self.filed, self.writers)
            text = await asyncio.to_thread(_text, out) if out is not None else None
            del out
        self._kept.pop(key, None)
        if text is None:
            return None
        self._kept[key] = (time.monotonic(), text)
        while len(self._kept) > KEPT_SPANS:
            del self._kept[next(iter(self._kept))]
        return text
