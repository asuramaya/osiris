"""The person's newest own message before a place in a conversation, without reading the pages
between.

The line at the top of a chat names the message all this work belongs to. It often lies tens of
megabytes further back than what is shown. Reading there page by page parsed, sent and drew every
step on the way, and gave up after a few pages; here only lines that can hold a person's words are
parsed."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from src.orchestrator import conversation
from src.orchestrator.sent_midway import about_queue

# How far back it is looked for: about a quarter of a second of reading.
REACH = 128 * 1024 * 1024
_TEXT_MAX = 2000        # the line at the top shows the first line of it


def _can_be_own(raw: bytes) -> bool:
    return (b'"user"' in raw and b'"tool_result"' not in raw) or about_queue(raw)


def newest_own(path: Path, before: int, intent: str = "") -> dict[str, Any] | None:
    """The item a page would show for it, its text cut, or None when none is within REACH.
    `before` is a page's cursor: the start of a line."""
    end = max(0, min(before, path.stat().st_size))
    for off, raw in conversation.newest_first(path, end):
        if end - off > REACH:
            return None
        if raw is None or not _can_be_own(raw):
            continue
        own = next((i for i in reversed(conversation.parse_line(off, raw, intent)[0])
                    if i["who"] == "you"), None)
        if own is None:
            continue
        if about_queue(raw):    # sent while the agent worked: it stands where it was sent
            told = conversation.follow_queue(path, intent, False).feed(off, raw)[0]
            own = {**own, "id": next((i["id"] for _, i in told), own["id"])}
        return {**own, "text": str(own.get("text") or "")[:_TEXT_MAX]}
    return None
