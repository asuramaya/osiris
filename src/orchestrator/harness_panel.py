"""What the program an agent runs in can tell about one session, in a shape no program owns.

    {harness, mode: {now, name, as_of, can_change, why, can_wait, choices: [{id, name, says}],
                     waiting: {mode, name, until}, last: {ok, detail, at}},
     helpers: [...], tasks: [{id, name, state}], recap: {text, at}, suggestion: {text, at}, effort}

A part that is not known is left out, never guessed and never empty for show, so another program can
fill the same shape with what it has. Reading asks a session nothing and writes nothing.

Claude Code is the one program read here so far. Its transcript, job file and task folder are not a
stable interface by its own word: whatever does not read as expected is a part left out. It keeps no
suggested next message anywhere outside its own screen, so `suggestion` never comes from it. The
mode in the transcript is the one the last turn ran in: a change made since in a terminal is not
seen before the next turn, which is what `as_of` says."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.orchestrator import agent_status, conversation, home

TASKS = Path.home() / ".claude" / "tasks"
NOTES = Path.home() / ".osiris" / "mode-set"
# how far back from its end a transcript is searched, and how many tasks are shown
REACH = 4 * 1024 * 1024
_TASKS = 100

# The modes that can be chosen, in this program's own order: (our id, its word on record, name, what
# it means). The mode that skips every question is not among them and is never offered.
MODES = (
    ("manual", "default", "Ask first", "Asks you before it changes files or runs commands."),
    ("edits", "acceptEdits", "Edit freely", "Changes files without asking, asks before commands."),
    ("plan", "plan", "Plan only", "Reads and makes a plan, changes nothing."),
    ("auto", "auto", "Automatic", "Works without asking; a check of its own stops risky steps."),
)
_BY_WORD = {word: (ident, name) for ident, word, name, _ in MODES} | {
    "manual": ("manual", "Ask first"),
    "dontAsk": ("no-questions", "Refuses instead of asking"),
    "bypassPermissions": ("unchecked", "Never asks, nothing is checked")}
_SKIPS = ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions",
          "bypassPermissions", "--permission-mode=bypassPermissions")
_ADVERT = re.compile(r"\s*\(turn off recaps in /config\)\s*$")


def name_of(ident: str) -> str:
    return next((name for i, name in _BY_WORD.values() if i == ident), ident)


def may_skip_everything(state: dict[str, Any]) -> bool:
    """Was this session started with the mode that skips every question within reach?"""
    flags = state.get("respawnFlags")
    return isinstance(flags, list) and any(str(f) in _SKIPS for f in flags)


def _from_transcript(path: Path) -> dict[str, Any]:
    """{mode: (word, offset), recap, effort}, each the newest one within REACH of the end."""
    out: dict[str, Any] = {}
    size = path.stat().st_size
    for offset, raw in conversation.newest_first(path, size):
        if size - offset > REACH or len(out) == 3:
            break
        # looked at as bytes first: most lines are long and none of these
        if raw is None or not (("mode" not in out and b'"permission-mode"' in raw[:80])
                               or ("recap" not in out and b'"away_summary"' in raw)
                               or ("effort" not in out and b'"effort"' in raw)):
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isSidechain"):
            continue
        kind = entry.get("type")
        if kind == "permission-mode" and isinstance(entry.get("permissionMode"), str):
            out.setdefault("mode", (entry["permissionMode"], offset))
        elif kind == "system" and entry.get("subtype") == "away_summary":
            text = _ADVERT.sub("", str(entry.get("content") or "")).strip()
            if text:
                out.setdefault("recap", {"text": text[:2000], "at": entry.get("timestamp")})
        elif kind == "assistant" and isinstance(entry.get("effort"), str):
            out.setdefault("effort", entry["effort"])
    return out


def tasks_of(sid: str, root: Path | None = None) -> list[dict[str, Any]]:
    """The session's own task list, in its order: what it is doing, what waits, what is done."""
    if not conversation._SESSION_ID.match(sid):
        return []
    rows: list[tuple[int, dict[str, Any]]] = []
    for path in ((root or TASKS) / sid).glob("*.json"):
        told = agent_status._json(path)
        state = {"in_progress": "doing", "pending": "waiting", "completed": "done"}.get(
            str((told or {}).get("status")))
        if told is None or state is None or not path.stem.isdigit() or not told.get("subject"):
            continue
        rows.append((int(path.stem), {
            "id": path.stem, "name": home._short(told["subject"]), "state": state}))
    rows.sort(key=lambda r: r[0])
    open_ = [r for r in rows if r[1]["state"] != "done"][-_TASKS:]
    done = [r for r in rows if r[1]["state"] == "done"]
    kept = open_ + (done[-(_TASKS - len(open_)):] if len(open_) < _TASKS else [])
    return [r for _, r in sorted(kept, key=lambda r: r[0])]


def note_mode(state: dict[str, Any], ident: str, *, notes: Path | None = None,
              projects: Path | None = None) -> None:
    """Remember a change the session itself has confirmed, until its own record says more."""
    path = conversation.find_transcript(state, projects)
    if path is None:
        return
    folder = notes or NOTES
    folder.mkdir(parents=True, exist_ok=True)
    kept = folder / f"{state['sessionId']}.json"
    fresh = kept.with_suffix(f".{os.getpid()}.tmp")
    fresh.write_text(json.dumps({"mode": ident, "size": path.stat().st_size}))
    fresh.replace(kept)


def _mode(state: dict[str, Any], seen: tuple[str, int] | None, row: dict[str, Any] | None,
          notes: Path) -> dict[str, Any] | None:
    kept = agent_status._json(notes / f"{state.get('sessionId')}.json") or {}
    now, as_of = None, "last turn"
    if seen is not None and seen[0] in _BY_WORD:
        now = _BY_WORD[seen[0]][0]
    size = kept.get("size")
    if isinstance(size, int) and kept.get("mode") in {m[0] for m in MODES} and (
            seen is None or seen[1] < size):
        now, as_of = kept["mode"], "changed here"
    if now is None:
        return None
    why = cannot_change(state, row)
    return {"now": now, "name": name_of(now), "as_of": as_of, "can_change": why is None,
            "why": why, "can_wait": why in PASSING,
            "choices": [{"id": i, "name": n, "says": s} for i, _, n, s in MODES]}


IN_A_TURN = "It is in the middle of a turn. Wait until that ends."
ASKING = "It is waiting for an answer. Answer that first."
PASSING = (IN_A_TURN, ASKING)       # reasons that end by themselves, so a change may wait for them


def cannot_change(state: dict[str, Any], row: dict[str, Any] | None) -> str | None:
    """Why the mode of this session cannot be changed at this moment, in plain words, or None.
    `row` is the session in Claude Code's own list of what runs."""
    if row is None or not row.get("pid"):
        return "It is not running. Start it first."
    if may_skip_everything(state):
        return "It was started so that it may skip every question. Change its mode in a terminal."
    if row.get("waitingFor") or row.get("status") == "waiting" or row.get("state") == "blocked":
        return ASKING
    # idle, or idle with a command left running; anything else is a turn, or a word not known here
    if row.get("status") not in ("idle", "shell"):
        return IN_A_TURN
    return None


def _unread(recap: dict[str, Any] | None, looked: str | None) -> dict[str, Any] | None:
    """The recap, when it was made after the operator's last look (or there never was one)."""
    if recap is None or looked is None:
        return recap
    try:
        made, seen = (datetime.fromisoformat(str(t)) for t in (recap["at"], looked))
        return recap if made > seen else None
    except (ValueError, TypeError):
        return None             # a time that cannot be read: newer is not known


def read(state: dict[str, Any], row: dict[str, Any] | None, *, looked: str | None = None,
         projects: Path | None = None, tasks: Path | None = None,
         notes: Path | None = None) -> dict[str, Any]:
    """The answer described at the top, for one Claude Code session. `looked` is when the operator
    last looked at its conversation."""
    out: dict[str, Any] = {"harness": "Claude Code"}
    path = conversation.find_transcript(state, projects)
    try:
        said = _from_transcript(path) if path is not None else {}
    except OSError:
        said = {}
    parts = {
        "mode": _mode(state, said.get("mode"), row, notes or NOTES),
        "helpers": agent_status.children(state, running=bool(row and row.get("pid")),
                                         projects=projects),
        "tasks": tasks_of(str(state.get("sessionId") or ""), tasks),
        "recap": _unread(said.get("recap"), looked), "effort": said.get("effort")}
    return out | {k: v for k, v in parts.items() if v}
