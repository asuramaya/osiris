"""After the computer restarted: who was at work before it, and the click that brings them back.

The console says it once on Global, in For you: when the computer restarted and which agents were at
work before it. What it says comes from what Osiris already records: the moment the computer started
(the system's own clock of it), the state file each Claude Code session keeps, and the operator's
stops in the audit log. Nobody is started by itself: the click is the operator's, the starts run one
after another, and each agent says starting, running or why not. The line goes when all run, or when
the operator puts it off.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator import home_actions
from src.orchestrator.home import JOBS, ListSessions, _when, read_jobs

BEFORE = timedelta(hours=1)          # "at work before it": recorded in the last hour before the end
_STAT = Path("/proc/stat")
SEEN = "restart_noticed"             # the agents named the first time the restart was seen
PUT_OFF = "operator_put_off_restart"
STOPPED = "operator_stop_session"
_OVER = ("done",)                    # a session that finished its work is not "at work"
_ID = re.compile(r"^[0-9a-f]{8}$")

# the progress of the starts, by the moment of the restart: {boot: {session: {"state", "detail"}}}
RUN: dict[str, dict[str, dict[str, str]]] = {}
_TASKS: set[asyncio.Task[None]] = set()


def boot_time(stat: Path = _STAT) -> datetime | None:
    """When the computer started, from the system's own record; none where it cannot be read."""
    try:
        for line in stat.read_text().splitlines():
            if line.startswith("btime "):
                return datetime.fromtimestamp(int(line.split()[1]), UTC)
    except (OSError, ValueError, IndexError):
        return None
    return None


def _plain_name(job: dict[str, Any], sid: str) -> str:
    name = re.sub(r"^\[[^\]]*\]\s*", "", str(job.get("name") or "")).strip() or sid
    return name[:1].upper() + name[1:]


async def _was_stopped(pool: asyncpg.Pool, sid: str, since: datetime) -> bool:
    """The operator stopped this session after its last sign of work."""
    return bool(await pool.fetchval(
        "SELECT 1 FROM audit_log WHERE action=$1 AND payload->>'session'=$2 "
        "AND (payload->>'ok')::boolean AND created_at >= $3 LIMIT 1",
        STOPPED, sid, since - timedelta(minutes=1)))


async def _at_work(pool: asyncpg.Pool, boot: datetime, jobs_root: Path) -> tuple[
        datetime | None, list[dict[str, str]]]:
    """(the last moment recorded before the end, the sessions at work in the hour before it)."""
    jobs = await asyncio.to_thread(read_jobs, jobs_root)
    seen = {sid: (job, _when(job.get("updatedAt"))) for sid, job in jobs.items()}
    before = {sid: (job, at) for sid, (job, at) in seen.items() if at is not None and at <= boot}
    if not before:
        return None, []
    end = max(at for _job, at in before.values())
    out = []
    for sid, (job, at) in sorted(before.items(), key=lambda kv: kv[1][1], reverse=True):
        if at < end - BEFORE or str(job.get("state") or "") in _OVER or not _ID.match(sid[:8]):
            continue
        if await _was_stopped(pool, sid, at):
            continue
        out.append({"id": sid, "name": _plain_name(job, sid)})
    return end, out


async def _remembered(pool: asyncpg.Pool, boot: datetime) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        "SELECT payload FROM audit_log WHERE action=$1 AND payload->>'boot'=$2 "
        "ORDER BY id LIMIT 1", SEEN, boot.isoformat())
    return dict(row["payload"]) if row else None


async def read_restart(
    pool: asyncpg.Pool, *, boot: datetime | None = None, jobs_root: Path = JOBS,
    list_sessions: ListSessions | None = None,
) -> dict[str, Any] | None:
    """What the console says about a restart of the computer, or none: the computer did not restart
    since anybody was at work, nobody is left to bring back, or the operator put it off."""
    boot = boot or boot_time()
    if boot is None:
        return None
    if await pool.fetchval(
            "SELECT 1 FROM audit_log WHERE action=$1 AND payload->>'boot'=$2 LIMIT 1",
            PUT_OFF, boot.isoformat()):
        return None
    noticed = await _remembered(pool, boot)
    if noticed is None:
        end, agents = await _at_work(pool, boot, jobs_root)
        if end is None or not agents:
            return None
        noticed = {"boot": boot.isoformat(), "end": end.isoformat(), "agents": agents}
        await pool.execute("INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
                           SEEN, "console", noticed)
    live = await home_actions._list(list_sessions)
    alive = set().union(*(home_actions._ids(r) for r in live)) if live else set()
    progress = RUN.get(boot.isoformat(), {})
    agents = []
    for a in noticed["agents"]:
        sid = a["id"]
        if sid in alive or sid[:8] in alive:
            state, detail = "running", ""
        else:
            got = progress.get(sid) or {}
            state, detail = got.get("state", "down"), got.get("detail", "")
        agents.append({"id": sid, "name": a["name"], "state": state, "detail": detail})
    if all(a["state"] == "running" for a in agents):
        return None
    return {"boot": noticed["boot"], "restarted_at": noticed["boot"], "end": noticed["end"],
            "agents": agents, "busy": any(a["state"] in ("starting", "waiting") for a in agents)}


async def _start_all(
    pool: asyncpg.Pool, boot: str, ids: list[str], **hooks: Any,
) -> None:
    """One after another: each says starting, then running, or why not."""
    run = RUN.setdefault(boot, {})
    for sid in ids:
        run[sid] = {"state": "waiting", "detail": ""}
    for sid in ids:
        run[sid] = {"state": "starting", "detail": ""}
        try:
            got = (await home_actions.resume(pool, [sid], **hooks))[0]
            run[sid] = ({"state": "running", "detail": ""} if got.get("ok")
                        else {"state": "failed", "detail": str(got.get("detail") or "")})
        except Exception as exc:  # noqa: BLE001, a start that broke says so and the next goes on
            run[sid] = {"state": "failed", "detail": f"It could not be started: {exc}"}


def begin(pool: asyncpg.Pool, boot: str, ids: list[str], **hooks: Any) -> asyncio.Task[None]:
    """Start the chosen agents again, one after another, in the background; the answer is read from
    `read_restart` while it runs. Only on the operator's click: nothing calls this by itself."""
    chosen = [i for i in dict.fromkeys(ids) if i]
    task = asyncio.ensure_future(_start_all(pool, boot, chosen, **hooks))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


async def put_off(pool: asyncpg.Pool, boot: str) -> dict[str, Any]:
    """The operator put the line off: it does not come back for this restart."""
    await pool.execute("INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
                       PUT_OFF, "operator", {"boot": boot})
    return {"ok": True}


Starter = Callable[[str], Awaitable[tuple[bool, str]]]
