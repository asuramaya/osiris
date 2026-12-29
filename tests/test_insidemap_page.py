# ruff: noqa: E501
"""A project from the inside (insidemap.js): where things stand, that nothing turns, and that nothing is left out unsaid."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")
_PRE = """const g=require(@@G), m=require(@@M); Object.assign(global,g,m,{GM_YOU:'operator',gmAgo:()=>'just now',
  gmText:s=>String(s==null?'':s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),gmCount:n=>String(n),gmMany:(n,o,p)=>n+' '+(n===1?o:p||o+'s'),gmState:s=>s||'Not here now'});
const T0=Date.UTC(2026,11,20,12)/1000;
const D=(made,o)=>{const agents=Object.keys(made).map(id=>({id,name:id==='nobody'||id==='nameless'?null:id.slice(5),state:id==='seat:ada'?'working':null,session:id==='seat:ada'?'s1':null,project:'p'}));
  const things=[]; agents.forEach((a,k)=>{for(let i=0;i<made[a.id];i++) things.push(['decision:'+a.id+(made[a.id]-i),i%2,T0-i*600-k,k,'Thing '+i])}); things.sort((x,y)=>y[2]-x[2]);
  return Object.assign({project:'p',days:4,since:'2026-12-16T12:00:00+00:00',until:'2026-12-20T12:00:00+00:00',all:900,people:{Agent:7,Seat:1},left_out:0,agents,
    kinds:[{type:'Decision',name:'Decisions',group:'work',story:true},{type:'Rarity',name:'Rarities',group:'changes',story:false}],groups:[{key:'work',name:'Work'},{key:'changes',name:'Changes'},{key:'messages',name:'Messages'},{key:'people',name:'Agents and people'}],things,lines:[],links:[]},o)};
const take=(d,kept)=>{const b=m.imBuild(d,kept||{}); Object.assign(m.IM,{data:d,name:'p',days:d.days,agents:b.agents,by:b.by,at:null}); m.IM.shown=m.imShow(b.agents,null); m.IM.here=b.agents.filter(a=>a.shown||!a.stands); return b};
const turn=(b,t)=>{const a=b.by[t.who]; return Math.atan2(t.y-a.y,t.x-a.x).toFixed(5)}, far=(b,t)=>{const a=b.by[t.who]; return Math.hypot(t.x-a.x,t.y-a.y)};
"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@G", json.dumps(str(_STATIC / "globalmap.js"))).replace(
        "@@M", json.dumps(str(_STATIC / "insidemap.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_everything_the_span_holds_is_drawn_the_newest_nearest_and_nobody_stands_in_anothers_things() -> None:
    got = _run("""
      const b=take(D({'seat:ada':900,'seat:bo':60,'nobody':400,'seat:cy':3,'seat:di':0})), over=[]; let order=true;
      for(const a of b.agents){ for(const c of b.agents) if(a.id<c.id&&Math.hypot(a.x-c.x,a.y-c.y)<a.reach+c.reach) over.push(a.name+c.name); for(let i=1;i<a.mine.length;i++) if(far(b,a.mine[i])<=far(b,a.mine[i-1])||a.mine[i].at>a.mine[i-1].at) order=false; }
      let least=1e9; const l=b.by['seat:ada'].mine; for(let i=0;i<l.length;i++) for(let j=i+1;j<l.length;j++) least=Math.min(least,Math.hypot(l[i].x-l[j].x,l[i].y-l[j].y));
      return {n:m.IM.shown.length,over,order,least,inside:b.agents.every(a=>a.mine.every(t=>far(b,t)<=a.reach))};""")
    assert got["n"] == 1363 and got["over"] == [] and got["order"] and got["inside"]
    assert got["least"] > 9                                          # no mark lies on another


@needs_node
def test_a_new_thing_turns_nobody_and_so_does_the_slider_and_a_later_visit() -> None:
    got = _run("""
      const d=D({'seat:ada':50,'seat:bo':9}), b=take(d), was={}; m.IM.shown.forEach(t=>was[t.ref]=turn(b,t));
      const at=b.agents.map(a=>[a.x,a.y]);
      m.IM.shown=m.imShow(b.agents,(T0-20*600)*1000); const slid=m.IM.shown.filter(t=>was[t.ref]!==turn(b,t)).length, left=m.IM.shown.length;
      const e=D({'seat:ada':50,'seat:bo':9}); e.things=e.things.slice(0,-6); e.things.unshift(['decision:new',0,T0+60,0,'New']);
      const c=take(e,JSON.parse(JSON.stringify(b.kept))), turned=m.IM.shown.filter(t=>was[t.ref]&&was[t.ref]!==turn(c,t)).length, near=c.by['seat:ada'].mine[0].ref;
      return {slid,left,turned,near,moved:Math.max(...c.agents.map((a,i)=>Math.hypot(a.x-at[i][0],a.y-at[i][1])))};""")
    assert got["slid"] == 0 and 0 < got["left"] < 59
    assert got["turned"] == 0 and got["near"] == "decision:new" and got["moved"] < 2


@needs_node
def test_the_card_says_how_much_there_is_and_what_is_not_drawn() -> None:
    got = _run("""
      take(D({'seat:ada':5,'nobody':2})); m.IM.system={id:'f:x',name:'house'}; const all=m.imCardHtml(); m.IM.system=null;
      take(D({'seat:ada':5},{left_out:1200,days:30})); const cut=m.imCardHtml(); take(D({'seat:ada':5},{ended:'2026-07-11T12:00:00+00:00',since:'2026-07-07T12:00:00+00:00'})); const rests=m.imCardHtml(), end=m.imEnd(); take(D({'seat:ada':5},{ended:'2026-07-11T12:00:00+00:00',since:'2026-05-11T12:00:00+00:00'})); const wide=[m.imCardHtml(),m.imWider(),m.imHours()]; take(D({'seat:ada':5},{days:0,left_out:9,since:'2026-03-02T12:00:00+00:00'})); const ever=m.imCardHtml(), hours=m.imHours(); m.IM.days=4; m.IM.data=null; const wait=m.imCardHtml(); m.IM.failed='No.'; return {all,cut,rests,wide,end,ever,hours,wait,fail:m.imCardHtml()};""")
    text = re.sub(r"<[^>]+>", " ", got["all"])
    assert "7 things made in the last 4 days. The project holds 900 in all." in text and "Agents that came 7" in re.sub(r"\s+", " ", text)
    assert re.findall(r'data-gm="(\w+)"', got["all"]) == ["out", "into", "open"] and "not drawn" not in got["all"]
    assert "Last worked on " in got["rests"] and "5 things made in the 4 days up to then." in got["rests"] and got["end"] == 1783771200000
    assert "5 things made from " in got["wide"][0] and " to that day." in got["wide"][0] and got["wide"][1:] == [True, 61 * 24]
    assert "5 things made since " in got["ever"] and "9 older things are not drawn: the picture holds the newest 5." in got["ever"] and got["hours"] == 293 * 24
    assert "1200 older things of this time are not drawn" in got["cut"] and "Reading" in got["wait"] and "No." in got["fail"]


@needs_node
def test_a_group_or_an_agent_quiets_the_rest_and_the_groups_count_what_is_drawn() -> None:
    got = _run("""
      const b=take(D({'seat:ada':6,'seat:bo':2,'nobody':1},{lines:[['seat:ada','seat:bo',4]]})); Object.assign(g.GM,{inside:true,nodes:m.IM.shown.concat(m.IM.here),by:b.by,lines:b.lines});
      const lit=()=>{const f=g.gmFilter(); return [m.IM.shown.filter(t=>m.imLit(t,f)).length,m.IM.here.filter(a=>m.imLit(a,f)).map(a=>a.name)]};
      const groups=g.gmGroups(), all=lit(); g.GM.group='changes'; const changes=lit(); g.GM.point='seat:bo'; const bo=lit(); g.GM.point=''; g.GM.group=''; g.GM.hover=b.by['seat:ada']; const ada=lit(); g.GM.hover=null; g.GM.point='seat:gone'; return {groups,all,changes,bo,ada,gone:lit()[0]};""")
    assert [(x["key"], x["n"]) for x in got["groups"]] == [("work", 5), ("changes", 4), ("people", 2)]
    assert got["all"][0] == 9 and got["changes"][0] == 4 and got["gone"] == 9
    assert got["bo"] == [2, ["ada", "bo"]] and got["ada"] == [6, ["ada", "bo"]]


@needs_node
def test_words_are_text_and_the_list_says_the_same_as_the_picture() -> None:
    got = _run("""
      const d=D({'seat:ada':2,'nobody':1}); d.things[0][4]='<img src=x>'; d.links=[[0,1,'replies_to']]; d.joined=[[0,'Cy <x>']]; const b=take(d), tip=m.imTipHtml(b.things[0]), back=m.imTipHtml(b.things[1]), shut=m.imHearHtml(''), open=m.imHearHtml('seat:ada');
      const told=[]; global.document={getElementById:()=>null}; global.storyOpen=r=>told.push(r); const can=b.things.map(m.imCan); b.things.forEach(t=>m.imPress(t)); d.kinds[1].story=true; const c=take(d), every=m.imHearHtml('seat:ada'); c.things.forEach(t=>m.imPress(t)); delete global.storyOpen; delete global.document;
      return {told,can,every,tip,back,shut,open,url:m.imUrl('a/b c',4)};""")
    assert "<img" not in got["tip"] + got["open"]
    assert "joined by Cy" in got["tip"] and "joined by Cy" in got["open"] and "<x>" not in got["tip"] + got["open"] and "joined" not in got["back"]
    assert "Answers: " in got["tip"] or "Answered by: " in got["tip"]
    assert "Answers: " in got["tip"] + got["back"] and "Answered by: " in got["tip"] + got["back"]
    assert got["shut"].count("<li>") == 2 and "data-story" not in got["shut"] and 'data-gm="talk"' in got["shut"]
    assert got["open"].count("data-story=") == 1 and got["open"].count("<li>") == 4        # what has no story is said all the same
    assert got["can"].count(False) == 1 and len(got["told"]) == 2 + 3 and got["every"].count("data-story=") == 2     # any kind the server has a story of
    assert got["url"] == "/map/project/a%2Fb%20c?days=4"


@needs_node
def test_an_arrow_goes_to_the_next_thing_in_its_direction() -> None:
    got = _run("""
      const N=[['m',0,0],['right',50,10],['farther',90,0],['up',5,-40],['left',-30,0]].map(n=>({id:n[0],x:n[1],y:n[2]}));
      return [[1,0],[0,-1],[-1,0],[0,1]].map(d=>(g.gmNext(N,N[0],d[0],d[1])||{}).id||null);""")
    assert got == ["right", "up", "left", None]


def test_the_page_loads_it_after_the_map_and_keeps_to_the_measures() -> None:
    index = (_STATIC / "index.html").read_text()
    assert index.index("/ui/globalmap.js") < index.index("/ui/insidemap.js") and index.count("/ui/insidemap.js") == 1
    script = (_STATIC / "insidemap.js").read_text()
    assert "possible_upstream" not in script and all(int(n) >= 11 for n in re.findall(r"'c'\]\][^;]{0,60}?, (\d+), C\.", script))
