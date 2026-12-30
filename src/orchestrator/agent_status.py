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
from datetime import datetime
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


_DID_CACHE: dict[tuple[str, float], str | None] = {}


def _helper_did(path: Path, mtime: float) -> str | None:
    """What a finished helper reported, in its own words: the first sentence of its last reply
    (read from the end of its file, once for each state of the file), or None."""
    key = (str(path), mtime)
    if key in _DID_CACHE:
        return _DID_CACHE[key]
    text: str | None = None
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - 96 * 1024))
            tail = fh.read().split(b"\n")
    except OSError:
        tail = []
    for line in reversed(tail):
        if not line.strip() or not _ROW_KIND.search(line):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") != "assistant" or not isinstance(row.get("message"), dict):
            continue
        body = row["message"].get("content")
        words = " ".join(str(b.get("text") or "") for b in body if isinstance(b, dict)
                         and b.get("type") == "text") if isinstance(body, list) else str(body or "")
        words = " ".join(words.split())
        if words:
            first = re.split(r"(?<=[.!?])\s", words, maxsplit=1)[0]
            text = first if len(first) <= 200 else first[:197].rstrip() + "..."
            break
    if len(_DID_CACHE) > 400:
        _DID_CACHE.clear()
    _DID_CACHE[key] = text
    return text


def _meta_parent(told: dict[str, Any] | None) -> str | None:
    """The helper that started this helper, when one did (a helper of a helper), else None."""
    up = (told or {}).get("parentAgentId")
    return str(up) if isinstance(up, str) and _TASK.match(up) else None


def _meta_model(told: dict[str, Any] | None) -> str | None:
    """The model a helper was started on, as its own record names it ("haiku"), or None."""
    model = (told or {}).get("model")
    if not isinstance(model, str) or not model or model == "inherit":   # says nothing
        return None
    return str(model)[:40]


_NOTES: dict[str, tuple[int, list[tuple[float, str, str]]]] = {}
_NOTES_TAIL = 1024 * 1024


def _bash_notes(path: Path | None) -> list[tuple[float, str, str]]:
    """(when it began, command line, the description the agent gave it) of the Bash calls near the
    end of a transcript, oldest first; read again only when the file has grown."""
    if path is None:
        return []
    try:
        size = path.stat().st_size
        hit = _NOTES.get(str(path))
        if hit and hit[0] == size:
            return hit[1]
        with path.open("rb") as fh:
            fh.seek(max(0, size - _NOTES_TAIL))
            raw = fh.read()
    except OSError:
        return []
    notes = _notes_in(raw)
    _NOTES[str(path)] = (size, notes)
    if len(_NOTES) > 64:
        _NOTES.pop(next(iter(_NOTES)))
    return notes


def _notes_in(raw: bytes) -> list[tuple[float, str, str]]:
    """The Bash calls with a description in this piece of a transcript, oldest first."""
    notes: list[tuple[float, str, str]] = []
    for line in raw.split(b"\n"):
        if b'"Bash"' not in line or b"description" not in line:
            continue
        try:
            obj = json.loads(line)
            stamp = str(obj.get("timestamp")).replace("Z", "+00:00")
            when = datetime.fromisoformat(stamp).timestamp()
        except (ValueError, TypeError):
            continue
        content = (obj.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            is_bash = isinstance(block, dict) and block.get("name") == "Bash"
            args = block.get("input") if is_bash else None
            if isinstance(args, dict) and str(args.get("description") or "").strip():
                notes.append((when, str(args.get("command") or ""),
                              str(args["description"]).strip()))
    return notes


_STAMP = re.compile(rb'"timestamp":"(\d{4}-\d\d-\d\dT[\d:.]+Z)"')
_LOOK = 256 * 1024
_OLD_NOTES: dict[tuple[str, str], str | None] = {}     # a command's own description, once found


def _time_after(fh: Any, at: int, end: int) -> tuple[float | None, int]:
    """(about when, up to which place): when the lines after this place were written. A line may
    quote older times and never newer ones, so the newest in one piece counts; a piece without
    any (one very long line) is passed over, at most 32 of them."""
    for _ in range(32):
        if at >= end:
            break
        fh.seek(at)
        if found := _STAMP.findall(fh.read(_LOOK)):
            newest = max(found).decode().replace("Z", "+00:00")
            return datetime.fromisoformat(newest).timestamp(), at + _LOOK
        at += _LOOK
    return None, at


def _old_note(path: Path | None, row: dict[str, Any], label: str) -> str | None:
    """The description of a command that began long ago, further back than the end of the
    transcript that `_bash_notes` reads. The lines stand in the order of their time, so the place is
    found by halving, a few short reads in a file of any length, and what was found is kept."""
    began = row.get("started")
    if path is None or began is None:
        return None
    key = (str(path), str(row["id"]))
    if key in _OLD_NOTES:
        return _OLD_NOTES[key]
    try:
        with path.open("rb") as fh:
            low, high = 0, fh.seek(0, os.SEEK_END)
            last = high         # what was looked at to know that the place is before `high`
            while high - low > 2 * _LOOK:
                middle = (low + high) // 2
                when, seen = _time_after(fh, middle, high)
                if when is None or when >= began - 5:
                    high, last = middle, last if when is None else seen
                else:
                    low = middle
            start = max(0, low - 2 * _LOOK)
            fh.seek(start)
            notes = _notes_in(fh.read(min(last + 2 * _LOOK - start, 40 * _LOOK)))
    except (OSError, ValueError):
        return None
    if len(_OLD_NOTES) > 512:
        _OLD_NOTES.pop(next(iter(_OLD_NOTES)))
    _OLD_NOTES[key] = _described(row, label, [n for n in notes if abs(n[0] - began) < 120])
    return _OLD_NOTES[key]


def _described(row: dict[str, Any], label: str, notes: list[tuple[float, str, str]]) -> str | None:
    """The description the agent gave the call that began this command: found by its command line,
    or else by the moment it began (the harness lists a command a moment after its call starts)."""
    mine = label.rstrip("\u2026").strip()[:160]
    for _when, command, said in reversed(notes):
        theirs = command.strip()[:160]
        if mine and theirs and (theirs.startswith(mine) or mine.startswith(theirs)):
            return said
    began = row.get("started")
    if began is not None:
        near = [n for n in notes if -2 <= began - n[0] <= 30]
        if near:
            return near[-1][2]
    return None


def children(
    state: dict[str, Any], *, running: bool, projects: Path | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """The session's helpers and shell commands, running ones first: {id, kind, name, running,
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
            # a command that finished stays in the list for a day, as a helper does, so it can be
            # read and cleared; one that was only left behind by a session that ended is nothing
            done = _at(item.get("doneAt"))
            if done is None or now - done > _HELPER_KEPT:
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
    if any(r["kind"] == "shell" for r in out.values()):
        file = conversation.find_transcript(state, projects)
        notes = _bash_notes(file)
        labels = {str(i.get("id")): str(i.get("label") or "")
                  for i in state.get("fan") or [] if isinstance(i, dict)}
        for ident, row in out.items():
            label = labels.get(ident, "")
            said = _described(row, label, notes) if row["kind"] == "shell" else None
            if not said and row["kind"] == "shell" and row["running"]:
                said = _old_note(file, row, label)
            if said:
                row["name"], row["generic"] = home._short(said, 90), False
    folder = _helpers_dir(state, projects)
    for ident, row in out.items():
        if row["kind"] == "helper" and folder is not None:
            told_here = _json(folder / f"agent-{ident}.meta.json")
            row["model"] = _meta_model(told_here)
            row["parent"] = _meta_parent(told_here)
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
                             "ended": last, "name": name, "command": None,
                             "model": _meta_model(told), "parent": _meta_parent(told),
                             "did": _helper_did(meta.with_name(f"agent-{ident}.jsonl"), last)}))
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


_ROW_KIND = re.compile(rb'"type"\s*:\s*"(user|assistant)"')
# what the harness itself puts before the words a fork was given
_FORK_TALK = re.compile(
    r"\A<fork-boilerplate>.*?</fork-boilerplate>\s*(?:Your directive:\s*)?", re.S)
_FACTS_READ = 24 * 1024 * 1024   # a helper's file is read up to here for its facts, never more


def helper_facts(
    state: dict[str, Any], helper: str, projects: Path | None = None,
) -> dict[str, Any] | None:
    """What the page says about one helper at the top of its conversation: {id, name, task, model,
    tokens, started, last, finished, depth, parent}. `task` is what its starter asked it, whole
    (the page folds it). `tokens` are the words it read and wrote that were new each time, not
    what was read again from memory. The page knows from the live list whether it runs now.
    Nothing is guessed: what its file does not say is None."""
    found = helper_transcript(state, helper, projects)
    if found is None:
        return None
    path, name = found
    told = _json(path.with_name(f"agent-{helper}.meta.json")) or {}
    task: str | None = None
    model: str | None = None
    first = last = None
    used = 0
    seen = 0
    try:
        with path.open("rb") as fh:
            for raw in fh:
                seen += len(raw)
                if seen > _FACTS_READ:
                    break
                if first is None and b'"timestamp"' in raw:
                    try:
                        first = home._when(json.loads(raw).get("timestamp"))
                    except (ValueError, AttributeError):
                        first = None
                kind = _ROW_KIND.search(raw)
                is_user, is_reply = bool(kind and kind.group(1) == b"user"), bool(
                    kind and kind.group(1) == b"assistant")
                if not (is_user or is_reply):
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                when = home._when(row.get("timestamp"))
                if when is not None:
                    last = when
                said = row.get("message")
                msg: dict[str, Any] = said if isinstance(said, dict) else {}
                if is_user and task is None and not row.get("toolUseResult"):
                    body = msg.get("content")
                    if isinstance(body, list):
                        body = " ".join(str(b.get("text") or "") for b in body
                                        if isinstance(b, dict) and b.get("type") == "text")
                    if isinstance(body, str) and body.strip():
                        task = _FORK_TALK.sub("", body.strip()).strip()[:4000]
                if is_reply:
                    model = str(msg.get("model") or model or "") or None
                    use: dict[str, Any] = msg["usage"] if isinstance(msg.get("usage"), dict) else {}
                    for key in ("input_tokens", "output_tokens", "cache_creation_input_tokens"):
                        v = use.get(key)
                        if isinstance(v, int | float) and not isinstance(v, bool):
                            used += int(v)
    except OSError:
        return None
    parent = re.sub(r"^\[[^\]]*\]\s*", "", str(state.get("name") or "")).strip()
    return {"id": helper, "name": name, "task": task or None,
            "model": model or _meta_model(told),
            "tokens": used or None, "started": first.timestamp() if first else None,
            "last": last.timestamp() if last else None, "finished": bool(told.get("finished")),
            "depth": told.get("spawnDepth") if isinstance(told.get("spawnDepth"), int) else None,
            "way": helper_way(state, helper, projects),
            "parent": parent or None}


def helper_way(
    state: dict[str, Any], helper: str, projects: Path | None = None,
) -> list[dict[str, str]]:
    """The helpers between the session at the top and this one, from the top down: a helper started
    by a helper has that helper as its parent, and only the session at the top can be written to."""
    folder = _helpers_dir(state, projects)
    way: list[dict[str, str]] = []
    if folder is None:
        return way
    here, seen = helper, {helper}
    for _ in range(6):
        told = _json(folder / f"agent-{here}.meta.json") or {}
        up = str(told.get("parentAgentId") or "")
        if not up or up in seen or not _TASK.match(up):
            break
        seen.add(up)
        above = _json(folder / f"agent-{up}.meta.json") or {}
        way.insert(0, {"id": up, "name": home._short(
            above.get("description") or above.get("agentType") or "Helper", 90)})
        here = up
    return way


def helper_words(
    name: str, helper: str, text: str, way: list[dict[str, str]] | None = None,
    *, stop: bool = False,
) -> str:
    """What the agent that started a helper is told when the operator writes to the helper: what
    the operator wrote, whole, marked as the operator's and as meant for that helper. The harness
    has no door to a helper but its starter's SendMessage, so the starter is asked to pass it on."""
    down = ""
    if way:
        names = ", then ".join(f'"{w["name"]}" (id {w["id"]})' for w in way)
        down = (f" It is not your own helper but one further down: the way is {names}, then the "
                "helper itself. Pass it down that way, each passing it on with SendMessage.")
    if stop:   # the click on Stop: the agent is asked to stop it
        return (f'The operator asks you to stop the helper "{name}" (id {helper}).{down} '
                "Stop it now: with TaskStop if it is a background task, else with SendMessage "
                "asking it to end at once. Do not start it again.")
    return (f'The operator wrote to the helper "{name}" (id {helper}).{down} Pass it on with '
            f"SendMessage to that helper, as what the operator wrote, unchanged:\n\n{text.strip()}")


def shell_stop_words(name: str, shell: str) -> str:
    """What an agent is told when the operator presses Stop on one of its running commands."""
    return (f'The operator asks you to stop the command "{name}" (task id {shell}). Stop it now '
            "with TaskStop. Do not start it again.")


def _rows_after(path: Path, since: float, *, tail: int = 4 * 1024 * 1024) -> list[dict[str, Any]]:
    """The rows of a transcript written after `since`, from its last `tail` bytes."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - tail))
            raw = fh.read()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in raw.split(b"\n")[1 if size > tail else 0:]:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        when = home._when(row.get("timestamp")) if isinstance(row, dict) else None
        if when is not None and when.timestamp() > since:
            out.append(row)
    return out


def helper_handoff(
    state: dict[str, Any], helper: str, since: float, projects: Path | None = None,
) -> dict[str, float | None]:
    """Where what the operator wrote to a helper stands, from the two records and nothing else:
    `passed` is when its starter called SendMessage to this helper after `since`, `answered` is the
    helper's own next reply after that. None where the records do not show it (yet)."""
    found = helper_transcript(state, helper, projects)
    way = helper_way(state, helper, projects) if found is not None else []
    above = helper_transcript(state, way[-1]["id"], projects) if way else None
    # the last pass is made by its own starter: the session, or the helper just above it
    parent = above[0] if above else None if way else conversation.find_transcript(state, projects)
    if found is None or parent is None:
        return {"passed": None, "answered": None}
    passed: float | None = None
    for row in _rows_after(parent, since):
        said = row.get("message")
        msg: dict[str, Any] = said if isinstance(said, dict) else {}
        body = msg.get("content")
        for block in body if isinstance(body, list) else []:
            if (isinstance(block, dict) and block.get("type") == "tool_use"
                    and block.get("name") == "SendMessage"
                    and isinstance(block.get("input"), dict)
                    and str(block["input"].get("to") or "") == helper):
                when = home._when(row.get("timestamp"))
                if when is not None and passed is None:
                    passed = when.timestamp()
    answered: float | None = None
    if passed is not None:
        for row in _rows_after(found[0], passed):
            if row.get("type") == "assistant":
                when = home._when(row.get("timestamp"))
                if when is not None:
                    answered = when.timestamp()
    return {"passed": passed, "answered": answered}


def shell_output(
    state: dict[str, Any], shell: str, root: Path | None = None,
) -> dict[str, Any] | None:
    """The end of what one background command printed: {id, name, command, running, text, cut,
    readable}; `readable` is False while it runs and nothing of it can be read yet.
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
                "text": _ANSI.sub("", raw.decode(errors="replace")), "cut": size > OUTPUT_LIMIT,
                "readable": True}
    if item is not None and not item.get("doneAt"):
        # a command that runs in the foreground has no output to read before it ends: said so,
        # not left to look like an answer that has not come yet
        label = str(item.get("label") or "")
        return {"id": shell, "name": home._step_of(label) if label else "Command",
                "command": label[:2000], "running": True, "text": "", "cut": False,
                "readable": False}
    return None
