# ruff: noqa: E501, E702
"""The own title of a commit, by its hash, for a line that begins with one.

One `git cat-file --batch` for all the hashes of a page, in the repository this server runs from (every
worktree of it shares the objects, so a commit on any branch is found). An unknown hash is remembered, so
it is asked once. A hash git does not know, or an ambiguous one, has no title."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_HEX = re.compile(r"(?<![\w-])(?=[0-9a-f]*\d)[0-9a-f]{7,40}(?![\w-])")
_KNOWN: dict[str, str | None] = {}
_MOST = 3000


def hashes_in(texts: list[str], within: int = 400) -> list[str]:
    """The hashes at the front of a sentence in the first letters of each text."""
    found: dict[str, None] = {}
    for text in texts:
        for part in re.split(r"(?<=[.!?:])\s+", str(text or "")[:within]):
            m = _HEX.match(part.lstrip("#("))
            if m:
                found[m.group(0).lower()] = None
    return list(found)


async def titles_of(hashes: list[str]) -> dict[str, str]:
    """{hash: the first line of its commit message} for the ones git knows."""
    want = [h for h in dict.fromkeys(hashes) if h not in _KNOWN][:40]
    if want:
        try:
            proc = await asyncio.create_subprocess_exec(
                "git", "-C", str(ROOT), "cat-file", "--batch", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(("\n".join(want) + "\n").encode()), timeout=3)
        except (OSError, TimeoutError):
            return {h: t for h in hashes if (t := _KNOWN.get(h))}
        data, at = out, 0
        for h in want:
            end = data.find(b"\n", at)
            head = data[at:end].decode("utf-8", "replace").split() if end >= 0 else []
            if len(head) == 3 and head[1] == "commit" and head[2].isdigit():
                size = int(head[2]); body = data[end + 1:end + 1 + size].decode("utf-8", "replace")
                message = body.partition("\n\n")[2].strip()
                _KNOWN[h] = message.splitlines()[0].strip() if message else None
                at = end + 1 + size + 1
            else:
                _KNOWN[h] = None
                at = end + 1 if end >= 0 else len(data)
        while len(_KNOWN) > _MOST:
            _KNOWN.pop(next(iter(_KNOWN)))
    return {h: t for h in hashes if (t := _KNOWN.get(h))}
