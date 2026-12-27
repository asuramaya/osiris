"""From a thing an agent made back to the moment in the conversation where it was made.

Three parts:

- the record: `agent_sessions` holds every session an agent worked in (one row per agent and
  session: the transcript file and the time from and to). It is written when the agent mounts
  (`record_agent_session`), extended and healed when the watch of the transcripts sees the
  session (`touch_session`), and filled for the past from the transcripts themselves
  (`backfill_agent_sessions`): the line the harness leaves when a session starts, "ALREADY MOUNTED
  as <agent>", proves an agent worked in that file from that time. Such rows are marked `derived`.
  No guess by folder and time alone is ever written.
- the way back (`find_moment`, `find_commit_moment`): the record first, then the agent's first
  session id, then the search for `~/.claude/projects/*/<session id>*.jsonl` when a stored path no
  longer exists (a path found that way is healed). The file is searched by bisecting on the time
  its lines carry, not read whole. A line counts when the thing's own words stand in a tool call:
  `exact` when its first 50 letters do, `probable` when 80 percent of its first ten words do.
  Anything else returns None: no jump rather than a wrong one.
- the scan (`scan_transcript`): the agents that said they were mounted in one file, with times.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import mmap
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg

HARNESS = "claude-code"
_MOUNT = re.compile(
    rb'"type":"attachment".{0,4000}?ALREADY MOUNTED as (agent:[0-9a-f]{8}(?:-[A-Za-z0-9]+)?)')
_TS = re.compile(rb'"timestamp":"([0-9T:.\-]+Z?)"')
_PROJECTS = Path.home() / ".claude" / "projects"


def _when(raw: bytes) -> dt.datetime:
    return dt.datetime.fromisoformat(raw.decode().replace("Z", "+00:00"))


@dataclass
class Span:
    agent_id: str
    from_at: dt.datetime
    to_at: dt.datetime | None


def scan_transcript(path: str | Path) -> list[Span]:
    """The agents that were mounted in this file, in order, each from the time of its mount
    line to the next agent's (the last one to the file's last time). Reads only the lines that
    hold the mount sentence; a file that never says it has no spans."""
    try:
        with open(path, "rb") as f:
            if os.fstat(f.fileno()).st_size == 0:
                return []
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                found: list[tuple[str, dt.datetime]] = []
                pos = 0
                while True:
                    hit = mm.find(b"ALREADY MOUNTED as ", pos)
                    if hit < 0:
                        break
                    start = mm.rfind(b"\n", 0, hit) + 1
                    end = mm.find(b"\n", hit)
                    end = len(mm) if end < 0 else end
                    line = mm[start:end]
                    pos = end + 1
                    m = _MOUNT.search(line)
                    t = _TS.search(line)
                    if m and t:
                        found.append((m.group(1).decode(), _when(t.group(1))))
                tail = mm[max(0, len(mm) - 200_000):]
                stamps = _TS.findall(tail)
                last = _when(stamps[-1]) if stamps else None
            finally:
                mm.close()
    except (OSError, ValueError):
        return []
    found.sort(key=lambda x: x[1])
    spans: list[Span] = []
    for agent, at in found:
        if spans and spans[-1].agent_id == agent:
            continue
        if spans:
            spans[-1].to_at = at
        spans.append(Span(agent, at, None))
    if spans:
        spans[-1].to_at = last if last and last >= spans[-1].from_at else spans[-1].from_at
    return spans


# --- the record --------------------------------------------------------------------------

_UPSERT = (
    "INSERT INTO agent_sessions "
    "  (agent_id, harness, session_id, source_path, from_at, to_at, derived) "
    "VALUES ($1, $2, $3, $4, $5, $6, $7) "
    "ON CONFLICT (agent_id, harness, session_id) DO UPDATE SET "
    "  source_path = COALESCE(EXCLUDED.source_path, agent_sessions.source_path), "
    "  from_at = LEAST(agent_sessions.from_at, EXCLUDED.from_at), "
    "  to_at = CASE WHEN EXCLUDED.to_at IS NULL THEN agent_sessions.to_at "
    "               ELSE GREATEST(COALESCE(agent_sessions.to_at, EXCLUDED.to_at), "
    "                             EXCLUDED.to_at) END, "
    "  derived = agent_sessions.derived AND EXCLUDED.derived"
)


async def record_agent_session(
    pool: asyncpg.Pool, *, agent_id: str, session_id: str, source_path: str | None,
    at: dt.datetime, to_at: dt.datetime | None = None, derived: bool = False,
    harness: str = HARNESS,
) -> None:
    """Note that `agent_id` worked in `session_id` from `at` (and to `to_at` when known). Seen
    again it only widens the span and fills a missing path; a row seen by the agent itself is
    never marked derived again."""
    await pool.execute(_UPSERT, agent_id, harness, session_id, source_path, at, to_at or at,
                       derived)


async def record_mount_session(
    pool: asyncpg.Pool, *, agent_id: str, transcript_path: str | None,
    now: dt.datetime | None = None,
) -> bool:
    """Called when an agent mounts: the hook-stamped transcript path names the session (its file
    name is the session id). Quietly does nothing without one. Earlier agents of the same session
    are closed at this moment (a new generation starts where the old one ended)."""
    if not transcript_path:
        return False
    sid = Path(transcript_path).stem
    if len(sid) < 8:
        return False
    at = now or dt.datetime.now(dt.UTC)
    await pool.execute(
        "UPDATE agent_sessions SET to_at = LEAST(COALESCE(to_at, $3), $3) "
        "WHERE harness = $1 AND session_id = $2 AND agent_id <> $4 AND from_at < $3 "
        "  AND (to_at IS NULL OR to_at > $3)", HARNESS, sid, at, agent_id)
    await record_agent_session(pool, agent_id=agent_id, session_id=sid,
                               source_path=transcript_path, at=at)
    return True


async def touch_session(
    pool: asyncpg.Pool, *, session_id: str, source_path: str | None, seen_at: dt.datetime,
    harness: str = HARNESS,
) -> None:
    """The watch of the transcripts saw this session: the agent that worked in it last is still
    there up to `seen_at`, and a path that was stale is mended."""
    await pool.execute(
        "UPDATE agent_sessions SET source_path = COALESCE($3, source_path), "
        "  to_at = GREATEST(COALESCE(to_at, $4), $4) "
        "WHERE harness = $1 AND session_id = $2 AND from_at <= $4 AND NOT EXISTS ("
        "  SELECT 1 FROM agent_sessions n WHERE n.harness = $1 AND n.session_id = $2 "
        "    AND n.from_at > agent_sessions.from_at AND n.from_at <= $4)",
        harness, session_id, source_path, seen_at)


async def backfill_agent_sessions(
    pool: asyncpg.Pool, *, projects_dir: Path | None = None,
) -> dict[str, int]:
    """Fill the past from the transcripts: every file that says "ALREADY MOUNTED as <agent>"
    proves that agent worked in that session from that time. Rows are marked `derived`. Files
    that say nothing get nothing. Safe to run again."""
    root = projects_dir or _PROJECTS
    files = await asyncio.to_thread(lambda: sorted(root.glob("*/*.jsonl")))
    done = {"files": len(files), "files_with_agents": 0, "rows": 0}
    for path in files:
        spans = await asyncio.to_thread(scan_transcript, path)
        if not spans:
            continue
        done["files_with_agents"] += 1
        for s in spans:
            await record_agent_session(
                pool, agent_id=s.agent_id, session_id=path.stem, source_path=str(path),
                at=s.from_at, to_at=s.to_at, derived=True)
            done["rows"] += 1
    return done


# --- the way back ------------------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower()).strip()


def _flat(o: Any, out: list[str]) -> None:
    if isinstance(o, str):
        out.append(o)
    elif isinstance(o, dict):
        for v in o.values():
            _flat(v, out)
    elif isinstance(o, list):
        for v in o:
            _flat(v, out)


def _first_time_at_or_after(f: Any, pos: int) -> tuple[dt.datetime | None, int]:
    f.seek(pos)
    if pos:
        f.readline()
    while True:
        start = f.tell()
        line = f.readline()
        if not line:
            return None, start
        m = _TS.search(line)
        if m:
            return _when(m.group(1)), start


def _lines_between(path: str, lo: dt.datetime, hi: dt.datetime) -> list[tuple[int, bytes]]:
    """The lines whose time is within [lo, hi], with the byte offset each starts at: found by
    bisecting on the times the lines carry, so a large file is not read whole."""
    size = os.path.getsize(path)
    out: list[tuple[int, bytes]] = []
    with open(path, "rb") as f:
        a, b = 0, size
        while b - a > 4096:
            mid = (a + b) // 2
            t, _ = _first_time_at_or_after(f, mid)
            if t is None or t >= lo:
                b = mid
            else:
                a = mid
        f.seek(a)
        if a:
            f.readline()
        while True:
            start = f.tell()
            line = f.readline()
            if not line:
                break
            m = _TS.search(line)
            if not m:
                continue
            t = _when(m.group(1))
            if t < lo:
                continue
            if t > hi:
                break
            out.append((start, line))
    return out


@dataclass
class Moment:
    session_id: str
    path: str
    offset: int
    line_uuid: str | None
    at: dt.datetime | None
    sure: str  # "exact" | "probable"


def _match(
    lines: list[tuple[int, bytes]], text: str, must_contain: str | None = None,
) -> tuple[str, int, bytes] | None:
    want = _norm(text)[:50]
    words = [w for w in _norm(text).split()[:10] if len(w) > 2]
    best: tuple[str, int, bytes] | None = None
    for off, line in lines:
        if b'"tool_use"' not in line:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        parts: list[str] = []
        _flat((o.get("message") or {}).get("content", []), parts)
        blob = _norm(" ".join(parts))
        if must_contain and must_contain not in blob:
            continue
        if want and want in blob:
            return "exact", off, line
        if (best is None and words
                and sum(w in blob for w in words) >= max(4, int(0.8 * len(words)))):
            best = ("probable", off, line)
    return best


def _find_file(session_id: str, stored: str | None, root: Path | None) -> str | None:
    if stored and os.path.exists(stored):
        return stored
    hits = sorted((root or _PROJECTS).glob(f"*/{session_id}*.jsonl"))
    return str(hits[0]) if hits else None


async def _search_session(
    session_id: str, stored: str | None, text: str, lo: dt.datetime, hi: dt.datetime,
    root: Path | None, must_contain: str | None = None,
) -> tuple[Moment, bool] | None:
    path = await asyncio.to_thread(_find_file, session_id, stored, root)
    if path is None:
        return None
    lines = await asyncio.to_thread(_lines_between, path, lo, hi)
    hit = _match(lines, text, must_contain)
    if hit is None:
        return None
    sure, off, line = hit
    uid = re.search(rb'"uuid":"([0-9a-f-]{36})"', line)
    t = _TS.search(line)
    return (Moment(session_id, path, off, uid.group(1).decode() if uid else None,
                   _when(t.group(1)) if t else None, sure), path != stored)


async def find_moment(
    pool: asyncpg.Pool, *, agent_id: str, text: str, at: dt.datetime,
    before: dt.timedelta = dt.timedelta(minutes=5), after: dt.timedelta = dt.timedelta(minutes=5),
    root: Path | None = None,
) -> Moment | None:
    """The moment in a conversation where `agent_id` wrote `text` at about `at`, or None. Looks
    in the sessions the record holds for the agent (those covering `at` first), then in the
    agent's first session id; a path found by search is healed in the record."""
    lo, hi = at - before, at + after
    rows = await pool.fetch(
        "SELECT session_id, source_path, from_at, to_at FROM agent_sessions "
        "WHERE agent_id = $1 AND harness = $2 "
        "ORDER BY (from_at <= $3 AND COALESCE(to_at, $3) >= $3) DESC, from_at DESC",
        agent_id, HARNESS, hi)
    tried: set[str] = set()
    cands = [(r["session_id"], r["source_path"]) for r in rows]
    first = await pool.fetchval(
        "SELECT a.value #>> '{}' FROM assertions a JOIN objects o ON o.id = a.object_id "
        "WHERE o.type = 'Agent' AND o.canonical = $1 AND a.name = 'session' "
        "ORDER BY a.id LIMIT 1", agent_id)
    if first:
        sess = await pool.fetchrow(
            "SELECT session_id, source_path FROM harness_sessions "
            "WHERE harness = $1 AND (anchor_sid = $2 OR session_id LIKE $2 || '%') LIMIT 1",
            HARNESS, first)
        cands.append((sess["session_id"], sess["source_path"]) if sess else (first, None))
    for sid, stored in cands:
        if sid in tried:
            continue
        tried.add(sid)
        got = await _search_session(sid, stored, text, lo, hi, root)
        if got is None:
            continue
        moment, healed = got
        if healed:
            await pool.execute(
                "UPDATE agent_sessions SET source_path = $3 WHERE harness = $1 AND session_id = $2",
                HARNESS, sid, moment.path)
        return moment
    return None


async def find_commit_moment(
    pool: asyncpg.Pool, *, subject: str, authored_at: dt.datetime, root: Path | None = None,
) -> tuple[str | None, Moment] | None:
    """The worker's own commit, in the worker's own transcript: a `git commit` whose message
    begins with the commit's subject. The sessions the record shows were open when it was made
    are searched first (they also name the agent that wrote it); then any other session seen
    at that time, for which the words alone decide and the agent is not named. The commit's
    own words must stand in a command that says `git commit`: a mail that only mentions the
    commit is not it. Returns (agent that wrote it or None, moment), or None."""
    lo, hi = authored_at - dt.timedelta(minutes=20), authored_at + dt.timedelta(minutes=2)
    rows = await pool.fetch(
        "SELECT agent_id, session_id, source_path FROM agent_sessions "
        "WHERE harness = $1 AND from_at <= $3 AND COALESCE(to_at, $3) >= $2 "
        "ORDER BY derived, from_at DESC", HARNESS, lo, hi)
    seen: set[str] = set()
    for r in rows:
        if r["session_id"] in seen:
            continue
        seen.add(r["session_id"])
        got = await _search_session(r["session_id"], r["source_path"], subject, lo, hi, root,
                                    must_contain="git commit")
        if got is not None and got[0].sure == "exact":
            return r["agent_id"], got[0]
    others = await pool.fetch(
        "SELECT session_id, source_path FROM harness_sessions "
        "WHERE harness = $1 AND channel = 'primary' AND first_seen_at <= $3 "
        "  AND last_ingested_at >= $2", HARNESS, lo, hi)
    for r in others:
        if r["session_id"] in seen:
            continue
        seen.add(r["session_id"])
        got = await _search_session(r["session_id"], r["source_path"], subject, lo, hi, root,
                                    must_contain="git commit")
        if got is not None and got[0].sure == "exact":
            return None, got[0]
    return None
