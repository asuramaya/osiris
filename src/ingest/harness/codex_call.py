"""Codex says who is calling on every tool call, so nothing of its own has to be read.

Each request's `_meta` carries `threadId` (its session) and `x-codex-turn-metadata`, which
names the model running that turn. It holds across a restart of the memory server and when
the two run on different computers. Seen on Codex 0.135.0.

An anchor here is /codex/<thread id>/jobs/<the first eight of its random end>. The START of a
Codex id is the time: two sessions begun within a minute share it, so it must never name one."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

CLIENT = "codex-mcp-client"  # what it calls itself when it connects
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ROOT = "/codex/"


@dataclass(frozen=True)
class CodexCall:
    anchor: str
    model: str | None


def is_anchor(job_dir: str | None) -> bool:
    return (job_dir or "").startswith(_ROOT)


def read(meta: dict[str, Any] | None) -> CodexCall | None:
    """The session and model one request's `_meta` names, or None when it is not Codex's."""
    turn = (meta or {}).get("x-codex-turn-metadata")
    if not isinstance(turn, dict):
        return None
    thread = str((meta or {}).get("threadId") or turn.get("thread_id") or "").lower()
    if not _ID.fullmatch(thread):
        return None
    model = turn.get("model")
    return CodexCall(f"{_ROOT}{thread}/jobs/{thread[-12:-4]}",
                     model if isinstance(model, str) and model else None)
