"""Which build of the console a page was loaded with, and which one the server runs now.

After a deploy an open tab keeps running the scripts it loaded. The server knows its build from
memory (worked out once, when it starts), puts it into the page it serves and into GET /global,
and the page compares the two (src/ui/static/stale.js). The build is a short hash of the console's
own files (names, sizes and times of change), so any change to a page or script is a new build, and
it is the same for every process serving the same files.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

TOKEN = "@BUILD@"                 # in index.html's meta tag; nothing is built here
_SKIP = {"vendor"}                 # third-party files do not change with a deploy of ours


def compute_build(ui_dir: Path) -> str:
    """A 12 character hash of the console's files; "unknown" when the folder cannot be read."""
    digest = hashlib.sha256()
    if not ui_dir.is_dir():
        return "unknown"
    try:
        for path in sorted(ui_dir.rglob("*")):
            if not path.is_file() or _SKIP & set(path.relative_to(ui_dir).parts):
                continue
            st = path.stat()
            digest.update(f"{path.relative_to(ui_dir).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n"
                          .encode())
    except OSError:
        return "unknown"
    return digest.hexdigest()[:12]


_ASSET = re.compile(r'((?:src|href)=")(/ui/[^"?#]+\.(?:js|css))(")')


def version_assets(html: str, version: str) -> str:
    """Each script and stylesheet of the page gets `?v=<build>`: a file that changes is a new
    address, so an unchanged one can be kept by the browser for good (no request next visit)."""
    safe = re.sub(r"[^0-9a-z]", "", version)
    return _ASSET.sub(lambda m: f"{m[1]}{m[2]}?v={safe}{m[3]}", html) if safe else html


def render_index(ui_dir: Path, build: str) -> str | None:
    """index.html with the build where its meta tag says @BUILD@, or None when the file cannot
    be read. The build is made safe (letters and digits only) before it goes in."""
    try:
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
    except OSError:
        return None
    return html.replace(TOKEN, re.sub(r"[^0-9a-z]", "", build), 1)
