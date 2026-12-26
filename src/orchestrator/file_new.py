"""Making a new file or folder in the folder an agent works in, and giving one another name.

The operator's own click on this console, nothing else (src/api/file_save.py has the guard), by
the rules a save has (file_save.py): inside the folder the session works in or another worktree of
its repository, never in `.git`, never by way of a link, never under a name that says it holds a
key or a password. On top of them:

* nothing that exists is ever written over: a new file and a new folder are made only where there
  is nothing, and a rename asks the system itself to refuse a name that is taken;
* the folder it goes into is there already, and a rename stays in its folder;
* a folder is not renamed when a repository or a worktree lies in it (git would lose it), or when
  the agent works in it now;
* nothing is deleted here."""
from __future__ import annotations

import ctypes
import errno
import logging
import os
import stat
from pathlib import Path
from typing import Any

from src.orchestrator import chat_files, session_files

LOOKED = 50_000                     # names looked at in a folder before it is renamed
_NOREPLACE = 1
_AT_FDCWD = -100
TAKEN = "There is something by that name already."
log = logging.getLogger("osiris.file_save")


def _no(detail: str, **more: Any) -> dict[str, Any]:
    return {"ok": False, "detail": detail, **more}


def _name(name: str) -> str | None:
    """Why this cannot be the name of a file, or None."""
    if not name or name != name.strip() or name in (".", ".."):
        return "Give it a name."
    if "/" in name or "\\" in name:
        return "A name has no slash in it."
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        return "That is not a name."
    if len(os.fsencode(name)) > 255:
        return "That name is too long."
    if name.lower() == ".git":
        return "Nothing is made or renamed to .git here."
    return None


def _there(folder: Path, home: Path, path: str) -> Path | str:
    """The real place of `path` inside `folder`, or why nothing is done there."""
    if "\x00" in path or "\n" in path or len(path) > chat_files.PATH_MAX or path.startswith("/"):
        return "That is not a path of this folder."
    norm = Path(os.path.normpath(folder / path))
    if norm != folder and folder not in norm.parents:
        return "That is not in the folder this agent works in."
    if ".git" in (p.lower() for p in norm.relative_to(folder).parts):
        return "Nothing inside .git is changed here."
    if Path(os.path.realpath(norm)) != norm:
        return "A link lies on the way to it, so it is not changed here."
    return chat_files.forbidden(norm, home, folder) or norm


def make(state: dict[str, Any], transcript: Path | None, path: str, kind: str, tree: str = "",
         who: str = "the operator", home: Path | None = None) -> dict[str, Any]:
    """An empty file or folder at `path` (relative to the folder), where nothing is yet."""
    where = session_files.place_in(state, transcript, tree, home)
    if isinstance(where, str):
        return _no(where)
    if kind not in ("file", "folder"):
        return _no("That is not a file or a folder.")
    into, _, name = path.rpartition("/")
    if (why := _name(name)) is not None:
        return _no(why)
    parent = _there(where.folder, where.home, into or ".")
    if isinstance(parent, str):
        return _no(parent)
    if not parent.is_dir():
        return _no("The folder it should go into is not there any more.")
    new = parent / name
    if (why := chat_files.forbidden(new, where.home, where.folder)) is not None:
        return _no(f"{why} It would not be shown here.")
    try:
        if kind == "folder":
            os.mkdir(new)
        else:
            os.close(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                             | os.O_CLOEXEC, 0o666))
    except FileExistsError:
        return _no(TAKEN, taken=True)
    except OSError as e:
        return _no(f"It could not be made ({e.strerror or 'a disk error'}).")
    log.info("%s made: %s, by %s, session %s", kind, new, who, _session(state))
    return {"ok": True, "path": new.relative_to(where.folder).as_posix(), "kind": kind}


def rename(state: dict[str, Any], transcript: Path | None, path: str, name: str, tree: str = "",
           who: str = "the operator", home: Path | None = None) -> dict[str, Any]:
    """Another name for the file or folder at `path`, in the same folder."""
    where = session_files.place_in(state, transcript, tree, home)
    if isinstance(where, str):
        return _no(where)
    if (why := _name(name)) is not None:
        return _no(why)
    old = _there(where.folder, where.home, path or ".")
    if isinstance(old, str):
        return _no(old)
    if old == where.folder:
        return _no("The folder itself is not renamed here.")
    try:
        mode = os.lstat(old).st_mode
    except OSError:
        return _no("That is not there any more.")
    if not stat.S_ISREG(mode) and not stat.S_ISDIR(mode):
        return _no("That is not an ordinary file.")
    new = old.with_name(name)
    if new == old:
        return _no("That is its name already.")
    if (why := chat_files.forbidden(new, where.home, where.folder)) is not None:
        return _no(f"{why} It would not be shown here.")
    if stat.S_ISDIR(mode) and (why := _held(old, transcript)) is not None:
        return _no(why)
    try:
        _move(old, new, stat.S_ISDIR(mode))
    except FileExistsError:
        return _no(TAKEN, taken=True)
    except OSError as e:
        return _no(f"It could not be renamed ({e.strerror or 'a disk error'}).")
    log.info("renamed: %s to %s, by %s, session %s", old, name, who, _session(state))
    return {"ok": True, "path": new.relative_to(where.folder).as_posix(),
            "kind": "folder" if stat.S_ISDIR(mode) else "file"}


def _session(state: dict[str, Any]) -> str:
    return str(state.get("sessionId") or state.get("id") or "?")


def _held(folder: Path, transcript: Path | None) -> str | None:
    """Why this folder keeps its name, or None."""
    at = session_files.newest_cwd(transcript) if transcript is not None else None
    if at and folder in (real := Path(os.path.realpath(at)), *real.parents):
        return "The agent works in that folder now."
    seen = 0
    for _, folders, files in os.walk(folder):
        if ".git" in folders or ".git" in files:
            return "A repository or a worktree lies in that folder, and git would lose it."
        seen += len(folders) + len(files)
        if seen > LOOKED:
            return "That folder holds too much to be renamed here."
    return None


def _move(old: Path, new: Path, folder: bool) -> None:
    """Rename, and FileExistsError when the new name is taken, decided by the system in one step.
    Where it cannot: a file by a second name and the first taken away; a folder after a look."""
    call = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if call is not None:
        if call(_AT_FDCWD, os.fsencode(old), _AT_FDCWD, os.fsencode(new), _NOREPLACE) == 0:
            return
        code = ctypes.get_errno()
        if code not in (errno.ENOSYS, errno.EINVAL):
            raise OSError(code, os.strerror(code))
    if not folder:
        os.link(old, new, follow_symlinks=False)
        os.unlink(old)
        return
    if os.path.lexists(new):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST))
    os.rename(old, new)
