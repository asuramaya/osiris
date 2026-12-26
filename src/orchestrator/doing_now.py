"""What a session at work is doing, for the moment its own status line does not say so.

Claude Code writes a session's status line now and then. When a new turn begins, the line of the
turn before stands there for a while: a question it had asked, the wait it ended with, or the very
message it was just given. None of that is what it does now, and in a long turn a line can be many
minutes old. Then its transcript is asked: the
newest thing it said or named itself in this turn, a sentence of its own or the description it gave
a command. A turn that has said nothing yet says nothing here."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.orchestrator import conversation

REACH = 1024 * 1024                 # how far back from its end the transcript is searched
_SENTENCE = re.compile(r".{12,}?[.!?:](?=\s|$)")


def _first_sentence(text: str) -> str:
    line = next((ln.strip() for ln in text.split("\n") if ln.strip()), "")
    found = _SENTENCE.match(line)
    return (found[0] if found else line).rstrip(".:")


def _begins_turn(content: Any) -> bool:
    """Is this record of the user's side a message, and not the result of a step?"""
    return not any(b.get("type") == "tool_result" for b in conversation._blocks(content))


def of_transcript(path: Path) -> str:
    """The newest words of the turn that goes on now, or "" when there are none within REACH."""
    size, step = path.stat().st_size, ""
    for offset, raw in conversation.newest_first(path, size):
        if size - offset > REACH:
            break
        if raw is None or not (b'"assistant"' in raw or b'"user"' in raw):
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain") or entry.get("isMeta"):
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if entry.get("type") == "user" and _begins_turn(content):
            break
        if entry.get("type") != "assistant":
            continue
        for block in reversed(conversation._blocks(content)):
            if block.get("type") == "text" and (said := _first_sentence(
                    str(block.get("text") or ""))):
                return said
            if block.get("type") != "tool_use":
                continue
            args = block.get("input")
            told = args.get("description") if isinstance(args, dict) else None
            if block.get("name") == "Bash" and isinstance(told, str) and told.strip():
                return told.strip()
            if block.get("name") != "Bash":     # "Command" would say nothing
                step = step or conversation.tool_label(str(block.get("name") or ""), args)
    return step


def of(state: dict[str, Any], projects: Path | None = None) -> str:
    """The same for one session, by its state file; "" when its transcript cannot be read."""
    try:
        path = conversation.find_transcript(state, projects)
        return of_transcript(path) if path is not None else ""
    except OSError:
        return ""
