"""Which build of the console a page was loaded with, and which one the server runs now.

After a deploy an open tab keeps running the scripts it loaded. The server knows its build from
memory (worked out once, when it starts), puts it into the page it serves and into GET /global,
and the page compares the two (src/ui/static/stale.js). The build is a short hash of the console's
own files (names, sizes and times of change), so any change to a page or script is a new build, and
it is the same for every process serving the same files.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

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


JOINED = "/ui/joined.js"
_LINE = r'\S\w+ src="/ui/([\w-]+\.js)">\S{2}\w+>\n'     # a script of the page, alone on its line
# scripts one directly after another; the few in the page's head are asked for before the rest on
# purpose and stay as they are
_RUN = re.compile(rf"^(?:{_LINE}){{5,}}", re.M)


class Joined(NamedTuple):
    """The page with one script where it named many, and that script, plain and compressed."""

    html: str
    files: tuple[str, ...]
    script: bytes
    packed: bytes


def join_scripts(ui_dir: Path, html: str) -> Joined | None:
    """One file for the page's own scripts: a browser asks for six at a time, so some forty of
    them stood in a queue at every first visit. The files inside stay scripts of their own, run
    one after another in the page's order: what one of them declares, a name that is not there yet
    and a mistake in one of them mean what they meant before, and an error names the file and the
    line. None when a file cannot be read: the page then asks for each, as it is written."""
    run = _RUN.search(html)
    if run is None:
        return None
    names = tuple(re.findall(_LINE, run[0]))
    try:
        texts = [(ui_dir / n).read_text(encoding="utf-8") for n in names]
    except (OSError, UnicodeDecodeError):
        return None
    inside = json.dumps([[n, f"{t}\n//# sourceURL=/ui/{n}"]
                         for n, t in zip(names, texts, strict=True)], ensure_ascii=False)
    script = ("for (const [, text] of " + inside + ") { const s = document.createElement('script');"
              " s.textContent = text; document.head.append(s); s.remove(); }\n").encode()
    line = run[0].splitlines(keepends=True)[0].replace(f"/ui/{names[0]}", JOINED)
    return Joined(html[:run.start()] + line + html[run.end():], names, script,
                  gzip.compress(script, 9, mtime=0))


def render_index(ui_dir: Path, build: str) -> str | None:
    """index.html with the build where its meta tag says @BUILD@, or None when the file cannot
    be read. The build is made safe (letters and digits only) before it goes in."""
    try:
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
    except OSError:
        return None
    return html.replace(TOKEN, re.sub(r"[^0-9a-z]", "", build), 1)
