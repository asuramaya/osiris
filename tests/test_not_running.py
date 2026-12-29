# ruff: noqa: E501
"""Whoever has no living process is not running, whatever its last written state says: the list, the
head, the count at the foot, Start, Stop and the way of a message ask one function."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import agent_acts, conversation, global_bar, harness_process, home_actions
from src.orchestrator.home import needs_you, sessions

_NOW = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
_ID = "aaaa1111"
_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"


def _row(state: str, **more: Any) -> dict[str, Any]:
    return {"id": _ID, "sessionId": f"{_ID}-0000", "kind": "background", "name": "[X] Ada", "state": state, **more}


def _file(state: str) -> dict[str, Any]:
    return {"state": state, "name": "[X] Ada", "cwd": "/tmp/tree", "updatedAt": (_NOW - timedelta(days=5)).isoformat(),
            **({"needs": "Which colour?", "tempo": "blocked"} if state == "blocked" else {"detail": "was at it"})}


@pytest.mark.parametrize("pid", [{}, {"pid": None}])
@pytest.mark.parametrize("state", ["blocked", "idle", "working"])
async def test_without_a_process_it_is_not_running_for_everybody(state: str, pid: dict[str, Any]) -> None:
    row = _row(state, **pid)

    async def listed() -> list[dict[str, Any]]:
        return [row]

    async def job(_ids: set[str]) -> dict[str, Any]:
        raise AssertionError("nothing is sent to whoever does not run")

    got = sessions([row], {_ID: _file(state)}, {}, _NOW)
    assert [(s["state"], s["open"], s["can"], s.get("asked")) for s in got] == [("stopped", False, ["resume"], True if state == "blocked" else None)]
    assert not harness_process.runs(row) and not agent_acts._alive(row)
    assert await home_actions.send(_ID, "hello", find_job=job, list_sessions=listed, person=True) == (False, harness_process.NOT_RUNNING)
    assert await home_actions._list(listed) == []          # so Start does not say "it is already running"
    assert await global_bar.agents_part(listed) == {"working": 0, "idle": 0}
    items, _older = needs_you(got, {}, [], _NOW)
    assert [i["label"] for i in items] == (["Stopped"] if state == "blocked" else [])     # its question still stands
    assert conversation.describe({}, got[0]).get("asked") == got[0].get("asked")


async def test_with_a_process_it_runs_for_everybody_also_when_its_turn_is_done() -> None:
    for state, status in (("blocked", "idle"), ("done", "idle"), ("working", "busy")):
        row = _row(state, status=status, pid=7)

        async def listed(row: dict[str, Any] = row) -> list[dict[str, Any]]:
            return [row]

        async def job(_ids: set[str]) -> dict[str, Any]:
            return {}

        async def say(_job: dict[str, Any], _words: str) -> bool:
            return True

        got = sessions([row], {_ID: _file(state)}, {}, _NOW)[0]
        assert got["open"] and got["can"] == ["send"] and "asked" not in got
        assert agent_acts._alive(row) and (await home_actions.send(_ID, "hello", find_job=job, say=say, list_sessions=listed, person=True))[0]
        assert sum((await global_bar.agents_part(listed)).values()) == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_list_says_it_asked_something_beside_start() -> None:
    js = ("const c=require('./crew.js'),m=require('./agentmark.js');const a={id:'aaaa1111',name:'Ada',state:'stopped',open:false,asked:true,line:'Which colour?',can:['resume']};"
          "console.log(JSON.stringify({w:m.markWords(a),k:m.markKey(a),plain:m.markWords({state:'stopped'}),needs:c.crewNeeds(a),"
          "row:c.crewOffHtml([{id:'seat:1',name:'Ada'}],'x',{said:{},busy:{},asked:{ada:a}}),off:c.crewOffHtml([{id:'seat:1',name:'Ada'}],'x',{said:{},busy:{}})}))")
    ran = subprocess.run(["node", "-e", js], cwd=_STATIC, capture_output=True, text=True, timeout=30, check=False)
    assert ran.returncode == 0, ran.stderr
    got = json.loads(ran.stdout)
    assert (got["w"], got["k"], got["plain"], got["needs"]) == ("Not running, it asked you something", "off", "Not running", False)
    assert 'data-job="aaaa1111"' in got["row"] and "Not running, asked you<" in got["row"] and "Which colour?" in got["row"] and ">Start<" in got["row"]
    assert "asked" not in got["off"] and ">Start<" in got["off"]
