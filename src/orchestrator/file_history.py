"""The commits that touched one file, for the third switch of an open file: History.

Read only, through session_files._Git, with everything a repository could make git run turned off
and GIT_SECS at most. A file that was given another name is followed back through it: such a commit
carries `path`, the name the file has in it, and that name is what its change is asked for by. The
rules of the pane hold for every name on the way: a commit that knew the file by a name that is
never shown is counted and not listed."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from src.orchestrator import session_files
from src.orchestrator.session_files import COMMITS, TITLE_LONG

NO_GIT = "This folder keeps no history: it is not a git repository."
_LOG = ("log", "-z", "--follow", "-M", "-l200", "--name-status", "--no-diff-merges",
        "--no-show-signature", "--no-ext-diff", "--no-textconv", "--no-color", "--no-decorate",
        "--no-notes", "--ignore-submodules=all", "--format=%H%n%an%n%cI%n%s")


def _rows(said: bytes) -> Iterator[tuple[list[str], str]]:
    """([hash, who, when, title], the file's name in that commit); one cut short is left out."""
    words = [session_files._text(w) for w in said.split(b"\0")]
    at = 0
    while at + 3 < len(words):          # what stands behind the last end is empty, or was cut
        head, letter = words[at].split("\n", 3), words[at + 1].strip("\n")[:1]
        step = 4 if letter in ("R", "C") else 3
        if len(head) != 4 or not letter or at + step >= len(words):
            return
        yield head, words[at + step - 1]
        at += step


def history(state: dict[str, Any], transcript: Path | None, path: str, skip: int = 0, *,
            tree: str = "", home: Path | None = None) -> dict[str, Any] | None:
    """The answer of GET /sessions/{job}/files/history: {commits: [{id, title, who, when, path?}],
    more, next, hidden, part}, newest first; `next` is where the earlier ones begin, `part` says
    that git ran out of time. {commits: [], why} when there is none to be had, and None when the
    path is not one of the folder."""
    place = session_files.place_in(state, transcript, tree, home)
    if isinstance(place, str) or not session_files._inside(place, path):
        return None
    none: dict[str, Any] = {"commits": [], "more": False, "next": 0, "hidden": 0, "part": False}
    if (why := session_files._never(place, path)) is not None:
        return none | {"why": why}
    if place.git is None:
        return none | {"why": NO_GIT}
    skip = max(0, skip)
    said, end = place.git.partly(*_LOG, f"-n{COMMITS + 1}", f"--skip={skip}", "HEAD", "--", path)
    rows = list(_rows(said))
    out: list[dict[str, str]] = []
    hidden = 0
    for (commit, who, when, title), name in rows[:COMMITS]:
        if session_files._never(place, name) is not None:
            hidden += 1
            continue
        out.append({"id": commit, "who": who if len(who) <= TITLE_LONG else "", "when": when,
                    "title": session_files._said(title)[:TITLE_LONG]}
                   | ({"path": session_files._said(name)} if name != path else {}))
    return {"commits": out, "more": len(rows) > COMMITS, "next": skip + min(len(rows), COMMITS),
            "hidden": hidden, "part": end in ("late", "cut")}
