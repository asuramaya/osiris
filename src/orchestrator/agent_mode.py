"""Change how much a running session may do without asking, from the console, on one person's click.

Claude Code has no way to change this from outside for a session that runs. What it has is a key,
Shift+Tab, that steps through its modes, and `claude attach`, which opens a running session in a
terminal. This does what a person would do there: open the session, press the key until the
session's own status line names the wanted mode, and close the terminal. The session is not
restarted and is told nothing.

THE RULES:
- Only the console's route calls this. No agent, timer or message does (a test holds that).
- Only the modes in harness_panel.MODES. A session that could step into the mode that skips every
  question is refused, because the key would pass through it.
- Not while a turn runs or a question waits: the key steps through the modes in between, and on a
  question the same key is an answer. Not while somebody has the session open in a terminal.
- Each press is read back before the next. A status line that does not say a mode this knows ends
  it, and the answer says where the session was last seen: never a change that was not read back.
- A click may ask for the change when the turn ends (`later`). It is carried out once, within
  WAIT_FOR, is shown as waiting, and can be taken back. It is kept in this process only: a restart
  of the console forgets it, and nothing changes."""
from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import re
import select
import struct
import subprocess
import termios
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import asyncpg

from src.orchestrator import agent_acts, conversation, harness_panel, harness_process
from src.orchestrator.home import ListSessions

_KEY = b"\x1b[Z"        # Shift+Tab
WAIT_FOR = 600.0        # the longest a change waits for a turn to end
_LOOK = 3.0             # seconds between looks while it waits
_FIRST = 10.0           # seconds for the session to be drawn after opening it
_NEXT = 4.0             # seconds for one press to show
_ANSI = re.compile(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?<>=]*[ -/]*[@-~]")
# The status line's own words, with the sign it puts in front so that text of a conversation is not
# taken for it. The screen is redrawn in pieces, so a word only counts when it is whole.
_LINE = re.compile(r"(?:\u23f8|\u23f5\u23f5)\s*(manual mode|accept edits|plan mode|auto mode"
                   r"|bypass permissions) on\b")
_WORDS = {"manual mode": "manual", "accept edits": "edits", "plan mode": "plan",
          "auto mode": "auto", "bypass permissions": "unchecked"}


class Screen(Protocol):
    def mode(self, wait: float, other_than: str | None = None) -> str | None: ...
    def press(self) -> None: ...
    def close(self) -> None: ...


def shown(raw: bytes) -> str | None:
    """The mode the status line last named in what was drawn, or None."""
    text = re.sub(r"[ \t]+", " ", _ANSI.sub(b" ", raw).decode(errors="replace"))
    found = _LINE.findall(text)
    return _WORDS[found[-1]] if found else None


class Attached:
    """One running session open in a terminal of our own, for as long as this object is open."""

    def __init__(self, short: str) -> None:
        self._fd, theirs = pty.openpty()
        try:
            fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 33, 136, 0, 0))
            self._proc = subprocess.Popen(
                harness_process.attach_argv(short), stdin=theirs, stdout=theirs, stderr=theirs,
                start_new_session=True, env={**os.environ, "TERM": "xterm-256color"})
        except OSError:
            os.close(self._fd)
            raise
        finally:
            os.close(theirs)
        self._drawn = b""

    def mode(self, wait: float, other_than: str | None = None) -> str | None:
        """The mode the status line names, waiting for one that is not `other_than`."""
        until = time.monotonic() + wait
        while (left := until - time.monotonic()) > 0:
            if not select.select([self._fd], [], [], min(left, 0.2))[0]:
                continue
            try:
                got = os.read(self._fd, 65536)
            except OSError:
                return None
            if not got:
                return None
            self._drawn += got
            now = shown(self._drawn)
            if now is not None and now != other_than:
                return now
        return None

    def press(self) -> None:
        self._drawn = b""
        os.write(self._fd, _KEY)

    def close(self) -> None:
        """Leave the session as a closed terminal window does; it goes on running."""
        os.close(self._fd)
        self._proc.terminate()
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)


def step_to(screen: Screen, want: str) -> tuple[bool, str | None]:
    """Press until the status line says `want`: (reached, the mode last read or None)."""
    now = first = screen.mode(_FIRST)
    if now is None:
        return False, None
    for _ in range(len(harness_panel.MODES) + 1):
        if now == want:
            return True, now
        screen.press()
        got = screen.mode(_NEXT, other_than=now)
        if got is None:
            return False, None      # pressed, and nothing known came back: do not claim a mode
        now = got
        if now == first:
            break                   # once round: this session does not have the wanted one
    return now == want, now


_changing: set[str] = set()
_waiting: dict[str, tuple[asyncio.Task[None], dict[str, Any]]] = {}
_last: dict[str, dict[str, Any]] = {}


def waiting(short: str) -> dict[str, Any]:
    """What a page shows beside the mode: {waiting?: {mode, name, until}, last?: {ok, detail, at}},
    `last` being how a change that waited came out, for as long as one may wait."""
    out: dict[str, Any] = {}
    if short in _waiting:
        out["waiting"] = _waiting[short][1]
    last = _last.get(short)
    if last and datetime.now(UTC) - datetime.fromisoformat(last["at"]) < timedelta(
            seconds=WAIT_FOR):
        out["last"] = last
    return out


async def take_back(pool: asyncpg.Pool, session: str) -> dict[str, Any]:
    """Drop a change that still waits for the turn to end."""
    if session in _changing or session not in _waiting:
        return {"ok": False, "detail": "No change is waiting any more. Look at its mode."}
    task, told = _waiting.pop(session)
    task.cancel()
    detail = f"Taken back. The mode was not changed to “{told['name']}”."
    await agent_acts._record(pool, "mode", session, {}, True, detail)
    return {"ok": True, "detail": detail}


def _wait_for_the_turn(pool: asyncpg.Pool, short: str, who: str, mode: str, wait: float,
                       look: float, **how: Any) -> dict[str, Any]:
    if short in _waiting:
        _waiting.pop(short)[0].cancel()     # the newest click counts
    _last.pop(short, None)
    until = datetime.now(UTC) + timedelta(seconds=wait)
    name = harness_panel.name_of(mode)

    async def go() -> None:
        out: dict[str, Any] = {"ok": False, "detail": f"The turn of {who} did not end in time. "
                                                      f"The mode was not changed to “{name}”."}
        try:
            while await asyncio.sleep(look, True) and datetime.now(UTC) < until:
                got = await change(pool, short, mode, **how)
                if not got.get("can_wait"):
                    out = got
                    break
        except Exception:  # noqa: BLE001 - a failed look ends the wait, and the page says so
            out = {"ok": False, "detail": f"The mode of {who} could not be changed."}
        if _waiting.get(short, (None,))[0] is asyncio.current_task():
            del _waiting[short]
        _last[short] = {"ok": out["ok"], "detail": out["detail"],
                        "at": datetime.now(UTC).isoformat()}

    told = {"mode": mode, "name": name, "until": until.isoformat()}
    _waiting[short] = (asyncio.create_task(go()), told)
    return {"ok": True, "waiting": told,
            "detail": f"{who} changes to “{name}” when this turn ends."}


async def change(
    pool: asyncpg.Pool, session: str, mode: str, *, later: bool = False,
    wait: float = WAIT_FOR, look: float = _LOOK, list_sessions: ListSessions | None = None,
    attached: agent_acts.Attached | None = None, open_: Callable[[str], Screen] = Attached,
    jobs: Path | None = None, projects: Path | None = None, notes: Path | None = None,
) -> dict[str, Any]:
    """Change the mode of one running session: {ok, detail, mode?}, in plain words. A refusal that
    ends by itself says `can_wait`; with `later` the change then waits for that instead."""
    if mode not in {m[0] for m in harness_panel.MODES}:
        return {"ok": False, "detail": "That is not a mode that can be chosen here."}
    row, refused = await agent_acts._checked(session, list_sessions)
    if row is None:
        return {"ok": False, "detail": refused}
    short, who = str(row.get("id") or ""), agent_acts._name(row)
    state = await asyncio.to_thread(conversation.find_job, short, jobs)
    if state is None:
        return {"ok": False, "detail": f"{who} has no record on this machine. Nothing was done."}
    if (why := harness_panel.cannot_change(state, row)) is not None:
        if why not in harness_panel.PASSING:
            return {"ok": False, "detail": f"{who}: {why}"}
        if later:
            return _wait_for_the_turn(
                pool, short, who, mode, wait, look, list_sessions=list_sessions,
                attached=attached, open_=open_, jobs=jobs, projects=projects, notes=notes)
        return {"ok": False, "can_wait": True, "detail": f"{who}: {why}"}
    if await (attached or agent_acts._someone_attached)(row):
        return {"ok": False, "detail": f"{who} is open in a terminal. Change its mode there, "
                                       "with Shift+Tab."}
    if short in _changing:
        return {"ok": False, "detail": f"The mode of {who} is being changed already."}
    if short in _waiting and _waiting[short][0] is not asyncio.current_task():
        _waiting.pop(short)[0].cancel()     # this click is newer than the one that waits
    _changing.add(short)
    try:
        ok, now = await asyncio.to_thread(_go, open_, short, mode)
    finally:
        _changing.discard(short)
    known = now in {m[0] for m in harness_panel.MODES}
    if known and now is not None:
        await asyncio.to_thread(harness_panel.note_mode, state, now, notes=notes,
                                projects=projects)
    if ok:
        detail = f"{who} is now in the mode “{harness_panel.name_of(mode)}”."
    elif now is None:
        detail = (f"{who} did not show which mode it is in, so this stopped. Open it in a "
                  "terminal to see its mode.")
    else:
        detail = (f"{who} does not have the mode “{harness_panel.name_of(mode)}”. It is in "
                  f"“{harness_panel.name_of(now)}”.")
    await agent_acts._record(pool, "mode", short, row, ok, f"{mode}: {detail}")
    return {"ok": ok, "detail": detail} | ({"mode": now} if known else {})


def _go(open_: Callable[[str], Screen], short: str, want: str) -> tuple[bool, str | None]:
    try:
        screen = open_(short)
    except OSError:
        return False, None
    try:
        return step_to(screen, want)
    except OSError:
        return False, None
    finally:
        screen.close()
