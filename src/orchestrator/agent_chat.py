"""Two choices the operator makes about one agent's chat, each only on their click: condense it
now, and start a new chat in the same place.

Nothing here runs by itself. Condensing is a word to the running session, refused in words while
it is in the middle of a turn. A new chat stops the running one (named on the button, never in the
middle of a turn) and starts another in the same folder; the earlier chat stays as it was and can be
read. What the program is asked comes through the adapter (harness_process.py)."""
from __future__ import annotations

from typing import Any

import asyncpg

from src.orchestrator import agent_acts, harness_process
from src.orchestrator.home import ListSessions

KEEP_LIMIT = 500
_IN_A_TURN = "{who} is in the middle of a turn. Wait until that ends."


async def compact(
    pool: asyncpg.Pool, sid: str, keep: str = "", *, list_sessions: ListSessions | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Condense the chat of one running session, keeping what `keep` says. {ok, detail}."""
    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await agent_acts._checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    keep = " ".join((keep or "").split())
    if len(keep) > KEEP_LIMIT:
        return {"ok": False, "detail": f"What to keep is over {KEEP_LIMIT} characters."}
    if not agent_acts._alive(row):
        return {"ok": False, "detail": f"{who} is not running. Start it from Home first."}
    if agent_acts._busy(row):
        return {"ok": False, "detail": _IN_A_TURN.format(who=who)}
    got = await adapter.compact(session_id=str(row.get("sessionId") or sid), keep=keep)
    ok = bool(got.get("said"))
    detail = (f"Asked {who} to condense its chat" + (f", keeping: {keep}" if keep else "")
              + ". It does it between turns." if ok else str(got.get("why") or "It was not sent."))
    await agent_acts._record(pool, "compact", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


async def new_chat(
    pool: asyncpg.Pool, sid: str, *, list_sessions: ListSessions | None = None,
    run: agent_acts.Run = agent_acts._run,
    attached: agent_acts.Attached = agent_acts._someone_attached,
    stop_seat: agent_acts.StopSeat | None = None, launch: Any = None, adapter: Any = None,
    wait: float = agent_acts._SETTLE_WAIT,
) -> dict[str, Any]:
    """Start a new chat in the folder of this session. A running one is stopped first, never in
    the middle of a turn, and stays readable. {ok, detail}."""
    from src.actions.core import Actions
    from src.orchestrator.home_start import _SAYS, _handle_of

    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await agent_acts._checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    folder = str(row.get("cwd") or "")
    if not folder:
        return {"ok": False, "detail": f"The folder {who} works in is not known, so no new chat "
                                       "was started."}
    alive = agent_acts._alive(row)
    if alive and agent_acts._busy(row):
        return {"ok": False, "detail": _IN_A_TURN.format(who=who)}
    if alive:
        ok, detail = await agent_acts._stop_one(
            pool, sid, row, list_sessions, run, attached, stop_seat, wait)
        if not ok:
            await agent_acts._record(pool, "new_chat", sid, row, False, detail)
            return {"ok": False, "detail": f"{detail} No new chat was started."}
    seat = await agent_acts._seat_of(pool, sid)
    stopped = (f"{who}'s earlier chat was stopped" if alive
               else f"{who}'s earlier chat was not running")
    if seat is not None:
        if launch is None:
            from src.orchestrator.trigger import launch_seat as launch
        handle = await _handle_of(pool, seat)
        if handle is None:
            return {"ok": False, "detail": f"{stopped}, and its seat has no name, so no new chat "
                                           "was started."}
        out = await launch(Actions(pool), caller="operator", target=handle, message="",
                           operator_authorized=True)
        status = str(out.get("status") or "")
        ok = status == "launched"
        why = "" if ok else " " + str(_SAYS.get(status) or out.get("detail") or out.get("error")
                                      or "It could not be started.")
    else:
        got = await adapter.spawn(repo=folder)
        ok = "error" not in got
        why = "" if ok else " " + str(got["error"])
    if ok:
        detail = f"Started a new chat for {who} in the same place. The earlier chat stays readable."
    else:
        detail = f"{stopped}, but the new chat did not start.{why} Start it again from Home."
    await agent_acts._record(pool, "new_chat", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}
