"""Global's Now: a row for each agent with the one sentence the server gives for it (node)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_NODE = shutil.which("node")
_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")
NOW = "2026-12-23T12:00:00Z"


def _run(expr: str) -> Any:
    script = (
        f"globalThis.homeText=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/\"/g,'&quot;');"
        f""
        f"const g=require({json.dumps(str(_STATIC / 'globalnow.js'))});"
        f"process.stdout.write(JSON.stringify({expr}))"
    )
    assert _NODE is not None
    return json.loads(
        subprocess.run(
            [_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True
        ).stdout
    )


def _row(
    i: str, name: str, kind: str, before: str, words: str, at: str | None = None
) -> dict[str, Any]:
    return {
        "id": i,
        "name": name,
        "project": "harbor",
        "state": "working",
        "says": {"before": before, "words": words, "at": at, "kind": kind},
    }


def test_the_rows_stand_in_the_order_of_what_they_do_and_say_what_the_server_says() -> None:
    sessions = [
        _row("j1", "Eve", "last", "Last:", "The lamp is mended.", "2026-12-23T10:00:00Z"),
        _row("j2", "Bo", "works", "", "Writing the export"),
        _row(
            "j3", "Ada", "asks", "Asks you:", "Is the lamp bright enough?", "2026-12-23T11:00:00Z"
        ),
        _row("j4", "Cy", "waits", "Waiting:", "For the tests"),
    ]
    got = _run(f"g.gnRows({json.dumps(sessions)}, []).run.map(r => r.name)")
    assert got == ["Ada", "Bo", "Cy", "Eve"]
    html = _run(f"g.gnHtml({json.dumps(sessions)}, [], [], Date.parse('{NOW}'), false)")
    assert (
        "Asks you, 1 h" in html
        and "Is the lamp bright enough?" in html
        and "Writing the export" in html
    )
    assert html.count("gn-row") == 4 and "Last, 2 h" in html


def test_an_agent_whose_question_stands_in_for_you_says_only_that_it_asks() -> None:
    sessions = [
        _row("j3", "Ada", "asks", "Asks you:", "Is the lamp bright enough?", "2026-12-23T11:00:00Z")
    ]
    html = _run(
        f"g.gnHtml({json.dumps(sessions)}, [], [{{session: 'j3'}}], Date.parse('{NOW}'), false)"
    )
    assert "Asks you" in html and "Asks you, 1 h" in html and "bright enough" not in html


def test_agents_nobody_runs_stand_in_a_fold_and_nothing_is_run_by_looking() -> None:
    off = [
        {
            "id": "s1",
            "name": "Gus",
            "project": "orchard",
            "last_worked": NOW,
            "says": {
                "before": "Not running. Left off:",
                "words": "The list is half done.",
                "at": NOW,
                "kind": "off",
            },
        }
    ]
    shut = _run(f"g.gnHtml([], {json.dumps(off)}, [], Date.parse('{NOW}'), false)")
    assert (
        "Not running, 1" in shut
        and "The list is half done" not in shut
        and 'aria-expanded="false"' in shut
    )
    wide = _run(f"g.gnHtml([], {json.dumps(off)}, [], Date.parse('{NOW}'), true)")
    assert "The list is half done" in wide and 'data-ov="seat"' in wide
    assert _run("g.gnHtml([], [], [], 0, false)") == ""


def test_what_an_agent_says_is_shown_and_never_run() -> None:
    bad = "<img src=x onerror=alert(1)>"
    html = _run(f"g.gnHtml([{json.dumps(_row('j1', bad, 'works', '', bad))}], [], [], 0, false)")
    assert "<img" not in html


def test_a_session_that_is_over_and_closed_is_not_a_row() -> None:
    over = [{**_row(f"j{n}", f"Trial {n}", "last", "Last:", "Said ok"), "state": state, "open": up}
            for n, (state, up) in enumerate([("finished", False), ("stopped", False),
                                             ("finished", True)])]
    got = _run(f"g.gnRows({json.dumps([*over, _row('j9', 'Ada', 'works', '', 'Writing')])}, [])"
               ".run.map(r => r.name)")
    assert got == ["Ada", "Trial 2"]        # one that is over but still there stands as idle
