"""What an agent asks a person through its program's own question tools, and what was answered.

Claude Code has two such calls: one puts up to a few questions with choices, one hands in a plan and
waits for a word on it. Their raw shape is a program's; here it becomes one plain shape that the
chat, For you and the way back all read:

    {"key", "questions": [{"title", "question", "many",
        "options": [{"label", "value", "description", "preview", "recommended"}]}]}
    {"key", "plan": the plan's words}

`key` is made of the question's own words, so that the same question is the same one wherever it was
read. `value` is the label exactly as the agent wrote it: it goes back as the answer. The answers
come from the program's own record of the call, never from reading its sentence about them."""
from __future__ import annotations

import hashlib
import re
from typing import Any

CHOICES, PLAN = "AskUserQuestion", "ExitPlanMode"
_RECOMMENDED = re.compile(r"\s*\((?:recommended|empfohlen)\)\s*$", re.IGNORECASE)
_MOST = 12          # questions of one call, and options of one question
_REFUSED = "<tool_use_error>"


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _key(words: list[str]) -> str:
    return "ask-" + hashlib.sha256("\n".join(w.strip() for w in words).encode()).hexdigest()[:16]


def _option(raw: Any) -> dict[str, Any] | None:
    raw = {"label": raw} if isinstance(raw, str) else raw
    if not isinstance(raw, dict) or not _text(raw.get("label")):
        return None
    value = raw["label"]
    label = _RECOMMENDED.sub("", value).strip()
    out: dict[str, Any] = {"label": label or value.strip(), "value": value,
                           "description": _text(raw.get("description"))}
    if label and label != value.strip():
        out["recommended"] = True
    if isinstance(raw.get("preview"), str) and raw["preview"].strip():
        out["preview"] = raw["preview"]
    return out


def ask_of(tool: str, args: Any) -> dict[str, Any] | None:
    """What this call asks a person, or None when it asks nothing or cannot be read whole: then it
    is shown as the text it is, never as half a question."""
    if not isinstance(args, dict):
        return None
    if tool == PLAN:
        plan = _text(args.get("plan"))
        return {"key": _key([plan]), "plan": plan} if plan else None
    if tool != CHOICES or not isinstance(args.get("questions"), list):
        return None
    out = []
    for q in args["questions"]:
        if not isinstance(q, dict) or not _text(q.get("question")):
            return None
        raw: Any = q.get("options")
        options = [_option(o) for o in raw] if isinstance(raw, list) else []
        if None in options or len(options) > _MOST:
            return None
        out.append({"title": _text(q.get("header")), "question": q["question"],
                    "many": bool(q.get("multiSelect")), "options": options})
    return {"key": _key([q["question"] for q in out]), "questions": out} \
        if 0 < len(out) <= _MOST else None


def title(block: Any) -> str:
    """One line for a session that waits on such questions: the first, and how many more."""
    qs = block.get("questions") if isinstance(block, dict) else None
    if not isinstance(qs, list) or not qs or not isinstance(qs[0], dict):
        return ""
    first, more = _text(qs[0].get("question")), len(qs) - 1
    return first + (f" (and {more} more question{'s' if more > 1 else ''})" if first and more
                    else "")


def plain_answers(ask: dict[str, Any], answers: dict[str, str]) -> str:
    """All answers as one text, for a program that takes no more than typed words. askcard.js
    reads this same form back, so each answer is shown at its own question."""
    if len(ask["questions"]) == 1:
        return next(iter(answers.values()))
    return "\n".join(f"{n}. {q['question']}\n   {answers[q['question']]}"
                     for n, q in enumerate(ask["questions"], 1))


def view(tool: str, args: Any) -> dict[str, Any]:
    """For a line of the chat. A plan stands in the record with no words, or with the words of the
    version before (seen): `file` is where the program keeps it, and what waits is read there."""
    ask = ask_of(tool, args)
    if tool == PLAN and isinstance(args, dict):
        ask = {"key": "", "plan": "", **(ask or {}), "file": _text(args.get("planFilePath"))}
    return {"ask": ask} if ask else {}


def answered(tool_use_result: Any, text: str, ok: bool) -> dict[str, Any]:
    """{answered: {question: answer}} from the program's record; {refused: True} where the program
    never put the question to anybody (its form was wrong)."""
    if not ok and text.lstrip().startswith(_REFUSED):
        return {"refused": True}
    if ok and isinstance(tool_use_result, dict) and _text(tool_use_result.get("plan")):
        return {"approved": _text(tool_use_result["plan"])}
    if not isinstance(tool_use_result, dict) or \
            not isinstance(tool_use_result.get("answers"), dict):
        return {}
    notes = tool_use_result.get("annotations")
    said = {str(q): ", ".join(map(str, a)) if isinstance(a, list) else str(a)
            for q, a in tool_use_result["answers"].items()}
    kept = {str(q): _text(n.get("notes")) for q, n in notes.items()
            if isinstance(n, dict) and _text(n.get("notes"))} if isinstance(notes, dict) else {}
    return {"answered": said, **({"notes": kept} if kept else {})}
