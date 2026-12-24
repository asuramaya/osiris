"""Pictures the operator pastes into a conversation's message box.

A picture reaches a running session as a file in its own folder and the file's path in the message
(the daemon's reply takes text only). Everything here is about doing that safely:

- the folder is `.osiris-pasted` directly inside the session's folder, made by this module, mode
  0700, with a `.gitignore` of its own (`*`) so a picture never reaches a commit; it refuses to be a
  link or anything but a folder;
- a name is made here (`p-` and 24 random hex digits, then the extension the picture's own first
  bytes call for), never taken from the page; a file is created exclusively, never through a link;
- only png, jpeg, gif and webp, judged by their first bytes, 8 MB each, 40 in a folder;
- the sweeper removes only regular files directly inside that folder whose names are exactly the
  ones this module makes and that are older than 14 days; it never follows a link, never goes
  into a sub-folder, never touches the `.gitignore`.
"""
from __future__ import annotations

import os
import re
import secrets
import stat
import time
from pathlib import Path

from src.orchestrator.conversation import IMAGE_MAX, _image_mime

FOLDER = ".osiris-pasted"
NAME = re.compile(r"^p-[0-9a-f]{24}\.(?:png|jpg|gif|webp)$")
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
MAX_PER_FOLDER = 40
MAX_PER_MESSAGE = 10
KEEP_DAYS = 14
GITIGNORE = b"*\n"


class Refused(Exception):
    """A refusal in words the reader can read as they are."""


def folder_of(cwd: str | Path, *, make: bool = True) -> Path:
    """The pictures folder of a session folder, made if need be; refuses a link or a non-folder."""
    root = Path(cwd)
    if not root.is_dir():
        raise Refused("The session's folder is not here, so the picture has nowhere to go.")
    path = root / FOLDER
    if path.is_symlink():
        raise Refused("The folder for pictures is a link, so nothing was written.")
    if os.path.lexists(path) and not path.is_dir():
        raise Refused("There is a file where the folder for pictures should be.")
    if not path.exists():
        if not make:
            return path
        try:
            os.mkdir(path, 0o700)
        except OSError:
            raise Refused("This session's folder cannot be written to.") from None
    ignore = path / ".gitignore"
    if not os.path.lexists(ignore):
        try:
            fd = os.open(ignore, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(GITIGNORE)
        except FileExistsError:
            pass
        except OSError:
            raise Refused("This session's folder cannot be written to.") from None
    return path


def _ours(entry: os.DirEntry[str]) -> bool:
    """A regular file (not a link) whose name is one this module makes."""
    try:
        mode = entry.stat(follow_symlinks=False).st_mode
        return bool(NAME.match(entry.name)) and stat.S_ISREG(mode)
    except OSError:
        return False


def count(folder: Path) -> int:
    with os.scandir(folder) as it:
        return sum(1 for e in it if _ours(e))


def save(cwd: str | Path, blobs: list[bytes]) -> list[Path]:
    """Write each picture into the folder; all or none. Raises Refused with the reason."""
    if not blobs:
        raise Refused("There is no picture here.")
    if len(blobs) > MAX_PER_MESSAGE:
        raise Refused(f"At most {MAX_PER_MESSAGE} pictures go in one message.")
    kinds: list[str] = []
    for blob in blobs:
        if len(blob) > IMAGE_MAX:
            raise Refused("A picture is over 8 MB.")
        mime = _image_mime(blob[:16])
        if mime is None:
            raise Refused("Only png, jpeg, gif and webp pictures can be sent.")
        kinds.append(EXT[mime])
    folder = folder_of(cwd)
    sweep(cwd)
    if count(folder) + len(blobs) > MAX_PER_FOLDER:
        raise Refused(f"This session already has {count(folder)} pasted pictures; "
                      f"the most is {MAX_PER_FOLDER}. They are cleared after {KEEP_DAYS} days.")
    made: list[Path] = []
    try:
        for blob, ext in zip(blobs, kinds, strict=True):
            path = folder / f"p-{secrets.token_hex(12)}.{ext}"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            made.append(path)
            with os.fdopen(fd, "wb") as fh:
                fh.write(blob)
    except OSError:
        remove(made)
        raise Refused("The picture could not be written.") from None
    return made


def remove(paths: list[Path]) -> None:
    """Take back what save() wrote (a send that failed): our own names only, never a link."""
    for p in paths:
        try:
            st = os.lstat(p)
            if NAME.match(p.name) and p.parent.name == FOLDER and stat.S_ISREG(st.st_mode):
                os.unlink(p)
        except OSError:
            pass


def sweep(cwd: str | Path, now: float | None = None, days: int = KEEP_DAYS) -> int:
    """Remove pasted pictures older than `days`; returns how many went."""
    try:
        folder = folder_of(cwd, make=False)
    except Refused:
        return 0
    if not folder.is_dir() or folder.is_symlink():
        return 0
    cutoff = (time.time() if now is None else now) - days * 86400
    gone = 0
    try:
        with os.scandir(folder) as it:
            entries = list(it)
    except OSError:
        return 0
    for e in entries:
        try:
            if _ours(e) and e.stat(follow_symlinks=False).st_mtime < cutoff:
                os.unlink(e.path)
                gone += 1
        except OSError:
            continue
    return gone


_SWEPT_AT = 0.0


def sweep_known(jobs: Path | None = None, now: float | None = None, every: int = 3600) -> int:
    """Sweep the pictures folder of every session known here, at most once in `every` seconds
    (called whenever a picture is sent, so old pictures go without a timer of their own)."""
    import json

    from src.orchestrator import home

    global _SWEPT_AT
    t = time.time() if now is None else now
    if t - _SWEPT_AT < every:
        return 0
    _SWEPT_AT = t
    gone = 0
    try:
        states = list((jobs or home.JOBS).glob("*/state.json"))
    except OSError:
        return 0
    seen: set[str] = set()
    for f in states:
        try:
            cwd = json.loads(f.read_text()).get("cwd")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(cwd, str) and cwd not in seen:
            seen.add(cwd)
            gone += sweep(cwd, now=t)
    return gone
