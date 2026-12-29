"""How the answers to a question with choices, or to a plan, get back into a Claude Code session.

Tried on sessions of our own, one way each:
- A session that Osiris started carries our hook (permissions.py). Claude Code hands it the call,
  and it may answer `allow` with the call's input and the answers in it: every answer then stands
  at its own question. A plan is approved the same way (a bare `allow` is ignored), and `deny` with
  words brings the agent the words.
- A session without the hook takes typed words as the answer, the whole text for the FIRST question.
  With one question that is the same record; with several the agent reads all of them in one text.
- What the record says of a plan is not to be trusted: it can hold the version before, or nothing.
  The hook's request has the words that are handed in; without it the program's plan file has.
- A plan without the hook cannot be answered from here: typed words only stand in its queue."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from src.orchestrator import asked, conversation, harness_process

WHOLE, TEXT, TERMINAL = "whole", "text", "terminal"
_PAGE = 12                  # the open call is at the end of the record
TAKEN_WITHIN = 8.0          # seconds the program gets to write the answer down
_given: dict[str, float] = {}       # calls answered from here a moment ago: a second press is none


def _when(at: str) -> float:
    return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()


def _in_record(state: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """(what the last call in the record asks, when nothing came after it; when the last thing in
    the record happened)."""
    path = conversation.find_transcript(state)
    if path is None:
        return None, ""
    for item in reversed(conversation.read_page(path, limit=_PAGE)["items"]):
        if item["who"] not in ("tool", "you", "agent", "peer"):
            continue
        tool = item.get("tool") or {}
        ask = (tool.get("view") or {}).get("ask")
        return (ask if ask and tool.get("ok") is None else None,
                str(tool.get("ended") or item.get("at") or ""))
    return None, ""


def _requests(
    session: str, base: Path,
) -> list[tuple[str, dict[str, Any], dict[str, Any], float]]:
    """[(request id, what it asks, the call's own input, when)] of our hook for this session,
    newest first. A hook whose question was answered elsewhere may stay for a while."""
    from src.orchestrator import permissions

    return [(r["id"], ask, r["input"], float(r["at"]))
            for r in reversed(permissions._requests(base))
            if r["session"] == session[:8] and (base / "pending" / f"{r['id']}.says").exists()
            and (ask := asked.ask_of(r["tool"], r["input"]))]


def _open_call(session: str, base: Path) -> dict[str, Any] | None:
    """{ask, request} of what waits now. The program writes a call into its record sometimes at
    once and sometimes only when it is over, so three places are read: the record, our hook's
    request, and the state file, which holds questions without headings and without saying whether
    several may be chosen."""
    state = conversation.find_job(session)
    if state is None:
        return None
    block = asked.ask_of(asked.CHOICES, state.get("block"))
    ask, last = _in_record(state)
    asking = _requests(session, base)
    if ask is None and block is not None:
        ask = next((a for _r, a, _i, _t in asking if a["key"] == block["key"]), None) or {
            **block, "questions": [{**q, "many": True, "unsure": True}
                                   for q in block["questions"]]}
    if ask is None or "plan" in ask:
        if asking and "plan" in asking[0][1] and last and _when(last) <= asking[0][3]:
            ask = asking[0][1]      # handed in, and nothing has happened since
        elif ask is not None:       # never the record's words: they can be the version before
            ask = {"key": "ask-plan", "plan": "", **(asked.ask_of(asked.PLAN, {
                "plan": harness_process.plan_words(ask.get("file") or "")}) or {})}
    if ask is None:
        return None
    return {"ask": ask, "request": next(
        ((r, given) for r, a, given, _t in asking if a["key"] == ask["key"]), None)}


def _just_given(session: str, key: str, within: float) -> bool:
    return time.monotonic() - _given.get(f"{session[:8]} {key}", -1e9) < within


def waiting(session: str, base: Path | None = None) -> dict[str, Any] | None:
    from src.orchestrator import permissions

    call = _open_call(session, base or permissions.perm_dir())
    if call is None or _just_given(session, call["ask"]["key"], TAKEN_WITHIN):
        return None
    ask = call["ask"]
    way = WHOLE if call["request"] else TERMINAL if "plan" in ask else TEXT
    return {"id": ask["key"], "ask": ask, "way": way,
            **({"command": harness_process.attach_command(session[:8])} if way == TERMINAL else {})}


def _say(behaviour: dict[str, Any]) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                              "decision": behaviour}}, ensure_ascii=False)


async def answer(session: str, call_id: str, answers: dict[str, str], plan: str | None = None,
                 *, base: Path | None = None, within: float = TAKEN_WITHIN) -> dict[str, Any]:
    """Pass the answers on, once, and look whether the program wrote them down. {ok, detail}."""
    from src.orchestrator import permissions

    base = base or permissions.perm_dir()
    call = await asyncio.to_thread(_open_call, session, base)
    if call is None or call["ask"]["key"] != call_id:
        return {"ok": False, "detail": "That question is not waiting any more."}
    mark = f"{session[:8]} {call_id}"
    if _just_given(session, call_id, within * 2):
        return {"ok": False, "detail": "That was already answered a moment ago."}
    is_plan = "plan" in call["ask"]
    if is_plan and plan is None:
        return {"ok": False, "detail": "Say go ahead, or what should be different."}
    _given[mark] = time.monotonic()
    req = call["request"]
    if req is not None:
        rid, given = req
        full = given if is_plan else {**given, "answers": answers}
        words = _say({"behavior": "deny", "message": plan} if is_plan and plan
                     else {"behavior": "allow", "updatedInput": full})
        how, said = await asyncio.to_thread(
            harness_process.pass_answer, base, f"{rid}.say", words, secrets.token_hex(6))
        if how != "passed":
            return {"ok": False, "detail": "That was already answered in another window."
                    if how == "already" else f"The answer could not be passed on ({said})."}
    elif is_plan:
        _given.pop(mark, None)
        return {"ok": False, "detail": "This session takes the word on a plan only in "
                "its terminal."}
    else:
        job = await harness_process.find_job({session, session[:8]})
        if job is None:
            _given.pop(mark, None)
            return {"ok": False, "detail": harness_process.NOT_RUNNING}
        if not await harness_process.speak(job, asked.plain_answers(call["ask"], answers),
                                           person=True):
            _given.pop(mark, None)
            return {"ok": False, "detail": "Claude Code did not take the answer. It still waits."}
    until = time.monotonic() + within
    while time.monotonic() < until:
        await asyncio.sleep(0.25)
        now = await asyncio.to_thread(_open_call, session, base)
        if now is None or now["ask"]["key"] != call_id:
            return {"ok": True, "detail": "Answered."}
    return {"ok": False, "sent": True, "detail": "The answer was handed over, but Claude Code has "
            "not written it down yet. Look again in a moment before you answer once more."}
