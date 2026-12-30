"""What is read to cut an agent's turn in the middle, and the mark that lets the cut be undone.

A very long turn is condensed only when it ends. To condense it sooner the turn is stopped at a
free moment, the agent writes its hand-over, is condensed and goes on (`condense_act.py`). This
module only reads and never starts or stops anything:

- a free moment: no call without its result at the end of the chat's file, and nothing running for
  the agent that the program lists (a helper, a background command). A standing watch does not
  count: it waits and holds nothing, and the agent is told after the stop which ended;
- the settings a stopped agent must come back with (model, permission mode, folder), from the
  program's own record of the session; where one cannot be read nothing is started;
- the place just before the cut, as the id the page uses for "Continue from here", kept so that
  the cut can be undone. The chat's file is not rewritten by a cut: everything before it stays.

Chats reach hundreds of megabytes: only the end of the file is read."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, transcript_cut

FREE_WAIT = 10 * 60.0           # how long a free moment is waited for before the person is told
_TAIL = 1024 * 1024             # of the end of the chat's file, how much is read
_MODES = ("plan", "default", "acceptEdits", "auto", "bypassPermissions")   # looser to the right
_MARKS_ENV = "OSIRIS_CONDENSE_ACTS_DIR"
_DEFAULT = "~/.local/state/osiris/condense-acts"


def state_of(session: str) -> dict[str, Any] | None:
    """The program's own record of the session (its job file), or None."""
    return conversation.find_job(session[:8])


def _listed(state: dict[str, Any] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    fan = state.get("fan") if isinstance(state, dict) else None
    for item in fan if isinstance(fan, list) else []:
        if not isinstance(item, dict) or item.get("kind") == "todo" or item.get("doneAt"):
            continue
        out.append({"kind": str(item.get("kind") or "program"),
                    "label": str(item.get("label") or "")[:120]})
    return out


def running_now(state: dict[str, Any] | None) -> list[dict[str, str]]:
    """What the program lists as running for this agent apart from its own turn and its standing
    watches: helpers and background commands, as {kind, label}. These keep a turn from being cut.
    A to-do item is a plan, not a program; a watch waits and holds nothing (see `watches_of`)."""
    return [x for x in _listed(state) if x["kind"] != "monitor"]


def watches_of(state: dict[str, Any] | None) -> list[str]:
    """The descriptions of the standing watches of this agent (a mail watch, say). A stop ends
    them, so the agent is told which, to start them again."""
    return [x["label"] for x in _listed(state) if x["kind"] == "monitor" and x["label"]]


def scan(path: Path | None) -> dict[str, Any] | None:
    """What the end of the chat's file says: {open: [{name, what}] (calls with no result),
    last_free: where the last line starts after which no call was open, or None}. None when the
    file cannot be read."""
    return transcript_cut.scan_end(path) if path is not None else None


def free_moment(session: str) -> tuple[bool, str]:
    """Is it a moment to cut in: (True, "") or (False, why, in plain words)."""
    state = state_of(session)
    if state is None:
        return False, "The program's record of this agent cannot be read."
    path = conversation.find_transcript(state)
    seen = scan(path)
    if seen is None:
        return False, "The chat's file cannot be read."
    if seen["open"]:
        first = seen["open"][0]
        return False, f"A call is still running ({first['name']})."
    live = running_now(state)
    if live:
        kinds = {"shell": "a background command", "agent": "a helper"}
        return False, f"{kinds.get(live[0]['kind'], 'a program')} is still running."
    return True, ""


def options_of(state: dict[str, Any] | None) -> dict[str, Any] | None:
    """The settings the agent must come back with: {model, mode, folder, name}. None where the
    model or the folder cannot be read (nothing is then started). No mode in the program's record
    means the one it starts in."""
    if not isinstance(state, dict):
        return None
    flags = state.get("respawnFlags")
    folder = state.get("cwd")
    if not isinstance(flags, list) or not isinstance(folder, str) or not folder:
        return None

    def after(*names: str) -> str | None:
        for i, word in enumerate(flags[:-1]):
            if word in names and isinstance(flags[i + 1], str):
                return str(flags[i + 1])
        return None

    model = after("--model")
    if not model:
        return None
    flagged = after("--permission-mode")
    return {"model": model, "mode": flagged or "default", "explicit": flagged is not None,
            "folder": folder, "name": after("-n", "--name") or ""}


def looser(before: str, now: str) -> bool:
    """Is `now` a looser permission mode than `before`? An unknown one counts as looser."""
    if before not in _MODES or now not in _MODES:
        return before != now
    return _MODES.index(now) > _MODES.index(before)


def kept(before: dict[str, Any], now: dict[str, Any] | None) -> str | None:
    """None when the agent came back with what it had; else why not, in words."""
    if now is None:
        return "Its settings cannot be read after the restart."
    if now["model"] != before["model"]:
        return "It came back on another model."
    if looser(before["mode"], now["mode"]):
        return "It came back in a looser permission mode."
    if now["mode"] != before["mode"]:
        return "It came back in another permission mode."
    if now["folder"] != before["folder"]:
        return "It came back in another folder."
    return None


def loose_words(calls: list[dict[str, str]]) -> str:
    """For the agent: the calls that were open when it was stopped and have no known result."""
    if not calls:
        return ""
    names = "; ".join(f"{c['name']}" + (f" ({c['what']})" if c["what"] else "") for c in calls[:5])
    return (f" It was stopped while a call was open, so its result is not known: {names}. "
            "Look at what it did before you do anything else, and do not repeat it blindly.")


# ── the mark of a cut, kept so that it can be undone ──

def _marks() -> Path:
    return Path(os.environ.get(_MARKS_ENV) or _DEFAULT).expanduser() / "cuts"


def keep_mark(session: str, last_free: int | None) -> dict[str, Any] | None:
    """Remember the place just before the cut: {at, when}. None where there is none."""
    if last_free is None:
        return None
    mark = {"at": f"{last_free}.r", "when": datetime.now(UTC).isoformat()}
    folder = _marks()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = folder / f"{session[:8]}.tmp"
    tmp.write_text(json.dumps(mark))
    os.replace(tmp, folder / f"{session[:8]}.json")
    return mark


def mark_of(session: str) -> dict[str, Any] | None:
    try:
        got = json.loads((_marks() / f"{session[:8]}.json").read_text())
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("at") else None


def watch_words(watches: list[str]) -> str:
    """For the agent: the watches the stop ended, each by its description, to start again."""
    if not watches:
        return ""
    names = "; ".join(f"\u201c{w}\u201d" for w in watches[:8])
    return (f" The stop also ended your standing watches: {names}. Start each of them again "
            "before you go on.")


# ── what the chat itself says it runs on, against what the program would bring it back on ──

def last_model(path: Path | None) -> str | None:
    """The model of the agent's last real reply in the chat's file, or None."""
    if path is None:
        return None
    try:
        size = path.stat().st_size
        for offset, raw in conversation.newest_first(path, size):
            if size - offset > _TAIL:
                break
            if raw is None or b'"model"' not in raw:
                continue
            try:
                entry = json.loads(raw)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("type") == "assistant":
                model = (entry.get("message") or {}).get("model")
                if isinstance(model, str) and not model.startswith("<"):
                    return model
    except OSError:
        return None
    return None


def same_model(saved: str, said: str) -> bool:
    """Is the model the program would start (`saved`, a full name or a family word such as
    "opus") the one the chat's last reply was made by (`said`, a full name)?"""
    if saved == said:
        return True
    word = saved.split("[")[0].strip().lower()
    return bool(word) and "-" not in word and word in said.lower()


def truth_gap(state: dict[str, Any] | None, row: dict[str, Any] | None,
              saved: dict[str, Any]) -> str | None:
    """None when what the chat itself says (the model of its last reply, the mode the page
    shows) is what the program would bring it back on; else why not, in words. Never a restart
    in a looser mode than it has now."""

    if state is None:
        return "Its record cannot be read."
    said = last_model(conversation.find_transcript(state))
    if said is not None and not same_model(saved["model"], said):
        return (f"It runs on {said} now, but the program would bring it back on "
                f"{saved['model']}.")
    word = chat_mode(state, row)
    if word is None:
        return "Its permission mode cannot be read from its chat."
    if saved.get("explicit") and word != saved["mode"]:
        return (f"It is in the mode \u201c{word}\u201d now, but the program would bring it back "
                f"in \u201c{saved['mode']}\u201d.")
    return None


def chat_mode(state: dict[str, Any] | None, row: dict[str, Any] | None) -> str | None:
    """The permission mode the chat is in, as the program's start word (default, acceptEdits,
    plan, auto), from the chat itself; None where it cannot be read. Where the program records no
    mode of its own for the session (it takes it from its settings) this is the only mode there is
    to compare, before and after a restart."""
    from src.orchestrator import harness_panel

    if state is None:
        return None
    try:
        now = (harness_panel.read(state, row).get("mode") or {}).get("now")
    except Exception:  # noqa: BLE001 - not readable is not known
        return None
    return (harness_panel.start_word(str(now)) or "default") if now else None
