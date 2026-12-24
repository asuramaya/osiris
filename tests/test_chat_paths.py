# ruff: noqa: E501
"""Paths an agent names are links, pictures on this machine open large, and nothing else is linked."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _run(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_only_what_plainly_is_a_path_is_linked_with_its_line() -> None:
    got = _run("""
      const L=(h)=>c.talkLinkPaths(h);
      return {yes:L('<p>See src/ui/static/details.js:42 and /home/me/x.py, <code>tests/test_a.py</code> (docs/a.md). ~/notes/b.txt</p>'),
        no:L('<p>GET /needs/later, 3/4, and/or, client/server, <a href="u">src/a.js</a>, https://x.org/a/b.js</p>'),
        pre:L('<pre><code>src/a.js here</code></pre>')};""")
    assert got["yes"].count('class="talk-path"') == 5 and 'data-line="42"' in got["yes"] and ">src/ui/static/details.js:42<" in got["yes"]
    assert 'data-talk-path="~/notes/b.txt"' in got["yes"] and 'data-talk-path="docs/a.md"' in got["yes"]
    assert 'class="talk-path"' not in got["no"].replace('href="u"', "") and "talk-path" not in got["pre"]


@needs_node
def test_a_local_picture_name_is_found_and_a_web_one_is_not() -> None:
    got = _run("""return {a:c.talkLocalPath('/tmp/shot.png'), b:c.talkLocalPath('out/a.png:3'), web:c.talkLocalPath('https://x.org/a.png'), proto:c.talkLocalPath('data:image/png;base64,xx')};""")
    assert got["a"]["path"] == "/tmp/shot.png" and got["b"] == {"path": "out/a.png", "line": 3} and got["web"] is None and got["proto"] is None


def test_the_chat_opens_pictures_large_and_closes_them_with_escape_and_files_in_the_details() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("data-talk-img", "role', 'dialog'", "talkLightboxClose()", "e.key === 'Escape' && talkLightboxClose()", "detOpenFile(pth.dataset.talkPath", "loading=\"lazy\"", "/file?raw=1&path="):
        assert part in talk, part
    assert "max-height: 240px" in (_STATIC / "osiris.css").read_text()
    det = (_STATIC / "details.js").read_text()
    assert "/file?path=" in det and "Copy path" in det and "Open in the editor" not in det
