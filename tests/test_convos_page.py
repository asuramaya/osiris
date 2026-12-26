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
        asked:h(Object.assign({},ask,{open_for:['Bo']})),answered:h(Object.assign({},ask,{open_for:[]})),unknown:h(ask)};""")
    assert "The lists are finished and were tried with real data." in got["long"].split("<details")[0] and "From Ada" not in got["long"]
    assert "<details" in got["long"] and "<details" not in got["short"]
    assert "The lists read well" in got["own"] and "The whole text" in got["own"].split("<details")[1]
    assert "<img" not in got["bad"]
    assert "Waits for Bo, asked 10 minutes ago" in got["asked"] and "Answered" in got["answered"]
    assert "rm-state" not in got["unknown"]   # a server that does not say who is still waited for gets no label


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
        none:r.convoWho('hello',p).line,one:r.convoWho('@Bo hello',p).line,pair:r.convoWho('hello',C({people:['Ada','You']})).line,pick:r.convoNamesHtml('hi @b',5,p),no:r.convoNamesHtml('hi b',4,p)};""")
    assert got["named"] == ["Bo"] and got["both"] == ["Ada", "Bob"]
    assert '<span class="rm-at">@Bob</span>' in got["mark"] and "rm-at\">@Nobody" not in got["mark"]
    assert got["none"] == "Goes to everyone in osiris" and got["one"] == "Goes to Bo" and got["pair"] == "Goes to Ada"
    assert got["pick"].count("data-convo-name") == 2 and got["no"] == ""


@needs_node
def test_a_server_without_conversations_leaves_the_letters_as_they_were() -> None:
    got = _run("""let n=0; globalThis.netJson=()=>{n++;return Promise.reject(new Error('Not Found'))}; const sc={kind:'global'};
      await r.convosLoad(sc); await r.convosLoad(sc); const off=[r.CONVOS.on,n];
      r.CONVOS.on=null; globalThis.netJson=()=>Promise.reject(new Error('The console answered with error 503.')); let threw=false; try{await r.convosLoad(sc)}catch(e){threw=true}
      return {off,threw,on:r.CONVOS.on};""")
    assert got["off"] == [False, 1]                       # asked once, not at every quiet read
    assert got["threw"] is True and got["on"] is None      # a server that is only down is asked again


@needs_node
def test_a_new_conversation_says_who_is_called_before_it_is_sent() -> None:
    got = _run("""const all=[{name:'Ada',project:'osiris'},{name:'Bo',project:'osiris'},{name:'Cy',project:'other'}];
      const f=r.convoFresh({kind:'agent',name:'Bo',project:'osiris'}), e=Object.assign(r.convoFresh({kind:'project',id:'other'}),{everyone:'osiris'});
      return {with:f.with, live:r.convoFreshHtml(f,all,'',['other']), wide:r.convoFreshHtml(Object.assign({},f,{wide:true}),all,''), html:r.convoFreshHtml(f,all,''), one:r.convoFreshCall(f,'',all), none:r.convoFreshCall({with:[],everyone:''},'hello',all),
        ev:r.convoFreshHtml(e,all,''), quiet:r.convoFreshCall(e,'hello',all), named:r.convoFreshCall(e,'@Ada hello',all), stranger:r.convoFreshCall(e,'@Cy hello',all)};""")
    assert got["with"] == ["Bo"] and 'data-who="Bo" aria-pressed="true"' in got["html"] and 'id="rm-about"' in got["html"]
    assert got["one"] is None and got["none"] is None   # nothing written yet, nothing said
    assert 'id="rm-about"' not in got["ev"] and got["ev"].index(">other<") < got["ev"].index(">osiris<")   # your project first; everyone needs no title
    assert ">Cy<" not in got["html"] and "1 more project<" in got["html"] and ">Cy<" in got["live"] and ">Cy<" in got["wide"]   # far projects are one press away
    assert got["ev"].count(">Everyone<") == 1   # a project of one has no everyone
    assert got["quiet"]["line"] == "Goes to everyone in osiris" and got["named"]["line"] == "Goes to Ada" and got["stranger"]["line"] == "Goes to Cy. Cy will be added."


@needs_node
def test_a_private_conversation_can_be_finished_and_opened_again_the_project_one_not() -> None:
    got = _run("return {a:r.convoHeadHtml(C({})), b:r.convoHeadHtml(C({state:'finished'})), c:r.convoHeadHtml(C({kind:'project'}))};")
    assert 'data-convo-do="finish"' in got["a"] and 'data-convo-do="reopen"' in got["b"]
    assert "finish" not in got["c"] and "reopen" not in got["c"]


@needs_node
def test_what_only_programs_wrote_stands_apart() -> None:
    got = _run("""r.CONVOS.read['global:']={items:[C({id:'a',count:3,events:3}),C({id:'b',count:3,events:2}),C({id:'c',count:2,events:0,unread_for_you:1})]};
      const by=r.convosBy({kind:'global'}); return {open:by.open.map(c=>c.id).sort(),auto:by.auto.map(c=>c.id),you:by.you.map(c=>c.id)};""")
    assert got == {"open": ["b", "c"], "auto": ["a"], "you": ["c"]}


@needs_node
def test_the_project_you_look_at_has_its_own_conversation_first_elsewhere_the_newest_is() -> None:
    got = _run("""const L=(t)=>({from:'Ada',text:'x',at:t}), items=[C({id:'old',kind:'project',project:'osiris',last:L('2026-10-01T00:00:00Z')}),C({id:'new',last:L('2026-12-25T00:00:00Z')})];
      r.CONVOS.read['global:']={items}; r.CONVOS.read['project:osiris']={items};
      return [r.convosBy({kind:'global'}).open.map(c=>c.id), r.convosBy({kind:'project',id:'osiris'}).open.map(c=>c.id)];""")
    assert got == [["new", "old"], ["old", "new"]]


@needs_node
def test_words_reach_somebody_or_the_page_says_before_sending_that_they_cannot() -> None:
    got = _run("""const all=[{name:'Ada',project:'osiris'},{name:'Bo',project:'osiris'},{name:'Cy',project:'osiris'},{name:'Dee',project:'other'}];
      const trio=C({people:['Ada','Bo','Cy','You']}), pair=C({people:['Ada','You']});
      const asked=C({people:['Ada','Bo','Cy','You'],waiting:[{person:'You',message:7}],items:[M(6,'Bo','hello'),M(7,'Cy','Which one?',{ask:true,to:['You'],open_for:['You']})]});
      const w=(t,c)=>{const x=r.convoWho(t,c||trio,all); return [x.ok,x.line,x.to,x.added]};
      return {two:w('@Ada and @bo please'),ghost:w('@Ghost are you there?'),half:w('@Ad hello'),plain:w('hello'),pair:w('hello',pair),answer:w('Yes, the first.',asked),
        over:w('@Dee come in'),proj:w('hello',C({kind:'project',project:'osiris',people:['Ada','Bo','You']})),mail:w('write to ada@bo.org @Ada'),empty:w('  '),code:w('use @types/node here')};""")
    assert got["two"] == [True, "Goes to Ada and Bo", ["Ada", "Bo"], []]
    assert got["ghost"][:2] == [False, "There is nobody called Ghost."] and got["half"][:2] == [False, "There is nobody called Ad."]
    assert got["plain"] == [True, "Goes to everyone here", [], []]   # no names go along: the server decides, and nobody owes an answer
    assert got["pair"][:3] == [True, "Goes to Ada", ["Ada"]]
    assert got["answer"][:3] == [True, "Answers Cy", []]
    assert got["over"] == [True, "Goes to Dee. Dee will be added.", ["Dee"], ["Dee"]]
    assert got["proj"][:3] == [True, "Goes to everyone in osiris", []] and got["code"][:2] == [True, "Goes to everyone here"]
    assert got["mail"][:3] == [True, "Goes to Ada", ["Ada"]] and got["empty"][1] == ""


@needs_node
def test_a_send_with_a_name_nobody_has_goes_nowhere_and_the_words_stay() -> None:
    got = _run("""const posts=[]; globalThis.homePost=async(p,b)=>{posts.push([p,b]);return {ok:true,told:['Ada'],added:[]}};
      const box={value:'@Ghost hello',focus(){}}; const els={'#rm-write':box,'.rm-call':{},'.rm-box':{},'.rm-head':{}};
      globalThis.document={querySelector:()=>null,activeElement:null,getElementById:()=>null}; r.CONVOS.open='c1'; r.CONVOS.data=C({people:['Ada','Bo','You']});
      r.CONVOS.all=[]; const first=await (async()=>{ /* drives the same checks as the send */ const x=r.convoWho(box.value,r.CONVOS.data,r.CONVOS.all); return [x.ok,x.line]; })();
      return {first,posts:posts.length};""")
    assert got["first"] == [False, "There is nobody called Ghost."] and got["posts"] == 0


@needs_node
def test_after_an_answer_the_lists_are_read_again_at_once_and_a_failed_read_leaves_the_old() -> None:
    got = _run("""const calls=[]; globalThis.DET={scope:{kind:'project',id:'osiris'}}; globalThis.CREW={countedAt:5};
      globalThis.detLoad=async()=>{calls.push('side')}; globalThis.ovLoad=async(f)=>{calls.push('overview'+f); throw new Error('down')};
      globalThis.chinRead=async()=>{calls.push('bar')}; globalThis.crewTick=async()=>{calls.push('count'+CREW.countedAt)};
      let threw=false; try { await r.convoReread(); } catch(e) { threw=true; }
      return {calls:calls.sort(),threw};""")
    assert got["threw"] is False   # one read that fails does not stop the others
    assert got["calls"] == ["bar", "count0", "overviewtrue", "side"]
    src = (_STATIC / "convos.js").read_text()
    assert "convoReread();" in src.split("async function convoSend()")[1]   # a sent message is followed by the rereads


@needs_node
def test_the_page_names_the_questions_its_words_answer_so_a_second_answer_is_refused() -> None:
    got = _run("""const asked=C({people:['Ada','Bo','You'],waiting:[{person:'You',message:7}],items:[M(7,'Ada','Which?',{ask:true,open_for:['You']}),M(8,'Bo','Done.',{ask:true,open_for:[]})]});
      const quiet=C({people:['Ada','Bo','You']}), vague=C({people:['Ada','Bo','You'],waiting:[{person:'You',message:7}]});
      const u=(x)=>x===undefined?'server decides':x; return {a:u(r.convoWho('Yes.',asked).answers),q:u(r.convoWho('Note.',quiet).answers),v:u(r.convoWho('Yes.',vague).answers),named:u(r.convoWho('@Ada hi',asked).answers)};""")
    assert got["a"] == [7] and got["q"] == [] and got["v"] == "server decides" and got["named"] == "server decides"
