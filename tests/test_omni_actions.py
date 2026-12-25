# ruff: noqa: E501
"""Ctrl+K does things (src/ui/static/omniacts.js): which words ask for which action, that every action is
the button's own call, and that the finding stays first. The page itself is tried by looking at it."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")
_DATA = {"startable": [{"id": "s1", "name": "Wren", "project": "alpha"}, {"id": "s2", "name": "Pike", "project": "beta"}],
         "sessions": [{"id": "j1", "name": "Moss", "state": "working"}, {"id": "j2", "name": "Pike", "state": "finished"}, {"id": "j3", "name": "Old", "state": "stopped"}]}


def _acts(q: str, data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    assert _NODE is not None
    script = (f"const o=require({json.dumps(str(_STATIC / 'omniacts.js'))});"
              f"process.stdout.write(JSON.stringify(o.omniActionsFor({json.dumps(q)}, {json.dumps(data or _DATA)})))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_launch_names_only_agents_that_are_not_running() -> None:
    assert [a["label"] for a in _acts("launch")] == ["Launch Wren", "Launch Pike"]
    assert [a["label"] for a in _acts("launch wr")] == ["Launch Wren"]
    assert _acts("launch mo") == []  # Moss is running; there is nothing to launch


@needs_node
def test_stop_names_only_running_agents_and_says_it_asks() -> None:
    got = _acts("stop")
    assert [(a["label"], a["hint"]) for a in got] == [("Stop Moss", "Asks first")]
    assert _acts("stop pike") == []


@needs_node
def test_the_other_words() -> None:
    assert [a["label"] for a in _acts("new proj")] == ["New project"]
    assert [a["label"] for a in _acts("open settings: back")] == ["Open settings: backups"]
    assert [a["label"] for a in _acts("fold every")] == ["Fold every project"]
    assert _acts("an ordinary word") == [] and _acts("la") == []


def test_every_action_is_the_buttons_own_call_and_the_finding_stays_first() -> None:
    js = (_STATIC / "omniacts.js").read_text()
    for call in ("crewStart(", "crewSure(", "newFormOpen('project')", "openSettings(", "listClick("):
        assert call in js, call
    for dialog in ("confirm(", "prompt(", "alert("):
        assert dialog not in js.replace("omniStopAsk", "")
    console = (_STATIC / "console.js").read_text()
    assert console.index("talkFindRows(omniTalkRepaint)") < console.index("acts.filter(i => !i.first)")
    page = (_STATIC / "index.html").read_text()
    assert page.count('<script src="/ui/omniacts.js">') == 1 and page.index("/ui/search.js") < page.index("/ui/omniacts.js")


_NEAR = {"startable": [{"id": "s1", "name": "Ada"}, {"id": "s2", "name": "Adam"}],
         "sessions": [{"id": "j1", "name": "Ada", "state": "finished"}, {"id": "j2", "name": "Adam", "state": "working"}]}


@needs_node
def test_a_prefix_that_fits_a_running_agent_too_never_stands_first() -> None:
    # "launch ad" fits Ada and the running Adam: Ada is offered, but not first and selected
    got = _acts("launch ad", _NEAR)
    assert [(a["label"], a["first"]) for a in got] == [("Launch Ada", False)]
    # "stop ada" fits Ada (stopped) and Adam (running): Adam is offered, not first
    assert [(a["label"], a["first"]) for a in _acts("stop ada", _NEAR)] == [("Stop Adam", False)]
    # the whole name of one agent still stands first
    assert [(a["label"], a["first"]) for a in _acts("stop adam", _NEAR)] == [("Stop Adam", True)]
    assert [(a["label"], a["first"]) for a in _acts("launch wren")] == [("Launch Wren", True)]


@needs_node
def test_an_agent_without_a_name_is_left_out_and_a_bare_open_offers_nothing() -> None:
    odd = {"startable": [{"id": "s1", "name": None}, {"id": "s2", "name": "  "}, {"id": "s3", "name": "Wren"}],
           "sessions": [{"id": "j1", "name": None, "state": "working"}, {"id": "j2", "state": "working"},
                        {"id": "j3", "name": "Moss", "state": "working"}]}
    assert [a["label"] for a in _acts("launch", odd)] == ["Launch Wren"]
    assert [a["label"] for a in _acts("stop", odd)] == ["Stop Moss"]
    assert _acts("open") == []
    assert [a["label"] for a in _acts("open every")] == ["Open every project"]
