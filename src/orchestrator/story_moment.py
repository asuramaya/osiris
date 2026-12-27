"""From a story to the sure moment in the agent's conversation where the thing was made, and from
there to the words a person typed just before. Read after the first answer when it takes longer
than 50 ms: the story is never held up by it.

The way back is the one in src/ingest/agent_sessions.py: the record of every session an agent worked
in, then the conversation bisected on the time its lines carry. It returns the moment or None; a
thing it is not sure of has no moment, so the page shows no jump rather than a wrong one."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections import OrderedDict
from pathlib import Path
from typing import Any

import asyncpg

FIRST_ANSWER_S = 0.05      # the story answers at once; a moment later than this comes by itself
KEEP = 64                  # readings kept for the second call
PERSON_BACK_MIN = 60       # last words of a person at most this far before the work found
_TEXT_MAX = 1500


def _agent_part(story: dict[str, Any]) -> tuple[str, str, dt.datetime] | None:
    """(agent, words, time) of the thing the story is about, from the story itself: the part
    that carries the story's own address, or the decision, or the work item as it was put."""
    for key in ("answered", "asked"):
        part = story.get(key)
        if not part or not part.get("who") or not str(part["who"]).startswith("agent:"):
            continue
        mine = part.get("ref") == story.get("ref") or (
            story["kind"] in ("decision", "work item") and part.get("kind") in
            ("decision", "work item", "closed"))
        when = _when(part.get("at"))
        if mine and part.get("text") and when is not None:
            return str(part["who"]), str(part["text"]), when
    return None


def _when(iso: Any) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(iso)) if iso else None
    except ValueError:
        return None


_JOBS: dict[str, Any] = {"at": 0.0, "by_session": {}}


def job_of(session_id: str) -> str | None:
    """The id the conversation route takes for a session: the job whose state file says this is
    the session it runs now (the route opens that session, and only that one). None for a session
    that has since been replaced in its job: there the page can show no jump."""
    import time

    from src.orchestrator import home

    def state_session(job_dir: Path) -> str:
        try:
            return str(json.loads((job_dir / "state.json").read_text()).get("sessionId") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    root = home.JOBS
    direct = root / session_id[:8]
    if state_session(direct) == session_id:
        return session_id[:8]
    if time.time() - float(_JOBS["at"]) > 60:       # every job once a minute, not per story
        _JOBS["by_session"] = {state_session(d): d.name for d in root.iterdir() if d.is_dir()}
        _JOBS["at"] = time.time()
    found = _JOBS["by_session"].get(session_id)
    return str(found) if found else None


def route_offset(job: str | None, moment_path: str, offset: int,
                 line_uuid: str | None) -> tuple[str | None, int]:
    """The line of the moment in the file the conversation route of this job opens. The same
    session can lie in two folders (copies, one of them longer); the route opens one, so the
    line is looked for there by its own id. Not found there: no job, hence no jump."""
    import mmap

    from src.orchestrator import conversation

    if not job:
        return None, offset
    state = conversation.find_job(job)
    path = conversation.find_transcript(state) if state else None
    if path is None:
        return None, offset
    try:
        if path.resolve() == Path(moment_path).resolve():
            return job, offset
        if not line_uuid:
            return None, offset
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            hit = mm.find(b'"uuid":"' + line_uuid.encode() + b'"')
            return (job, mm.rfind(b"\n", 0, hit) + 1) if hit >= 0 else (None, offset)
    except (OSError, ValueError):
        return None, offset


def _person_before(path: str, offset: int, work: dt.datetime) -> dict[str, Any] | None:
    """The last words a person typed in this conversation before the line at `offset`, at most
    PERSON_BACK_MIN minutes before the work; a notice, hook text, tool answer or summary is not
    a person (the same rule as the story's own)."""
    from src.orchestrator.conversation import newest_first
    from src.orchestrator.story import _RAW_TIME, _RAW_USER, _typed_words
    from src.orchestrator.story import _when as stamp

    try:
        lines = newest_first(Path(path), offset)
        read = 0
        for _start, raw in lines:
            if raw is None:
                continue
            read += len(raw)
            if read > 4 * 1024 * 1024:
                return None
            if not _RAW_USER.search(raw) or b"tool_result" in raw:
                continue
            t = _RAW_TIME.search(raw)
            when = stamp(t.group(1).decode().replace("Z", "+00:00")) if t else None
            if when is None or when > work:
                continue
            if work - when > dt.timedelta(minutes=PERSON_BACK_MIN):
                return None
            try:
                words = _typed_words(json.loads(raw))
            except ValueError:
                continue
            if words:
                return {"text": words[:_TEXT_MAX], "at": when}
    except OSError:
        return None
    return None


async def moment_of(pool: asyncpg.Pool, story: dict[str, Any]) -> dict[str, Any] | None:
    """The sure moment of the story's own thing, or None. Never raises: a failure is no moment."""
    try:
        from src.ingest import agent_sessions

        if story.get("kind") == "commit":
            ch = (story.get("changed") or [None])[0]
            when = _when(ch.get("at")) if ch else None
            if not ch or when is None or not ch.get("title"):
                return None
            got = await agent_sessions.find_commit_moment(
                pool, subject=ch["title"], authored_at=when)
            if got is None:
                return None
            who, moment = got
        else:
            part = _agent_part(story)
            if part is None:
                return None
            who = part[0]
            found = await agent_sessions.find_moment(
                pool, agent_id=part[0], text=part[1], at=part[2])
            if found is None:
                return None
            moment = found
        job = await asyncio.to_thread(job_of, moment.session_id)
        job, offset = await asyncio.to_thread(
            route_offset, job, moment.path, moment.offset, moment.line_uuid)
        return {"session": moment.session_id, "job": job,
                "at": moment.at.isoformat() if moment.at else None,
                "line": offset, "line_uuid": moment.line_uuid, "sure": moment.sure,
                "who": who, "_path": moment.path, "_offset": moment.offset}
    except (asyncpg.PostgresError, OSError, ValueError, KeyError):
        return None


def _public(moment: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: v for k, v in moment.items() if not k.startswith("_")} if moment else None


class MomentShelf:
    """The readings of moments in progress or done, by address, so the second call finds what
    the first one started."""

    def __init__(self) -> None:
        self._tasks: OrderedDict[str, asyncio.Task[dict[str, Any] | None]] = OrderedDict()

    def start(self, ref: str, pool: asyncpg.Pool, story: dict[str, Any],
              ) -> asyncio.Task[dict[str, Any] | None]:
        task = self._tasks.pop(ref, None)
        if task is None or (task.done() and task.exception() is not None):
            task = asyncio.ensure_future(self._whole(pool, story))
        self._tasks[ref] = task
        while len(self._tasks) > KEEP:
            self._tasks.popitem(last=False)
        return task

    def get(self, ref: str) -> asyncio.Task[dict[str, Any] | None] | None:
        return self._tasks.get(ref)

    @staticmethod
    async def _whole(pool: asyncpg.Pool, story: dict[str, Any]) -> dict[str, Any] | None:
        return await moment_of(pool, story)


async def story_with_moment(
    pool: asyncpg.Pool, story: dict[str, Any], shelf: MomentShelf,
) -> dict[str, Any]:
    """The story with its moment where it was read within 50 ms; otherwise `moment` is None,
    `moment_pending` is true and the reading goes on for GET /story/moment."""
    if story.get("kind") not in ("decision", "work item", "commit", "mail"):
        return {**story, "moment": None, "moment_pending": False}
    task = shelf.start(str(story["ref"]), pool, story)
    done, _ = await asyncio.wait({task}, timeout=FIRST_ANSWER_S)
    if not done:
        return {**story, "moment": None, "moment_pending": True}
    return await _finish(story, task.result())


async def _finish(story: dict[str, Any], moment: dict[str, Any] | None) -> dict[str, Any]:
    out = {**story, "moment": _public(moment), "moment_pending": False}
    if moment and out.get("asked") is None:
        words = await asyncio.to_thread(
            _person_before, moment["_path"], int(moment["_offset"]),
            _when(moment["at"]) or dt.datetime.now(dt.UTC))
        if words is not None:
            at = _when(moment["at"])
            out["asked"] = {
                "kind": "person", "ref": None, "who": None, "to": moment["who"],
                "at": words["at"].isoformat(), "text": words["text"],
                "before_the_work_s": int((at - words["at"]).total_seconds()) if at else None,
                "via": "the last words of a person before the work, in the conversation "
                       "where the work was found"}
            out["sources"] = sorted({*out.get("sources", []), "conversation"})
    return out


async def second_call(
    pool: asyncpg.Pool, story: dict[str, Any], shelf: MomentShelf,
) -> dict[str, Any]:
    """What GET /story/moment answers: the moment (and the person's words found with it) of a
    story, waiting for the reading the first call started."""
    task = shelf.get(str(story["ref"])) or shelf.start(str(story["ref"]), pool, story)
    try:
        moment = await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
    except TimeoutError:
        return {"moment": None, "moment_pending": True}
    full = await _finish(story, moment)
    return {"moment": full["moment"], "moment_pending": False, "asked": full.get("asked")}
