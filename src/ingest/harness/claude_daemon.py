"""The Claude harness daemon's control socket: the visible push lane for injected turns.

The UI renders the daemon's job stream, not transcript files. A turn a foreign
`claude -p --resume` appends is real in the record but invisible in that stream (a gap
that was confirmed fixed on 2026-07-20). The daemon holds every backgrounded session as
a job, and its `reply` op injects text as that job's next turn, daemon-owned: the tile
updates, the conversation shows the hop, and the addressee answers in its own window.

THESE ARE UNDOCUMENTED HARNESS INTERNALS, version-fragile BY NATURE. Everything here
fails OPEN (None/False, never raises) so the resume lane stays the permanent fallback:
an EPROTO after a harness update, a missing key, a dead socket, the dispatch simply
falls through to `claude -p --resume` exactly as before this module existed.

Protocol: newline-delimited JSON over the unix socket at
/tmp/cc-daemon-<uid>/<daemon-id>/control.sock; every request carries {proto: 1} and
privileged ops carry auth = the contents of ~/.claude/daemon/control.key (0600,
owned by the user; the worker runs as the same user).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

_PROTO = 1
_TIMEOUT = 3.0


def _sock_paths() -> list[Path]:
    base = Path(tempfile.gettempdir()) / f"cc-daemon-{os.getuid()}"
    try:
        return sorted(base.glob("*/control.sock")) if base.exists() else []
    except OSError:
        return []


def _control_key() -> str | None:
    try:
        key = (Path.home() / ".claude" / "daemon" / "control.key").read_text().strip()
        return key or None
    except OSError:
        return None


async def _call(sock: Path, payload: dict[str, Any], wait_secs: float = _TIMEOUT
                ) -> dict[str, Any] | None:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(sock)), wait_secs)
    except (OSError, TimeoutError):
        return None
    try:
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), wait_secs)
        out = json.loads(line) if line else None
        return out if isinstance(out, dict) else None
    except (OSError, TimeoutError, ValueError):
        return None
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def list_jobs() -> list[dict[str, Any]]:
    """Every job every reachable daemon holds, as data for the agents-view tiles. Each row
    carries its origin socket under `_sock` so a later `reply` reaches the same daemon."""
    out: list[dict[str, Any]] = []
    for sock in _sock_paths():
        r = await _call(sock, {"proto": _PROTO, "op": "list"})
        if r and r.get("ok") and isinstance(r.get("jobs"), list):
            out.extend({**j, "_sock": str(sock)} for j in r["jobs"] if isinstance(j, dict))
    return out


async def job_for(ids: set[str]) -> dict[str, Any] | None:
    """The daemon job holding one of these identities. Matched on the job SHORT (the
    CLAUDE_JOB_DIR basename) or the sessionId (full or 8-char prefix), because a session
    resumed across jobs wears a short that differs from its session id."""
    if not ids:
        return None
    for j in await list_jobs():
        sid = str(j.get("sessionId") or "")
        if (str(j.get("short") or "") in ids or sid in ids or (sid and sid[:8] in ids)):
            return j
    return None


def as_words(text: str, *, allow: tuple[str, ...] = ()) -> str:
    """`text` as words. The program takes a text whose first character is "!" for a shell command
    in the session's folder, and one that begins with "/" and a word for one of its own commands
    (seen on a throwaway session; a space in front makes either plain words). Mail, agents,
    wakes and what a person types as words all pass through here, so they arrive as written, with
    one space in front where they began with one of the two. `allow`: a command of our own that
    may stand (the condensing word)."""
    if text[:1] in ("!", "/") and not text.startswith(allow or ("\0",)):
        return " " + text
    return text


async def reply(job: dict[str, Any], text: str, *, command: bool = False) -> bool:
    """Inject `text` as the job's next turn, daemon-owned and visible in the UI. True only
    on the daemon's own {ok:true}; every failure is False and the caller falls through.

    SANCTIONED, NOT ILLEGAL. This rides the Claude-harness daemon's op='reply'
    control-socket channel. It was initially reported as an RCE and disclosed; Anthropic
    reviewed it and deemed the behavior intended design, so the earlier prohibition on
    building new machinery on it is withdrawn.
    TWO THINGS THAT DID NOT CHANGE, and a reader who skips them will misuse this: (1) an
    injected turn is stamped origin.kind='human' by the harness no matter who wrote it, so
    any caller must carry its own provenance marker rather than let that label stand
    (wake() does exactly this). Attribution honesty is ours to keep, not the harness's to
    give. (2) this is an undocumented internal of someone else's product, sanctioned to
    use but free to break without notice, so the injectable `nudge` parameter in
    trigger.trigger_mail_tick stays as the override hook, kept as operational insurance
    rather than legal cover. (`job_for` above is a read of daemon job state, the same
    liveness read that reachability checks consult.)"""
    if not command:
        text = as_words(text)       # words are delivered as words, whatever they begin with
    key = _control_key()
    raw = str(job.get("_sock") or "")
    short = str(job.get("short") or "")
    if not key or not short or not raw:
        return False
    # no exists() pre-check: a vanished socket just fails the connect below, same fail-open
    sock = Path(raw)
    r = await _call(sock, {"proto": _PROTO, "op": "reply", "short": short,
                           "text": text, "auth": key}, wait_secs=8.0)
    return bool(r and r.get("ok"))
