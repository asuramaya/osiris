"""The count in the table is said for 3 s, only when it changes, and never in the way."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
node = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def _say_script(body: str) -> str:
    # the page's own code is loaded first, then a fake page is put in front of it
    return (
        f"global.HOME_DATA=null;const c=require({json.dumps(str(_STATIC / 'chin.js'))});"
        "const timers=[];global.setTimeout=(f,ms)=>{timers.push([f,ms]);return timers.length};"
        "global.clearTimeout=()=>{};"
        "const el={textContent:'',classList:{on:false,toggle(c,v){this.on=v},"
        "remove(){this.on=false}}};global.document={getElementById:()=>el};" + body)


@node
def test_a_short_message_stays_three_seconds_when_asked_and_nine_by_default() -> None:
    assert _NODE is not None
    out = subprocess.run([_NODE, "-e", _say_script(
        "c.chinSay('1500 of 1500 entities', 3000);const a=timers[0][1];"
        "c.chinSay('Saved.');const b=timers[1][1];timers[1][0]();"
        "process.stdout.write(JSON.stringify([a,b,el.textContent,el.classList.on]))")],
        capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(out.stdout) == [3000, 9000, "", False]       # and it clears itself


def test_the_entity_count_is_said_only_when_it_changes() -> None:
    src = (_STATIC / "console.js").read_text()
    snippet = re.search(r"var ENTITY_STATUS_LAST = null;\nfunction entityStatus.*?\n}\n", src, re.S)
    assert snippet is not None and "setStatus(text, 3000)" in snippet.group(0)
    assert _NODE is not None
    script = ("const said=[];function setStatus(t,ms){said.push([t,ms])}" + snippet.group(0) +
              "entityStatus('1500 of 1500 entities');entityStatus('1500 of 1500 entities');"
              "entityStatus('12 in focus');entityStatus('12 in focus');"
              "entityStatus('1500 of 1500 entities');process.stdout.write(JSON.stringify(said))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    assert json.loads(done.stdout) == [["1500 of 1500 entities", 3000], ["12 in focus", 3000],
                                       ["1500 of 1500 entities", 3000]]
    assert "entityStatus(focusCount !== null" in src                  # the table's own call
    assert "pointer-events: none" in re.search(r"\.chin-say \{[^}]*\}",
                                               (_STATIC / "osiris.css").read_text()).group(0)  # type: ignore[union-attr]
