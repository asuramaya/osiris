"""What the operator is told about the program the agents run in: its login and its version.

A line only when something needs doing, and what to type then. Nothing is renewed, updated or
restarted from here. The answers come from the adapter (harness_process.py), so another program
that answers the same two questions is told the same way. A question that costs a program start
is asked once in a while and its answer kept."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.orchestrator import harness_process

LOGIN_AGAIN_DAYS = 3
LOGIN_KEPT = 300.0           # seconds a login answer is kept
RELEASE_KEPT = 24 * 3600.0   # seconds the newest published version is kept (one read a day)
KEPT_FOR = timedelta(hours=1)   # how long the page believes what the worker kept
_kept: dict[str, tuple[float, Any]] = {}


async def _keep(name: str, secs: float, ask: Callable[[], Awaitable[Any]]) -> Any:
    at = time.monotonic()
    held = _kept.get(name)
    if held is not None and at - held[0] < secs:
        return held[1]
    got = await ask()
    _kept[name] = (at, got)
    return got


def _day(when: datetime) -> str:
    return f"{when.day} {when.strftime('%B %Y')}"


def login_line(state: dict[str, Any], now: datetime) -> dict[str, str] | None:
    """The line about the login, or None while all is well (or nothing is known)."""
    if not state.get("known"):
        return None
    command = harness_process.LOGIN_COMMAND
    if not state.get("logged_in"):
        return {"kind": "login", "line": "Claude Code is not logged in, so no agent can work.",
                "do": command}
    ends = state.get("expires")
    if not ends:
        return None
    try:
        end = datetime.fromisoformat(str(ends).replace("Z", "+00:00"))
    except ValueError:
        return None
    if end <= now:
        return {"kind": "login", "line": f"The login of Claude Code ran out on {_day(end)}.",
                "do": command}
    if end - now <= timedelta(days=LOGIN_AGAIN_DAYS):
        left = max(1, round((end - now).total_seconds() / 86400))
        return {"kind": "login",
                "line": f"The login of Claude Code ends on {_day(end)}, in {left} "
                        f"{'day' if left == 1 else 'days'}.",
                "do": command}
    return None


def _names(older: list[dict[str, Any]]) -> str:
    from src.orchestrator.agent_acts import _name

    names = [_name({"name": o.get("name"), "id": o.get("id")}) for o in older]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0]


def version_lines(state: dict[str, Any], release: dict[str, str] | None = None
                  ) -> list[dict[str, str]]:
    """Lines about the version: agents on an older one than is installed, and the installed one
    against the newest published. Nothing at all when the newest is installed, whatever the last
    try to update said."""
    out: list[dict[str, str]] = []
    older = state.get("older") or []
    if state.get("known") and older:
        many = len(older) > 1
        out.append({
            "kind": "version",
            "line": f"{_names(older)} {'run' if many else 'runs'} an older Claude Code "
                    f"({older[0]['version']}) than the one installed ({state.get('newest')}). "
                    "Restart them on their page when they are between turns; nothing is "
                    "restarted by itself.",
            "do": ""})
    installed = state.get("current") or state.get("newest")
    newest = (release or {}).get("version")
    if installed and newest and harness_process._version_key(newest) > harness_process._version_key(
            str(installed)):
        out.append({"kind": "update",
                    "line": f"Claude Code {installed} is installed; {newest} is the newest.",
                    "do": update_command()})
    return out


def update_command() -> str:
    return harness_process.UPDATE_COMMAND


def _path() -> Path:
    return Path.home() / ".osiris" / "program-notes.json"


async def refresh(rows: list[dict[str, Any]] | None = None, now: datetime | None = None,
                  adapter: Any = None, path: Path | None = None, *, again: bool = False
                  ) -> list[dict[str, str]]:
    """Ask the program and keep the lines for the page: [{kind, line, do}], empty while all is
    well. Run by the worker once in a while, never by a page: a page starts no program. Any trouble
    in asking is a missing line, never a failure."""
    now = now or datetime.now(UTC)
    adapter = adapter or harness_process.ClaudeAdapter()
    out: list[dict[str, str]] = []
    if again:                      # "Look again": what was kept is not believed
        _kept.clear()
    try:
        if rows is None:
            rows = await harness_process.roster_strict()
        state = await _keep(f"login:{adapter.name}", LOGIN_KEPT, adapter.login)
        if (line := login_line(state, now)) is not None:
            out.append(line)
        seen = await adapter.version(rows)
        release = await _keep(f"release:{adapter.name}", RELEASE_KEPT, adapter.newest_release)
        out += version_lines(seen, release)
    except Exception:  # noqa: BLE001 - a hiccup in asking must not take the worker with it
        return out
    target = path or _path()
    try:
        await asyncio.to_thread(_write, target, {"at": now.isoformat(), "notes": out})
    except OSError:
        pass
    return out


EVERY = 300.0     # seconds between two askings by the worker
_last_asked = [0.0]


async def refresh_when_due() -> bool:
    """`refresh` once in a while (the worker's pass is more often than this is worth). True when
    it asked."""
    at = time.monotonic()
    if _last_asked[0] and at - _last_asked[0] < EVERY:
        return False
    _last_asked[0] = at
    await refresh()
    return True


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


async def read(now: datetime | None = None, path: Path | None = None) -> list[dict[str, str]]:
    """The lines last kept for the page, or none when nothing was kept lately (a page that cannot
    tell says nothing, and starts no program to find out)."""
    now = now or datetime.now(UTC)

    def load() -> list[dict[str, str]]:
        try:
            kept = json.loads((path or _path()).read_text())
            at = datetime.fromisoformat(kept["at"])
        except (OSError, ValueError, KeyError, TypeError):
            return []
        if now - at > KEPT_FOR or not isinstance(kept.get("notes"), list):
            return []
        return [n for n in kept["notes"] if isinstance(n, dict)]

    return await asyncio.to_thread(load)
