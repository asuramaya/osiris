"""Searching and splitting large files and texts in pieces.

One call into C that runs over hundreds of megabytes (a search, a split, a decoding) keeps the
interpreter to itself until it is through: every other thread waits, the one that answers pages
too, so moving the call to a side thread does not help. A search in a mapped file is the worst of
them, since it also waits for the disk. In pieces, others get their turn between two of them."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

PIECE = 512 * 1024


def text_lines(path: Path) -> Iterator[str]:
    """The lines of a text file, read `PIECE` bytes at a time. Python's own way takes 8 KB at a
    time and lets go of the interpreter for an instant at each: a thread that waits for its turn
    is woken, finds it taken again and starts its wait anew, so it stood 40 to 90 ms where it now
    stands about 15."""
    with path.open("rb", buffering=PIECE) as f:
        for line in f:
            yield line.decode("utf-8", errors="replace")


def find_in(f: BinaryIO, needle: bytes, at: int = 0) -> int:
    """Where `needle` first stands in the file at or after `at`, or -1. The file's own place is
    moved."""
    f.seek(at)
    keep = len(needle) - 1
    tail = b""
    while piece := f.read(PIECE):
        text = tail + piece
        hit = text.find(needle)
        if hit >= 0:
            return at - len(tail) + hit
        at += len(piece)
        tail = text[-keep:] if keep else b""
    return -1


def line_start(f: BinaryIO, pos: int) -> int:
    """Where the line that holds byte `pos` begins."""
    while pos > 0:
        frm = max(0, pos - PIECE)
        f.seek(frm)
        cut = f.read(pos - frm).rfind(b"\n")
        if cut >= 0:
            return frm + cut + 1
        pos = frm
    return 0


def split_lines(content: bytes, end: int | None = None) -> list[bytes]:
    """`content[:end].split(b"\\n")`, in pieces."""
    end = len(content) if end is None else end
    out: list[bytes] = []
    at = 0
    while at < end:
        cut = end
        if at + PIECE < end:
            cut = content.rfind(b"\n", at, at + PIECE)
            if cut < 0:
                cut = content.find(b"\n", at + PIECE, end)
            if cut < 0:
                cut = end
        out.extend(content[at:cut].split(b"\n"))
        at = cut + 1
    if at == end:           # it ends with a line end, or is empty: one empty line more
        out.append(b"")
    return out
