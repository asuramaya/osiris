# ruff: noqa: E501
"""Global under what waits: what finished or failed since the person last looked, one line each (globalpage.js).
Nothing is guessed from words: Failed only for a listed failure, Done only for an agent whose own state is finished."""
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
global.homeAgo=()=>'2 hours ago'; const g=require(@@); Object.assign(global,{glHtml:g.glHtml,glLook:g.glLook,glLooked:g.glLooked}); const o=require(@O);"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "globalpage.js"))).replace("@O", json.dumps(str(_STATIC / "overview.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_only_listed_failures_and_finished_agents_since_the_last_look_make_lines_and_a_failure_is_no_question() -> None:
    got = _run("""
      const looked=Date.parse('2026-12-26T10:00:00Z'), now=Date.parse('2026-12-26T12:00:00Z');
      const S=(id,name,state,at,line)=>({id,name,state,at,line,project:'osiris'});
      const sessions=[S('a','Ada','finished','2026-12-26T11:00:00Z','Four reels are cut'), S('b','Bo','finished','2026-12-26T09:00:00Z','Old news'),
        S('c','Cy','working','2026-12-26T11:30:00Z','Tests stopped'), S('d','Di','stopped','2026-12-26T11:40:00Z','Stopped')];
      const fail={source:'failure',id:'x',title:'The backup service failed',command:'journalctl -n 50',project:null};
      const needs=[fail,{source:'session',id:'q',title:'May I?',project:'osiris',acts:['answer'],since:'2026-12-26T11:00:00Z'}];
      const html=g.glHtml(needs,sessions,looked,now), never=g.glHtml([],sessions,0,now), none=g.glHtml([],[],looked,now);
      return {html,never,none,asks:o.ovQuestions(needs,null,{}).map(n=>n.id),
              fin:g.glFinished(sessions,looked).map(s=>s.id)};""")
    assert got["fin"] == ["a"]                                         # not the old one, not a working or stopped one
    assert got["html"].count("rm-word done") == 1 and got["html"].count("rm-word fail") == 1
    assert "Since you last looked, 2 hours ago" in got["html"] and "Tests stopped" not in got["html"] and "Old news" not in got["html"]
    assert got["never"] == "" and got["none"] == ""                    # no "since" before the first look; nothing to say, nothing shown
    assert got["asks"] == ["q"]                                        # a failure stands as a line, not among the questions
    assert "journalctl -n 50" in got["html"] and "data-id=\"a\"" in got["html"]


@needs_node
def test_a_question_that_waits_has_answer_you_decide_and_later_in_place_and_you_decide_answers_in_one_press() -> None:
    got = _run("""
      const posts=[]; global.homePost=async(p,b)=>{posts.push([p,b]); return {ok:true,done:['tid']};};
      const ta={value:'',dataset:{key:'thread:tid'}}; const els={'ov-answer':ta};
      global.document={getElementById:i=>els[i]||null,addEventListener(){},hidden:false,activeElement:null,querySelector:()=>null};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false});
      const q={source:'thread',id:'tid',title:'Shall I go on?',project:'osiris',who:'Ada',since:'2026-12-26T10:00:00Z',acts:['answer','close']};
      global.netJson=async()=>({items:[q]}); o.OV.needs=[q];
      const html=o.ovMsgHtml(q,{kind:'global'},[],Date.now());
      await o.ovDecide('thread:tid');
      return {html,posts};""")
    for word in ("Answer</button>", "You decide</button>", "Later</button>"):
        assert word in got["html"]
    assert got["posts"] == [["/work/act", {"ids": ["tid"], "act": "answer", "text": "You decide."}]]


@needs_node
def test_coming_back_to_global_shows_what_finished_at_once_but_never_a_question_from_before() -> None:
    got = _run("""
      const box={innerHTML:'',scrollHeight:10,scrollTop:0,clientHeight:10}; const els={'talk-body':box};
      const mk=()=>{const e={innerHTML:'',dataset:{},closest:()=>null,querySelector:()=>null}; return e;};
      const flow=mk(), flash=mk(), since=mk(), now=mk();
      global.document={getElementById:i=>i==='talk-body'?box:i==='ov'?{}:i==='ov-flow'?flow:i==='ov-since'?since:i==='ov-now'?now:i==='ov-flash'?flash:null,activeElement:null,addEventListener(){},querySelector:()=>null};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false}); global.HOME_DATA={sessions:[]};
      global.talkSessions=()=>[{id:'a',name:'Ada',state:'finished',at:'2026-12-26T11:00:00Z',line:'Four reels are cut',project:'osiris'}];
      global.localStorage={getItem:()=>String(Date.parse('2026-12-26T10:00:00Z')),setItem(){}};
      o.OV.looked=Date.parse('2026-12-26T10:00:00Z'); o.OV.shell='global:'; o.OV.marked=true;
      const q={source:'thread',id:'tid',title:'Is it lit?',project:'osiris',who:'Ada',since:'2026-12-26T10:00:00Z',acts:['answer']};
      const f={source:'failure',id:'f',title:'A job failed',project:null};
      o.OV.needs=[q,f]; o.OV.fresh=false; o.overviewPaint(); const held=flow.innerHTML+since.innerHTML;
      o.OV.fresh=true; o.OV.sig={}; o.overviewPaint(); const fresh=flow.innerHTML+since.innerHTML;
      return {held,fresh};""")
    assert "Four reels are cut" in got["held"] and "Looking for what waits" in got["held"]
    assert "Is it lit?" not in got["held"] and "A job failed" not in got["held"]     # nothing that may be answered since
    assert "Is it lit?" in got["fresh"] and "A job failed" in got["fresh"]


@needs_node
def test_words_cut_with_dots_open_whole_in_place_on_a_press() -> None:
    got = _run("""
      const q={source:'thread',id:'t',title:'Faster loading between pages, so it feels instant. Tell me…',project:'osiris',who:'Ada',since:'2026-12-26T10:00:00Z',acts:['answer']};
      const key='thread:t';
      const before=o.ovMsgHtml(q,{kind:'global'},[],Date.now());
      o.OV.text[key]='Faster loading between pages, so it feels instant. Tell me when a seen page opens under 100 ms and what is left.'; o.OV.whole[key]=true; const after=o.ovMsgHtml(q,{kind:'global'},[],Date.now());
      return {before,after};""")
    assert 'data-ov="whole"' in got["before"] and "Read all" in got["before"]
    assert "what is left." in got["after"] and 'data-ov="whole"' not in got["after"]          # opened whole, nothing to press any more


@needs_node
def test_a_cut_question_nobody_picked_opens_to_its_whole_text_with_a_press() -> None:
    got = _run("""
      const box={innerHTML:'',scrollHeight:10,scrollTop:0,clientHeight:10}; const flow={innerHTML:'',dataset:{},closest:()=>null,querySelector:()=>null}, flash={innerHTML:''};
      global.document={getElementById:i=>i==='talk-body'?box:i==='ov'?{}:i==='ov-flow'?flow:i==='ov-flash'?flash:null,activeElement:null,addEventListener(){},querySelector:()=>null};
      global.TALK={project:'*'}; global.CREW={who:false}; global.matchMedia=()=>({matches:false}); global.talkSessions=()=>[];
      global.localStorage={getItem:()=>'0',setItem(){}};
      const asked=[]; global.netJson=async u=>{asked.push(u); return {text:'Faster loading between pages, so it feels instant. Tell me when a seen page opens under 100 ms and what is left.'}};
      const q={source:'thread',id:'t',title:'Faster loading between pages, so it feels instant. Tell me…',project:'osiris',who:'Ada',since:'2026-12-26T10:00:00Z',acts:['answer']};
      o.OV.shell='global:'; o.OV.needs=[q]; o.OV.fresh=true; o.OV.marked=true; o.OV.looked=1; o.OV.open['thread:t']=true;      // the line was pressed open
      o.overviewPaint(); const first=flow.innerHTML;                      // nobody picked it: the whole text is read all the same
      await new Promise(r=>setTimeout(r,20)); const read=flow.innerHTML;
      o.OV.whole['thread:t']=true; o.OV.sig={}; o.overviewPaint(); const whole=flow.innerHTML;
      return {asked,first,read,whole,picked:o.OV.cur};""")
    assert got["picked"] is None and got["asked"] == ["/needs/item?source=thread&id=t"]     # asked at the first drawing, not when picked
    assert 'data-ov="whole"' in got["first"] and "what is left." not in got["first"]
    assert "what is left." in got["whole"] and 'data-ov="whole"' not in got["whole"]


@needs_node
def test_a_waiting_agents_question_of_187_letters_stands_to_its_last_word_without_read_all() -> None:
    got = _run("""
      const text='Cy is running, then it will build the page and run all the checks. '.repeat(2) + 'Then it waits for your word on the colour of the header and the footer, and nothing else at all, thank you very much.';
      const q={source:'session',id:'cy',session:'cy',title:'Cy needs your input',text,project:'osiris',who:'Cy',since:'2026-12-26T10:00:00Z',acts:['send']};
      const html=o.ovMsgHtml(q,{kind:'global'},[{id:'cy',name:'Cy'}],Date.now());
      const long=o.ovMsgHtml(Object.assign({},q,{text:'word '.repeat(200)}),{kind:'global'},[{id:'cy',name:'Cy'}],Date.now());
      return {n:text.length, html, long};""")
    assert got["n"] >= 187 and "very much." in got["html"] and "Read all" not in got["html"] and "…" not in got["html"]
    assert "Read all" in got["long"]                                   # only where something is really cut
