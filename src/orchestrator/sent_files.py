"""The pictures and videos an agent sent the person with a call, read for the chat.

The page names none of them by path: it gives the place of the call in the conversation
(`<line>.<block>.<file>`), and only a file that this very call names, and that really was sent, is
read. The rules of chat_files.py hold, with one place more (said_between.sent_forbidden): the real
path is judged, with every link followed, and keys, sign-ins and the like stay closed whatever the
call says. What a file is, is judged by its first bytes. A video is read piece by piece from an
open file, never whole.
"""
from __future__ import annotations

import functools
import io
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.orchestrator import conversation
from src.orchestrator.chat_files import IMAGE_MAX, _kind_of_image, _open_regular
from src.orchestrator.said_between import outgoing, sent_forbidden

# An answer to "from here to the end" is at most this long; the browser asks for the next piece
# when it needs it. What is loaded before play is pressed is bounded by this too.
PIECE = 512 * 1024
BLOCK = 256 * 1024
GONE = "It is not there any more."
_REF = re.compile(r"^(\d{1,15})\.(\d{1,4})\.(\d{1,4})$")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_BOXES = (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip")


@dataclass
class Sent:
    file: io.FileIO
    size: int
    mime: str
    tag: str


def _video(name: str, head: bytes) -> str | None:
    low = name.lower()
    if low.endswith(".webm"):
        return "video/webm" if head.startswith(b"\x1aE\xdf\xa3") else None
    if low.endswith(".mp4"):
        return "video/mp4" if head[4:8] == b"ftyp" else None
    return "video/quicktime" if low.endswith(".mov") and head[4:8] in _BOXES else None


@functools.lru_cache(maxsize=512)
def _was_sent(transcript: Path, offset: int, call: str, helper: bool) -> bool:
    done = conversation._results_ahead(transcript, offset, {call}, helper).get(call)
    if done is None:
        raise LookupError                    # not answered yet: never remembered
    return bool(done["ok"])


def _path_of(transcript: Path, ref: str, helper: bool) -> str | None:
    """The path the call at `ref` names, when that call was made and went well."""
    m = _REF.match(ref)
    if m is None:
        return None
    offset, block, n = (int(x) for x in m.groups())
    if offset:
        with transcript.open("rb") as fh:
            fh.seek(offset - 1)
            if fh.read(1) != b"\n":
                return None                  # not where a line begins
    raw = next((r for _, r, _ in conversation.lines_forward(transcript, offset, offset + 1)), None)
    try:
        obj = json.loads(raw or b"")
        call: dict[str, Any] = obj["message"]["content"][block]
        if obj["type"] != "assistant" or call["type"] != "tool_use" or (
                call["name"] != "SendUserFile" or (obj.get("isSidechain") and not helper)):
            return None
        got = outgoing(call["name"], call["input"], "")
        path = next((f["path"] for f in (got or {})["files"] if f["ref"] == f".{n}"), None)
        return path if path and _was_sent(transcript, offset, str(call["id"]), helper) else None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, LookupError):
        return None


def open_sent(transcript: Path, ref: str, *, cwd: Path | None, helper: bool = False,
              home: Path | None = None) -> Sent | str:
    """The open file behind `ref`, or in plain words why it is not shown."""
    path = _path_of(transcript, ref, helper)
    if path is None or "\x00" in path:
        return "No file was sent there."
    home = Path(os.path.realpath(home or Path.home()))
    root = Path(os.path.realpath(cwd)) if cwd is not None else None
    written = Path(path)
    if not written.is_absolute():
        if cwd is None:
            return "No file was sent there."
        written = cwd / written
    norm = Path(os.path.normpath(written))
    real = Path(os.path.realpath(norm))
    why = sent_forbidden(real, home, root) or sent_forbidden(norm, home, root)
    if why is not None:
        return why
    opened = _open_regular(real)
    if isinstance(opened, dict):
        return str(opened.get("why") or GONE)
    fd, st = opened
    file = io.FileIO(fd, "rb")               # closes itself when nobody holds it any more
    head = os.pread(fd, 4096, 0)
    mime = _kind_of_image(real.name, head)
    if mime is not None and st.st_size > IMAGE_MAX:
        mime = None
    mime = mime or _video(real.name, head)
    if mime is None:
        file.close()
        return "It is not a picture or a video this page can show."
    return Sent(file, st.st_size, mime, f'"{st.st_mtime_ns:x}-{st.st_size:x}"')


def part(asked: str | None, size: int) -> tuple[int, int] | None | bool:
    """The bytes (first, last) a Range header asks for; None for the whole file (no such header, or
    one nobody understands), False when it asks for what is not there."""
    m = _RANGE.match((asked or "").strip())
    if m is None or not (m[1] or m[2]):
        return None
    if not m[1]:
        first, last = max(0, size - int(m[2])), size - 1
        return (first, last) if int(m[2]) and size else False
    first = int(m[1])
    if m[2] and int(m[2]) < first:
        return None
    if first >= size:
        return False
    return first, min(int(m[2]) if m[2] else first + PIECE - 1, size - 1)


def read(sent: Sent, first: int, last: int) -> Iterator[bytes]:
    """The bytes from `first` to `last`, both counted, in small blocks."""
    try:
        while first <= last:
            block = os.pread(sent.file.fileno(), min(BLOCK, last - first + 1), first)
            if not block:
                return
            first += len(block)
            yield block
    finally:
        sent.file.close()
