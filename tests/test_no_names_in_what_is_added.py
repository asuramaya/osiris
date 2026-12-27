"""What is added since the last published state names no real agent, project or agent id.

The names come from the running system, written outside the repository by
scripts/names_not_public.py (default ~/.osiris/names-not-public.txt, or the file named in
OSIRIS_NAMES_FILE). Where that file does not exist (GitHub, a fresh clone) nothing is checked and
the test skips; this file itself holds no name. The comparison is the working tree against
origin/main, so only what is new is judged."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_FILE = Path(os.environ.get("OSIRIS_NAMES_FILE")
             or Path.home() / ".osiris" / "names-not-public.txt")


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                              timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout


def _added(base: str) -> list[tuple[str, int, str]]:
    diff = _git("diff", "-U0", "--no-color", base, "--", ":!docs/images") or ""
    out: list[tuple[str, int, str]] = []
    path, line = "", 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else ""
        elif m := re.match(r"@@ -\S+ \+(\d+)", raw):
            line = int(m.group(1))
        elif raw.startswith("+") and not raw.startswith("+++") and path:
            out.append((path, line, raw[1:]))
            line += 1
    return out


def test_nothing_added_names_a_real_agent_project_or_id() -> None:
    if not _FILE.is_file():
        pytest.skip("no list of names on this computer (GitHub, a fresh clone)")
    if _git("rev-parse", "--verify", "origin/main") is None:
        pytest.skip("no origin/main to compare with")
    words = {e.strip().lower() for e in _FILE.read_text().splitlines() if e.strip()}
    ignore = Path(str(_FILE) + ".ignore")      # names that are also ordinary words
    if ignore.is_file():
        words -= {e.strip().lower() for e in ignore.read_text().splitlines()}
    hits = []
    for path, line, text in _added("origin/main"):
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", text):
            if token.lower() in words:
                hits.append(f"{path}:{line}")
                break
    assert not hits, "a real name or id is added at: " + ", ".join(hits[:30])
