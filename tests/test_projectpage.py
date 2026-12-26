# ruff: noqa: E501
"""A project's page (projectpage.js): what was said in the project in time order, what the person at the console says and is asked, in
full with a small word, agent talk as one title line that opens, one message to several agents once, replies under their
first message, and a box that says to whom it goes."""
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
_PRE = """global.homeText=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
global.homeAgo=()=>'1 h ago'; global.lineTitle=require(@T).lineTitle; const r=require(@@);
const M=(id,from,to,text,x)=>Object.assign({id,from,to,text,at:'2026-12-25T10:00:00Z',ask:false,event:false,thread:id,reply_to:null},x||{});"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@T", json.dumps(str(_STATIC / "titles.js"))).replace("@@", json.dumps(str(_STATIC / "projectpage.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(x=>process.stdout.write(JSON.stringify(x)))"],
                          capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_what_is_said_to_the_console_stands_whole_with_a_word_and_agent_talk_is_one_line_that_opens() -> None:
    got = _run("""
      const items=[M(1,'Ada',['Bo','Cy','Di','Ed'],'Please read the shed plan. It is long and has many parts.'),
        M(2,'Bo',['Ada'],'Read it, it is fine.',{thread:1,reply_to:1}),
        M(3,'Cy',['You'],'May the door be blue? The paint is cheap.',{ask:true,open_for:['You']}),
        M(4,'You',['Cy'],'Yes, blue.',{thread:3,reply_to:3}), M(5,'cron',['Ada'],'a notice',{event:true})];
      return {html:r.ppFlowHtml(items,Date.now()), threads:r.ppThreads(items).map(t=>[t.m.id,t.replies.length])};""")
    html = got["html"]
    assert got["threads"] == [[1, 1], [3, 1]]                                   # replies sit under their first message, notices are none
    assert html.count("<details") == 1 and "to Bo, Cy, Di, Ed" in html          # one message to four agents stands once
    assert 'class="rm-word ask">Question<' in html and "May the door be blue?" in html and "Yes, blue." in html
    assert "1 reply" in html and "Please read the shed plan." in html           # the title line, the whole text inside
    assert html.index("details") < html.index("Question")                       # time order


@needs_node
def test_the_box_goes_to_the_one_last_written_to_else_everyone_and_a_title_skips_the_greeting() -> None:
    got = _run("""
      const items=[M(1,'You',['Bo'],'first'),M(2,'You',['Ada','Cy'],'second'),M(3,'Bo',['You'],'back')];
      const names=r.ppNames(items);
      return {names, last:r.ppDefaultTo(items,names), none:r.ppDefaultTo([M(9,'Bo',['Ada'],'x')],['Ada','Bo']),
              t1:r.ppFirst({text:'From Ada. The roof is done and checked. Next.'}), t2:r.ppFirst({text:'The operator asks: May the shed be red? More.'})};""")
    assert got["names"] == ["Ada", "Bo", "Cy"] and got["last"] == ["Ada", "Cy"] and got["none"] == []
    assert got["t1"] == "The roof is done and checked." and got["t2"] == "May the shed be red?"


@needs_node
def test_the_same_words_sent_one_by_one_to_several_agents_stand_once_and_days_are_told_apart() -> None:
    got = _run("""
      const at=(m)=>'2026-12-25T10:'+m+':00Z', day2='2026-12-26T09:00:00Z';
      const items=[M(1,'Ada',['Bo'],'When this wraps up, tell me.',{at:at('01')}), M(2,'Ada',['Cy'],'When this wraps up, tell me.',{at:at('02')}),
        M(3,'Ada',['Di'],'When this wraps up, tell me.',{at:at('03')}), M(4,'Bo',['Ada'],'Will do.',{at:at('05'),thread:1,reply_to:1}),
        M(5,'Cy',['Ada'],'Me too.',{at:at('06'),thread:2,reply_to:2}),
        M(6,'Ada',['Bo'],'Another thing.',{at:at('04')}), M(7,'Ada',['Bo'],'When this wraps up, tell me.',{at:day2})];
      const t=r.ppThreads(items), html=r.ppFlowHtml(items,Date.parse('2026-12-26T12:00:00Z'));
      return {n:t.length, first:{to:t[0].m.to,replies:t[0].replies.map(x=>x.id)}, days:(html.match(/class="pp-day"/g)||[]).length,
              labels:[...html.matchAll(/class="pp-day"><span>([^<]*)</g)].map(m=>m[1]), follow:r.PP.follow};""")
    assert got["first"] == {"to": ["Bo", "Cy", "Di"], "replies": [4, 5]}          # one line to three, the replies of all beneath
    assert got["n"] == 3                                                          # that one, the other thing, the same words a day later
    assert got["days"] == 2 and got["labels"] == ["Yesterday", "Today"]            # a thin line with the date between days
    assert got["follow"] is True                                                  # a page opens at the newest


@needs_node
def test_a_thread_stands_where_its_last_word_was_said_with_who_spoke_last() -> None:
    got = _run("""
      const items=[M(1,'Ada',['Bo'],'An old question about the shed.'), M(2,'Cy',['Di'],'A new matter entirely, started later.'),
        M(3,'Bo',['Ada'],'The answer comes an hour later.',{thread:1,reply_to:1})];
      const t=r.ppThreads(items), html=r.ppFlowHtml(items,Date.now());
      return {order:t.map(x=>x.m.id), last:r.ppLast(t[1]).from, line:/1 reply, newest from (\\w+)/.exec(html)};""")
    assert got["order"] == [2, 1] and got["last"] == "Bo" and got["line"][1] == "Bo"   # the answered one is at the foot


@needs_node
def test_half_written_words_and_whom_they_go_to_stay_with_their_project_and_nothing_goes_out_while_one_opens() -> None:
    got = _run("""
      let ta=null; const box={dataset:{},set innerHTML(h){const m=/data-project="([^"]*)"/.exec(h); ta={dataset:{project:m[1]},value:'',focus(){},setSelectionRange(){}}; box.html=h;}};
      const line={}; global.document={activeElement:null,getElementById:i=>i==='talk-box'?box:i==='pp-say'?ta:i==='pp-line'?line:null};
      const sent=[]; global.homePost=async(u,b)=>{sent.push(b);return {ok:false}}; global.TALK={project:'shed'};
      const P=r.PP; P.project='shed'; P.ready=true; P.id=1; P.items=[M(1,'You',['Bo'],'x')]; r.ppBox(); ta.value='half a word for Bo';
      TALK.project='barn'; r.ppDraftKeep(); P.to=null; P.items=[]; P.ready=false; P.project=''; r.ppBox();
      const barn=[ta.dataset.project,ta.value,/Bo/.test(box.html)]; ta.value='for the barn'; await r.ppSend(); const early=sent.length, why=line.innerHTML;
      TALK.project='shed'; P.project='shed'; P.ready=true; P.items=[M(1,'You',['Bo'],'x')]; r.ppBox(); const back=ta.value; await r.ppSend();
      return {barn,early,why,back,sent,drafts:P.drafts};""")
    assert got["barn"] == ["barn", "", False]                                   # neither the words nor the addressee came along
    assert got["early"] == 0 and "still opening" in got["why"]
    assert got["back"] == "half a word for Bo" and got["sent"][0]["project"] == "shed" and got["sent"][0]["people"] == ["Bo"]
    assert got["drafts"]["barn"] == "for the barn"


@needs_node
def test_a_project_seen_before_stands_at_once_from_what_was_held_without_a_waiting_question_and_its_number_is_asked_once() -> None:
    got = _run("""
      const asked=[]; const box={innerHTML:'',scrollHeight:500,scrollTop:0,clientHeight:300,dataset:{},addEventListener(){}};
      global.document={getElementById:i=>i==='talk-body'?box:i==='pp'&&box.innerHTML.includes('id="pp"')?box:null,activeElement:null};
      global.TALK={project:'shed'}; global.netNow=()=>Date.parse('2026-12-26T12:00:00Z');
      const Q=M(1,'Bo',['You'],'Shall I go on?',{ask:true,open_for:['You']}); const fresh=M(2,'Bo',['You'],'Yes.');
      const answers={'/projects/shed/conversation':{id:7},'/conversations/7?limit=40':{items:[Q],older:null,total:1}};
      global.heldRead=async(url,draw)=>{asked.push(url); const c=answers[url]; if(url.includes('limit') && r.PP.seen.shed && r.PP.seen.shed.items.length) {} 
        if(draw && url.includes('limit') && r.PP.heldBefore) draw(JSON.parse(JSON.stringify({items:[Object.assign({},Q)],older:null,total:1})),true);
        await new Promise(x=>setTimeout(x,20)); if(draw) draw(c,false); return c;};
      global.heldGet=()=>null; global.netJson=async u=>answers[u];
      global.ppStands=undefined;
      await r.ppRead('shed'); const first=r.PP.items.map(m=>!!m.open_for);
      r.PP.project='shed'; r.ppLeave(box); TALK.project='barn'; r.PP.project='barn'; r.PP.ready=false; r.PP.items=[];
      TALK.project='shed'; r.PP.heldBefore=true; r.PP.id=0; r.PP.project='';
      const p=r.ppRead('shed'); const sync=[r.PP.ready, r.PP.items.map(m=>!!m.open_for)]; await p;
      return {first, sync, numberAsks:asked.filter(u=>u==='/projects/shed/conversation').length, ids:r.PP.ids};""")
    assert got["first"] == [True]                                  # the fresh read says the question still waits
    assert got["sync"] == [True, [False]]                          # a project seen before stands in the same moment, not as waiting
    assert got["numberAsks"] == 1 and got["ids"] == {"shed": 7}    # the number is asked once and kept


@needs_node
def test_a_project_that_cannot_be_read_says_so_and_waits_and_late_answers_stay_out_of_another_project() -> None:
    got = _run("""
      let asked=0, clock=1e12; const real=Date.now; Date.now=()=>clock;
      const box={innerHTML:'',scrollHeight:500,scrollTop:0,clientHeight:300,dataset:{ppWatch:'1'},addEventListener(){}};
      global.document={getElementById:i=>i==='talk-body'?box:i==='pp'&&box.innerHTML.includes('id="pp"')?box:null,activeElement:null};
      global.TALK={project:'ghost'}; const P=r.PP;
      global.heldRead=async()=>{asked++; throw new Error('404')}; global.netJson=global.heldRead; global.heldGet=()=>null;
      const rest=ms=>new Promise(x=>setTimeout(x,ms));
      r.projectPaint(); await rest(60); r.projectPaint(); r.projectPaint(true); await rest(60); const early=asked, says=box.innerHTML;
      clock+=9000; r.projectPaint(); await rest(30); const later=asked;
      let give; TALK.project='shed'; P.project='shed'; P.id=1; P.ready=true; P.loading=false; P.items=[M(9,'Bo',['Ada'],'new')]; P.older=9; box.innerHTML='<div id="pp"></div>';
      global.netJson=()=>new Promise(x=>{give=x}); const p=r.ppOlder();
      TALK.project='barn'; P.project='barn'; P.gen++; P.items=[M(20,'Di',['Cy'],'barn')]; give({items:[M(1,'Bo',['Ada'],'old shed')],older:null}); await p;
      Date.now=real; return {early,says,later,barn:P.items.map(m=>m.id)};""")
    assert got["early"] == 1 and "could not be read" in got["says"]     # it was asked every 12 ms before
    assert got["later"] == 2 and got["barn"] == [20]


def test_one_line_at_the_top_says_who_does_what_in_the_project_and_a_name_opens_that_agent() -> None:
    got = _run("""
      const S=(id,name,state,project,line,x)=>Object.assign({id,name,state,project,line,open:true},x||{});
      const list=[S('a','Ada','working','Shed','Cutting the reels'), S('b','Bo','waiting','shed','Needs a word'), S('c','Cy','finished','shed','Done'),
        S('d','Di','working','barn','Elsewhere'), S('e','Ed','idle','repo:shed','',{open:true}), S('f','Fy','stopped','shed','')];
      return {names:r.ppCrew(list,'shed').map(s=>s.name), html:r.ppCrewHtml(list,'shed'), none:r.ppCrewHtml(list,'quay')};""")
    assert got["names"] == ["Ada", "Bo", "Ed"]                       # at work, waiting or idle here; not finished, stopped or elsewhere
    assert 'data-job="a"' in got["html"] and "Cutting the reels" in got["html"] and "waits: Needs a word" in got["html"] and got["none"] == ""
