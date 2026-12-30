"""What a terminal can do for one chat and the console could not, on the person's click: choose how
hard a running agent thinks (its effort). Also what is connected to the program on this computer
(tools and plugins), to look at and nothing more. (Taking a stopped agent out of the list is
`agent_acts.remove`, with its question in the crew list: one home.)

Everything the program is asked comes through the adapter (harness_process.py), so another program
answers the same questions or says it cannot."""
from __future__ import annotations

from typing import Any

import asyncpg

from src.orchestrator import agent_acts, harness_process
from src.orchestrator.home import ListSessions

_IN_A_TURN = "{who} is in the middle of a turn. Wait until that ends."


async def set_effort(
    pool: asyncpg.Pool, sid: str, level: str, *, list_sessions: ListSessions | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Ask a running session to think at this level from its next turn on. Refused in words while
    it is in the middle of a turn, when it is not running, and for a level it does not have."""
    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await agent_acts._checked(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    if level not in adapter.effort_levels():
        return {"ok": False, "detail": f"{who} has no such level."}
    if not agent_acts._alive(row):
        return {"ok": False, "detail": f"{who} is not running. Start it from Home first."}
    if agent_acts._busy(row):
        return {"ok": False, "detail": _IN_A_TURN.format(who=who)}
    got = await adapter.set_effort(session_id=str(row.get("sessionId") or sid), level=level)
    ok = bool(got.get("said"))
    detail = (f"Asked {who} to think at {level} from its next turn." if ok
              else str(got.get("why") or f"{who} did not take it."))
    await agent_acts._record(pool, "effort", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


async def connected(cwd: str | None = None, *, adapter: Any = None) -> dict[str, Any]:
    """The tools and plugins connected to the program, for the page. Read only."""
    adapter = adapter or harness_process.ClaudeAdapter()
    return dict(await adapter.connected(cwd))
