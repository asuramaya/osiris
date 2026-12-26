"""The code editor the console uses is somebody else's, kept as it was published: every file has
the checksum written down when it was taken, nothing was added, and its license stays beside it."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

HERE = Path(__file__).parent.parent / "src/ui/static/vendor/codemirror"


def test_the_editor_is_kept_as_it_was_published() -> None:
    said = dict(
        (name, digest) for digest, name in
        re.findall(r"^([0-9a-f]{64})  \./(.+)$", (HERE / "SOURCE.txt").read_text(), re.M))
    found = {str(p.relative_to(HERE)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in HERE.rglob("*") if p.is_file() and p.name != "SOURCE.txt"}
    assert found == said
    assert "MIT License" in (HERE / "LICENSE").read_text()


def test_the_editor_neither_calls_out_nor_runs_text_as_code() -> None:
    for p in HERE.rglob("*.js"):
        assert not re.search(r"\beval\(|new Function|XMLHttpRequest|\bfetch\(", p.read_text()), p
