"""The questions with choices, and the plans, that agents put to a person: which one waits, and the
person's answer to it. Whatever program the agent runs in is asked through its adapter; one that has
no such questions says nothing. An answer is only ever the person's own press in this console: no
agent, no letter and no word of Osiris's can give one."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import asyncpg

from src.orchestrator import harness_process

_log = logging.getLogger(__name__)
_LONGEST = 8000


async def waiting(session: str, adapter: Any = None) -> dict[str, Any]:
    adapter = adapter or harness_process.ClaudeAdapter()
    return {"waiting": await asyncio.to_thread(adapter.waiting_questions, session)}


def _checked(ask: dict[str, Any], answers: dict[str, Any]) -> tuple[dict[str, str], str]:
    """({question: answer}, "") or ({}, what is wrong): one for every question, none besides."""
    out: dict[str, str] = {}
    for q in ask["questions"]:
        given = answers.get(q["question"])
        many = [str(x).strip() for x in given] if isinstance(given, list) else \
            [str(given or "").strip()]
        if not all(many) or not many or (len(many) > 1 and not q["many"]):
            return {}, "Every question needs its answer. Nothing was sent."
        out[q["question"]] = ", ".join(many)
    if set(answers) - set(out):
        return {}, "The question has changed since. Nothing was sent; look at it again."
    if sum(map(len, out.values())) > _LONGEST:
        return {}, f"The answers are over {_LONGEST} characters. Nothing was sent."
    return out, ""


async def answer(
    pool: asyncpg.Pool, session: str, call: str, answers: dict[str, Any], plan: str | None = None,
    *, adapter: Any = None,
) -> dict[str, Any]:
    """Pass on the person's answers to the question `call` of this session. {ok, detail}."""
    adapter = adapter or harness_process.ClaudeAdapter()
    now = await asyncio.to_thread(adapter.waiting_questions, session)
    if now is None or now["id"] != call:
        return {"ok": False, "detail": "That question is not waiting any more."}
    said: dict[str, str] = {}
    if "plan" not in now["ask"]:
        said, wrong = _checked(now["ask"], answers)
        if wrong:
            return {"ok": False, "detail": wrong}
    elif plan is not None and len(plan) > _LONGEST:
        return {"ok": False, "detail": f"That is over {_LONGEST} characters. Nothing was sent."}
    got: dict[str, Any] = await adapter.answer_questions(
        session_id=session, id=call, answers=said, plan=None if plan is None else plan.strip())
    try:
        await pool.execute(
            "INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
            "operator_question_answer", "operator",
            {"session": session, "call": call, "answers": said, "plan": plan,
             "ok": bool(got.get("ok")), "detail": str(got.get("detail"))[:300]})
    except Exception:  # noqa: BLE001 - a log hiccup must not undo an answer already passed on
        _log.warning("could not record the answer to %s", call, exc_info=True)
    return got
