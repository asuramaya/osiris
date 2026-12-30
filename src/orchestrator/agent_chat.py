"""Two choices the operator makes about one agent's chat, each only on their click: condense it
now, and start a new chat in the same place.

Nothing here runs by itself. Condensing is a word to the running session, refused in words while
it is in the middle of a turn. A new chat stops the running one (named on the button, never in the
middle of a turn) and starts another in the same folder; the earlier chat stays as it was and can be
read. What the program is asked comes through the adapter (harness_process.py)."""
from __future__ import annotations

from datetime import datetime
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
    if ok:      # no scheduled wake of this agent while it condenses
        seat = await agent_acts._seat_of(pool, sid)
        if seat is not None:
            from src.orchestrator import wake_periods

            await wake_periods.hold(pool, seat)
    await agent_acts._record(pool, "compact", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


async def new_chat(
    pool: asyncpg.Pool, sid: str, *, list_sessions: ListSessions | None = None,
    run: agent_acts.Run = agent_acts._run,
    attached: agent_acts.Attached = agent_acts._someone_attached,
    stop_seat: agent_acts.StopSeat | None = None, launch: Any = None, adapter: Any = None,
    wait: float = agent_acts._SETTLE_WAIT, mode: str | None = None,
) -> dict[str, Any]:
    """Start a new chat in the folder of this session. A running one is stopped first, never in
    the middle of a turn, and stays readable. {ok, detail}. `mode` is what the new chat may start
    in (the person's click): only a mode of harness_panel.MODES, never the one that skips every
    question, and only here, where a NEW session begins: any option on a resume makes a copy."""
    from src.actions.core import Actions
    from src.orchestrator import harness_panel
    from src.orchestrator.home_start import _SAYS, _handle_of

    adapter = adapter or harness_process.ClaudeAdapter()
    try:
        word = harness_panel.start_word(mode)
    except ValueError as exc:
        return {"ok": False, "detail": f"{exc} Nothing was started."}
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
                           operator_authorized=True, **({"permission_mode": word} if word else {}))
        status = str(out.get("status") or "")
        ok = status == "launched"
        why = "" if ok else " " + str(_SAYS.get(status) or out.get("detail") or out.get("error")
                                      or "It could not be started.")
    else:
        got = await adapter.spawn(repo=folder, **({"permission_mode": word} if word else {}))
        ok = "error" not in got
        why = "" if ok else " " + str(got["error"])
    if ok:
        detail = f"Started a new chat for {who} in the same place. The earlier chat stays readable."
    else:
        detail = f"{stopped}, but the new chat did not start.{why} Start it again from Home."
    await agent_acts._record(pool, "new_chat", sid, row, ok, detail)
    return {"ok": ok, "detail": detail}


def _chat_file_row(sid: str) -> dict[str, Any] | None:
    """A stopped session the program's list no longer knows (taken out with Remove, or very old)
    but whose chat file is still on this computer: a row for it made from that file, so a copy can
    still be made from any message of it. None where there is no such file or its folder is
    not known."""
    import json
    import re

    if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f-]{27})?", sid or ""):
        return None
    from src.orchestrator import conversation

    path, cwd = conversation.newest_copy(conversation.PROJECTS, f"{sid[:8]}*.jsonl"), ""
    if path is None:
        return None
    try:
        with path.open("rb") as fh:
            for _ in range(60):
                line = fh.readline()
                if not line:
                    break
                try:
                    got = json.loads(line)
                except ValueError:
                    continue
                if isinstance(got, dict) and isinstance(got.get("cwd"), str):
                    cwd = got["cwd"]
                    break
    except OSError:
        return None
    return {"id": sid[:8], "sessionId": path.stem, "cwd": cwd, "name": sid[:8], "state": "stopped",
            "status": "idle", "pid": None}


async def _row_for_copy(
    sid: str, list_sessions: ListSessions | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """The session's row for a copy: from the program's list, or, where the list does not know it,
    from its chat file."""
    row, refused = await agent_acts._checked(sid, list_sessions)
    if row is None and (made := _chat_file_row(sid)) is not None:
        return made, None
    return row, refused


async def continue_plan(
    pool: asyncpg.Pool, sid: str, at: str, *, list_sessions: ListSessions | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """What 'Continue from here' on this message would do, for the question before the click:
    {ok, ended_at, inside_turn, running_command?, who} or {ok: False, detail}. Nothing is made."""
    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await _row_for_copy(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    alive = agent_acts._alive(row)
    if alive and agent_acts._busy(row):
        return {"ok": False, "detail": _IN_A_TURN.format(who=who)}
    got = await adapter.fork_plan(session_id=str(row.get("sessionId") or sid), at=at)
    if not got.get("possible"):
        return {"ok": False, "detail": str(got.get("why") or "It cannot be copied.")}
    return {"ok": True, "who": who, "running": alive, "ended_at": got.get("ended_at"),
            "inside_turn": bool(got.get("inside_turn"))}


async def _unseen_mail(pool: asyncpg.Pool, holder: str, after: str) -> list[tuple[int, str]]:
    """The mail the earlier chat read after `after`: (number, who from), oldest first."""
    from src.orchestrator.agents import _generation

    line = _generation(holder)[0]
    when = datetime.fromisoformat(after)
    rows = await pool.fetch(
        "SELECT m.id, m.from_agent FROM fleet_messages m "
        "WHERE (m.to_agent = $1 OR m.to_agent LIKE $1 || '-%') AND m.read_at > $2 UNION "
        "SELECT m.id, m.from_agent FROM message_recipients r "
        "JOIN fleet_messages m ON m.id = r.message_id "
        "WHERE (r.agent_id = $1 OR r.agent_id LIKE $1 || '-%') AND r.read_at > $2 "
        "ORDER BY id LIMIT 30", line, when)
    return [(int(r["id"]), str(r["from_agent"])) for r in rows]


def notice_words(ended_at: str | None, unseen: list[tuple[int, str]], names: Any) -> str:
    """The first words of the new chat, from us and marked so: what it is, that the folder did not
    go back, and what the earlier chat did after the cut (mail it read, by number and sender)."""
    when = ended_at or "an earlier point"
    out = (f"System notice: this chat is a copy of an earlier one, up to {when}. The folder was "
           "not set back to that time: look at it before you trust your memory of it. Whatever "
           "the earlier chat wrote into the graph after that time stands: look before you "
           "repeat it.")
    if unseen:
        shown = ", ".join(f"{n} from {names.of(who)}" for n, who in unseen)
        out += f" Mail the earlier chat read after that time, which you have not seen: {shown}."
    return out


async def continue_from(
    pool: asyncpg.Pool, sid: str, at: str, *, list_sessions: ListSessions | None = None,
    run: agent_acts.Run = agent_acts._run,
    attached: agent_acts.Attached = agent_acts._someone_attached,
    stop_seat: agent_acts.StopSeat | None = None, adapter: Any = None,
    wait: float = agent_acts._SETTLE_WAIT,
) -> dict[str, Any]:
    """A new chat from a message of this one: the chat up to the end of that message's turn is
    copied, the running chat is stopped (after the copy is written and checked, never in the
    middle of a turn) and the copy starts in its place. The first chat stays as it was and can be
    read. For an agent that holds a seat the copy is filed as its next session. {ok, detail}."""
    from src.actions.core import Actions
    from src.orchestrator.handshake import record_session_anchor
    from src.orchestrator.home_actions import _whose
    from src.orchestrator.messages import Names
    from src.orchestrator.mounts import save_mount

    adapter = adapter or harness_process.ClaudeAdapter()
    row, refused = await _row_for_copy(sid, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    who = agent_acts._name(row)
    folder = str(row.get("cwd") or "")
    if not folder:
        return {"ok": False, "detail": f"The folder {who} works in is not known, so nothing "
                                       "was copied."}
    alive = agent_acts._alive(row)
    if alive and agent_acts._busy(row):
        return {"ok": False, "detail": _IN_A_TURN.format(who=who)}
    holder, _seat, elsewhere = await _whose(pool, sid)
    if elsewhere:
        return {"ok": False, "detail": "Another agent has taken its seat since. Nothing was "
                                       "copied."}
    stopped: list[str] = []

    async def before_start(cut: Any) -> str | None:
        if not alive:
            return None
        ok, detail = await agent_acts._stop_one(
            pool, sid, row, list_sessions, run, attached, stop_seat, wait)
        if not ok:
            return f"{detail} Nothing was started."
        stopped.append(detail)
        return None

    names = await Names().load(pool)

    async def notice(cut: Any) -> str:
        unseen = await _unseen_mail(pool, holder, cut.ended_at) if holder and cut.ended_at else []
        return notice_words(cut.ended_at, unseen, names)

    got = await adapter.fork(session_id=str(row.get("sessionId") or sid), at=at, repo=folder,
                             notice=notice, before_start=before_start)
    if not got.get("forked"):
        said = str(got.get("why") or "The copy could not be made.")
        if stopped:
            said += f" {who}'s earlier chat is stopped; start it again from Home."
        await agent_acts._record(pool, "continue", sid, row, False, said)
        return {"ok": False, "detail": said}
    new = str(got["session_id"])
    if holder:
        await record_session_anchor(Actions(pool), agent_id=holder, session_id=new,
                                    actor="operator-continue")
        await save_mount(pool, job_dir=str(harness_process.job_folder(new[:8])),
                         agent_id=holder, project=None, cwd=folder, model=None,
                         session_key=None)
    ended = got.get("ended_at")
    try:
        clock = datetime.fromisoformat(str(ended)).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        clock = "an earlier time"
    detail = (f"{who} continues in a new chat from a message of {clock}. The earlier chat "
              "stays readable.")
    await agent_acts._record(pool, "continue", sid, row, True, detail)
    return {"ok": True, "detail": detail, "session": new}
