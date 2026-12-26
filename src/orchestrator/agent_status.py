"""What each session has going on, for the Conversations page: its context and usage numbers, the
helper agents it started and the shell commands it left running.

Everything comes from files Claude Code and the status line already keep on this computer: the
session's state file (`fan` lists running shells and helpers), the helpers' own transcripts, each
background command's output file, and the last status line drawn. Nothing asks a session anything,
nothing is written, and no database is read, so this can be polled."""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, home

RENDERS = Path.home() / ".osiris" / "statusline-render"
SHELLS = Path(tempfile.gettempdir()) / f"claude-{os.getuid()}"
_ANSI = re.compile(r"\x1b\][^\x1b\x07]*(?:\x1b\\|\x07)|\x1b\[[0-9;?]*[ -/]*[@-~]|\r(?!\n)")
_TASK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_HELPER_KEPT = 24 * 3600  # an ended helper stays in the tree this long, as an ended session does
_HELPERS = 20
OUTPUT_LIMIT = 64 * 1024
# A usage reading older than this says nothing about now: the five-hour window has moved on.
_USAGE_FOR = 30 * 60


def _json(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _pct(value: Any) -> int | None:
    return round(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def status_line(sid: str, renders: Path | None = None) -> dict[str, Any] | None:
    """The numbers of the last status line drawn for session `sid`: {context, model, owes, mail,
    team, five_hour, seven_day, at}. A number the line did not have is None, never 0."""
    if not conversation._SESSION_ID.match(sid):
        return None
    kept = _json((renders or RENDERS) / f"{sid}.json")
    if kept is None:
        return None
    try:
        sig = json.loads(str(kept.get("sig")))
        _cwd, model, context, _size, limits = sig[:5]
        at = float(kept.get("ts") or 0)
    except (ValueError, TypeError, IndexError):
        return None
    text = _ANSI.sub("", str(kept.get("out") or ""))
    owes, mail = re.search(r"\bowe (\d+)", text), re.search(r"\u2709\ufe0e? (\d+)", text)
    team = re.search(r"\bteam (\d+)/(\d+)", text)
    limits = limits if isinstance(limits, list) and len(limits) == 2 else [None, None]
    return {"context": _pct(context), "model": str(model) if model else None,
            # the line leaves out what is owed when it is nothing, and shows mail always
            "owes": int(owes[1]) if owes else 0 if mail else None,
            "mail": int(mail[1]) if mail else None,
            "team": [int(team[1]), int(team[2])] if team else None,
            "five_hour": _pct(limits[0]), "seven_day": _pct(limits[1]), "at": at}


def _at(ms: Any) -> float | None:
    return ms / 1000 if isinstance(ms, int | float) and ms > 0 else None


def _helpers_dir(state: dict[str, Any], projects: Path | None = None) -> Path | None:
    path = conversation.find_transcript(state, projects)
    return path.with_suffix("") / "subagents" if path is not None else None


def _first_time(path: Path) -> float | None:
    """The time on the first line of a helper's file (when it began), or None."""
    try:
        with path.open("rb") as fh:
            first = fh.readline(65536)
        when = home._when(json.loads(first).get("timestamp"))
    except (OSError, ValueError, AttributeError):
        return None
    return when.timestamp() if when is not None else None


def children(
    state: dict[str, Any], *, running: bool, projects: Path | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """The session's helpers and running shells, running ones first: {id, kind, name, running,
    started, ended}. A session that is not running has nothing running under it, whatever its file
    says. `ended` is when a helper that is not running stopped: None while it runs and None where
    no end is known (it is not guessed): the harness's own doneAt, or the last word a helper known
    only by its file wrote. `started` of such a helper is the time on the first line of its file,
    None when that cannot be read."""
    now = now or time.time()
    out: dict[str, dict[str, Any]] = {}
    for item in state.get("fan") or []:
        if not isinstance(item, dict) or not _TASK.match(str(item.get("id") or "")):
            continue
        kind = {"shell": "shell", "agent": "helper"}.get(str(item.get("kind")))
        if kind is None:
            continue
        live = running and not item.get("doneAt")
        if not live and kind == "shell":
            continue
        label = str(item.get("label") or "")
        out[str(item["id"])] = {
            "id": str(item["id"]), "kind": kind, "running": live,
            "started": _at(item.get("startedAt")),
            "ended": None if live else _at(item.get("doneAt")),
            "name": home._step_of(label) if kind == "shell" else home._short(label, 90),
            # a command nothing could name ("Running a script"): says nothing, so an overview may
            # leave it out (it still counts as running)
            "generic": kind == "shell" and home._step_of(label) in home.GENERIC_STEPS,
            "command": label[:400] if kind == "shell" else None}
    folder = _helpers_dir(state, projects)
    ended: list[tuple[float, dict[str, Any]]] = []
    try:
        metas = list(folder.glob("agent-*.meta.json")) if folder else []
    except OSError:
        metas = []
    for meta in metas:
        ident = meta.name.removeprefix("agent-").removesuffix(".meta.json")
        if ident in out or not _TASK.match(ident):
            continue
        try:
            last = meta.with_name(f"agent-{ident}.jsonl").stat().st_mtime
        except OSError:
            continue
        if now - last > _HELPER_KEPT:
            continue
        told = _json(meta) or {}
        name = home._short(told.get("description") or told.get("agentType") or "Helper", 90)
        began = _first_time(meta.with_name(f"agent-{ident}.jsonl"))
        ended.append((last, {"id": ident, "kind": "helper", "running": False, "started": began,
                             "ended": last, "name": name, "command": None}))
    ended.sort(key=lambda e: -e[0])
    rows = [*out.values(), *(e for _, e in ended[:_HELPERS])]
    return sorted(rows, key=lambda r: (not r["running"], r["kind"],
                                       -((r["started"] if r["running"] else r["ended"]
                                          or r["started"]) or 0)))


def read_status(
    running: set[str] | None, *, jobs_root: Path | None = None, projects: Path | None = None,
    renders: Path | None = None, now: float | None = None,
) -> dict[str, Any]:
    """{sessions: {job id: {status, children}}, usage}. `running` is the ids of the sessions that
    run now, or None when that list could not be read: the state files are then believed. `usage`
    is the newest reading of the account's limits, which every session shares."""
    now = now or time.time()
    out: dict[str, Any] = {}
    usage: dict[str, Any] | None = None
    for job, state in home.read_jobs(jobs_root or home.JOBS).items():
        live = job in running if running is not None else state.get("state") not in (
            "done", "stopped")
        at = home._when(state.get("updatedAt"))
        if not live and (at is None or now - at.timestamp() > home.ENDED_FOR.total_seconds()):
            continue
        line = status_line(str(state.get("sessionId") or ""), renders)
        out[job] = {"status": line, "children": children(
            state, running=live, projects=projects, now=now)}
        if line and line["five_hour"] is not None and now - line["at"] <= _USAGE_FOR and (
                usage is None or line["at"] > usage["at"]):
            usage = {k: line[k] for k in ("five_hour", "seven_day", "at")}
    return {"sessions": out, "usage": usage}


def helper_transcript(
    state: dict[str, Any], helper: str, projects: Path | None = None,
) -> tuple[Path, str] | None:
    """(transcript, name) of one helper agent of this session, or None."""
    folder = _helpers_dir(state, projects)
    if folder is None or not _TASK.match(helper):
        return None
    path = folder / f"agent-{helper}.jsonl"
    if not path.is_file():
        return None
    told = _json(path.with_name(f"agent-{helper}.meta.json")) or {}
    return path, home._short(told.get("description") or told.get("agentType") or "Helper", 90)


def shell_output(
    state: dict[str, Any], shell: str, root: Path | None = None,
) -> dict[str, Any] | None:
    """The end of what one background command printed: {id, name, command, running, text, cut}.
    None when this session has no such command or its output is gone."""
    sid, root = str(state.get("sessionId") or ""), root or SHELLS
    if not conversation._SESSION_ID.match(sid) or not _TASK.match(shell):
        return None
    item = next((i for i in state.get("fan") or [] if isinstance(i, dict)
                 and i.get("id") == shell and i.get("kind") == "shell"), None)
    for path in root.glob(f"*/{sid}/tasks/{shell}.output"):
        # a link would lead to another file than this command's own output
        if path.is_symlink() or not path.is_file():
            continue
        try:
            with path.open("rb") as fh:
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(0, size - OUTPUT_LIMIT))
                raw = fh.read(OUTPUT_LIMIT)
        except OSError:
            continue
        label = str((item or {}).get("label") or "")
        return {"id": shell, "name": home._step_of(label) if label else "Command",
                "command": label[:2000], "running": item is not None and not item.get("doneAt"),
                "text": _ANSI.sub("", raw.decode(errors="replace")), "cut": size > OUTPUT_LIMIT}
    return None
