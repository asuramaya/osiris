"""Continuing a sleeping session from the file Claude Code itself wrote.

Finding a session to continue used to read its whole conversation into the store and write it
out again into the agent's folder: ten seconds and more for a long one, while a person waits.
Where the session has Claude Code's own record and its file lies on this disk, that file is the
conversation. It has to pass the same questions as the stored one: is it whole (at least as many
lines as the store holds), can it be continued, does it belong to the account signed in. Then
only one thing is left to do: Claude Code reads the copy in the folder it is started in, so an
older copy there is replaced by the newest file. The store takes the new lines in afterwards, on
the worker's own round.

Whatever is not certain here answers None, and the caller goes the long way."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg

from src.ingest.pieces import PIECE
from src.ingest.sessions import locate_current_transcript, resume_tail, resume_verdict
from src.ingest.soul_store import _finalize_tmp, _open_tmp_writer
from src.orchestrator import resume_account, session_record

_log = logging.getLogger(__name__)
_Stamp = tuple[int, int, int]


@dataclass(frozen=True)
class OwnTranscript:
    session_id: str
    path: Path
    mtime: float
    tail_bytes: int
    placed: bool        # the folder asked for holds the newest conversation


def _stamp(path: Path) -> _Stamp | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def _count(path: Path) -> tuple[int, dict[str, int]]:
    """(whole lines, lines per owning account) in one reading. From line end to line end and from
    owner to owner: taking every line out by itself needs twice as long for a large file."""
    lines, owners = 0, Counter[str]()
    rest = b""
    with path.open("rb", buffering=0) as f:
        while piece := f.read(PIECE):
            text = rest + piece
            end = text.rfind(b"\n") + 1
            rest = text[end:]
            at = text.find(b"\n")
            while at >= 0:
                lines += 1
                at = text.find(b"\n", at + 1)
            at = text.find(resume_account.OWNER_KEY, 0, end)
            while at >= 0:
                if found := resume_account.owner_of_line(text[at:at + 200]):
                    owners[found] += 1
                at = text.find(resume_account.OWNER_KEY, at + 1, end)
    return lines, dict(owners)


def _bring(source: Path, target: Path) -> tuple[Any, Path]:
    """The conversation under a passing name beside `target`. A second name for the same file, and
    a copy only where that cannot be: hundreds of megabytes written anew keep the disk busy, and
    the start then waits seconds for its own few words to the database."""
    f, tmp = _open_tmp_writer(target)
    try:
        try:
            tmp.unlink()
            os.link(source, tmp)
            return f, tmp
        except OSError:                         # another disk, or one without second names
            f.close()
            f = tmp.open("wb")
        with source.open("rb") as src:
            try:                                # by the kernel: nothing passes through here
                while os.copy_file_range(src.fileno(), f.fileno(), 64 << 20):
                    pass
            except (AttributeError, OSError):   # not on this system or between these disks
                src.seek(0)
                f.seek(0)
                f.truncate()
                shutil.copyfileobj(src, f, PIECE)
        f.flush()
    except OSError:
        f.close()
        tmp.unlink(missing_ok=True)
        raise
    return f, tmp


def _find(session: str, root: Path) -> tuple[str, Path] | None:
    """The full id and the newest file of a session that has Claude Code's record."""
    record = session_record.read_record(session)
    if record is None:
        return None
    whole = str(record.get("resumeSessionId") or record.get("sessionId") or "")
    path = locate_current_transcript(root, f"jobs/{session[:8]}", anchored_only=True)
    if path is None or path.stem != whole or len(whole) <= 8:
        return None
    return whole, path


def _drop(made: tuple[Any, Path] | None) -> None:
    if made is not None:
        made[0].close()
        made[1].unlink(missing_ok=True)


async def own_transcript(
    pool: asyncpg.Pool, session: str, *, root: Path, ceiling_bytes: int, min_tail_bytes: int,
    folder: Path | None = None,
) -> OwnTranscript | None:
    """The session's own file when it may be continued as it is, else None. `folder` is the
    transcript folder it will be read from: it holds the newest conversation afterwards."""
    found = await asyncio.to_thread(_find, session, root)
    if found is None:
        return None
    whole, path = found
    target = folder / path.name if folder is not None else None
    made: tuple[Any, Path] | None = None
    try:
        stamp = await asyncio.to_thread(_stamp, path)
        if stamp is None or await asyncio.to_thread(
                resume_verdict, path, ceiling_bytes=ceiling_bytes,
                min_tail_bytes=min_tail_bytes) is not None:
            return None
        old = await asyncio.to_thread(_stamp, target) if target is not None else None
        if old is not None and old[0] == stamp[0]:
            path = target or path               # one file under two names since an earlier start
        counting = asyncio.to_thread(_count, path)
        if target is not None and target != path:
            got = await asyncio.gather(
                counting, asyncio.to_thread(_bring, path, target), return_exceptions=True)
            if not isinstance(got[1], BaseException):
                made = got[1]
            for one in got:
                if isinstance(one, BaseException):
                    raise one
            lines, owners = got[0]
        else:
            lines, owners = await counting
        stored = await pool.fetchval(
            "SELECT last_line_idx FROM soul_sessions WHERE harness='claude-code' "
            "AND anchor_sid=$1", whole[:8])
        if lines < int(stored or 0):
            return None                         # the store holds more than the file
        if await asyncio.to_thread(_stamp, path) != stamp:
            return None                         # somebody is writing it
        now = resume_account.current_account_uuid()
        if resume_account.mismatch_in(owners, now) is not None:
            return None                         # the long way ends in a new session with a brief
        if made is not None and target is not None:
            if await asyncio.to_thread(_stamp, target) != old:
                return None
            await asyncio.to_thread(_finalize_tmp, made[0], made[1], target)
            made = None
            path, stamp = target, await asyncio.to_thread(_stamp, target)
        if stamp is not None:
            resume_account.remember_owners(whole[:8], path, stamp, owners)
        tail_bytes, _ = await asyncio.to_thread(resume_tail, path)
        return OwnTranscript(whole, path, os.stat(path).st_mtime, tail_bytes,
                             target is not None)
    except OSError as exc:
        _log.warning("session %s is not continued from its own file: %s", session[:8], exc)
        return None
    finally:
        await asyncio.to_thread(_drop, made)
