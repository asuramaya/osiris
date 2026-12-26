"""The one title of a message (titles.js): its first sentence without who speaks and to whom."""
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


def _titles(cases: list[list[Any]]) -> list[str]:
    assert _NODE is not None
    path = json.dumps(str(_STATIC / "titles.js"))
    script = (f"const {{lineTitle:L}}=require({path});"
              f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(c=>L(c[0],c[1]))))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return list(json.loads(done.stdout))


@needs_node
def test_an_address_at_the_front_is_taken_off_the_title_and_never_a_real_first_word() -> None:
    names = ["Ada", "Bo", "Cy"]
    got = _titles([
        ["Ada: 3cdd7ea0 is joined, the rest follows.", names],
        ["ada -> bo: Please look at the table. Then say.", names],
        ["Ada-ii to Bo: the roof is done and checked. More.", names],
        ["to Cy: the paint is dry. More.", names],
        ["From Ada to Bo. The roof is done and checked.", None],
        ["Ada here. All good now, thanks.", names],
        ["Note: the roof is done and dry.", names],
        ["Ada: ", names],
    ])
    assert got == [
        "3cdd7ea0 is joined, the rest follows.", "Please look at the table.",
        "the roof is done and checked.", "the paint is dry.", "The roof is done and checked.",
        "All good now, thanks.", "Note: the roof is done and dry.", "Ada:"]
