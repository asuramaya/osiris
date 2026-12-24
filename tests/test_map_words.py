"""The words on the map's big-hub captions are plain, and never an internal name."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def caption(kind: str, who: str, n: int) -> str | None:
    assert _NODE is not None
    url = json.dumps("file://" + str(_STATIC / "spacewords.js"))
    script = (f"import {{ hubCaption }} from {url};"
              f"process.stdout.write(JSON.stringify(hubCaption({json.dumps(kind)},"
              f"{json.dumps(who)},{n})))")
    done = subprocess.run([_NODE, "--input-type=module", "-e", script], capture_output=True,
                          text=True, timeout=30, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


def test_plain_words_for_each_kind_of_hub() -> None:
    assert caption("acts_for", "analyst:operator", 30325) == "30,325 agents worked for you"
    assert caption("acts_for", "operator", 5) == "5 agents worked for you"
    assert caption("authored_by", "asuramaya", 11231) == "11,231 commits by asuramaya"
    assert caption("acts_for", "Ada Lovelace", 2) == "2 agents worked for Ada Lovelace"


def test_an_internal_name_or_nothing_to_say_leaves_the_caption_out() -> None:
    assert caption("authored_by", "agent:cafe99aa-iii", 4) is None
    assert caption("acts_for", "seat:34f4e5fa", 4) is None
    assert caption("authored_by", "", 4) is None
    assert caption("something_else", "asuramaya", 4) is None


def test_the_old_internal_words_are_gone_and_the_period_bar_is_avoided() -> None:
    src = (_STATIC / "space.js").read_text()
    assert " act for " not in src and "${who} wrote" not in src
    assert "hubCaption(t, who, lm.count)" in src
    assert "never under the period bar" in src and "periodBar.getBoundingClientRect" not in src
    assert "bar.getBoundingClientRect()" in src
