"""A temporary identity, for a program the memory server cannot recognise again.

Most programs give nothing that names their session, and keep no record this server can read.
The full server refuses to mount them. The small profile lets them in for one connection: the
id says it is temporary and carries the program's own name (agent:temp-<program>-<number>).
It may record, open and close promises, and leave or pick up a project's handoff. It may not
take a seat, read or send mail, or act in anyone else's name."""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

PREFIX = "agent:temp-"

# what it may call; a tool added later is closed to it until it is named here
_OPEN = frozenset({"mount", "orient", "record_decision", "open_thread", "thread", "recall",
                   "search", "settle", "ack_handoff"})
# arguments that would write, or arrive, as somebody else
_AS_ANOTHER = ("subagent_id", "session_anchor", "operator_authorized", "job_dir",
               "bridge_session_id", "transcript_path")
_salt = secrets.token_hex(8)  # a connection's key must not be readable from its public id


def temporary_id(client: str | None, conn_key: str) -> str:
    number = hashlib.sha256(f"{_salt}{conn_key}".encode()).hexdigest()[:10]
    name = re.sub(r"[^a-z0-9]+", "-", client or "").strip("-") or "unnamed"
    return f"{PREFIX}{name}-{number}"


def is_temporary(agent_id: str | None) -> bool:
    return bool(agent_id and agent_id.startswith(PREFIX))


def refusal(tool: str, arguments: dict[str, Any], agent_id: str | None) -> str | None:
    """Why this caller may not make this call in the small profile, or None when it may.
    A caller who never mounted has no mailbox either."""
    if agent_id is None:
        return ("mount first: mail belongs to an agent the server knows"
                if tool in ("inbox", "send") else None)
    if not is_temporary(agent_id):
        return None
    if tool not in _OPEN:
        return (f"{tool} is not open to a temporary identity. It may record decisions, open and "
                "close promises, and leave a handoff")
    items = [arguments, *(i for i in arguments.get("decisions") or [] if isinstance(i, dict))]
    for name in _AS_ANOTHER:
        if any(i.get(name) for i in items):
            return f"a temporary identity acts only as itself, so {name} is refused"
    return None
