# ruff: noqa: E501
"""Conversations on the page (convos.js): the list says who is waited for, a message is one sentence with the rest folded,
what a program reports is a quiet line, only the people named are called, and what could not be sent stays in the box."""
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
_PRE = """const r=require(@@); const now=Date.parse('2026-12-25T12:00:00Z'), at='2026-12-25T11:50:00Z';
const C=(x)=>Object.assign({id:'c1',title:'Lists that read well',kind:'private',project:'osiris',people:['Ada','Bo'],state:'open',waiting:[],items:[],last:{from:'Ada',text:'Done.',at},unread_for_you:0},x);
const M=(id,from,text,x)=>Object.assign({id,from,to:[],text,at,ask:false,event:false},x);"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "convos.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(x=>process.stdout.write(JSON.stringify(x)))"],
                          capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_list_puts_the_projects_convo_first_and_says_who_is_waited_for() -> None:
    got = _run("""const sc={kind:'project',id:'osiris'}; r.CONVOS.read['project:osiris']={items:[C({id:'a',last:{from:'Ada',text:'x',at:'2026-12-25T11:59:00Z'}}),
        C({id:'b',waiting:[{person:'You',message:1}]}),C({id:'c',state:'finished',unread_for_you:3}),C({id:'d',kind:'project',title:null})]};
      const by=r.convosBy(sc); return {open:by.open.map(c=>c.id),you:by.you.map(c=>c.id),done:by.finished.map(c=>c.id),title:r.convoTitle(by.open[0]),
        waits:[r.convoWaits(C({waiting:[{person:'Bo',message:1},{person:'Bo',message:2}]})),r.convoWaits(by.you[0]),r.convoWaits(C())],row:r.convoEntryHtml(by.you[0],now)};""")
    assert got["open"] == ["d", "a", "b"] and got["you"] == ["b"] and got["done"] == ["c"]
    assert got["title"] == "osiris, everyone" and got["waits"] == ["Waits for Bo", "Waits for you", ""]
    assert "sd-amber" in got["row"] and "Ada: Done." in got["row"]


@needs_node
def test_a_message_is_one_sentence_and_the_rest_is_folded() -> None:
    got = _run("""const long='From Ada: the lists are finished and were tried with real data. '+'More about it. '.repeat(30);
      const ask=M(5,'Ada','Please look.',{ask:true,to:['Bo']}), h=(m,x)=>r.convoMsgHtml(m,C(x),now);
      return {long:h(M(1,'Ada',long)),short:h(M(2,'Ada','Yes.')),own:h(M(3,'Ada','The whole text',{headline:'The lists read well'})),bad:h(M(4,'Ada','<img src=x onerror=alert(1)>')),
        asked:h(ask,{waiting:[{person:'Bo',message:5}]}),seen:h(ask,{waiting:[{person:'Bo',message:5,seen:at}]}),answered:h(ask)};""")
    assert "The lists are finished and were tried with real data." in got["long"].split("<details")[0] and "From Ada" not in got["long"]
    assert "<details" in got["long"] and "<details" not in got["short"]
    assert "The lists read well" in got["own"] and "The whole text" in got["own"].split("<details")[1]
    assert "<img" not in got["bad"]
    assert "Bo was asked, 10 minutes ago" in got["asked"] and "seen but not answered" in got["seen"] and "Answered" in got["answered"]


@needs_node
def test_what_a_program_reports_is_one_quiet_line_in_plain_words() -> None:
    got = _run("""const E=(id,t)=>M(id,'Osiris',t,{event:true}); const c=C({items:[E(1,'deploy 4941ad27: osiris-mcp restarted and is back up. More'),E(2,'bo just compaction, new generation agent:x'),M(3,'Ada','Hello.'),E(4,'stopping; assignment 1a2b3c4d (Finish the lists): in progress')]});
      return {n:r.convoRuns(c.items).map(x=>x.m?'m':x.events.length),html:r.convoFlowHtml(c,now)};""")
    assert got["n"] == [2, "m", 1] and got["html"].count("<article") == 1 and "2 automatic notices" in got["html"]
    for words in ("A new version was put live", "Bo started again with a fresh memory", "Stopped for now, not finished: Finish the lists"):
        assert words in got["html"]


@needs_node
def test_only_the_people_named_are_called_and_it_is_said_before_sending() -> None:
    got = _run("""const p=C({kind:'project',people:['Ada','Bo','Bob','You']});
      return {named:r.convoNamed('@bo please, and mail ada@bo.org',p.people),both:r.convoNamed('(@Bob) @Ada',p.people),mark:r.convoWords('@Bob and @Nobody',p.people),
        none:r.convoCallHtml('hello',p),one:r.convoCallHtml('@Bo hello',p),pair:r.convoCallHtml('hello',C({people:['Ada','You']})),pick:r.convoNamesHtml('hi @b',5,p),no:r.convoNamesHtml('hi b',4,p)};""")
    assert got["named"] == ["Bo"] and got["both"] == ["Ada", "Bob"]
    assert '<span class="rm-at">@Bob</span>' in got["mark"] and "rm-at\">@Nobody" not in got["mark"]
    assert "nobody is called" in got["none"] and "Bo is called" in got["one"] and got["pair"] == "Ada gets this."
    assert got["pick"].count("data-convo-name") == 2 and got["no"] == ""


@needs_node
def test_a_server_without_conversations_leaves_the_letters_as_they_were() -> None:
    got = _run("""let n=0; globalThis.netJson=()=>{n++;return Promise.reject(new Error('Not Found'))}; const sc={kind:'global'};
      await r.convosLoad(sc); await r.convosLoad(sc); const off=[r.CONVOS.on,n];
      r.CONVOS.on=null; globalThis.netJson=()=>Promise.reject(new Error('The console answered with error 503.')); let threw=false; try{await r.convosLoad(sc)}catch(e){threw=true}
      return {off,threw,on:r.CONVOS.on};""")
    assert got["off"] == [False, 1]                       # asked once, not at every quiet read
    assert got["threw"] is True and got["on"] is None      # a server that is only down is asked again
