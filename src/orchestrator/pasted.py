"""Pictures and documents the operator pastes into a conversation's message box.

A picture reaches a running session as a file in its own folder and the file's path in the message
(the daemon's reply takes text only). Everything here is about doing that safely:

- the folder is `.osiris-pasted` directly inside the session's folder, made by this module, mode
  0700, with a `.gitignore` of its own (`*`) so a picture never reaches a commit; it refuses to be a
  link or anything but a folder;
- a name is made here (`p-` for a picture or `d-` for a document, 24 random hex digits, then an
  extension the content calls for), never taken from the page; a file is created exclusively,
  never through a link;
- a picture is png, jpeg, gif or webp, judged by its first bytes; a document is a PDF or a plain
  text file (text, Markdown, CSV, JSON, source code), judged by its content too: never a web page or
  an SVG, whatever its name says, and never anything that is not text. 8 MB each, 40 in a folder.
  A name is only a hint for the extension of a text file; what a file is comes from what is in it;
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
from typing import Any

from src.orchestrator.conversation import IMAGE_MAX, _image_mime

FOLDER = ".osiris-pasted"
# extensions kept for a text document, from its name when the content is text; anything else is .txt
TEXT_EXT = frozenset((
    "txt md markdown csv tsv json jsonl yaml yml toml ini cfg conf log diff patch py js mjs cjs "
    "ts tsx jsx css scss sh bash zsh sql rs go java kt c h cpp hpp cc cs rb php swift lua r pl ex "
    "exs hs scala dart "
    "vue svelte tf proto graphql gradle cmake makefile dockerfile").split())
# names that are web pages or drawings: never taken, whatever is inside
MARKUP_EXT = frozenset("html htm xhtml svg svgz xml xsl xslt mht mhtml".split())
NAME = re.compile(
    r"^[pd]-[0-9a-f]{24}\.(?:png|jpg|gif|webp|pdf|" + "|".join(sorted(TEXT_EXT)) + r")$")
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
MAX_PER_FOLDER = 40
MAX_PER_MESSAGE = 10
KEEP_DAYS = 14
GITIGNORE = b"*\n"
NAMES = ".names"    # in the folder: a line for each file, the name it was sent with
NAME_MAX = 200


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


_MARKUP_START = re.compile(
    rb"^(?:<!doctype\s+html|<html|<head|<body|<svg|<\?xml|<script|<iframe|<object|<embed)",
    re.I)


def _is_text(blob: bytes) -> bool:
    """Plain text: no zero byte and valid UTF-8 (a byte order mark is fine)."""
    if b"\x00" in blob:
        return False
    try:
        blob.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def classify(blob: bytes, name: str = "") -> tuple[str, str]:
    """(`image` or `document`, extension) from what is IN the file; the name is a hint for the
    extension of a text file and for refusing a web page, never what decides. Raises Refused."""
    if len(blob) > IMAGE_MAX:
        raise Refused("it is over 8 MB.")
    mime = _image_mime(blob[:16])
    if mime is not None:
        return "image", EXT[mime]
    suffix = Path(name.replace("\\", "/")).suffix.lower().lstrip(".")
    if suffix in MARKUP_EXT:
        raise Refused("Web pages and SVG drawings are not sent: they can run code. "
                      "Send the text as a .txt file if it is the words you mean.")
    if blob[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
        return "document", "pdf"
    if not blob.strip():
        raise Refused("it is empty.")
    if not _is_text(blob):
        raise Refused("Only pictures (png, jpeg, gif, webp), PDF and plain text files "
                      "(text, Markdown, CSV, JSON, source code) can be sent.")
    if _MARKUP_START.match(blob.lstrip(b"\xef\xbb\xbf \t\r\n")[:64]):
        raise Refused("it holds a web page or a drawing, which can run code, "
                      "whatever its name says.")
    return "document", suffix if suffix in TEXT_EXT else "txt"


_KEY_NAME = re.compile(
    r"^(?:id_(?:rsa|dsa|ecdsa|ed25519)|\.netrc|\.pgpass|\.?env(?:\..+)?"
    r"|(?:credentials?|secrets?|token|api[_-]?key)(?:\..+)?"
    r"|.+\.(?:pem|key|p12|pfx|ppk|kdbx|keystore|jks))$", re.I)
_KEY_TEXT = (
    re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"),
    re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(rb"\b(?:ghp|gho|ghs|ghu|github_pat)_[0-9A-Za-z_]{30,}"),
    re.compile(rb"\bxox[abprs]-[0-9A-Za-z-]{20,}"),
    re.compile(rb"\bsk-[A-Za-z0-9_-]{32,}"),
    re.compile(rb"(?im)^\s*(?:export\s+)?[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_?KEY|PRIVATE_?KEY)"
               rb"[A-Z0-9_]*\s*=\s*[^\s#]{8,}"),
)


def key_reason(blob: bytes, name: str = "") -> str:
    """In a few words why this file looks like it holds a key, or ''. Only a way to ask first."""
    base = Path(name.replace("\\", "/")).name
    if base and _KEY_NAME.search(base):
        return "its name says so"
    if any(rx.search(blob) for rx in _KEY_TEXT):
        return "something inside it is shaped like one"
    return ""


def check(blob: bytes, name: str, want: str) -> None:
    """Refuse one file in words unless its content is what the page took it for."""
    if want == "image" and (len(blob) > IMAGE_MAX or _image_mime(blob[:16]) is None):
        raise Refused("it is over 8 MB." if len(blob) > IMAGE_MAX
                      else "only png, jpeg, gif and webp pictures can be sent as pictures.")
    kind, _ext = classify(blob, name)
    if kind != want:
        raise Refused("It holds " + ("a picture" if kind == "image" else "text or a PDF")
                      + f", not {'a picture' if want == 'image' else 'a document'}, "
                      "whatever its name says: take it out and add it again.")


def save(cwd: str | Path, blobs: list[bytes], names: list[str] | None = None,
         kinds: list[str] | None = None) -> list[Path]:
    """Write each file (a picture or a document) into the folder; all or none. `kinds` is what the
    page took each for ("image" or "document", all pictures when not given): the content has to
    agree. Raises Refused with the reason."""
    if not blobs:
        raise Refused("There is nothing to send here.")
    if len(blobs) > MAX_PER_MESSAGE:
        raise Refused(f"At most {MAX_PER_MESSAGE} files go in one message.")
    names = names or [""] * len(blobs)
    kinds = kinds or ["image"] * len(blobs)
    if len(names) != len(blobs) or len(kinds) != len(blobs):
        raise Refused("The files could not be read.")
    made_for: list[tuple[str, str]] = []
    for blob, name, want in zip(blobs, names, kinds, strict=True):
        check(blob, name, want)
        made_for.append(classify(blob, name))
    folder = folder_of(cwd)
    sweep(cwd)
    if count(folder) + len(blobs) > MAX_PER_FOLDER:
        raise Refused(f"This session already has {count(folder)} pasted files; "
                      f"the most is {MAX_PER_FOLDER}. They are cleared after {KEEP_DAYS} days.")
    made: list[Path] = []
    try:
        for blob, name, (kind, ext) in zip(blobs, names, made_for, strict=True):
            path = folder / f"{'p' if kind == 'image' else 'd'}-{secrets.token_hex(12)}.{ext}"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            made.append(path)
            with os.fdopen(fd, "wb") as fh:
                fh.write(blob)
            given = _clean_name(name)
            if given and kind == "document":
                _note_name(path, given)
    except OSError:
        remove(made)
        raise Refused("A file could not be written.") from None
    return made


def _clean_name(name: str) -> str:
    """The name a file was sent with: the last part only, without control letters."""
    last = name.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in last if c.isprintable()).strip()[:NAME_MAX]


def _note_name(path: Path, given: str) -> None:
    """Keep the name beside the file. A name is only for the page's looks: where it cannot be
    written (a link, a full disk) the file is still sent, without one."""
    try:
        fd = os.open(path.parent / NAMES, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                     0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(f"{path.name}\t{given}\n".encode())
    except OSError:
        pass


def name_of(path: str | Path) -> str | None:
    """The name a pasted file was sent with, or None (not ours, no name kept, or not readable)."""
    p = Path(path)
    if not NAME.match(p.name) or p.parent.name != FOLDER:
        return None
    try:
        fd = os.open(p.parent / NAMES, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, 1 << 20)
    except OSError:
        return None
    finally:
        os.close(fd)
    found = None
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        key, _, given = line.partition("\t")
        if key == p.name:
            found = given
    return _clean_name(found or "") or None


_SENT = re.compile(r"^- \{document \d+\}: (/.+)$", re.M)


def with_names(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items of a conversation, where a message of the operator that has documents says what
    they were called: `names`, {path: name}. Only for our own files whose name was kept."""
    out = []
    for it in items:
        _, head, tail = (str(it.get("text") or "") if it.get("who") == "you" else "").rpartition(
            "Documents the operator attached:\n")
        paths = _SENT.findall(tail)[:MAX_PER_MESSAGE] if head else []
        names = {p: given for p in paths if (given := name_of(p))}
        out.append(it | {"names": names} if names else it)
    return out


def _forget_names(folder: Path) -> None:
    """Drop the names of files that are gone, so the list never outgrows the folder. The list is
    read without following a link and written as a new file put in its place, so a link there is
    left alone and whatever it points at is never touched; anything that is not a plain file is
    not touched at all."""
    path = folder / NAMES
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        raw = os.read(fd, 1 << 20)
    except OSError:
        return
    finally:
        os.close(fd)
    kept = [ln for ln in raw.decode("utf-8", errors="replace").split("\n")
            if ln and os.path.lexists(folder / ln.partition("\t")[0])]
    tmp = folder / f".names-{secrets.token_hex(6)}"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(out, "wb") as fh:
            fh.write("".join(f"{ln}\n" for ln in kept).encode())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def remove(paths: list[Path]) -> None:
    """Take back what save() wrote (a send that failed): our own names only, never a link."""
    for p in paths:
        try:
            st = os.lstat(p)
            if NAME.match(p.name) and p.parent.name == FOLDER and stat.S_ISREG(st.st_mode):
                os.unlink(p)
                _forget_names(p.parent)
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
    if gone:
        _forget_names(folder)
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
