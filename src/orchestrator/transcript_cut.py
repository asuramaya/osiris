"""A stored chat cut at the end of a finished turn, as the file of a new chat.

Claude Code takes a chat file that holds the first part of another chat as a session of its own
(tried on a throwaway session: cut after turn two of three, it knew the first two and not the
third). A turn is never cut in the middle: a call and its result stay together. The message a
person points at is named by its place in the file (the number before the dot in the page's id for
it), and a message inside a turn takes the end of that turn.

Chats here reach hundreds of megabytes, so nothing is read whole: the end of the turn is found by
reading forward from the message, one line at a time, and the copy is streamed a line at a time.
Both are meant to run in a thread of their own. A line is parsed only where it has to be: the one
at the message, the one that ends the turn, and the ones that name the old session."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# What marks a line of a person's or the agent's words, in either spacing the file may use.
_SAYS = (b'"type":"user"', b'"type": "user"', b'"type":"assistant"', b'"type": "assistant"')
_TURN_END = b'"turn_duration"'
_BIGGEST_LINE = 64 * 1024 * 1024        # a line over this is not a message of a chat


@dataclass(frozen=True)
class Cut:
    """Where the copy ends: `end` is the byte after the last kept line, `inside_turn` says that the
    message pointed at was not the last of its turn, `ended_at` is when that turn ended (ISO, or
    None where the file does not say), `lines` how many lines are kept."""

    end: int
    inside_turn: bool
    ended_at: str | None
    lines: int


class CannotCut(ValueError):
    """The reason in plain words."""


def _parsed(line: bytes) -> dict[str, Any] | None:
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _says(line: bytes) -> bool:
    return any(mark in line for mark in _SAYS)


def _line_of(fh: Any, offset: int) -> tuple[int, bytes] | None:
    """The line that holds byte `offset`: (where it starts, its bytes), or None past the end. The
    start is found by reading back in small blocks, never the file."""
    size = os.fstat(fh.fileno()).st_size
    if offset < 0 or offset >= size:
        return None
    start = offset
    while start > 0:
        step = min(4096, start)
        fh.seek(start - step)
        block = fh.read(step)
        cut = block.rfind(b"\n")
        if cut >= 0:
            start = start - step + cut + 1
            break
        start -= step
    fh.seek(start)
    line = fh.readline(_BIGGEST_LINE)
    return start, line


_SCAN_TAIL = 1024 * 1024    # of the end of a file, how much `scan_end` reads


def _blocks(line: bytes) -> list[dict[str, Any]] | None:
    """The blocks of a line of the agent's or the person's words, or None for any other line."""
    obj = _parsed(line)
    if obj is None or obj.get("type") not in ("user", "assistant"):
        return None
    content = (obj.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def scan_end(path: Path, upto: int | None = None) -> dict[str, Any] | None:
    """What the end of the file (or the end of the part before byte `upto`) says about calls:
    {open: [{name, what}] (calls with no result yet), last_free: where the last line of words
    starts after which no call was open, or None, line_free: whether the line that starts at
    `upto` is such a line}. None when the file cannot be read. Only the last megabyte is read; a
    call from before that is not seen."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            end = size if upto is None else min(size, upto)
            start = max(0, end - _SCAN_TAIL)
            fh.seek(start)
            raw = fh.read(end - start)
            if upto is not None and upto < size:
                fh.seek(upto)
                raw += fh.readline(_BIGGEST_LINE)
    except OSError:
        return None
    pieces = raw.split(b"\n")
    if start > 0:
        pieces = pieces[1:]                 # it began in the middle of a line
        start += len(raw.split(b"\n")[0]) + 1
    open_calls: dict[str, dict[str, str]] = {}
    last_free: int | None = None
    line_free = False
    at = start
    for piece in pieces:
        here, at = at, at + len(piece) + 1
        blocks = _blocks(piece) if piece else None
        if blocks is None:
            continue
        for b in blocks:
            if b.get("type") == "tool_use" and b.get("id"):
                given = b.get("input")
                what = given.get("description") if isinstance(given, dict) else ""
                open_calls[str(b["id"])] = {"name": str(b.get("name") or "a tool"),
                                            "what": str(what or "")[:100]}
            elif b.get("type") == "tool_result":
                open_calls.pop(str(b.get("tool_use_id") or ""), None)
        if not open_calls:
            last_free = here
            line_free = upto is not None and here == upto
    return {"open": list(open_calls.values()), "last_free": last_free, "line_free": line_free}


def cut_at_free_line(path: Path, offset: int) -> Cut:
    """The cut that ends with the line of words that starts at byte `offset`, inside a turn: only
    where no call was open after it (a call and its result stay together). Raises CannotCut in
    plain words otherwise."""
    not_here = CannotCut("A copy cannot end there: a call was still open at that point.")
    with path.open("rb") as fh:
        first = _line_of(fh, offset)
        if first is None:
            raise CannotCut("That is not a message of this chat, so nothing can be copied from it.")
        start, line = first
        count = _count_lines(fh, start) + 1
    obj = _parsed(line)
    if start != offset or obj is None or obj.get("type") not in ("user", "assistant"):
        raise CannotCut("That is not a message of this chat, so nothing can be copied from it.")
    ended = obj.get("timestamp")
    seen = scan_end(path, start)
    if seen is None or not seen["line_free"]:
        raise not_here
    return Cut(end=start + len(line), inside_turn=True, ended_at=_iso(ended), lines=count)


def cut_after_turn(path: Path, offset: int) -> Cut:
    """The cut for the message that starts at byte `offset` of the file at `path`. Raises
    CannotCut in plain words where there is no such message or its turn has not finished."""
    not_a_message = CannotCut("That is not a message of this chat, so nothing can be copied "
                              "from it.")
    with path.open("rb") as fh:
        first = _line_of(fh, offset)
        if first is None:
            raise not_a_message
        start, line = first
        obj = _parsed(line)
        if obj is None or obj.get("type") not in ("user", "assistant"):
            raise not_a_message
        position = start + len(line)
        count = _count_lines(fh, start) + 1
        fh.seek(position)
        later_says = False
        while True:
            line = fh.readline(_BIGGEST_LINE)
            if not line:
                raise CannotCut("That turn has not finished yet. Wait until it ends.")
            position += len(line)
            count += 1
            if _TURN_END in line:
                ended = _parsed(line)
                if (ended and ended.get("type") == "system"
                        and ended.get("subtype") == "turn_duration"):
                    return Cut(end=position, inside_turn=later_says,
                               ended_at=_iso(ended.get("timestamp")), lines=count)
            if _says(line):
                later_says = True


def _count_lines(fh: Any, upto: int) -> int:
    """How many lines come before byte `upto`, counted in blocks."""
    fh.seek(0)
    left, total = upto, 0
    while left > 0:
        block = fh.read(min(1 << 20, left))
        if not block:
            break
        total += block.count(b"\n")
        left -= len(block)
    return total


def _iso(stamp: Any) -> str | None:
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).isoformat()
    except ValueError:
        return None


def copy_of(path: Path, cut: Cut, old_id: str, new_id: str, target: Path) -> None:
    """Write the kept part of the file to `target`, a line at a time, every line that names the
    old session given the new one. A line that does not is passed on as it stands. `target` is
    made new, readable by its owner only, and never overwritten."""
    old = old_id.encode()
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out, path.open("rb") as src:
        left = cut.end
        while left > 0:
            line = src.readline(min(left, _BIGGEST_LINE))
            if not line:
                break
            left -= len(line)
            if old in line:
                obj = _parsed(line)
                if obj is not None and obj.get("sessionId") == old_id:
                    obj["sessionId"] = new_id
                    line = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
            out.write(line)
