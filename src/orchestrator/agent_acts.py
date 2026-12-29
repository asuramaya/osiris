"""What the operator can do to a running or finished agent session from the console: stop it,
restart it onto the newest Claude Code, or remove it from the list.

Each takes the session's short id as Home lists it. The id is checked against Claude Code's own
list before anything is run, and only the id from that list is handed to Claude Code, as one
argument and never through a shell. Each act is recorded as the operator's, and each answers in
plain words: {ok, detail}. None reports a success it has not seen in Claude Code's list."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg

from src.orchestrator.home import ListSessions

_log = logging.getLogger(__name__)

OPERATOR = "operator"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{3,63}$")
_RUN_DEADLINE = 30.0
_SETTLE_WAIT = 15.0
_DEAD = ("done", "stopped", "failed", "completed")

Run = Callable[[list[str]], Awaitable[tuple[int, str]]]
Attached = Callable[[dict[str, Any]], Awaitable[bool]]
StopSeat = Callable[..., Awaitable[dict[str, Any]]]


async def _run(argv: list[str]) -> tuple[int, str]:
    """Run Claude Code with these arguments (a list, never a shell string) and return its exit
    code and what it said, outside this service's own control group like every other agent
    process."""
    from src.orchestrator import harness_process
    from src.orchestrator.trigger import outside_our_service

    try:
        proc = await asyncio.create_subprocess_exec(
            *outside_our_service(), *harness_process.command(*argv), start_new_session=True,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT)
    except OSError as exc:
        return 127, str(exc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), _RUN_DEADLINE)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"Claude Code did not answer within {int(_RUN_DEADLINE)} seconds"
    return proc.returncode or 0, out.decode(errors="replace").strip()[-400:]


async def _list_all(list_sessions: ListSessions | None) -> list[dict[str, Any]] | None:
    """Every session Claude Code knows, finished ones too; None when the list cannot be read."""
    from src.orchestrator.harness_process import ClaudeAdapter
    from src.orchestrator.trigger import HarnessListUnreadable

    try:
        if list_sessions is not None:
            return await list_sessions()
        return await ClaudeAdapter().who_runs(include_completed=True)
    except HarnessListUnreadable:
        return None


def _find(rows: list[dict[str, Any]], sid: str) -> dict[str, Any] | None:
    for row in rows:
        if sid in {str(row.get("id") or ""), str(row.get("sessionId") or "")[:8]}:
            return row
    return None


def _name(row: dict[str, Any]) -> str:
    return re.sub(r"^\[[^\]]*\]\s*", "", str(row.get("name") or "")).strip() or str(row.get("id"))


def _alive(row: dict[str, Any]) -> bool:
    """Claude Code still has a process for it (working, or waiting on somebody)."""
    return str(row.get("state") or "").lower() not in _DEAD


def _busy(row: dict[str, Any]) -> bool:
    """In the middle of a turn: Claude Code says busy (a session that is working but idle is
    waiting for someone to speak)."""
    status = str(row.get("status") or "").lower()
    return status == "busy" or (not status and str(row.get("state") or "").lower() in (
        "working", "running"))


async def _someone_attached(row: dict[str, Any]) -> bool:
    """Is a person looking at this session through `claude attach` in a terminal right now?"""
    ids = {str(row.get("id") or ""), str(row.get("sessionId") or "")[:8],
           str(row.get("name") or "")} - {""}

    def scan() -> bool:
        for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                argv = cmdline.read_bytes().split(b"\0")
            except OSError:
                continue
            words = [a.decode(errors="replace") for a in argv if a]
            if "attach" in words and any(Path(w).name == "claude" for w in words[:3]):
                if any(w in ids or w == _name(row) for w in words[words.index("attach") + 1:]):
                    return True
        return False

    return await asyncio.to_thread(scan)


async def _record(pool: asyncpg.Pool, act: str, sid: str, row: dict[str, Any],
                  ok: bool, detail: str) -> None:
    """The operator's act, kept in the audit log whether or not it worked."""
    try:
        await pool.execute(
            "INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
            f"operator_{act}_session", OPERATOR,
            {"session": sid, "name": row.get("name"), "ok": ok, "detail": detail[:300]})
    except Exception:  # noqa: BLE001 - a log hiccup must not undo or hide what was done
        _log.warning("could not record the operator's %s of session %s", act, sid, exc_info=True)


async def _checked(
    sid: str, list_sessions: ListSessions | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """(the session's row in Claude Code's list, or a refusal in plain words)."""
    if not _ID.match(sid or ""):
        return None, "That is not a session id."
    rows = await _list_all(list_sessions)
    if rows is None:
        return None, "Claude Code's list of sessions could not be read. Nothing was done."
    row = _find(rows, sid)
    if row is None:
        return None, "Claude Code has no session with that id."
    return row, None


async def _gone(sid: str, list_sessions: ListSessions | None, *, wait: float,
                want_alive: bool) -> bool:
    """Wait for Claude Code's list to show the session no longer running (or running)."""
    for _ in range(max(1, int(wait))):
        row = _find(await _list_all(list_sessions) or [], sid)
        if row is not None and _alive(row) == want_alive:
            return True
        await asyncio.sleep(1 if wait >= 1 else 0)
    return False


async def stop(
    pool: asyncpg.Pool, sid: str, *, list_sessions: ListSessions | None = None,
    run: Run = _run, attached: Attached = _someone_attached,
    stop_seat: StopSeat | None = None, wait: float = _SETTLE_WAIT,
) -> dict[str, Any]:
    """Stop a session. Its conversation is kept, and Home can start it again."""
    row, refused = await _checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    ok, detail = await _stop_one(pool, sid, row, list_sessions, run, attached, stop_seat, wait)
    await _record(pool, "stop", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


async def _stop_one(
    pool: asyncpg.Pool, sid: str, row: dict[str, Any], list_sessions: ListSessions | None,
    run: Run, attached: Attached, stop_seat: StopSeat | None, wait: float,
) -> tuple[bool, str]:
    who = _name(row)
    if not _alive(row):
        return True, f"{who} is not running."
    typing = await attached(row)
    seat = await _seat_of(pool, sid)
    stopped = False
    if seat is not None:
        # the seat's own path: it also lets go of the seat's mounts, so a start right after
        # does not see a body that is already gone
        stopper = stop_seat or _stop_seat

        async def kill(_pid: int, key: str | None) -> None:
            await run(["stop", key or str(row.get("id"))])

        try:
            out = await stopper(pool, seat, kill)
            stopped = out.get("status") == "stopped"
        except Exception:  # noqa: BLE001 - fall back to stopping it directly
            stopped = False
    if not stopped:
        code, said = await run(["stop", str(row.get("id"))])
        if code != 0:
            return False, f"Claude Code could not stop {who}: {said or 'it gave no reason'}"
    if not await _gone(sid, list_sessions, wait=wait, want_alive=False):
        return False, (f"Claude Code said {who} was stopped, but it still shows as running. "
                       "Look again in a minute.")
    note = (" Someone has it open in a terminal and was cut off. It is yours to stop, so it "
            "was stopped." if typing else "")
    return True, f"Stopped {who}. Its conversation is kept; start it again from Home." + note


async def _stop_seat(pool: asyncpg.Pool, seat: str, kill: Any) -> dict[str, Any]:
    from src.actions.core import Actions
    from src.orchestrator.trigger import stop_seat

    return await stop_seat(Actions(pool), caller=OPERATOR, target=seat,
                           reason="stopped from the console", kill=kill)


async def _seat_of(pool: asyncpg.Pool, sid: str) -> str | None:
    from src.orchestrator.home_actions import _whose

    try:
        _agent, seat, _elsewhere = await _whose(pool, sid)
    except Exception:  # noqa: BLE001 - a lookup hiccup means "no seat", never a failed stop
        return None
    return seat


async def restart(
    pool: asyncpg.Pool, sid: str, *, interrupt: bool = False,
    list_sessions: ListSessions | None = None, run: Run = _run,
    attached: Attached = _someone_attached, wait: float = _SETTLE_WAIT,
) -> dict[str, Any]:
    """Restart a session so it uses the newest Claude Code. It keeps its conversation, model
    and permissions. A restart cuts a turn in progress short, so it is refused while one is
    running unless told to interrupt."""
    row, refused = await _checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = _name(row)
    if not _alive(row):
        # Claude Code's restart only replaces a process that is running; a session that has
        # stopped or finished is started again from Home, which also checks its seat
        return {"ok": False, "detail": f"{who} is not running, so there is nothing to restart. "
                                       "Start it again from Home."}
    if _busy(row) and not interrupt:
        detail = (f"{who} is in the middle of a turn. Restarting would cut it off. "
                  "Stop it, or restart it anyway on purpose.")
        return {"ok": False, "detail": detail, "running": True}
    typing = await attached(row)
    code, said = await run(["respawn", str(row.get("id"))])
    if code != 0:
        ok, detail = False, f"Claude Code could not restart {who}: {said or 'it gave no reason'}"
    elif not await _gone(sid, list_sessions, wait=wait, want_alive=True):
        ok, detail = False, (f"Claude Code said it restarted {who}, but it is not in the list "
                             "of running sessions yet. Look again in a minute.")
    else:
        ok = True
        detail = f"Restarted {who} on the newest Claude Code." + (
            " It was in a turn, which was cut off, as you asked." if _busy(row) else "") + (
            " Someone has it open in a terminal." if typing else "")
    await _record(pool, "restart", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


async def remove(
    pool: asyncpg.Pool, sid: str, *, list_sessions: ListSessions | None = None,
    run: Run = _run,
) -> dict[str, Any]:
    """Take a session that is not running out of Claude Code's list and delete its working
    folder. The conversation is kept. Claude Code decides whether that is safe; this never
    asks it to discard unpushed work or to force a folder away."""
    row, refused = await _checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = _name(row)
    if _alive(row):
        return {"ok": False, "detail": f"{who} is running. Stop it first."}
    code, said = await run(["rm", str(row.get("id"))])
    if code != 0:
        ok, detail = False, _refusal(who, said)
    else:
        ok = True
        detail = f"Removed {who} from the list. Its conversation is kept."
        still = _find(await _list_all(list_sessions) or [], sid)
        if still is not None:
            ok, detail = False, (f"Claude Code said it removed {who}, but it is still in the "
                                 "list. Look again in a minute.")
    await _record(pool, "remove", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


def _refusal(who: str, said: str) -> str:
    """Claude Code's own refusal, in plain words. It refuses when the working folder holds
    work that was never pushed; the operator can decide to discard that in a terminal."""
    low = said.lower()
    if "unpushed" in low or "uncommitted" in low or "discard" in low:
        return (f"Claude Code did not remove {who}: its folder holds work that was never "
                "pushed. Save or push that work first. Throwing it away can only be done "
                f"in a terminal. Claude Code said: {said}")
    return f"Claude Code did not remove {who}: {said or 'it gave no reason'}"
