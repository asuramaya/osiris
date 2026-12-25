"""What one step of a conversation looks like: a command with its output, or the lines it changed.

The page draws these shapes and knows nothing of a harness; the readers below know Claude Code's.
A reader for another harness gives the same shapes:

  {"kind": "command", "command", "output"?, "exit"?, "background"?, "interrupted"?, "diffs"?}
  {"kind": "edit", "diffs": [diff], "output"?}
  {"kind": "read" | "search" | "other", "path"?, "from"?, "lines"?, "output"?}
  diff = {"path", "added", "removed", "hunks": [{"old", "new", "lines": [" same", "-out", "+in"]}],
          "new_file"?, "more"? (lines left out), "why"? (why nothing of it is shown)}

The call gives a view at once (what is being done), its result lays more over it (`result_view`).
Everything is bounded. Nothing is guessed: no exit code, no change and no line number that the
transcript does not hold. A file the console's viewer never shows (keys, passwords, sign-ins) is
named here and its lines are not."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.orchestrator.chat_files import forbidden

COMMAND_LIMIT = 4000
OUT_HEAD, OUT_TAIL = 1200, 2800     # the end of an output says how it went
DIFF_LINES = 240                    # of one step, shared out over its files
FILE_LINES = 24                     # what each of them gets at least
DIFF_FILES = 12
LINE_LIMIT = 300
_EXIT = re.compile(r"^(?:Error: )?Exit code (\d+)\n?")
_EDITS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _out(text: str) -> str:
    text = _ANSI.sub("", text).strip("\n")
    if len(text) <= OUT_HEAD + OUT_TAIL:
        return text
    left = len(text) - OUT_HEAD - OUT_TAIL
    return f"{text[:OUT_HEAD]}\n… ({left} characters left out here) …\n{text[-OUT_TAIL:]}"


def _why(path: str) -> str | None:
    """Why the lines of this file are not shown, or None."""
    try:
        return forbidden(Path(path), Path.home())
    except (OSError, ValueError):
        return "Its path cannot be read."


def _diffs(files: list[dict[str, Any]], more_files: int = 0,
           room: int = DIFF_LINES) -> list[dict[str, Any]]:
    """`files` = [{path, hunks: [{old, new, lines}], new_file?}] cut to what a step may show.
    What the short ones leave of `room` goes to the long ones."""
    out: list[dict[str, Any]] = []
    sizes = [sum(len(h["lines"]) for h in f["hunks"]) for f in files[:DIFF_FILES]]
    share = {}
    for left, n in enumerate(sorted(range(len(sizes)), key=lambda i: sizes[i])):
        share[n] = min(sizes[n], max(FILE_LINES, room // (len(sizes) - left)))
        room = max(0, room - share[n])
    for n, f in enumerate(files[:DIFF_FILES]):
        room = share[n]
        lines = [ln for h in f["hunks"] for ln in h["lines"]]
        one: dict[str, Any] = {"path": f["path"], "hunks": [],
                               "added": sum(ln.startswith("+") for ln in lines),
                               "removed": sum(ln.startswith("-") for ln in lines)}
        if f.get("new_file"):
            one["new_file"] = True
        if (why := _why(f["path"])) is not None:
            one["why"] = why
        else:
            shown = 0
            for h in f["hunks"]:
                if room <= 0:
                    break
                part = [str(ln)[:LINE_LIMIT] for ln in h["lines"][:room]]
                room -= len(part)
                shown += len(part)
                one["hunks"].append({"old": h["old"], "new": h["new"], "lines": part})
            if len(lines) > shown:
                one["more"] = len(lines) - shown
        out.append(one)
    left = len(files) - len(out) + more_files
    if left > 0 and out:
        out[-1]["more_files"] = left
    return out


def _hunks(patch: Any) -> list[dict[str, Any]]:
    found = []
    for h in patch if isinstance(patch, list) else []:
        if isinstance(h, dict) and isinstance(h.get("lines"), list):
            found.append({"old": h.get("oldStart"), "new": h.get("newStart"),
                          "lines": [str(x) for x in h["lines"] if not str(x).startswith("\\")]})
    return found


def _whole(text: str) -> list[dict[str, Any]]:
    return [{"old": 0, "new": 1, "lines": ["+" + ln for ln in text.splitlines()]}]


def call_view(raw_name: str, args: Any) -> dict[str, Any]:
    """The view of a call before its result is there."""
    args = args if isinstance(args, dict) else {}
    path = str(args.get("file_path") or args.get("notebook_path") or args.get("path") or "")
    if raw_name == "Bash":
        return {"kind": "command", "command": str(args.get("command") or "")[:COMMAND_LIMIT],
                **({"background": True} if args.get("run_in_background") else {})}
    if raw_name in _EDITS and path:
        if raw_name == "Write":
            files = [{"path": path, "hunks": _whole(str(args.get("content") or ""))}]
        else:   # what it means to change; the line numbers come with the result
            asked = args.get("edits") if isinstance(args.get("edits"), list) else [args]
            files = [{"path": path, "hunks": [
                {"old": None, "new": None,
                 "lines": ["-" + ln for ln in str(e.get("old_string") or "").splitlines()]
                 + ["+" + ln for ln in str(e.get("new_string") or e.get("new_source")
                                           or "").splitlines()]}
                for e in asked or [] if isinstance(e, dict)]}]
        return {"kind": "edit", "diffs": _diffs(files)}
    if raw_name == "Read" and path:
        return {"kind": "read", "path": path,
                **({"from": args["offset"]} if isinstance(args.get("offset"), int) else {})}
    if raw_name in ("Grep", "Glob"):
        return {"kind": "search", **({"path": path} if path else {})}
    return {"kind": "other"}


def result_view(done: Any, text: str) -> dict[str, Any]:
    """What a result adds. `done` is the harness's own record of it (it may be missing), `text` is
    what the agent was given."""
    view: dict[str, Any] = {}
    got = _EXIT.match(text)
    if got:
        view["exit"] = int(got[1])
        text = text[got.end():]
    done = done if isinstance(done, dict) else {}
    if isinstance(done.get("filePath"), str) and "structuredPatch" in done:
        hunks, new = _hunks(done["structuredPatch"]), done.get("type") == "create"
        if new and not hunks:
            hunks = _whole(str(done.get("content") or ""))
        if hunks:
            view["diffs"] = _diffs([{"path": done["filePath"], "hunks": hunks, "new_file": new}])
        return view             # "the file has been updated" says nothing more
    changed = done.get("bashEditDiff")
    if isinstance(changed, dict) and isinstance(changed.get("files"), list):
        files = [{"path": str(f.get("filePath") or ""), "hunks": _hunks(f.get("hunks"))}
                 for f in changed["files"] if isinstance(f, dict)]
        more = changed.get("moreFiles")
        if files:
            view["diffs"] = _diffs(files, more if isinstance(more, int) else 0)
    if done.get("backgroundTaskId"):
        view["background"] = True
    if done.get("interrupted") is True:
        view["interrupted"] = True
    held = done.get("file")
    if isinstance(held, dict) and isinstance(held.get("numLines"), int):
        view["lines"] = held["numLines"]
        if isinstance(held.get("startLine"), int):
            view["from"] = held["startLine"]
        return view             # what it read is the file: one click away, never twice
    if "stdout" in done:
        said = "\n".join(str(done.get(k) or "") for k in ("stdout", "stderr") if done.get(k))
        text = said or text
    if text.strip():
        view["output"] = _out(text)
    return view
