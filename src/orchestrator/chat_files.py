"""Read one file for the chat: a path an agent wrote in its conversation, opened in the page.

Read only, and safety is the point. A path is shown only if it lies in the session's own project
folder or the agent really wrote it in that session's transcript; the real path (every symlink
followed) is what is checked, so a link cannot lead somewhere the words did not name. Keys,
credentials, environment files, browser profiles, the Osiris vault and seat tokens are never
shown, whatever the transcript says. Nothing is written, run or opened in an editor, and no
file is read whole: text comes a page at a time, images are cut off at a size. HTML and SVG
are never run: HTML is text, SVG is an image served under a policy that allows nothing.

The answer: {kind, ...}. `kind` is one of image, text, folder, missing, not_shown.
  image:     name, size, mime, image_url (the same route with raw=1)
  text:      name, size, text, page, pages, page_bytes, first_line (number of the first
             line on the page, None for a file too big to count), line (given with file:line)
  folder:    name, entries [{name, kind, size}], hidden (count left out), more
  missing:   name
  not_shown: name, why (plain words)
"""
from __future__ import annotations

import fnmatch
import functools
import os
import re
import stat
from pathlib import Path
from typing import Any

PAGE_BYTES = 64 * 1024
IMAGE_MAX = 8 * 1024 * 1024
LINE_SCAN_MAX = 4 * 1024 * 1024
FOLDER_MAX = 5000
PATH_MAX = 4096
SCAN_MAX = 256 * 1024 * 1024
SCAN_CHUNK = 1024 * 1024

_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
                ".ico": "image/x-icon", ".avif": "image/avif", ".svg": "image/svg+xml"}
_MAGIC = {"image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",),
          "image/gif": (b"GIF87a", b"GIF89a"), "image/bmp": (b"BM",),
          "image/x-icon": (b"\x00\x00\x01\x00",), "image/webp": (b"RIFF",),
          "image/avif": (b"\x00\x00\x00",)}
SVG_POLICY = "default-src 'none'; style-src 'unsafe-inline'; sandbox"

# names, wherever they are: patterns on the file or folder name (lower case)
_NAMES = (".env", ".env.*", "*.env", ".netrc", ".npmrc", ".pypirc", ".pgpass", ".git-credentials",
          "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.pem", "*.key", "*.p12", "*.pfx",
          "*.kdbx", "*.keystore", "*.jks", "*.gpg", "*.asc", ".htpasswd", "*secret*", "*token*",
          "*credential*", "*password*", "*passwd*", "*apikey*", "*api_key*", "*api-key*",
          "authorized_keys", "known_hosts", "shadow", "gshadow", "sudoers", "wallet*",
          "login data", "cookies", "cookies.sqlite", "key3.db", "key4.db", "logins.json")
# folders under the home folder, and what they are called to the person reading
_HOME_FOLDERS = {
    ".ssh": "keys", ".gnupg": "keys", ".aws": "cloud credentials", ".kube": "cluster credentials",
    ".azure": "cloud credentials", ".config/gcloud": "cloud credentials",
    ".docker": "registry credentials", ".osiris": "the Osiris vault and seat tokens",
    ".mozilla": "a browser profile", ".config/google-chrome": "a browser profile",
    ".config/chromium": "a browser profile", ".config/microsoft-edge": "a browser profile",
    ".config/bravesoftware": "a browser profile", ".config/vivaldi": "a browser profile",
    "snap/firefox": "a browser profile", "snap/chromium": "a browser profile",
    ".var/app": "an app's private data", ".password-store": "a password store",
    ".local/share/keyrings": "keys", ".config/1password": "a password store",
    ".config/gh": "a login", ".config/git": "a login", ".local/share/claude": "a login",
}
_ROOT_FOLDERS = {"/etc/ssl/private": "keys", "/etc/shadow": "passwords", "/proc": "the system",
                 "/sys": "the system", "/dev": "a device", "/root": "another account"}
_CLAUDE_OK = ("jobs/*/tmp",)               # what an agent leaves for the person: its own scratch


def _words(why: str) -> dict[str, Any]:
    return {"kind": "not_shown", "why": why}


def _under(path: Path, base: Path) -> bool:
    return path == base or base in path.parents


@functools.lru_cache(maxsize=8192)
def _secret_name(low: str) -> bool:
    """Does this file or folder name (lower case) say that it holds a secret? One page of a
    conversation asks for the same few hundred names thousands of times."""
    return any(fnmatch.fnmatchcase(low, pat) for pat in _NAMES)


def forbidden(real: Path, home: Path, root: Path | None = None) -> str | None:
    """Why this real path is never shown, in plain words; None when nothing forbids it. The
    project's own folder name is not judged, only what is inside it."""
    s = str(real)
    for top, what in _ROOT_FOLDERS.items():
        if s == top or s.startswith(top + "/"):
            return f"It is {what}."
    try:
        rel = real.relative_to(home)
    except ValueError:
        rel = None
    if rel is not None:
        low = rel.as_posix().lower()
        for folder, what in _HOME_FOLDERS.items():
            if low == folder or low.startswith(folder + "/"):
                return f"It is in a folder of {what}."
        if low == ".claude" or low.startswith(".claude/"):
            inside = low[len(".claude/"):]
            if not any(fnmatch.fnmatch(inside, pat + "/*") for pat in _CLAUDE_OK):
                return "It is in the folder Claude Code keeps its sign-in and settings in."
    judged = real.relative_to(root).parts if root is not None and _under(
        real, root) else real.parts
    for part in judged:
        if _secret_name(part.lower()):
            return "Its name says it holds a key, a password or other secrets."
    return None


def split_line(text: str) -> tuple[str, int | None]:
    """`file:12`, `file:12:3` and `file#L12` into the path and the line."""
    m = re.match(r"^(.*?)(?::(\d{1,7})(?::\d{1,7})?|#L(\d{1,7})(?:-L?\d+)?)$", text)
    if m and m.group(1):
        return m.group(1), int(m.group(2) or m.group(3))
    return text, None


def candidates(text: str, cwd: Path | None, home: Path) -> list[tuple[str, Path]]:
    """(the path as written without its line, where it points) for each way to read it."""
    out: list[tuple[str, Path]] = []
    for written in dict.fromkeys([text, split_line(text)[0]]):
        if written.startswith("file://"):
            written = written[len("file://"):]
        if written == "~" or written.startswith("~/"):
            base = home / written[2:]
        elif written.startswith("/"):
            base = Path(written)
        elif cwd is not None:
            base = cwd / written
        else:
            continue
        out.append((written, Path(os.path.normpath(base))))
    return out


_PATH_CHARS = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-/~")


def _stands_whole(data: bytes, at: int, size: int, final: bool) -> bool | None:
    """Whether the match at `at` is a whole name: nothing that belongs to a path stands right
    before or after it. None when the next character is not read yet."""
    if at > 0 and (data[at - 1] in _PATH_CHARS or (data[at - 1] == 0x2E and at > 1
                                                    and data[at - 2] in _PATH_CHARS)):
        return False
    end = at + size
    if end >= len(data):
        return True if final else None
    nxt = data[end]
    if nxt in _PATH_CHARS:
        return False
    if nxt == 0x2E:                                   # a dot ends a sentence unless a name goes on
        if end + 1 >= len(data):
            return True if final else None
        return data[end + 1] not in _PATH_CHARS
    return True


def occurs(transcript: Path | None, needles: list[str]) -> set[str]:
    """Which of `needles` the transcript names, each standing whole (`/a/b` is not found inside
    `/a/b2` or `/x/a/b`), read in chunks, never whole."""
    found: set[str] = set()
    if transcript is None or not needles:
        return found
    raw = {n: n.encode() for n in needles if n}
    keep = max((len(b) for b in raw.values()), default=0) + 2
    tail = b""
    read = 0
    try:
        with transcript.open("rb") as fh:
            block = fh.read(SCAN_CHUNK)
            while block and read < SCAN_MAX and len(found) < len(raw):
                read += len(block)
                nxt = fh.read(SCAN_CHUNK)
                final = not nxt
                data = tail + block
                for n, b in raw.items():
                    if n in found:
                        continue
                    at = data.find(b)
                    while at >= 0:
                        if _stands_whole(data, at, len(b), final) or (
                                at == 0 and not tail and _stands_whole(b" " + data, 1, len(b),
                                                                       final)):
                            found.add(n)
                            break
                        at = data.find(b, at + 1)
                tail = data[-keep:]
                block = nxt
    except OSError:
        return found
    return found


def _line_page(fd: int, size: int, line: int) -> int:
    """The page that holds `line`, counting newlines in a bounded read; 0 if too big to count."""
    if size > LINE_SCAN_MAX:
        return 0
    seen, pos = 1, 0
    os.lseek(fd, 0, os.SEEK_SET)
    while pos < size:
        block = os.read(fd, min(SCAN_CHUNK, size - pos))
        if not block:
            break
        count = block.count(b"\n")
        if seen + count >= line:
            at = -1
            for _ in range(line - seen):
                at = block.index(b"\n", at + 1)
            return (pos + at + 1) // PAGE_BYTES
        seen += count
        pos += len(block)
    return 0


def _first_line(fd: int, size: int, page: int) -> int | None:
    """The number of the first line shown on `page` (1 on the first page), or None when the file
    is too big to count the lines before it. A page that starts in the middle of a line begins
    with the rest of that line, and that line's number is the one given."""
    if page == 0:
        return 1
    start = page * PAGE_BYTES
    if size > LINE_SCAN_MAX:
        return None
    os.lseek(fd, 0, os.SEEK_SET)
    seen, left = 0, start
    while left > 0:
        block = os.read(fd, min(SCAN_CHUNK, left))
        if not block:
            break
        seen += block.count(b"\n")
        left -= len(block)
    return seen + 1


def _kind_of_image(name: str, head: bytes) -> str | None:
    mime = _IMAGE_TYPES.get(Path(name).suffix.lower())
    if mime is None:
        return None
    if mime == "image/svg+xml":
        return mime if b"<svg" in head.lower() else None
    if mime == "image/webp":
        return mime if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else None
    if mime == "image/avif":
        return mime if head[4:8] == b"ftyp" else None
    return mime if any(head.startswith(m) for m in _MAGIC.get(mime, ())) else None


def _sent_here(path: Path, root: Path | None) -> bool:
    """A file the person sent this very session from its message box: directly inside the
    session's own pasted folder, with a name only the console makes (pasted.py). An agent whose
    folder is its office lives inside `.osiris`, and what was sent to it is still shown."""
    from src.orchestrator import pasted

    return root is not None and path.parent == root / pasted.FOLDER and bool(
        pasted.NAME.match(path.name))


def _open_regular(real: Path) -> tuple[int, os.stat_result] | dict[str, Any]:
    """An open descriptor on a regular file, or the words for why not. A pipe or a device is
    never opened for reading (it could block or run on forever)."""
    try:
        before = os.stat(real)
    except FileNotFoundError:
        return {"kind": "missing"}
    except OSError:
        return _words("It cannot be read.")
    if stat.S_ISDIR(before.st_mode):
        return {"kind": "folder"}
    if not stat.S_ISREG(before.st_mode):
        return _words("It is not an ordinary file (a pipe, a device or a socket).")
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return _words("It cannot be read.")
    after = os.fstat(fd)
    if not stat.S_ISREG(after.st_mode):
        os.close(fd)
        return _words("It is not an ordinary file.")
    return fd, after


def _folder(real: Path, home: Path) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    hidden = 0
    try:
        names = sorted(os.listdir(real), key=str.lower)
    except OSError:
        return _words("The folder cannot be read.")
    for n in names:
        child = real / n
        try:
            target = Path(os.path.realpath(child))
        except OSError:
            hidden += 1
            continue
        if forbidden(target, home, home) is not None:
            hidden += 1
            continue
        if len(entries) >= FOLDER_MAX:
            break
        try:
            st = os.stat(target)
        except OSError:
            entries.append({"name": n, "kind": "broken", "size": None})
            continue
        entries.append({"name": n, "kind": "folder" if stat.S_ISDIR(st.st_mode) else
                        "file" if stat.S_ISREG(st.st_mode) else "other",
                        "size": st.st_size if stat.S_ISREG(st.st_mode) else None})
    return {"kind": "folder", "entries": entries, "hidden": hidden,
            "more": len(names) - hidden > len(entries)}


def read_file(text: str, *, cwd: Path | None, transcript: Path | None, page: int | None = None,
              home: Path | None = None) -> dict[str, Any]:
    """Resolve what the agent wrote and say what is there. Never raises for a bad path."""
    home = Path(os.path.realpath(home or Path.home()))
    text = (text or "").strip()
    if not text or "\x00" in text or "\n" in text or len(text) > PATH_MAX:
        return {"kind": "not_shown", "name": "", "why": "That is not a path."}
    roots = candidates(text, cwd, home)
    if not roots:
        return {"kind": "not_shown", "name": text,
                "why": "A path without a folder cannot be placed: this session has none."}
    line = split_line(text)[1]
    root = Path(os.path.realpath(cwd)) if cwd is not None else None
    reals = [(w, norm, Path(os.path.realpath(norm))) for w, norm in roots]
    seen = occurs(transcript, [w for w, _, _ in reals] + [str(r) for _, _, r in reals])
    refusal = "It is not in this session's project folder, and the conversation never names it."
    for written, norm, real in reals:
        if _sent_here(real, root):
            continue
        why = forbidden(real, home, root) or forbidden(norm, home, root)
        if why is not None:
            return {"kind": "not_shown", "name": written, "why": why}
    for written, norm, real in reals:
        inside = root is not None and _under(real, root)
        named = str(real) in seen or (written in seen and real == norm)
        if not (inside or named) or not os.path.lexists(real):
            continue
        opened = _open_regular(real)
        name = real.name or str(real)
        if isinstance(opened, dict):
            if opened["kind"] == "folder":
                return {**_folder(real, home), "name": name, "path": str(real)}
            return {**opened, "name": name, **({"path": str(real)} if opened["kind"] != "missing"
                                                else {})}
        fd, st = opened
        try:
            head = os.read(fd, 4096)
            mime = _kind_of_image(real.name, head)
            if mime is not None:
                if st.st_size > IMAGE_MAX:
                    return {**_words(f"The picture is too big to show here "
                                     f"({st.st_size // (1024 * 1024)} MB)."), "name": name}
                return {"kind": "image", "name": name, "path": str(real), "size": st.st_size,
                        "mime": mime}
            if head.startswith(b"%PDF-") and real.suffix.lower() == ".pdf":
                return {"kind": "pdf", "name": name, "path": str(real), "size": st.st_size}
            if b"\x00" in head:
                return {**_words("It is not a text file."), "name": name, "size": st.st_size}
            pages = max(1, -(-st.st_size // PAGE_BYTES))
            want = page if page is not None else (_line_page(fd, st.st_size, line) if line else 0)
            want = max(0, min(int(want), pages - 1))
            first = _first_line(fd, st.st_size, want)
            os.lseek(fd, want * PAGE_BYTES, os.SEEK_SET)
            chunk = os.read(fd, PAGE_BYTES)
        finally:
            os.close(fd)
        return {"kind": "text", "name": name, "path": str(real), "size": st.st_size,
                "text": chunk.decode("utf-8", errors="replace"), "page": want, "pages": pages,
                "page_bytes": PAGE_BYTES, "first_line": first,
                **({"line": line} if line else {})}
    # nothing that exists or is named: a path that really is not there says so only when the
    # words themselves were allowed (the conversation named them, or they point into the folder)
    for written, norm, real in reals:
        if (root is not None and _under(norm, root)) or written in seen or str(norm) in seen:
            if not os.path.lexists(real):
                return {"kind": "missing", "name": Path(written).name or written}
    return {"kind": "not_shown", "name": roots[0][0], "why": refusal}


def read_image_bytes(text: str, *, cwd: Path | None, transcript: Path | None,
                     home: Path | None = None) -> tuple[bytes, str] | None:
    """The bytes and type of an image the same rules allow, or None. Used for `raw=1`."""
    got = read_file(text, cwd=cwd, transcript=transcript, home=home)
    if got.get("kind") != "image":
        return None
    try:
        fd = os.open(got["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = b""
        while len(data) <= IMAGE_MAX:
            block = os.read(fd, SCAN_CHUNK)
            if not block:
                break
            data += block
    finally:
        os.close(fd)
    if len(data) > IMAGE_MAX:
        return None
    return data, str(got["mime"])


def read_pdf_bytes(text: str, *, cwd: Path | None, transcript: Path | None,
                   home: Path | None = None) -> bytes | None:
    """The bytes of a PDF the same rules allow, or None. Used for `download=1`: it is only ever
    handed over as a download, never opened by this page."""
    got = read_file(text, cwd=cwd, transcript=transcript, home=home)
    if got.get("kind") != "pdf":
        return None
    try:
        fd = os.open(got["path"], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = b""
        while len(data) <= IMAGE_MAX:
            block = os.read(fd, SCAN_CHUNK)
            if not block:
                break
            data += block
    finally:
        os.close(fd)
    return None if len(data) > IMAGE_MAX else data
