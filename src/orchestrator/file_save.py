"""Opening one text file of the folder an agent works in for editing, and saving it back.

The operator's own click on this console, nothing else (src/api/file_save.py has the guard). The
rules are narrow on purpose, and every one of them has a test:

* the file lies in the folder the session works in now, or in another worktree of its repository
  (session_files.place_in, the same rule the Files pane reads by); never in `.git`; never what
  chat_files.forbidden refuses; no link on the way (a path whose real place differs from where it
  is written is refused), and the file itself is an ordinary file; no new file yet: what is saved
  already exists;
* text only: no NUL byte, valid UTF-8, at most SAVE_MAX bytes; the line ends it had it keeps (all
  of one kind; a file that mixes them is not edited here), and so does its mode;
* the page sends the hash of the bytes it read; a file that changed since is REFUSED with the newer
  text beside it and nothing is written;
* written whole or not at all: a temporary file in the same folder, then one rename over it.
"""
from __future__ import annotations

import hashlib
import logging
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from src.orchestrator import chat_files, session_files

SAVE_MAX = 1024 * 1024
log = logging.getLogger("osiris.file_save")


def hash_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve(folder: Path, home: Path, path: str) -> tuple[Path, os.stat_result] | str:
    """The real path of `path` inside `folder` and its stat, or why not."""
    text = (path or "").strip()
    if not text or "\x00" in text or "\n" in text or len(text) > chat_files.PATH_MAX:
        return "That is not a path."
    joined = Path(text) if text.startswith("/") else folder / text
    norm = Path(os.path.normpath(joined))
    if norm != folder and folder not in norm.parents:
        return "That file is not in the folder this agent works in."
    if ".git" in norm.relative_to(folder).parts:
        return "Files inside .git are never edited here."
    real = Path(os.path.realpath(norm))
    if real != norm:
        return "A link lies on the way to that file, so it is not edited here."
    if (why := chat_files.forbidden(real, home, folder)) is not None:
        return why
    try:
        st = os.lstat(real)
    except FileNotFoundError:
        return "That file is not there: new files cannot be made here yet."
    except OSError:
        return "That file cannot be read."
    if not stat.S_ISREG(st.st_mode):
        return "That is not an ordinary file."
    return real, st


def _text_of(data: bytes) -> tuple[str, str] | str:
    """(the text with plain line ends, the line end the file uses), or why it is not edited."""
    if len(data) > SAVE_MAX:
        return f"The file is over {SAVE_MAX // 1024} KB, too big to edit here."
    if b"\x00" in data:
        return "It is not a text file."
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "It is not plain UTF-8 text, so it is not edited here."
    crlf, bare = text.count("\r\n"), text.count("\n") - text.count("\r\n")
    if "\r" in text.replace("\r\n", ""):
        return "Its line ends are mixed, so it is not edited here."
    if crlf and bare:
        return "Its line ends are mixed, so it is not edited here."
    return (text.replace("\r\n", "\n"), "\r\n" if crlf else "\n")


def open_file(state: dict[str, Any], transcript: Path | None, path: str,
              tree: str = "", home: Path | None = None) -> dict[str, Any]:
    """The whole text of one file for the editor, with the hash the save must send back."""
    where = session_files.place_in(state, transcript, tree, home)
    if isinstance(where, str):
        return {"ok": False, "detail": where}
    folder, home = where.folder, where.home
    got = _resolve(folder, home, path)
    if isinstance(got, str):
        return {"ok": False, "detail": got}
    real, _ = got
    try:
        data = real.read_bytes() if os.lstat(real).st_size <= SAVE_MAX else b"x" * (SAVE_MAX + 1)
    except OSError:
        return {"ok": False, "detail": "That file cannot be read."}
    text = _text_of(data)
    if isinstance(text, str):
        return {"ok": False, "detail": text}
    return {"ok": True, "path": str(real), "name": real.name, "folder": str(folder),
            "text": text[0], "eol": text[1], "hash": hash_of(data), "size": len(data),
            "mode": stat.S_IMODE(os.lstat(real).st_mode)}


def save_file(state: dict[str, Any], transcript: Path | None, path: str, text: str, base: str,
              tree: str = "", who: str = "the operator",
              home: Path | None = None) -> dict[str, Any]:
    """Write `text` over the file when it is still the one the page read (`base` is its hash).
    Never raises for a bad request; says why in words."""
    where = session_files.place_in(state, transcript, tree, home)
    if isinstance(where, str):
        return {"ok": False, "detail": where}
    folder, home = where.folder, where.home
    got = _resolve(folder, home, path)
    if isinstance(got, str):
        return {"ok": False, "detail": got}
    real, st = got
    if not isinstance(text, str) or "\x00" in text or "\r" in text:
        return {"ok": False, "detail": "That is not plain text."}
    try:
        now = real.read_bytes() if st.st_size <= SAVE_MAX else b"x" * (SAVE_MAX + 1)
    except OSError:
        return {"ok": False, "detail": "That file cannot be read."}
    old = _text_of(now)
    if isinstance(old, str):
        return {"ok": False, "detail": old}
    if hash_of(now) != base:
        # changed since the page read it: nothing is written, the newer text is shown beside
        return {"ok": False, "conflict": True, "detail": "The file changed while you were writing. "
                "Nothing was saved; the newer text is beside yours.",
                "text": old[0], "hash": hash_of(now), "eol": old[1]}
    out = text.replace("\n", old[1]).encode("utf-8")
    if len(out) > SAVE_MAX:
        return {"ok": False, "detail": f"The text is over {SAVE_MAX // 1024} KB, too big to save "
                "here."}
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".osiris-save-", dir=str(real.parent))
        with os.fdopen(fd, "wb") as fh:
            fh.write(out)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass                                    # not the owner: the mode is what counts here
        after = os.lstat(real)
        if (after.st_ino, after.st_mtime_ns, after.st_size) != (st.st_ino, st.st_mtime_ns,
                                                                 st.st_size):
            raise _Changed
        os.replace(tmp, real)
        tmp = None
    except _Changed:
        return {"ok": False, "conflict": True, "detail": "The file changed while it was being "
                "saved. Nothing was saved; look at it again."}
    except OSError as e:
        return {"ok": False, "detail": f"It could not be saved ({e.strerror or 'a disk error'}). "
                "The file is as it was."}
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    session = state.get("sessionId") or state.get("id") or "?"
    log.info("file saved: %s, by %s, session %s, %d bytes", real, who, session, len(out))
    return {"ok": True, "hash": hash_of(out), "size": len(out), "path": str(real)}


class _Changed(Exception):
    pass
