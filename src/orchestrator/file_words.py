"""Words looked for in the text of the files an agent works in, for the search field of the pane
beside its conversation.

`git grep` does the reading, over the files git knows and the new ones it does not leave out, with
everything a repository could make git run turned off (session_files._Git). What is typed is taken
letter by letter, never as a pattern, and large and small letters count the same. What is never
shown is never found either: a file the pane refuses is dropped without a word, because "a hidden
file holds these words" would already tell what is in it. It takes GIT_SECS at most; what was
found until then is given, and `part` says that it is not everything."""
from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src.orchestrator import session_files
from src.orchestrator.session_files import Place

FILES = 100                         # files with a hit in one answer
LINES = 20                          # lines shown of one file
SHORTEST = 2                        # letters, before the text is searched
LONGEST = 200
WIDE = 240                          # letters of one line shown
BEFORE = 40                         # letters kept in front of the hit in a longer line
FILE_BYTES = 1024 * 1024            # without git a larger file is not read
_GREP = ("grep", "-z", "-n", "-I", "-i", "-F", "--untracked", "--no-color", "--no-column",
         "--no-full-name", "--no-heading", "--no-break", "--no-textconv",
         "--no-recurse-submodules", "-e")

Hit = tuple[str, int, str]          # path, line number, the line


def _of_git(said: bytes, whole: bool) -> Iterator[Hit]:
    lines = said.split(b"\n")
    if not whole:
        lines = lines[:-1]          # the last one may have been cut in the middle
    for line in lines:
        path, _, rest = line.partition(b"\0")
        number, nul, text = rest.partition(b"\0")
        if nul and number.isdigit():
            yield session_files._text(path), int(number), text.decode(errors="replace")


def _by_hand(folder: Path, words: str, until: float) -> tuple[list[Hit], bool]:
    """The same without git: (the hits, was everything read in time)."""
    out: list[Hit] = []
    low = words.lower()
    for path in session_files._walk(folder):
        if time.monotonic() > until:
            return out, False
        full = folder / path
        try:
            if full.is_symlink() or not full.is_file() or full.stat().st_size > FILE_BYTES:
                continue
            data = full.read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue
        out += [(path, n, line) for n, line in enumerate(
            data.decode(errors="replace").split("\n"), 1) if low in line.lower()]
    return out, True


def _short(line: str, words: str) -> str:
    """The line without its indentation, cut around the hit when it is long."""
    text = line.strip()
    if len(text) <= WIDE:
        return text
    at = max(0, text.lower().find(words.lower()))
    start = max(0, at - BEFORE) if at + len(words) > WIDE else 0
    return ("\u2026" if start else "") + text[start:start + WIDE] + (
        "\u2026" if start + WIDE < len(text) else "")


def _may(place: Place, path: str) -> bool:
    return ".git" not in path.split("/") and session_files._inside(
        place, path) and session_files._never(place, path) is None


def search(state: dict[str, Any], transcript: Path | None, words: str, *,
           tree: str = "", home: Path | None = None) -> dict[str, Any]:
    """The answer of GET /sessions/{job}/files/words: {files: [{path, name, hits, lines: [{line,
    text}]}], more, part}. `hits` counts every line of the file that holds the words, `more` the
    files left out of the list, and `part` is true when the time or the space ran out."""
    words = words.strip()
    nothing: dict[str, Any] = {"files": [], "more": 0, "part": False}
    if not SHORTEST <= len(words) <= LONGEST or any(ord(c) < 32 for c in words):
        return nothing
    place = session_files.place_in(state, transcript, tree, home)
    if isinstance(place, str):
        return nothing
    if place.git is not None:
        # no hit at all is a failure to git, and so is a folder it cannot read: both find nothing
        said, end = place.git.partly(*_GREP, words, "--", ".")
        whole = end in ("whole", "failed")
        hits: Iterator[Hit] = _of_git(said, whole)
    else:
        got, whole = _by_hand(place.folder, words, time.monotonic() + session_files.GIT_SECS)
        hits = iter(got)
    files: dict[str, dict[str, Any]] = {}
    allowed: dict[str, bool] = {}
    for path, number, line in hits:
        if path not in allowed:
            allowed[path] = _may(place, path) and os.path.lexists(place.folder / path)
        if not allowed[path]:
            continue
        row = files.get(path)
        if row is None:
            row = files[path] = {"path": session_files._said(path), "name": session_files._said(
                path.rsplit("/", 1)[-1]), "hits": 0, "lines": []}
        row["hits"] += 1
        if len(files) <= FILES and len(row["lines"]) < LINES:
            row["lines"].append({"line": number, "text": _short(line, words)})
    return {"files": list(files.values())[:FILES], "more": max(0, len(files) - FILES),
            "part": not whole}
