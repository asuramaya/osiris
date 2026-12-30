# ruff: noqa: E501
"""Global as a picture (globalmap.js): where things stand, what is drawn of the server's answer, and what a press keeps bright."""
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
_PRE = """const g=require(@@);
const P=(name,things,kinds,last)=>({name,things,new:1,last:last||'2026-12-20T10:00:00+00:00',kinds:kinds||{Commit:things}});
const A=(id,name,project,state)=>Object.assign({id,name,project},state?{state,session:'s-'+id}:{});
const F=(lead,name,projects,house)=>Object.assign({lead,name,projects},house?{centre:{name:house,things:9,new:0,last:null,kinds:{}}}:{});
const D=(o)=>Object.assign({until:'2026-12-20T12:00:00+00:00',projects:[],quiet:[],systems:[],agents:[],lines:[],groups:[{key:'work',name:'Work',kinds:['Decision']},{key:'changes',name:'Changes',kinds:['Commit']},{key:'messages',name:'Messages',kinds:['Message']}]},o);
const many=[]; for(let i=0;i<40;i++) many.push(P('p'+i,i<2?40000-i*9000:1800-i*44));
const fams=[F('seat:a','house',['p5','p9','p20','p30','p33','p38'],'house'),F('seat:b','Bo',['p7','p36']),F('seat:c','Cy',['p8','p36'])];
"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "globalmap.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_nothing_overlaps_a_shared_project_stands_between_and_no_stranger_stands_in_a_system() -> None:
    got = _run("""
      const at=g.gmPlaces(many,fams,{}), all=many.map(p=>at['p:'+p.name]), over=[], strange=[];
      for(const a of all) for(const b of all) if(a.key<b.key&&Math.hypot(a.x-b.x,a.y-b.y)<a.r+b.r) over.push(a.key+b.key);
      for(const f of fams){const h=at['family:'+f.lead]; for(const m of f.projects.map(p=>at['p:'+p])) for(const n of all) if(!f.projects.includes(n.key.slice(2))){
        const x=m.x-h.x,y=m.y-h.y,u=Math.max(0,Math.min(1,((n.x-h.x)*x+(n.y-h.y)*y)/(x*x+y*y))); if(Math.hypot(n.x-h.x-x*u,n.y-h.y-y*u)<n.r+25) strange.push(n.key+' in '+f.name);}}
      const b=at['family:seat:b'],c=at['family:seat:c'],s=at['p:p36'],near=(q,h)=>Math.hypot(q.x-h.x,q.y-h.y), again=g.gmPlaces(many,fams,{});
      return {over,strange,n:all.length,between:near(s,b)<near(b,c)&&near(s,c)<near(b,c),same:JSON.stringify(Object.values(at).map(n=>[n.x,n.y]))===JSON.stringify(Object.values(again).map(n=>[n.x,n.y]))};""")
    assert got == {"over": [], "strange": [], "n": 40, "between": True, "same": True}


@needs_node
def test_a_project_keeps_its_place_when_others_come_and_when_sizes_change() -> None:
    got = _run("""
      const first=g.gmPlaces(many,fams,{}), kept={}; Object.keys(first).forEach(k=>kept[k]=[Math.round(first[k].x),Math.round(first[k].y)]);
      const more=many.map(p=>P(p.name,p.things+50)).concat(P('new-one',700),P('new-two',30)), now=g.gmPlaces(more,fams.concat(F('seat:d','Di',['p11','p12'])),kept), hit=[];
      for(const n of ['p:new-one','p:new-two']) for(const k in now) if(k!==n&&k.startsWith('p:')&&Math.hypot(now[n].x-now[k].x,now[n].y-now[k].y)<now[n].r+now[k].r) hit.push(n+k);
      return {moved:Object.keys(kept).filter(k=>now[k].x!==kept[k][0]||now[k].y!==kept[k][1]),hit};""")
    assert got == {"moved": [], "hit": []}


@needs_node
def test_a_project_stands_beside_the_one_it_grew_out_of() -> None:
    got = _run("""
      const near=(f)=>{const at=g.gmPlaces(many,fams,{},f), a=at['p:p15'], b=at['p:p31']; return Math.hypot(a.x-b.x,a.y-b.y)-a.r-b.r};
      g.GM.data=D({forks:[['p15','p31']]}); const tip=n=>g.gmTipHtml({t:'p',name:n,p:P(n,5),homes:[]});
      return {apart:near([]),beside:near([['p15','p31']]),both:near([['p15','p31'],['p31','p15']]),later:tip('p15'),earlier:tip('p31')};""")
    assert got["apart"] > 60 and 0 <= got["beside"] < 40 and got["both"] == got["beside"]
    assert "Grew out of p31" in got["later"] and "p15 grew out of it" in got["earlier"]


@needs_node
def test_every_thing_of_the_answer_is_drawn_once_and_only_what_is_there() -> None:
    got = _run("""
      const d=D({projects:[P('Big',900),P('one',9),P('both',3),P('two',9)],quiet:[P('trial',2)],
        systems:[F('seat:a','house',['one','both'],'house'),F('seat:b','Bo',['both','two'])],
        agents:[A('seat:a','Ada','house','working'),A('seat:b','Bo','two','waiting'),A('seat:c','Cy','big','idle'),A('seat:d','Di','trial'),A('seat:e','Ed',null),A('operator',null,null)],
        lines:[['seat:a','seat:b',5,'2026-12-20T11:00:00+00:00'],['operator','seat:c',2,null],['seat:a','seat:gone',9,null]]});
      const b=g.gmBuild(d,g.gmPlaces(d.projects,d.systems,{})), of=t=>b.nodes.filter(n=>n.t===t).map(n=>n.name).sort();
      return {p:of('p'),q:of('q'),f:of('f'),a:of('a'),y:of('y'),lines:b.lines.map(l=>[l.a.name,l.b.name,l.n]),
        homes:b.by['p:both'].homes.map(h=>h.name),ada:b.by['seat:a'].home.name,cy:b.by['seat:c'].home.name,
        lead:b.by['seat:b'].x===b.by['f:seat:b'].x&&!!b.by['f:seat:b'].led,own:!b.by['f:seat:a'].led,quiet:b.quiet.n,here:b.nodes.filter(n=>n.t==='a'&&!n.gone).length};""")
    assert got["p"] == ["Big", "both", "one", "two"] and got["q"] == ["trial"]
    assert got["f"] == ["Bo", "house"] and got["homes"] == ["house", "Bo"]           # led by two, drawn once
    assert got["a"] == ["Ada", "Bo", "Cy", "Di", "Ed"] and got["here"] == 3 and got["y"] == ["You"]
    assert got["ada"] == "house" and got["cy"] == "Big"                              # a name is the same in any spelling
    assert got["lead"] and got["own"]                                                # the lead is the middle of a system without a house
    assert got["lines"] == [["Ada", "Bo", 5], ["You", "Cy", 2]] and got["quiet"] == 1


@needs_node
def test_two_agents_never_stand_on_each_other_where_clouds_meet() -> None:
    got = _run("""
      const d=D({projects:[P('a',900),P('b',900),P('c',900)],agents:[]}); for(const p of 'abc') for(let i=0;i<9;i++) d.agents.push(A('seat:'+p+i,p+i,p,'idle'));
      const b=g.gmBuild(d,{'p:a':{x:0,y:0},'p:b':{x:62,y:0},'p:c':{x:31,y:55}}), l=b.nodes.filter(n=>n.t==='a'); let least=1e9;
      for(const x of l) for(const y of l) if(x!==y) least=Math.min(least,Math.hypot(x.x-y.x,x.y-y.y));
      return {n:l.length,least};""")
    assert got["n"] == 27 and got["least"] >= 30


@needs_node
def test_a_press_on_a_group_or_a_name_quiets_the_rest_and_takes_nothing_away() -> None:
    got = _run("""
      const d=D({projects:[P('Big',10,{Commit:6,Decision:4}),P('code',5,{Commit:5})],agents:[A('seat:a','Ada','big','idle'),A('seat:b','Bo','code','idle'),A('seat:c','Cy','code','idle')],lines:[['seat:a','seat:b',5,null]]});
      const b=g.gmBuild(d,g.gmPlaces(d.projects,[],{})); Object.assign(g.GM,{data:d,nodes:b.nodes,by:b.by,lines:b.lines});
      const lit=()=>{const f=g.gmFilter(); return b.nodes.filter(n=>g.gmLit(n,f)).map(n=>n.name).sort().concat(b.lines.filter(l=>g.gmLineLit(l,f)).length)};
      const all=lit(); g.GM.group='work'; const work=lit(), share=g.gmShare(d.projects[0],['Decision']); g.GM.group='messages'; const mail=lit(); g.GM.group=''; g.GM.who='seat:a'; const ada=lit();
      return {all,work,share,mail,ada,left:g.GM.nodes.length};""")
    assert got["all"] == ["Ada", "Big", "Bo", "Cy", "code", 1] and got["left"] == 5
    assert got["work"] == ["Big", 0] and got["share"] == {"n": 4, "part": 0.4}
    assert got["mail"] == ["Ada", "Bo", "Cy", 1]
    assert got["ada"] == ["Ada", "Big", "Bo", 1]                                     # itself, its project, who it wrote with


@needs_node
def test_a_name_is_text_and_a_line_over_a_cloud_can_be_read_while_a_press_goes_to_the_cloud() -> None:
    got = _run("""
      const d=D({projects:[P('<img src=x>',40000)],agents:[A('seat:a','Ada','<img src=x>','idle'),A('seat:b','B<b>','<img src=x>','idle')],lines:[['seat:a','seat:b',5,null]]});
      const b=g.gmBuild(d,g.gmPlaces(d.projects,[],{})); Object.assign(g.GM,{data:d,nodes:b.nodes,by:b.by,lines:b.lines,view:{x:0,y:0,z:1}});
      const l=b.lines[0], q=(a,m,c)=>a*.25+m*.5+c*.25, n=g.gmAt(q(l.a.x,l.mx,l.b.x),q(l.a.y,l.my,l.b.y));
      return {tip:g.gmTipHtml(b.nodes[0]),line:g.gmTipHtml(n),under:n.under&&n.under.t,far:g.gmAt(9999,9999),ask:[g.gmUrl(null),g.gmUrl(Date.UTC(2026,11,20,10))]};""")
    assert "<img" not in got["tip"] and "B<b>" not in got["line"] and "5 messages" in got["line"]
    assert got["under"] == "p" and got["far"] is None
    assert got["ask"] == ["/map/global?days=14", "/map/global?days=14&until=2026-12-20T10%3A00%3A00.000Z"]


@needs_node
def test_the_slider_goes_by_the_hour_for_fourteen_days_and_by_the_day_from_the_first_one() -> None:
    got = _run("""
      Date.now=()=>Date.UTC(2026,11,20,15,30); const iso=t=>t&&new Date(t).toISOString().slice(0,16), out={};
      g.GM.live={first:'2026-06-29T00:00:00+00:00'};
      for(const days of [14,30,0]){ g.GM.days=days; const n=g.gmSteps(); out[days]=[n,g.gmStepAt(0),iso(g.gmStepAt(1)),iso(g.gmStepAt(n)),[1,5,n].map(k=>g.gmStepOf(g.gmStepAt(k))),g.gmUrl(null)]; }
      g.GM.live={first:'2026-12-20T00:00:00+00:00'}; out.today=g.gmSteps();
      g.GM.data=D({since:'2026-06-29T00:00:00+00:00'}); out.now=g.gmSpan(); g.GM.at=Date.UTC(2026,7,4); out.then=g.gmSpan(); g.GM.at=null;
      return out;""")
    assert got["14"] == [336, None, "2026-12-20T15:00", "2026-12-06T16:00", [1, 5, 336], "/map/global?days=14"]
    assert got["30"] == [30, None, "2026-12-20T00:00", "2026-11-21T00:00", [1, 5, 30], "/map/global?days=30"]
    # the furthest step is the end of the first day, so something stands there
    assert got["0"] == [174, None, "2026-12-20T00:00", "2026-06-30T00:00", [1, 5, 174], "/map/global?days=0"]
    assert got["today"] == 1 and "29" in got["now"] and "since" in got["now"]
    assert "29" in got["then"] and "3" in got["then"] and "from" in got["then"]      # the last whole day that is shown


@needs_node
def test_going_through_time_moves_nobody_and_draws_nobody_who_was_not_there() -> None:
    got = _run("""
      const all=[P('Big',900),P('late',400),P('own',300)], sys=[F('seat:l','Shed',['late'])];
      const agents=[A('seat:a','Ada','Big'),A('seat:m','Mo',null),A('seat:n','Nu',null),A('seat:z','Zed',null)];
      const now=D({projects:all,systems:sys,agents,quiet:[P('q1',2),P('q2',2)]}), places=g.gmPlaces(all,sys,{});
      const was=D({projects:[P('Big',20)],systems:sys,agents:[agents[0],agents[2]],quiet:[P('q2',1)]});
      const a=g.gmBuild(now,places), b=g.gmBuild(was,places,now), at=(m,id)=>m.by[id]&&[m.by[id].x,m.by[id].y];
      return {there:b.nodes.map(n=>n.id).sort(),same:['p:Big','seat:n','p:q2'].map(id=>JSON.stringify(at(a,id))===JSON.stringify(at(b,id))),size:[a.by['p:Big'].r,b.by['p:Big'].r]};""")
    assert got["there"] == ["p:Big", "p:q2", "seat:a", "seat:n"]        # neither the later project nor its system
    assert got["same"] == [True, True, True] and got["size"][0] > got["size"][1]


def test_the_page_loads_it_and_a_project_on_a_narrow_screen_keeps_its_table() -> None:
    index, frame = (_STATIC / "index.html").read_text(), (_STATIC / "conversation.js").read_text()
    assert index.count("/ui/globalmap.js") == 1 and index.count("/ui/globalmap.css") == 1
    assert "globalmapSync()" in frame
    # nothing around the slider changes its size while it is drawn: its button keeps its room, and no keyboard comes up for it
    assert "#gm-now[hidden] { display: inline-flex; visibility: hidden; }" in (_STATIC / "globalmap.css").read_text()
    assert "a.type === 'range'" in (_STATIC / "chin.js").read_text().split("function chinKeyboard")[1][:400]
    script, style = (_STATIC / "globalmap.js").read_text(), (_STATIC / "globalmap.css").read_text()
    assert "(GM.on || gmTab()) : !!gmOwn()" in script and ".gm-bar:not(.gm-all) { display: none; }" in style   # on a phone a project keeps its table
    assert all(int(n) >= 11 for n in re.findall(r"font-size: (\d+)px", style)) and "border-left" not in style
