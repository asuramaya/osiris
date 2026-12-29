# ruff: noqa: E501
"""One mark and one set of words for an agent's state, from one function (agentmark.js), in the list, the header, the Status
and the table: working, waiting for its command, waits for you, idle, not running. Made-up names."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def _node(body: str) -> Any:
    assert _NODE is not None
    head = (f"const m=require({json.dumps(str(_STATIC / 'agentmark.js'))});global.homeAgo=(a,b)=>Math.round((b-Date.parse(a))/60000)+' minutes ago';"
            "const now=Date.parse('2026-12-29T12:00:00Z');")
    done = subprocess.run([_NODE, "-e", head + body], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_five_states_have_five_shapes_and_the_words_say_since_when() -> None:
    got = _node("""
      const ada={state:'working'}, bea={state:'awaiting',waits:'Waiting for its tests',since:'2026-12-29T11:48:00Z'}, cy={state:'waiting'},
        dee={state:'finished',open:true,at:'2026-12-29T11:56:00Z'}, eli={state:'finished',open:false}, fay={state:'idle',at:'2026-12-29T11:50:00Z'}, gus={state:'stopped'};
      const all=[ada,bea,cy,dee,eli,fay,gus];
      process.stdout.write(JSON.stringify({keys:all.map(m.markKey), words:all.map(s=>m.markWords(s,now)), svg:['working','awaiting','waiting','idle','off'].map(k=>m.markSvg(k)), str:[m.markKey('idle'),m.markKey('finished'),m.markKey('nope')]}));""")
    assert got["keys"] == ["working", "awaiting", "waiting", "idle", "off", "idle", "off"]
    assert got["words"] == ["Working", "Waiting for its tests, 12 minutes", "Waits for you", "Idle, 4 minutes", "Not running", "Idle, 10 minutes", "Not running"]
    assert got["str"] == ["idle", "off", "off"]
    shapes = [s.split(">", 1)[1] for s in got["svg"]]
    assert len({shapes[0], shapes[1], shapes[3], shapes[4]}) == 4                 # working, waiting for its command, idle and not running differ in shape, not only in colour
    assert "<path" in got["svg"][1] and 'fill="none"' in got["svg"][3] and "M3.2 6h5.6" in got["svg"][4]


@needs_node
def test_the_list_row_and_the_not_running_row_use_those_marks() -> None:
    script = f"""
const c=require({json.dumps(str(_STATIC / 'crew.js'))}); global.markKey=require({json.dumps(str(_STATIC / 'agentmark.js'))}).markKey;
const am=require({json.dumps(str(_STATIC / 'agentmark.js'))}); global.markSvg=am.markSvg; global.markWords=am.markWords; global.netNow=()=>Date.parse('2026-12-29T12:00:00Z'); global.homeAgo=(a,b)=>Math.round((b-Date.parse(a))/60000)+' minutes ago';
const row=(s)=>c.crewAgentHtml(Object.assign({{id:'a',name:'Ada',project:'harbor',open:true,at:'2026-12-29T11:50:00Z',line:''}},s),null,{{}},{{}});
c.LIST.loaded=true; const off=c.crewTreeHtml([],[{{id:'seat:x',name:'Bea',project:'harbor'}}],{{live:null,counts:{{}},said:{{}},busy:{{}},roles:{{}},needs:{{}}}},{{}});
process.stdout.write(JSON.stringify({{awaiting:row({{state:'awaiting',waits:'Waiting for a running command',since:'2026-12-29T11:48:00Z'}}), idle:row({{state:'idle'}}), work:row({{state:'working'}}), off}}));"""
    done = subprocess.run([_NODE, "-e", script], cwd=_STATIC, capture_output=True, text=True, timeout=30, check=True)
    got = json.loads(done.stdout)
    assert "crew-sym awaiting" in got["awaiting"] and "Waiting for a running command, 12 minutes" in got["awaiting"]
    assert "crew-sym idle" in got["idle"] and "Idle, 10 minutes" in got["idle"]
    assert "crew-sym working" in got["work"] and "crew-state" not in got["work"]
    assert "crew-sym off" in got["off"] and "Not running" in got["off"] and "data-crew=\"start\"" in got["off"]
