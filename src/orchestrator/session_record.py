"""Claude Code's own record of a background session, and continuing a session through it.

A stopped or finished background session keeps a record (`~/.claude/jobs/<id>/state.json`) beside
the files the agent left in its working folder. `claude --bg --resume <id>` with no other option
continues that very session with the options it was started with; with any option it starts a copy
under a new id. Osiris used to pass options and, to avoid the copy, ran `claude rm` first. That
removes the record and the whole folder: the agent's files were lost, it left every list until the
new one stood, and emptying a large folder took minutes, longer than the wait of the caller.

So: a session that has a record is continued in place (`continues_in_place`, after `let_go`). Only
where its saved options really must change is the record cleared, and then the files are set aside
first and put back (`clear_keeping_files`); a folder whose files cannot be set aside is not
cleared at all."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from src.orchestrator import harness_process

_log = logging.getLogger(__name__)

_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_OWN = frozenset({"state.json", "timeline.jsonl"})      # the harness's own, gone with the record
Remove = Callable[[str], Awaitable[bool]]


def jobs_root() -> Path:
    return harness_process.jobs_root()


def kept_root() -> Path:
    return Path.home() / ".osiris" / "session-files"


def read_record(session_id: str) -> dict[str, Any] | None:
    """The record of this session, or None. The folder is named by the first eight characters."""
    key = session_id[:8]
    if not _KEY.match(key):
        return None
    try:
        got = json.loads((jobs_root() / key / "state.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(got, dict):
        return None
    whole = str(got.get("resumeSessionId") or got.get("sessionId") or "")
    # a longer id must be this very session: a folder can be taken over by a later one
    return got if len(session_id) <= 8 or whole == session_id else None


def saved_model(record: dict[str, Any]) -> str | None:
    flags = record.get("respawnFlags")
    if isinstance(flags, list) and "--model" in flags[:-1]:
        return str(flags[flags.index("--model") + 1])
    return None


def _same_model(want: str, saved: str) -> bool:
    return want == saved or want in saved.split("-") or saved in want.split("-")


def continues_in_place(session_id: str, model: str | None = None) -> bool:
    """Whether the session is continued by its record alone. `model` is one it MUST run on; a
    record that says another has to be cleared first."""
    record = read_record(session_id)
    if record is None:
        return False
    saved = saved_model(record)
    return model is None or saved is None or _same_model(model, saved)


def is_held(session_id: str) -> bool:
    """Whether Claude Code's service still holds this session as running, by its own roster.
    After a stop it lets go a moment later, though every list already says it ended; a session
    continued in that moment would be started as a copy."""
    try:
        got = json.loads((jobs_root().parent / "daemon" / "roster.json").read_text())
        workers, boss = got["workers"], int(got["supervisorPid"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return session_id[:8] in workers and Path(f"/proc/{boss}").exists()


async def let_go(session_id: str, *, wait: float = 6.0, step: float = 0.2) -> bool:
    """Wait until the session is not held any more. False: it is simply running."""
    for _ in range(max(1, int(wait / step))):
        if not await asyncio.to_thread(is_held, session_id):
            return True
        await asyncio.sleep(step)
    return False


def _set_aside(key: str) -> bool:
    """Move the agent's files out of the session's folder. False when they cannot be moved, and
    then nothing has been: what was moved is put back."""
    home, kept = jobs_root() / key, kept_root() / key
    try:
        names = [n for n in os.listdir(home) if n not in _OWN]
    except OSError:
        return True                                     # no folder: nothing to keep
    if not names:
        return True
    try:
        kept.mkdir(parents=True, exist_ok=True, mode=0o700)
        for n in names:
            if (kept / n).exists():                     # left by an attempt that was cut short
                _merge(home / n, kept / n)
            else:
                os.rename(home / n, kept / n)           # same disk or not at all: never a slow copy
    except OSError as exc:
        _log.error("the files of session %s could not be set aside (%s): not cleared", key, exc)
        _put_back(key)
        return False
    return True


def _merge(src: Path, dst: Path) -> None:
    """Move what is in `src` into `dst`. What is newer in `src` takes its place; nothing is lost
    where a file and a folder have one name: the older one gets another name."""
    if src.is_dir() and not src.is_symlink() and dst.is_dir() and not dst.is_symlink():
        for n in os.listdir(src):
            if os.path.lexists(dst / n):
                _merge(src / n, dst / n)
            else:
                os.rename(src / n, dst / n)
        os.rmdir(src)
        return
    i = 1
    while os.path.lexists(dst.with_name(f"{dst.name}.before-{i}")):
        i += 1
    os.rename(dst, dst.with_name(f"{dst.name}.before-{i}"))
    os.rename(src, dst)


def _put_back(key: str) -> None:
    home, kept = jobs_root() / key, kept_root() / key
    if not kept.is_dir():
        return
    try:
        home.mkdir(parents=True, exist_ok=True)
        for n in os.listdir(kept):
            if os.path.lexists(home / n):
                _merge(home / n, kept / n)
            os.rename(kept / n, home / n)
        kept.rmdir()
    except OSError as exc:
        _log.error("the files of session %s stay in %s: %s", key, kept, exc)


async def _claude_rm(key: str) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            *harness_process.forget_argv(key),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return False
    return await proc.wait() == 0


async def clear_keeping_files(
    key: str, *, remove: Remove | None = None, put_back: bool = True,
) -> bool:
    """Take a stopped session's record away and keep every file the agent left. Whether there was
    a record and it is gone. `put_back=False` leaves the files in `kept_root()` (the session will
    not come back)."""
    if not _KEY.match(key):
        return False
    remove = remove or _claude_rm
    if not await asyncio.to_thread(_set_aside, key):
        return False
    gone = False
    try:
        gone = await remove(key)
    finally:
        if put_back or not gone:
            # also when this call is cancelled in the middle: the files belong to the agent
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(asyncio.to_thread(_put_back, key))
    return gone

