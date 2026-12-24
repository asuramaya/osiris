"""The agent list: a time is never followed by a second 'ago'."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"


def test_a_time_is_never_followed_by_a_second_ago() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const c=require('./crew.js'); const now=Date.parse('2026-12-24T12:00:00Z');
const status=c.crewStatusHtml({context:40,at:(now-8*3600e3)/1000},'Ada',now);
const work=c.crewWorkHtml({piles:[{key:'yours',name:'Yours',count:1}],items:[{id:'a',pile:'yours',
  title:'t',why:'w',touched:new Date(now-8*3600e3).toISOString(),can:[]}]},
  {busy:{},said:{},drafts:{},who:false,undo:null},now);
process.stdout.write(JSON.stringify({status,work}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert "ago ago" not in out["status"] and "ago ago" not in out["work"]
    assert "8 hours ago" in out["status"] and "Last touched 8 hours ago." in out["work"]


def test_the_list_bar_filters_sorts_pins_and_moves_in_plain_node() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const L=require('./agentlist.js');
const v=()=>({states:[],roles:[],sort:'activity',pins:{projects:[],agents:[]}});
const S=[
 {id:'a',name:'Ada',project:'p',state:'idle',at:'2026-12-24T01:00:00Z',line:'reading mail'},
 {id:'b',name:'Bo',project:'p',state:'working',at:'2026-12-24T00:00:00Z',line:'tests'},
 {id:'c',name:'Cy',project:'q',state:'waiting',at:'2026-12-23T00:00:00Z',line:''},
 {id:'d',name:'Di',project:'q',state:'finished',at:'2026-12-22T00:00:00Z',line:'done'}];
const roles={a:{role:'leader'},b:{role:'worker',leader:'a'}};
const hide=L.listFilter(S,v(),'',roles).map(s=>s.id);
const stopped=Object.assign(v(),{states:['stopped']});
const onlyStopped=L.listFilter(S,stopped,'',roles).map(s=>s.id);
const find=L.listFilter(S,v(),'mail',roles).map(s=>s.id);
const workers=L.listFilter(S,Object.assign(v(),{roles:['worker']}),'',roles).map(s=>s.id);
const act=L.listAgentOrder(L.listFilter(S,v(),'',roles),v(),null).map(s=>s.id);
const pinned=Object.assign(v(),{pins:{projects:['q'],agents:['bo']}});
const pa=L.listAgentOrder(L.listFilter(S,pinned,'',roles),pinned,null).map(s=>s.id);
const pp=L.listProjectOrder(['p','q'],{p:'2',q:'1'},pinned);
const mv=L.listMove(['x','y','z'],'z',-1), tg=L.listTogglePin(['x'],'x');
const bar=L.listBarHtml(Object.assign(v(),{states:['working']}),'');
process.stdout.write(JSON.stringify({hide,onlyStopped,find,workers,act,pa,pp,mv,tg,
  chip:bar.includes('Clear the filter Working'),plus:bar.includes('New project')}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out["hide"] == ["a", "b", "c"]  # a finished one never shows unless Stopped is asked for
    assert out["onlyStopped"] == ["d"] and out["find"] == ["a"] and out["workers"] == ["b"]
    assert out["act"] == ["c", "b", "a"]  # waiting for you first, then working, then idle
    assert out["pa"] == ["b", "c", "a"]  # the pinned agent first, then the rest by activity
    assert out["pp"] == ["q", "p"] and out["mv"] == ["x", "z", "y"] and out["tg"] == []
    assert out["chip"] and out["plus"]


def test_rows_hold_still_while_the_pointer_is_in_the_list_and_settle_after() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const L=require('./agentlist.js'); const id=(x)=>x;
const first=L.listStable(['a','b','c'],'k',id);
L.LIST.hold=true;
const held=L.listStable(['c','a','b','d'],'k',id);   // activity reordered them, and d is new
L.LIST.hold=false;
const settled=L.listStable(['c','a','b','d'],'k',id);
process.stdout.write(JSON.stringify({first,held,settled}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out["first"] == ["a", "b", "c"]
    assert out["held"] == ["a", "b", "c", "d"]  # the old order kept, the new one last
    assert out["settled"] == ["c", "a", "b", "d"]  # the real order once nothing is held
