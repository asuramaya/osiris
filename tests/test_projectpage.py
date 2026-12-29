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
      const answers={'/projects/shed/conversation?look=1&said=1':{id:7},'/conversations/7?limit=40&bare=1':{items:[Q],older:null,total:1}};
      global.heldRead=async(url,draw)=>{asked.push(url); const c=answers[url]; if(url.includes('limit') && r.PP.seen.shed && r.PP.seen.shed.items.length) {} 
        if(draw && url.includes('limit') && r.PP.heldBefore) draw(JSON.parse(JSON.stringify({items:[Object.assign({},Q)],older:null,total:1})),true);
        await new Promise(x=>setTimeout(x,20)); if(draw) draw(c,false); return c;};
      global.heldGet=()=>null; global.netJson=async u=>answers[u];
      global.ppStands=undefined;
      await r.ppRead('shed'); const first=r.PP.items.map(m=>!!m.open_for);
      r.PP.project='shed'; r.ppLeave(box); TALK.project='barn'; r.PP.project='barn'; r.PP.ready=false; r.PP.items=[];
      TALK.project='shed'; r.PP.heldBefore=true; r.PP.id=0; r.PP.project='';
      const p=r.ppRead('shed'); const sync=[r.PP.ready, r.PP.items.map(m=>!!m.open_for)]; await p;
      return {first, sync, numberAsks:asked.filter(u=>u.startsWith('/projects/shed/conversation')).length, ids:r.PP.ids};""")
    assert got["first"] == [True]                                  # the fresh read says the question still waits
    assert got["sync"] == [True, [False]]                          # a project seen before stands in the same moment, not as waiting
    assert got["numberAsks"] == 1 and got["ids"] == {"shed": 7}    # the number is asked once and kept


@needs_node
def test_the_line_at_the_top_says_who_does_what_in_the_project_and_a_name_opens_that_agent() -> None:
    got = _run("""
      const S=(id,name,state,project,line,x)=>Object.assign({id,name,state,project,line,open:true},x||{});
      const list=[S('a','Ada','working','Shed','Cutting the reels'), S('b','Bo','waiting','shed','Needs a word'), S('c','Cy','finished','shed','Done'),
        S('d','Di','working','barn','Elsewhere'), S('e','Ed','idle','repo:shed','',{open:true}), S('f','Fy','stopped','shed','')];
      return {names:r.ppCrew(list,'shed').map(s=>s.name), html:r.ppCrewHtml(list,'shed'), none:r.ppCrewHtml(list,'quay')};""")
    assert got["names"] == ["Ada"]                                   # only who is at work here: waiting and idle are said by the list, not by this line
    assert 'data-job="a"' in got["html"] and "Cutting the reels" in got["html"] and "waits" not in got["html"] and "Needs a word" not in got["html"] and "idle" not in got["html"] and got["none"] == ""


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


@needs_node
def test_the_box_leaves_out_agents_without_a_name_and_offers_no_choice_when_one_agent_is_left() -> None:
    got = _run("""
      const box={dataset:{},set innerHTML(h){box.html=h;}}; const ta={dataset:{},value:'',focus(){},setSelectionRange(){}};
      global.document={activeElement:null,getElementById:i=>i==='talk-box'?box:i==='pp-say'?ta:null}; global.TALK={project:'alpha'};
      const P=r.PP; P.project='alpha'; P.ready=true;
      P.items=[M(1,'You',['Rho','An agent without a name'],'x'), M(2,'An agent without a name',['You'],'y')];
      const names=r.ppNames(P.items); r.ppBox(); const one=box.html;
      P.items=P.items.concat([M(3,'Sol',['You'],'z')]); box.dataset={}; r.ppBox();
      return {names, one, two:box.html, all:r.ppNames(P.items)};""")
    assert got["names"] == ["Rho"] and "pp-to-line" not in got["one"] and "pp-say" in got["one"]   # one agent: nothing to choose
    assert got["all"] == ["Rho", "Sol"] and "pp-to-line" in got["two"] and "without" not in got["two"]


@needs_node
def test_lines_between_the_same_two_agents_that_follow_each_other_stand_as_one_line_that_opens_to_every_one() -> None:
    got = _run("""
      const at=h=>'2026-12-25T'+h+':00:00Z';
      const items=[M(1,'Cy',['Dee'],'Please look at the lists.',{at:at('09')}), M(2,'Cy',['Dee'],'Also the titles.',{at:at('10')}),
        M(3,'Dee',['Cy'],'The lists are done.',{at:at('11')}), M(4,'Ada',['Bo'],'Something else.',{at:at('11')}),
        M(5,'Cy',['Dee'],'One more thing, much later.',{at:at('20')}), M(6,'Bo',['You'],'Shall I?',{at:at('21'),ask:true,open_for:['You']}),
        M(7,'Cy',['Dee'],'And a day later.',{at:'2026-12-26T09:00:00Z'})];
      const runs=r.ppRuns(r.ppThreads(items), Date.parse('2026-12-26T12:00:00Z')).map(x=>x.one?['one',x.one.m.id]:x.list.map(t=>t.m.id));
      const html=r.ppFlowHtml(items, Date.parse('2026-12-26T12:00:00Z'));
      return {runs, runCount:(html.match(/pp-run"/g)||[]).length, three:/3 messages, newest from Dee/.test(html), all:[1,2,3,4,5,7].every(i=>html.includes('data-pp-id="'+i+'"'))};""")
    assert got["runs"][0] == [1, 2, 3] and got["runs"][1] == [4]          # the same two agents, close in time, one day: one line
    assert got["runCount"] == 1 and got["three"]                           # a single line is not made a group
    assert got["all"]                                                      # every one of them is still there to open


@needs_node
def test_the_same_words_are_made_into_markdown_once_however_often_the_page_is_drawn() -> None:
    got = _run("""
      let made=0; global.talkMarkdown=t=>{made++; return '<p>'+t+'</p>'};
      const items=[M(1,'You',['Bo'],'Is the **tea** ready?'), M(2,'Bo',['You'],'Yes.')];
      const a=r.ppFlowHtml(items,Date.now()), b=r.ppFlowHtml(items,Date.now()), c=r.ppFlowHtml(items.concat([M(3,'Bo',['You'],'More.')]),Date.now());
      return {made, same:a===b, grew:c.includes('More.')};""")
    assert got["made"] == 3 and got["same"] and got["grew"]       # three different texts, each made once over three drawings


def test_the_line_of_who_does_what_stands_still_under_the_head() -> None:
    css = (_STATIC / "projectpage.css").read_text()
    rule = next(line for line in css.splitlines() if line.startswith(".pp-top {"))
    assert "position: sticky" in rule and "top: -16px" in rule   # the box has 16px of padding above: it sticks over it and "flex-wrap: nowrap" in rule and "overflow-x: auto" in rule


@needs_node
def test_a_program_is_left_out_of_who_the_box_writes_to_by_what_the_server_says_of_its_writer() -> None:
    got = _run("""
      const items=[M(1,'Undelivered',['Ada'],'Not delivered yet.',{program:true}), M(2,'Ada',['Undelivered'],'ok'), M(3,'Bo',['Ada'],'hi')];
      return {names:r.ppNames(items), without:r.ppNames(items.map(m=>Object.assign({},m,{program:undefined})))};""")
    assert got["names"] == ["Ada", "Bo"] and "Undelivered" in got["without"]     # left out by the flag the server sets, not by a list of names


@needs_node
def test_a_line_takes_the_title_the_server_made_before_making_one_itself() -> None:
    got = _run("""
      const m=M(1,'Cy',['Ada'],'Cy: NEW JOB, start now. Go through the roofs.',{line:'Go through the roofs'});
      const own=M(2,'Cy',['Ada'],'Cy: the shed plan is ready. More.');
      return {served:r.ppFirst(m), own:r.ppFirst(own)};""")
    assert got["served"] == "Go through the roofs" and "shed plan" in got["own"]


@needs_node
def test_a_project_is_only_looked_for_and_gets_its_conversation_when_it_has_none_yet() -> None:
    got = _run("""
      const asked=[]; global.document={getElementById:()=>null,activeElement:null}; global.netNow=()=>0;
      const made={'/projects/shed/conversation?look=1&said=1':{id:7,said:{items:[M(1,'Bo',['You'],'Hello.')],older:null}},'/projects/barn/conversation?look=1&said=1':{id:null},'/projects/barn/conversation':{id:8}}, put=[]; global.heldPut=u=>put.push(u);
      global.heldGet=()=>null; global.heldRead=async(url,draw)=>{asked.push(url); const c=made[url]||{items:[],older:null}; if(draw) draw(c,false); return c;};
      global.TALK={project:'shed'}; await r.ppRead('shed'); const shed=r.PP.items.map(m=>m.text); global.TALK={project:'barn'}; await r.ppRead('barn');
      return {shed, put, asked, ids:r.PP.ids, ready:r.PP.ready};""")
    assert got["asked"] == ["/projects/shed/conversation?look=1&said=1", "/projects/barn/conversation?look=1&said=1",
                            "/projects/barn/conversation", "/conversations/8?limit=40&bare=1"]
    assert got["shed"] == ["Hello."] and got["put"] == ["/conversations/7?limit=40&bare=1"]     # the messages came with the number
    assert got["ids"] == {"shed": 7, "barn": 8} and got["ready"]


def test_the_line_of_who_does_what_has_a_label_and_each_doing_ends_at_a_word() -> None:
    got = _run("""
      const S=(id,name,line)=>({id,name,state:'working',project:'shed',line,open:true});
      return r.ppCrewHtml([S('a','Ada','Landing the new reels on a branch of their own, with every test run twice')],'shed');""")
    assert got.startswith('<span class="pp-label">Right now</span>') and "\u2026" in got and "twice" not in got and "run tw" not in got


def test_a_project_nobody_made_is_said_so_and_not_asked_for_again() -> None:
    js = (_STATIC / "projectpage.js").read_text()
    assert "There is no project by that name." in js and "none: /no such project|no project of that name/i" in js
    assert "(PP.failed.none || Date.now() - PP.failed.at < 8000)" in js        # no 8 second window for it: it is not asked again


@needs_node
def test_story_and_answer_stand_side_by_side_under_a_question() -> None:
    got = _run("""
      global.PP={pick:null,open:{}}; const q=M(5,'Ada',['You'],'Is the lamp in the yard bright enough?',{ask:true,open_for:['You']});
      return {ask:r.ppFullHtml({m:q,replies:[]},Date.now()), plain:r.ppFullHtml({m:M(6,'Bo',['Ada'],'Fine.'),replies:[]},Date.now())};""")
    assert got["ask"].count('class="pp-acts"') == 1 and got["ask"].index("Story</button>") < got["ask"].index(">Answer</button>")
    assert got["plain"].count('class="pp-acts"') == 1 and "Answer</button>" not in got["plain"]


@needs_node
def test_a_question_can_be_put_off_or_given_back_inside_the_project_page() -> None:
    got = _run("""
      global.PP=r.PP; r.PP.pick=null; r.PP.open={}; r.PP.later=null;
      const q=M(5,'Ada',['You'],'Is the lamp in the yard bright enough?',{ask:true,open_for:['You']});
      const shut=r.ppFullHtml({m:q,replies:[]},Date.now()); r.PP.later=5; const open=r.ppFullHtml({m:q,replies:[]},Date.now());
      const plain=r.ppFullHtml({m:M(6,'Bo',['Ada'],'Fine.'),replies:[]},Date.now());
      const sent=[]; global.document={getElementById:()=>null,activeElement:null}; global.netNow=()=>0; global.heldPut=()=>{}; global.heldGet=()=>null;
      global.heldRead=async()=>({id:7,said:{items:[],older:null}}); r.PP.project='shed'; global.TALK={project:'shed'};
      global.homePost=async(path,body)=>{ sent.push([path,body]); return path==='/needs/later' ? {done:['request:5'],words:'until tomorrow'} : {done:['request:5']}; };
      await r.ppLater('5','tomorrow'); await r.ppDecide('5');
      return {shut,open,plain,sent,said:r.PP.said};""")
    assert got["shut"].count("data-pp=\"decide\"") == 1 and got["shut"].count("data-pp=\"later\"") == 1 and "data-pp=\"when\"" not in got["shut"]
    assert got["open"].count("data-pp=\"when\"") == 4 and 'data-when="tomorrow"' in got["open"]
    assert "You decide" not in got["plain"] and "Later" not in got["plain"]       # only a question waiting for the person has them
    assert got["sent"][0][0] == "/needs/later" and got["sent"][0][1]["items"] == [{"source": "request", "id": "5"}] and got["sent"][0][1]["when"] == "tomorrow"
    assert got["sent"][1] == ["/needs/decide", {"keys": ["request:5"]}]
    assert got["said"]["ok"] and got["said"]["text"].startswith("Handed back")


@needs_node
def test_the_box_writes_to_the_lead_of_a_project_when_it_has_one_and_nobody_was_written_to_yet() -> None:
    got = _run("""
      const S=(id,name,project)=>({id,name,project,state:'working'});
      const sessions=[S('a','Ada','shed'),S('b','Bo','shed'),S('c','Cy','barn')], roles={a:{role:'leader'},b:{role:'worker',leader:'a'},c:{role:'leader'}};
      const two=[S('a','Ada','shed'),S('b','Bo','shed')], both={a:{role:'leader'},b:{role:'leader'}};
      const said=[M(1,'You',['Bo'],'Hello.')];
      return {lead:r.ppLead(sessions,roles,'shed'), barn:r.ppLead(sessions,roles,'barn'), none:r.ppLead(sessions,{},'shed'), two:r.ppLead(two,both,'shed'),
              fresh:r.ppDefaultTo([],['Ada','Bo'],'Ada'), written:r.ppDefaultTo(said,['Ada','Bo'],'Ada'), nolead:r.ppDefaultTo([],['Ada','Bo'],''),
              gone:r.ppDefaultTo([],['Bo'],'Ada')};""")
    assert got["lead"] == "Ada" and got["barn"] == "Cy" and got["none"] == "" and got["two"] == ""      # one lead or none
    assert got["fresh"] == ["Ada"] and got["written"] == ["Bo"] and got["nolead"] == [] and got["gone"] == []
