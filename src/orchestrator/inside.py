"""Reading the conversation of an agent that is not running.

The conversation of an agent is not gone when it stops: Claude Code's own file lies on the disk,
and where the file was cleaned away Osiris holds every line in its store. This reads either, newest
page first, for a seat and not for a running session. Reading starts nothing, asks for no key from
anybody, and writes nothing: a session in the store is read line by line from the database and
opened with the key as one piece of work opens it (`one_key`), never put back on the disk.

A seat has many sessions over its life (each new generation, each start). They stand in one row,
newest first, and a page that reaches the start of one goes on at the end of the one before: the
cursor is `<n>:<position>`, session number n of that row (0 is the newest) and the position in it
(a byte in a file, a line in the store). An empty position is that session's own end."""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from src.ingest.soul_crypto import one_key
from src.orchestrator import conversation, generations, line_kinds, said_between
from src.orchestrator.sent_midway import Midway, settle

_SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_HARNESS = "claude-code"
STORE_CHUNK = 120           # store lines read in one go
STORE_REACH = 400           # lines read ahead of a page for the result of a call


@dataclass
class Session:
    id: str
    path: Path | None       # Claude Code's own file, when it lies on this disk
    at: datetime | None     # the last time anything was written to it
    began: datetime | None
    where: str              # "file" or "store" or "none"
    agents: set[str] = field(default_factory=set)     # the agents that worked in it


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _file_time(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return None


def _find_file(sid: str, stored: str | None, projects: Path) -> Path | None:
    if stored:
        candidate = Path(stored)
        if candidate.name == f"{sid}.jsonl" and candidate.is_file():
            return candidate
    for candidate in projects.glob(f"*/{sid}.jsonl"):
        if candidate.is_file():
            return candidate
    return None


def _folder_of(cwd: str) -> str:
    """The folder name Claude Code gives a working directory."""
    return re.sub(r"[^A-Za-z0-9-]", "-", cwd)


async def seat_sessions(
    pool: asyncpg.Pool, seat: str, *, projects: Path | None = None, jobs: Path | None = None,
) -> list[Session]:
    """Every session the seat's agents worked in that Osiris can still show, newest first. From
    the record of sessions, from the session each mount points to, and from the conversations
    lying in the folders the agents worked in; one row per session id."""
    from src.orchestrator import home

    root = projects or conversation.PROJECTS
    jobs_root = jobs or home.JOBS
    agents = [str(h["agent"]) for h in await generations.seat_holders(pool, seat)]
    if not agents:
        return []
    found: dict[str, Session] = {}

    def add(sid: str, stored: str | None, began: datetime | None, last: datetime | None,
            agent: str | None = None) -> None:
        if not _SESSION_ID.match(sid):
            return
        path = _find_file(sid, stored, root)
        at = _aware(last)
        if path is not None:
            at = max([t for t in (at, _file_time(path)) if t], default=None)
        old = found.get(sid)
        if old:
            old.agents |= {agent} if agent else set()
            old.began = min([t for t in (old.began, _aware(began)) if t], default=None)
            old.at = max([t for t in (old.at, at) if t], default=None)
            old.path = old.path or path
            return
        found[sid] = Session(sid, path, at, _aware(began), "file" if path else "none",
                             {agent} if agent else set())

    for r in await pool.fetch(
            "SELECT agent_id, session_id, source_path, from_at, to_at FROM agent_sessions "
            "WHERE agent_id = ANY($1::text[]) AND harness = $2", agents, _HARNESS):
        add(r["session_id"], r["source_path"], r["from_at"], r["to_at"], r["agent_id"])
    folders: set[str] = set()
    for m in await pool.fetch(
            "SELECT agent_id, job_dir, cwd, last_seen FROM agent_mounts "
            "WHERE agent_id = ANY($1::text[])",
            agents):
        if m["cwd"]:
            folders.add(_folder_of(str(m["cwd"])))
        state = conversation.find_job(Path(str(m["job_dir"])).name, jobs_root)
        if state and state.get("sessionId"):
            add(str(state["sessionId"]), state.get("linkScanPath"), None, m["last_seen"],
                m["agent_id"])
    for folder in folders:
        for f in (root / folder).glob("*.jsonl") if (root / folder).is_dir() else []:
            add(f.stem, str(f), None, None)
    # what the store holds from the seat's own folder, whether or not the record links it
    handle = str(await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "WHERE o.canonical = $1 AND a.name = 'handle' "
        "ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1", seat) or "")
    if re.fullmatch(r"[a-z0-9-]+", handle.lower()):
        for r in await pool.fetch(
                "SELECT source_path, first_seen_at, last_ingested_at FROM soul_sessions "
                "WHERE harness = $1 AND lower(source_path) LIKE $2",
                _HARNESS, f"%-seats-{handle.lower()}/%.jsonl"):
            add(Path(str(r["source_path"])).stem, str(r["source_path"]), r["first_seen_at"],
                r["last_ingested_at"])
    rows = list(found.values())
    # what is not on the disk may still be in the store
    gone = [s for s in rows if s.path is None]
    if gone:
        have = {str(r["anchor_sid"]) for r in await pool.fetch(
            "SELECT anchor_sid FROM soul_sessions "
            "WHERE harness = $1 AND anchor_sid = ANY($2::text[])",
            _HARNESS, [s.id[:8] for s in gone])}
        for s in gone:
            s.where = "store" if s.id[:8] in have else "none"
    rows = [s for s in rows if s.where != "none"]
    rows.sort(key=lambda s: (s.at or s.began or datetime.min.replace(tzinfo=UTC)),
              reverse=True)
    return rows


def parse_joint(value: str | None) -> tuple[int, int | None]:
    """(session number, position or None for that session's end) from a cursor this page gave."""
    if value is None or value == "":
        return 0, None
    n, _colon, rest = value.partition(":")
    try:
        number = int(n)
        position = conversation.parse_cursor(rest)
    except ValueError:
        raise ValueError("That position is not one this page gave.") from None
    if number < 0:
        raise ValueError("That position is not one this page gave.")
    return number, position


def _cursor(n: int, position: int | None) -> str:
    return f"{n}:" if position is None else f"{n}:{position}"


# ---- the store ---------------------------------------------------------------------------------


class _Store:
    """One stored session, read by lines. The cold blob (a whole folded session) is opened once, in
    a side thread, when a line inside it is asked for; hot rows are read as pages."""

    def __init__(self, pool: asyncpg.Pool, anchor: str) -> None:
        from src.ingest.soul_store import _LazyFernet

        self.pool, self.anchor, self.fernet = pool, anchor, _LazyFernet()
        self.cold: list[bytes] | None = None
        self.first_hot: int | None = None

    async def _open(self) -> None:
        import asyncio

        from src.ingest.soul_dicts import ensure_dictionaries
        from src.ingest.soul_store import _open_cold

        if self.first_hot is not None:
            return
        await ensure_dictionaries(self.pool)
        row = await self.pool.fetchrow(
            "SELECT content_gzip FROM soul_lines_cold WHERE harness = $1 AND anchor_sid = $2",
            _HARNESS, self.anchor)
        self.cold = [] if row is None else await asyncio.to_thread(
            _open_cold, self.fernet, bytes(row["content_gzip"]))
        self.first_hot = len(self.cold)

    async def _hot(self, sql: str, *args: Any) -> list[tuple[int, bytes]]:
        import asyncio

        from src.ingest.soul_store import _open_rows

        rows = await self.pool.fetch(sql, _HARNESS, self.anchor, *args)
        if not rows:
            return []
        await self.fernet.ready(bytes(r["raw_line"]) for r in rows)
        plain = await asyncio.to_thread(_open_rows, self.fernet, rows)
        return [(int(r["line_idx"]), p) for r, p in zip(rows, plain, strict=True)]

    async def newest(self, below: int | None, n: int) -> list[tuple[int, bytes]]:
        """Up to `n` lines under line `below` (or the end), oldest first."""
        await self._open()
        assert self.first_hot is not None and self.cold is not None
        hot = list(reversed(await self._hot(
            "SELECT line_idx, raw_line FROM soul_lines WHERE harness = $1 AND anchor_sid = $2 "
            "AND line_idx >= $3 AND ($4::int IS NULL OR line_idx < $4) "
            "ORDER BY line_idx DESC LIMIT $5", self.first_hot, below, n)))
        if len(hot) >= n or (hot and hot[0][0] > self.first_hot):
            return hot
        top = self.first_hot if below is None or below > self.first_hot else below
        low = max(0, top - (n - len(hot)))
        return [(i, self.cold[i]) for i in range(low, top)] + hot

    async def ahead(self, start: int, n: int) -> list[tuple[int, bytes]]:
        """Up to `n` lines from line `start` on, oldest first."""
        await self._open()
        assert self.first_hot is not None and self.cold is not None
        cold = [(i, self.cold[i]) for i in range(start, min(self.first_hot, start + n))]
        if len(cold) >= n:
            return cold
        return cold + await self._hot(
            "SELECT line_idx, raw_line FROM soul_lines WHERE harness = $1 AND anchor_sid = $2 "
            "AND line_idx >= $3 ORDER BY line_idx ASC LIMIT $4",
            max(start, self.first_hot), n - len(cold))


async def _store_page(
    pool: asyncpg.Pool, anchor: str, *, before: int | None, limit: int, intent: str,
) -> dict[str, Any]:
    """One page of a stored session, with the same shape `conversation.read_page` gives."""
    limit = max(1, min(limit, conversation.MAX_LIMIT))
    store = _Store(pool, anchor)
    kept: list[tuple[int, bytes]] = []
    results: dict[str, dict[str, Any]] = {}
    count = 0
    below = before
    oldest = before
    while True:
        chunk = await store.newest(below, STORE_CHUNK)
        if not chunk:
            oldest = 0 if below is None else oldest
            break
        for idx, raw in reversed(chunk):
            its, res = conversation.parse_line(idx, raw, intent, False)
            results.update({k: v for k, v in res.items() if k not in results})
            oldest = idx
            if its:
                kept.append((idx, raw))
                count += sum(i["who"] not in ("plain", "recap", "thought") for i in its)
            if count >= limit:
                break
        if count >= limit or chunk[0][0] == 0:
            break
        below = chunk[0][0]
    follow = Midway(lambda off, raw: conversation.parse_line(off, raw, intent, False),
                    lambda text: "peer" if said_between.received(text)
                    else conversation._who_typed(text, intent, {}),
                    lambda offset, text, sent: None)
    events = [e for idx, raw in reversed(kept) for e in follow.feed(idx, raw)[0]]
    items = settle(events)
    wanted = {it["id"] for it in items if it["who"] == "tool" and it["id"] not in results}
    top = kept[0][0] + 1 if kept else (before or 0)
    if wanted:
        for idx, raw in await store.ahead(top, STORE_REACH):
            if b'"tool_result"' in raw:
                results.update({k: v for k, v in conversation.parse_line(idx, raw)[1].items()
                                if k in wanted and k not in results})
            if wanted <= results.keys():
                break
    for it in items:
        if it["who"] == "tool" and it["id"] in results:
            conversation._fold(it, results[it["id"]])
    conversation._name_asker(items)
    items = line_kinds.once(items, before is None)
    conversation._time_thoughts(items)
    conversation.classify_said(items, None)
    return {"items": items, "older": str(oldest) if oldest and count >= limit else None,
            "latest": None}


# ---- the page ----------------------------------------------------------------------------------


async def seat_page(
    pool: asyncpg.Pool, seat: str, *, before: str | None, limit: int = conversation.DEFAULT_LIMIT,
    sessions: list[Session] | None = None,
) -> dict[str, Any] | None:
    """One page of the seat's conversation, newest first, going back over the joints between
    its sessions. None where the seat has no conversation Osiris can show."""
    import asyncio

    n, position = parse_joint(before)
    rows = sessions if sessions is not None else await seat_sessions(pool, seat)
    if n >= len(rows):
        return None if not rows else {"items": [], "older": None, "latest": None,
                                      "sessions": len(rows)}
    s = rows[n]
    if s.path is not None:
        page = await asyncio.to_thread(conversation.read_page, s.path, before=position, limit=limit)
    else:
        page = await _page_from_store(pool, s.id[:8], position, limit)
    older = page["older"]
    if before is None or position is None:     # the page ends where the session ends
        newer = _cursor(n - 1, 0) if n > 0 else None
    else:
        newer = _cursor(n, position)
    nxt = _cursor(n, int(older)) if older is not None else (
        _cursor(n + 1, None) if n + 1 < len(rows) else None)
    return {**page, "older": nxt, "newer": newer, "sessions": len(rows),
            "session": {"n": n, "id": s.id, "at": s.at.isoformat() if s.at else None,
                        "from": s.where},
            "earlier": older is None and n + 1 < len(rows)}


@one_key
async def _page_from_store(
    pool: asyncpg.Pool, anchor: str, position: int | None, limit: int,
) -> dict[str, Any]:
    # the key costs seconds and is forgotten after every page: a stored page is the largest one
    big = max(limit, conversation.MAX_LIMIT)
    return await _store_page(pool, anchor, before=position, limit=big, intent="")


def start_of(rows: list[Session], agent: str) -> str | None:
    """The cursor that opens the newest session this agent worked in, None where it has none."""
    for n, s in enumerate(rows):
        if agent in s.agents:
            return f"{n}:"
    return None


def last_at(rows: list[Session]) -> str | None:
    return rows[0].at.isoformat() if rows and rows[0].at else None


# ---- search inside ------------------------------------------------------------------------------

BUDGET = 1.0            # seconds one piece of a search reads for
MAX_HITS = 20
AFTER = 40              # lines kept after a hit, so it does not stand at the very bottom
SCAN = 1000             # store lines looked at in one go


def _after_file(path: Path, hit_id: str) -> int:
    """The place a page may end at to show a hit with a little of what came after it."""
    start = int(hit_id.split(".")[0])
    end = start
    for n, (_off, _raw, nxt) in enumerate(conversation.lines_forward(
            path, start, start + 512 * 1024)):
        end = nxt
        if n >= AFTER:
            break
    return end


async def find(
    pool: asyncpg.Pool, seat: str, query: str, cursor: dict[str, Any] | None, *,
    sessions: list[Session] | None = None, budget: float = BUDGET,
) -> dict[str, Any]:
    """One piece of a search through the seat's conversation, newest first over all its sessions:
    {hits, next, count}. Each hit says which session it is in and the cursor that opens the page
    with it on. `next` is None when everything has been read."""
    import asyncio
    import time

    from src.orchestrator import talk_search

    words = talk_search.words_of(query)
    rows = sessions if sessions is not None else await seat_sessions(pool, seat)
    if not words or not rows:
        return {"hits": [], "next": None, "count": 0, "sessions": len(rows)}
    needles = talk_search.needles_of(words)
    n = int((cursor or {}).get("n") or 0)
    pos: int | None = (cursor or {}).get("pos")
    deadline = time.monotonic() + budget
    hits: list[dict[str, Any]] = []
    while n < len(rows) and len(hits) < MAX_HITS and time.monotonic() < deadline:
        s = rows[n]
        space = MAX_HITS - len(hits)
        if s.path is not None:
            found, left = await asyncio.to_thread(
                talk_search.scan_file, s.path, words, needles, end=pos, deadline=deadline,
                stop=lambda: False, room=functools.partial(int, space))
            stamp = s.at.isoformat() if s.at else None
            hits += [{**h, "cursor": _cursor(n, _after_file(s.path, h["at_item"])),
                      "session_at": stamp} for h in found]
        else:
            found, left = await _find_store(pool, s, words, needles, pos, deadline, space)
            hits += [{**h, "cursor": _cursor(n, int(h["at_item"].split(".")[0]) + AFTER),
                      "session_at": s.at.isoformat() if s.at else None} for h in found]
        if left is not None:
            return {"hits": hits, "next": {"n": n, "pos": left}, "count": len(hits),
                    "sessions": len(rows)}
        n, pos = n + 1, None
    more = {"n": n, "pos": None} if n < len(rows) else None
    return {"hits": hits, "next": more, "count": len(hits), "sessions": len(rows)}


@one_key
async def _find_store(
    pool: asyncpg.Pool, s: Session, words: list[str], needles: list[bytes], pos: int | None,
    deadline: float, room: int,
) -> tuple[list[dict[str, Any]], int | None]:
    import time

    from src.orchestrator import talk_search

    store = _Store(pool, s.id[:8])
    below = pos
    out: list[dict[str, Any]] = []
    while True:
        chunk = await store.newest(below, SCAN)
        if not chunk:
            return out, None
        for idx, raw in reversed(chunk):
            low = raw.lower()
            if talk_search._said(raw) and any(x in low for x in needles):
                out += talk_search.hits_in_line(raw, idx, words)
            if len(out) >= room:
                return out, idx
        if chunk[0][0] == 0:
            return out, None
        below = chunk[0][0]
        if time.monotonic() > deadline:
            return out, below


# ---- reading on, towards the newest ------------------------------------------------------------

WINDOW = 512 * 1024         # bytes of a file read in one go on the way forward
FORWARD_LINES = 300         # store lines read in one go on the way forward


def _forward_file(path: Path, start: int, limit: int) -> tuple[list[dict[str, Any]], int | None]:
    """Items of whole lines from byte `start` on, until `limit` are made, and the place to go on
    from (None where the file ends)."""
    size = path.stat().st_size
    follow = conversation.follow_queue(path, "", False)
    items: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    cur = start
    while cur < size and sum(i["who"] not in ("plain", "recap", "thought") for i in items) < limit:
        events, nxt = conversation.events_after(path, cur, follow=follow, stop=cur + WINDOW)
        if nxt == cur:                         # a half-written last line: nothing more to read yet
            break
        items += [e for k, e, _ in events if k == "item"]
        results |= {e["id"]: {"ok": e["ok"], "text": e["text"]} for k, e, _ in events
                    if k == "update"}
        cur = nxt
    for it in items:
        if it["who"] == "tool" and it["id"] in results:
            conversation._fold(it, results[it["id"]])
    items = line_kinds.once(items, False)
    conversation._time_thoughts(items)
    return items, (cur if cur < size else None)


@one_key
async def _forward_store(
    pool: asyncpg.Pool, anchor: str, start: int,
) -> tuple[list[dict[str, Any]], int | None]:
    store = _Store(pool, anchor)
    lines = await store.ahead(start, FORWARD_LINES)
    follow = Midway(lambda off, raw: conversation.parse_line(off, raw, "", False),
                    lambda text: "peer" if said_between.received(text)
                    else conversation._who_typed(text, "", {}),
                    lambda offset, text, sent: None)
    events: list[tuple[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    for idx, raw in lines:
        found, res = follow.feed(idx, raw)
        events += found
        results |= res
    items = settle(events)
    for it in items:
        if it["who"] == "tool" and it["id"] in results:
            conversation._fold(it, results[it["id"]])
    conversation.classify_said(items, None)
    items = line_kinds.once(items, False)
    conversation._time_thoughts(items)
    return items, (start + len(lines) if len(lines) >= FORWARD_LINES else None)


async def seat_forward(
    pool: asyncpg.Pool, seat: str, *, after: str, limit: int = conversation.DEFAULT_LIMIT,
    sessions: list[Session] | None = None,
) -> dict[str, Any] | None:
    """The page that follows a place (a cursor of this module), towards the newest: its items,
    oldest first, and `newer`, the cursor to go on from, over the joint into the newer session;
    None for `newer` at the very end of the newest."""
    import asyncio

    n, position = parse_joint(after)
    rows = sessions if sessions is not None else await seat_sessions(pool, seat)
    if n >= len(rows):
        return None
    s = rows[n]
    start = position or 0
    if s.path is not None:
        items, nxt = await asyncio.to_thread(_forward_file, s.path, start, limit)
    else:
        items, nxt = await _forward_store(pool, s.id[:8], start)
    newer = _cursor(n, nxt) if nxt is not None else (_cursor(n - 1, 0) if n > 0 else None)
    return {"items": items, "newer": newer, "sessions": len(rows),
            "session": {"n": n, "id": s.id, "at": s.at.isoformat() if s.at else None,
                        "from": s.where}}


# ---- the search through all conversations -------------------------------------------------------

_ROWS: dict[str, Any] = {"at": 0.0, "rows": []}
ROWS_FOR = 60.0             # seconds a list of the sessions of agents that do not run is kept


async def search_rows(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """The sessions of every agent that does not run, as rows for the search through all
    conversations (talk_search.search_piece): one row per file on this disk. A session that
    lives in the store alone is searched from the agent's own page, where the key is worth its
    seconds."""
    import time

    from src.orchestrator.home_start import startable

    if time.monotonic() - float(_ROWS["at"]) < ROWS_FOR:
        return list(_ROWS["rows"])
    rows: list[dict[str, Any]] = []
    for seat in await startable(pool):
        for n, s in enumerate(await seat_sessions(pool, seat["id"])):
            if s.path is None:
                continue
            try:
                stat = s.path.stat()
            except OSError:
                continue
            rows.append({
                "job": f"{seat['id']}/{s.id}", "path": s.path, "mtime_ns": stat.st_mtime_ns,
                "size": stat.st_size, "name": seat["name"], "intent": "",
                "hit": {"seat": seat["id"], "project": seat.get("project")},
                "opens": functools.partial(_opens, s.path, n)})
    _ROWS.update(at=time.monotonic(), rows=rows)
    return list(rows)


def _opens(path: Path, n: int, hit_id: str) -> str:
    return _cursor(n, _after_file(path, hit_id))
