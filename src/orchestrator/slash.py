"""The slash commands a session takes, for the message box to offer while one is typed.

What is offered is what is on this computer for that session: Osiris's own commands, the
project's, the person's, their skills, and the few the harness itself has and answers without a
window of its own. Nothing is run here: the words go to the session as typed, and its harness
does with them what it does in its own window. So a command missing here can still be typed."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# The harness's own that work in a session with no window. Another harness brings its own list.
HARNESS: dict[str, dict[str, str]] = {
    "claude": {
        "compact": "Condense this conversation now; words after it say what to keep",
        "clear": "Start with an empty context; the conversation so far stays on disk",
        "context": "What fills this conversation's memory",
        "model": "Change the model; say which, for example opus",
        "rename": "Give this session another name; type it after the command",
        "init": "Write a first CLAUDE.md for this project",
        "code-review": "Review the current changes",
        "security-review": "Look for security problems in the current changes",
        "loop": "Repeat a request, at an interval or when the agent finds it useful",
    },
}
HARNESS_NAME = {"claude": "Claude Code"}
# Osiris's own command files are instructions to an agent; these say what a person gets.
OSIRIS = {
    "backlog": "What is still open for this project",
    "charter": "What this agent is responsible for",
    "decide": "Record a decision", "desk": "Requests that wait for you",
    "digest": "What the agents did since you last looked", "fleet": "All agents at a glance",
    "inspect": "Everything known about one thing", "launch": "Start an agent",
    "lint": "Check the records for mistakes, changes nothing", "mail": "Read this agent's mail",
    "merge": "Say that two records are the same thing", "open": "Open a thread",
    "orient": "Get up to date on the project", "osiris": "The state of Osiris",
    "osiris-settings": "Read or change a setting", "practices": "Ways of working that were kept",
    "project": "Projects: list, add, change", "promote": "Make an agent a manager",
    "proposal": "Judge a suggestion", "recall": "The full text of one record",
    "roster": "Who is on the team", "search": "Search everything Osiris knows",
    "seat": "Seats: list, add, change", "send": "Write to another agent",
    "settle": "Write everything down before the memory is condensed",
    "smoke": "Check that Osiris is healthy", "team": "This agent's team",
    "thread": "Change a thread", "threads": "Open threads", "unmerge": "Undo a merge",
    "wake": "Wake an agent of this team",
}
OURS = Path(__file__).resolve().parents[2] / "commands"
_ORDER = ("Osiris", *HARNESS_NAME.values(), "this project", "yours")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_:-]{0,63}$")
_READ = 4096
_MOST = 300


def _about(path: Path) -> str:
    """One line on what a command file does: its own `description`, else its first sentence."""
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            text = fh.read(_READ)
    except OSError:
        return ""
    if text.startswith("---"):
        head, _, body = text[3:].partition("\n---")
        found = re.search(r"^description:[ \t]*(\S.*)$", head, re.M)
        text = found[1].strip("\"' ") if found else body
        if found and re.fullmatch(r"[>|][+-]?", text):  # folded over the lines below it
            text = " ".join(re.findall(r"^[ \t]+(\S.*)$", head[found.end():], re.M))
    line = next((ln.strip() for ln in text.splitlines() if ln.strip().strip("#-> ")), "")
    line = re.sub(r"[`*]", "", line.lstrip("#> ")).strip()
    first = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
    return first if len(first) <= 120 else first[:119].rsplit(" ", 1)[0] + "…"


def _files(folder: Path) -> list[tuple[str, Path]]:
    """(name, file) of the commands and skills under one `.claude` folder."""
    out: list[tuple[str, Path]] = []
    commands = folder / "commands"
    try:
        for f in sorted(commands.rglob("*.md")):
            out.append((":".join(f.relative_to(commands).with_suffix("").parts), f))
        out += [(d.name, d / "SKILL.md") for d in sorted((folder / "skills").iterdir())
                if (d / "SKILL.md").is_file()] if (folder / "skills").is_dir() else []
    except OSError:
        pass
    return [(n, f) for n, f in out if _NAME.match(n)][:_MOST]


def commands(cwd: str | None, *, harness: str = "claude", home: Path | None = None,
             ) -> list[dict[str, str]]:
    """[{name, about, of}], Osiris's first, then the harness's, the project's, the person's. Of
    two with one name the project's wins, then the person's. `of` is whose it is, in words."""
    found: dict[str, dict[str, str]] = {}
    base = home or Path.home()

    def take(name: str, about: str, of: str) -> None:
        found[name] = {"name": name, "about": about, "of": of}

    for name, about in HARNESS.get(harness, {}).items():
        take(name, about, HARNESS_NAME.get(harness, harness))
    for name, path in _files(base / ".claude"):
        ours = name in OSIRIS and path.parent.name == "commands" and (OURS / path.name).is_file()
        take(name, OSIRIS[name] if ours else _about(path), "Osiris" if ours else "yours")
    here = Path(cwd) if cwd else None
    if here is not None and here.is_absolute():
        # a command of a folder above counts too, up to the repository or the home folder
        for folder in (here, *here.parents):
            if folder in (base, Path("/")):
                break
            for name, path in _files(folder / ".claude"):
                take(name, _about(path), "this project")
            if (folder / ".git").exists():
                break
    return sorted(found.values(), key=lambda c: (_ORDER.index(c["of"]), c["name"]))


def for_session(state: dict[str, Any]) -> dict[str, Any]:
    cwd = state.get("cwd")
    from src.orchestrator.harness_process import ClaudeAdapter

    return {"commands": ClaudeAdapter().commands(cwd if isinstance(cwd, str) else None)}
