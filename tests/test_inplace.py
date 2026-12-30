# ruff: noqa: E501
"""Helpers and commands without dead ends (inplace.js): a command opens in place with what it printed and a Stop, and is
never a page; a helper opens like a conversation with its path in the head, one plain line in its box, and one way on when
it has ended."""
from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.api.app import create_app
from src.orchestrator import agent_status, conversation

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")
SAME = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin", "content-type": "application/json"}


def _node(body: str) -> Any:
    assert _NODE is not None
    head = (f"const r=require({json.dumps(str(_STATIC / 'inplace.js'))});const c=require({json.dumps(str(_STATIC / 'conversation.js'))});"
            "global.netNow=()=>Date.parse('2026-12-26T12:00:00Z');global.sideLong=(a,b)=>Math.round((Date.parse(b)-Date.parse(a))/60000)+' min';"
            "const t0=Date.parse('2026-12-26T11:50:00Z')/1000;const calls=[];global.netJson=async u=>{calls.push(['GET',u]);return {text:'612 passed\\n<b>x</b>',running:true,command:'pytest -q'}};"
            "global.fetch=async(u,o)=>{calls.push(['POST',String(u),o&&o.body]);return {ok:true,status:200,json:async()=>({ok:true,detail:'Delivered.'}),text:async()=>'{\"ok\":true}'}};"
            "global.setInterval=()=>1;global.clearInterval=()=>{};global.document={getElementById:()=>null,querySelectorAll:()=>[],addEventListener(){}};")
    done = subprocess.run([_NODE, "-e", head + body], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_a_command_opens_in_place_with_what_it_printed_and_a_stop_only_while_it_runs() -> None:
    got = _node(
        "const run={id:'s1',kind:'shell',name:'Run <tests>',running:true,started:t0,command:'pytest -q\\nsecond'}, done=Object.assign({},run,{running:false,ended:t0+240});"
        "const shut=r.inplaceCmdHtml(run,'j1');r.INPLACE.open.s1='j1';"
        "const open=r.inplaceCmdHtml(run,'j1',{where:'Ada',go:'Ada'}), fin=r.inplaceCmdHtml(done,'j1'), li=r.inplaceCmdHtml(run,'j1',{tag:'li'});"
        "process.stdout.write(JSON.stringify({shut,open,fin,li}))")
    assert 'aria-expanded="false"' in got["shut"] and "data-cmd-out" not in got["shut"] and "data-inplace-stop" not in got["shut"]   # closed: one line
    assert 'aria-expanded="true"' in got["open"] and 'data-cmd-out="s1"' in got["open"] and 'data-inplace-stop="s1"' in got["open"]   # open: its output place and Stop
    assert "Run &lt;tests&gt;" in got["open"] and "<tests>" not in got["open"] and "pytest -q" in got["open"] and "second" not in got["open"]
    assert "Go to Ada" in got["open"] and "data-inplace-go" in got["open"]
    assert "data-inplace-stop" not in got["fin"] and "ran 4 min" in got["fin"] and "finished" in got["fin"]                       # ended: no Stop
    assert got["li"].startswith('<li class="rm-cmd open"') and got["open"].startswith('<div class="rm-cmd open"')


@needs_node
def test_opening_a_command_reads_its_output_and_the_text_is_written_as_text() -> None:
    got = _node(
        "const el={dataset:{cmdOut:'s1'},textContent:'',scrollTop:0,clientHeight:50,scrollHeight:50};global.document.querySelectorAll=()=>[el];"
        "r.inplaceCmdToggle('j1','s1');"
        "(async()=>{await new Promise(x=>setTimeout(x,20));const open=!!r.INPLACE.open.s1;r.inplaceFill(document);"
        "r.inplaceCmdToggle('j1','s1');process.stdout.write(JSON.stringify({open,text:el.textContent,calls,after:!!r.INPLACE.open.s1}));process.exit(0)})()")
    assert got["open"] is True and got["after"] is False                       # a press opens it, a second press closes it
    assert ["GET", "/sessions/j1/shells/s1"] in got["calls"]
    assert got["text"] == "612 passed\n<b>x</b>"                              # textContent: tags in the output stay text


@needs_node
def test_stop_asks_the_agent_through_its_own_route_once_and_says_what_happened() -> None:
    got = _node(
        "global.HOME_DATA={sessions:[{id:'j1',name:'Ada',can:['send']}]};global.talkSessions=()=>HOME_DATA.sessions;"
        "CREWSET=0;global.CREW={live:{sessions:{j1:{children:[{id:'s1',kind:'shell',name:'Tests',running:true,started:t0}]}}}};"
        "(async()=>{const a=r.inplaceCmdStop('j1','s1');const b=r.inplaceCmdStop('j1','s1');await Promise.all([a,b]);"
        "process.stdout.write(JSON.stringify({posts:calls.filter(x=>x[0]==='POST'),said:r.INPLACE.said.s1}));process.exit(0)})()")
    assert len(got["posts"]) == 1 and got["posts"][0][1].endswith("/sessions/j1/shells/s1/stop")     # one press, one request
    assert got["said"] == "Asked Ada to stop Tests."


@needs_node
def test_finished_commands_go_by_themselves_after_an_hour_and_when_cleared() -> None:
    got = _node(
        "global.sideClearedHas=(j,i)=>i==='cleared';"
        "const now=Date.parse('2026-12-26T12:00:00Z')/1000, k=(id,x)=>Object.assign({id,kind:'shell',name:id,running:false,started:now-9000,ended:now-60},x);"
        "global.CREW={live:{sessions:{j:{children:[k('run',{running:true,ended:null}),k('fresh',{}),k('old',{ended:now-7200}),k('cleared',{}),k('h',{kind:'helper'})]}}}};"
        "process.stdout.write(JSON.stringify({ids:r.inplaceShells('j').map(c=>c.id),strip:r.inplaceStripHtml('j'),none:r.inplaceStripHtml('nobody')}))")
    assert got["ids"] == ["run", "fresh"]                                       # a helper is not a command; the old one is gone
    assert 'class="rm-cmd' not in got["strip"] and "2 commands, 1 running" in got["strip"] and 'data-head="helpers"' in got["strip"]   # several are one line that opens the list
    assert got["none"] == ""


@needs_node
def test_a_helper_that_ends_while_open_swaps_its_box_for_the_one_way_on_and_the_path_has_every_way_back() -> None:
    got = _node(
        "global.homeCan=(a,w)=>(a.can||[]).includes(w);"
        "const talk=(extra)=>Object.assign({job:'j1',sub:{kind:'helper',id:'h1'},drafts:{},handed:{'j1/h1':[]},helperInfo:{way:[{id:'p2',name:'Middle'},{id:'p1',name:'Top'}]}},extra||{});"
        "global.CREW={live:{sessions:{j1:{children:[{id:'h1',kind:'helper',running:true}]}}}};"
        "const live=c.talkHelperBoxHtml({id:'j1',of:'Ada',can:['send']},talk());const was=r.inplaceHelperEnded(talk());"
        "global.CREW={live:{sessions:{j1:{children:[{id:'h1',kind:'helper',running:false}]}}}};"
        "const end=c.talkHelperBoxHtml({id:'j1',of:'Ada',can:['send']},talk());"
        "const gone=(global.CREW={live:{sessions:{j1:{children:[]}}}},r.inplaceHelperEnded(talk()));global.CREW={live:null};const unknown=r.inplaceHelperEnded(talk());"
        "const path=r.inplacePathSteps({of:'Ada'},talk(),'<s/>');"
        "process.stdout.write(JSON.stringify({live,was,end,gone,unknown,path}))")
    assert got["was"] is False and "<textarea" in got["live"] and "You can write to this helper." in got["live"]
    assert "<textarea" not in got["end"] and "Go on in Ada's conversation" in got["end"] and 'data-job="j1"' in got["end"]   # the one thing that works
    assert got["gone"] is True and got["unknown"] is False                      # aged out of the tree: ended; tree not read yet: not said
    steps = got["path"].split("<s/>")
    assert 'data-job="j1"' in steps[1] and "Ada" in steps[1]                    # the agent, then the helpers that started it, nearest the helper last
    assert 'data-id="p1"' in steps[2] and 'data-id="p2"' in steps[3] and len(steps) == 4


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    monkeypatch.setattr(conversation, "find_job", lambda job: {"sessionId": "x"} if job == "sess1" else None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)), base_url="http://127.0.0.1", headers=SAME) as c:
        yield c


async def test_stop_for_a_command_goes_to_its_agent_only_while_it_runs(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[tuple[str, str]] = []

    async def fake(session: str, text: str, sender: str | None = None, **_: Any) -> tuple[bool, str]:
        said.append((session, text))
        return True, "Delivered."

    monkeypatch.setattr("src.orchestrator.home_actions.send", fake)
    shells = {"run1": {"id": "run1", "name": "Tests", "command": "pytest", "running": True, "text": "", "cut": False},
              "done1": {"id": "done1", "name": "Old", "command": "ls", "running": False, "text": "", "cut": False}}
    monkeypatch.setattr(agent_status, "shell_output", lambda state, shell: shells.get(shell))
    ok = (await client.post("/sessions/sess1/shells/run1/stop", json={})).json()
    assert ok["ok"] is True and said == [("sess1", agent_status.shell_stop_words("Tests", "run1"))]
    assert "TaskStop" in said[0][1] and "run1" in said[0][1]
    ended = (await client.post("/sessions/sess1/shells/done1/stop", json={})).json()
    assert ended["ok"] is False and ended["detail"] == "It has already finished." and len(said) == 1   # nothing is sent for one that ended
    assert (await client.post("/sessions/sess1/shells/none/stop", json={})).status_code == 404
    assert (await client.post("/sessions/other/shells/run1/stop", json={})).status_code == 404


@needs_node
def test_the_running_tab_opens_a_command_in_its_line_goes_without_pages_and_drops_the_finished_after_an_hour() -> None:
    assert _NODE is not None
    script = (
        f"const s=require({json.dumps(str(_STATIC / 'side.js'))});const r=require({json.dumps(str(_STATIC / 'inplace.js'))});Object.assign(global,r);"
        "const store={};global.localStorage={getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=v}};"
        "const now=Date.parse('2026-12-26T12:00:00Z');global.netNow=()=>now;global.sideLong=(a,b)=>Math.round((Date.parse(b)-Date.parse(a))/60000)+' min';"
        "const kid=(id,x)=>Object.assign({id,kind:'shell',name:'Cmd '+id,running:false,started:now/1000-900,ended:now/1000-300},x);"
        "const kids=[kid('a',{running:true,ended:null}),kid('b',{}),kid('c',{ended:now/1000-4000}),{id:'h1',kind:'helper',name:'Look',running:false,started:now/1000-900,ended:now/1000-4000}];"
        "const ctx={live:{sessions:{j:{children:kids}}},sessions:[{id:'j',name:'Ada',project:'yard',can:['send']}],startable:[]};"
        "const st={scope:{kind:'agent',id:'j',name:'Ada'},base:{kind:'agent',id:'j',name:'Ada'},data:{},filter:'running',loaded:true,size:3};global.document={getElementById:()=>null};"
        "const run=s.sideRunning(st,ctx), ids=run.on.filter(x=>x.raw&&x.raw.id).map(x=>x.raw.id);"
        "const cmd=run.on.find(x=>x.raw&&x.raw.id==='a'), closed=s.sideEntryHtml(cmd,st,now); r.INPLACE.open.a='j'; const open=s.sideEntryHtml(cmd,st,now);"
        "st.sel=cmd.key; const cur=s.sideCurrent(st,ctx);"
        "const html=s.sideHtml(st,ctx,now);"
        "process.stdout.write(JSON.stringify({ids,closed,open,cur,sel:st.sel,opened:!!r.INPLACE.open.a,foot:html.foot,list:html.list,held:html.held}));process.exit(0)")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["ids"] == ["a", "b"]                                             # the helper and the command that ended over an hour ago are gone from the list
    assert got["closed"].startswith('<li class="rm-cmd"') and 'data-inplace-cmd="a"' in got["closed"] and "data-crew" not in got["closed"]   # a press opens it in its line, not in the middle
    assert 'data-inplace-stop="a"' in got["open"] and 'data-cmd-out="a"' in got["open"]
    assert got["cur"] is None and got["sel"] is None and got["opened"] is True    # an old address of a command opens it in its line, never a page
    assert got["held"] == 3 and "Back to the list" not in got["foot"]             # three lines (a, heading, b), no pager


def test_a_helpers_answer_by_the_handback_call_stands_as_its_own_last_words() -> None:
    line = json.dumps({"type": "assistant", "timestamp": "2026-12-26T10:00:00Z", "isSidechain": True, "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "SubagentHandback", "input": {"message": "## Answer\n\n1. It is safe."}}]}}).encode()
    items, _ = conversation.parse_line(5, line, helper=True)
    assert len(items) == 1 and items[0]["who"] == "agent" and items[0]["text"].startswith("## Answer") and items[0]["report"] is True and items[0]["tool"] is None
    mine, _ = conversation.parse_line(5, line, helper=False)                      # in an agent's own record the call is not a report
    assert mine == []
    empty = json.dumps({"type": "assistant", "isSidechain": True, "message": {"content": [
        {"type": "tool_use", "id": "t2", "name": "SubagentHandback", "input": {"message": "  "}}]}}).encode()
    again, _ = conversation.parse_line(6, empty, helper=True)
    assert again and again[0]["who"] == "tool"                                      # an empty hand-back stays an ordinary step


def test_a_running_command_with_no_output_file_says_it_cannot_be_read_yet_and_a_finished_one_without_is_gone(tmp_path: Path) -> None:
    sid = "0a1b2c3d-0000-4000-8000-00000000abcd"
    state = {"sessionId": sid, "fan": [{"id": "fg1", "kind": "shell", "label": "pytest -q tests"},
                                       {"id": "done1", "kind": "shell", "label": "ls", "doneAt": 5}]}
    run = agent_status.shell_output(state, "fg1", tmp_path)
    assert run is not None and run["running"] is True and run["readable"] is False and run["text"] == "" and run["command"] == "pytest -q tests"
    assert agent_status.shell_output(state, "done1", tmp_path) is None                  # finished and gone: no such output
    out = tmp_path / "x" / sid / "tasks"
    out.mkdir(parents=True)
    (out / "fg1.output").write_text("tick 1\n")
    seen = agent_status.shell_output(state, "fg1", tmp_path)
    assert seen is not None and seen["readable"] is True and seen["text"] == "tick 1\n"


@needs_node
def test_the_strip_leaves_out_a_command_that_is_a_running_step_of_the_chat_and_the_words_of_an_empty_output() -> None:
    got = _node(
        "global.CREW={live:{sessions:{j1:{children:[{id:'fg',kind:'shell',name:'Tests',running:true,started:t0,command:'pytest -q\\nmore'},{id:'bg',kind:'shell',name:'Watch',running:true,started:t0,command:'tail -f log'}]}}}};"
        "global.TALK=c.TALK;Object.assign(c.TALK,{job:'j1',items:[{id:'a',tool:{raw:'Bash',ok:null,command:'pytest -q\\nmore'}},{id:'b',tool:{raw:'Bash',ok:true,command:'tail -f log'}}]});"
        "const strip=r.inplaceStripHtml('j1');c.TALK.items=[];const both=r.inplaceStripHtml('j1');"
        "const pre=(id,o)=>{r.INPLACE.out[id]=o;const el={dataset:{cmdOut:id},textContent:'',scrollTop:0,clientHeight:1,scrollHeight:1};global.document.querySelectorAll=()=>[el];r.inplaceFill(document);return el.textContent};"
        "process.stdout.write(JSON.stringify({strip,both,none:pre('x',{}),empty:pre('y',{text:'',running:true,readable:true}),fg:pre('z',{text:'',running:true,readable:false}),fin:pre('w',{text:'',running:false,readable:true})}))")
    assert 'data-cmd="bg"' in got["strip"] and 'data-cmd="fg"' not in got["strip"]    # the one with a running step in the chat stands there once
    assert "2 commands running" in got["both"] and 'data-cmd=' not in got["both"]      # with no step in sight there are two: one line
    assert got["none"] == "No output yet." and got["empty"] == "No output yet."
    assert "runs in the foreground" in got["fg"] and "when it ends" in got["fg"] and got["fin"] == "It printed nothing."


def test_a_command_is_named_by_the_description_its_agent_gave_the_call_found_by_its_command_line_or_its_start(tmp_path: Path) -> None:
    sid = "0a1b2c3d-0000-4000-8000-00000000abcd"
    folder = tmp_path / "projects" / "yard"
    folder.mkdir(parents=True)
    command = "cd /code/yard && git status\nsleep 30 && echo done\n" + "x" * 400
    call = {"type": "assistant", "timestamp": "2026-12-26T12:00:00Z", "message": {"content": [
        {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": command, "description": "Deploy and try the helper"}}]}}
    (folder / f"{sid}.jsonl").write_text(json.dumps(call) + "\n")
    when = datetime.fromisoformat("2026-12-26T12:00:00+00:00").timestamp() + 3
    shell = lambda label, at=when: {"id": "bfg1", "kind": "shell", "label": label, "startedAt": int(at * 1000)}   # noqa: E731
    by_words = agent_status.children({"sessionId": sid, "fan": [shell(command[:300] + "\u2026")]}, running=True, projects=tmp_path / "projects", now=when + 5)
    assert by_words[0]["name"] == "Deploy and try the helper" and by_words[0]["generic"] is False     # the same words, cut short with an ellipsis
    by_time = agent_status.children({"sessionId": sid, "fan": [shell("a line the harness shortened itself")]}, running=True, projects=tmp_path / "projects", now=when + 5)
    assert by_time[0]["name"] == "Deploy and try the helper"                                           # else by the moment it began
    unrelated = agent_status.children({"sessionId": sid, "fan": [shell("sleep 5", when + 600)]}, running=True, projects=tmp_path / "projects", now=when + 700)
    assert unrelated[0]["name"] != "Deploy and try the helper"


@needs_node
def test_a_foreground_call_is_found_by_when_it_began_not_by_its_words_and_the_report_stands_last() -> None:
    got = _node(
        "global.TALK=c.TALK;const began=Date.parse('2026-12-26T12:00:00Z');"
        "const kid={id:'fg',kind:'shell',name:'Deploy',running:true,started:began/1000+3,command:'cd /code && sleep 1\\u2026'};"
        "Object.assign(c.TALK,{job:'j1',sub:null,items:[{id:'a',at:'2026-12-26T12:00:00Z',tool:{raw:'Bash',ok:null,command:'cd /code/yard && git status\\nsleep 30'}}]});"
        "const byTime=r.inplaceStepInSight('j1',kid);"
        "c.TALK.items=[{id:'a',at:'2026-12-26T11:00:00Z',tool:{raw:'Bash',ok:null,command:'cd /code/yard && git status'}}];const late=r.inplaceStepInSight('j1',Object.assign({},kid,{command:'cd /code/yard && git status\\u2026'}));"
        "c.TALK.items=[{id:'a',at:'2026-12-26T12:00:00Z',tool:{raw:'Bash',ok:true,command:'cd /code && sleep 1'}}];const answered=r.inplaceStepInSight('j1',kid);"
        "Object.assign(c.TALK,{sub:{kind:'helper',id:'h1'}});"
        "const A={id:'1',who:'agent',report:true,text:'answer'},auto=(i)=>({id:'x'+i,kind:'automatic'});"
        "const moved=r.inplaceReportLast([{id:'0',who:'tool'},A,auto(1),auto(2)]).map(i=>i.id), same=r.inplaceReportLast([A,{id:'z',who:'tool'}]).map(i=>i.id);"
        "c.TALK.sub=null;const agent=r.inplaceReportLast([A,auto(1)]).map(i=>i.id);"
        "process.stdout.write(JSON.stringify({byTime,late,answered,moved,same,agent}))")
    assert got["byTime"] is True                                              # the words differ (several lines, a cut end), the moment does not
    assert got["late"] is True                                                # no time near, but its own command line begins the same
    assert got["answered"] is False                                           # a call that has its answer is not a running step
    assert got["moved"] == ["0", "x1", "x2", "1"] and got["same"] == ["1", "z"] and got["agent"] == ["1", "x1"]   # only in a helper, only when automatic lines trail the report


@needs_node
def test_a_call_nothing_came_back_from_for_an_hour_in_a_conversation_that_is_not_going_on_is_not_shown_as_going_on() -> None:
    got = _node("""
      global.talkSessions=()=>[{id:'j1',state:'waiting'},{id:'j2',state:'working'}];
      const old=Date.parse('2026-12-26T06:00:00Z')/1000, k=(job,s)=>({id:'c',job,running:true,started:s,name:'Using Osiris'});
      process.stdout.write(JSON.stringify({
        waiting:r.inplaceCmdHtml(k('j1',old),'j1'), working:r.inplaceCmdHtml(k('j2',old),'j2'), fresh:r.inplaceCmdHtml(k('j1',t0),'j1'),
        stale:[r.inplaceStale(k('j1',old)), r.inplaceStale(k('j2',old)), r.inplaceStale(k('j1',t0))]}));""")
    assert "no answer since" in got["waiting"] and 'home-dot finished' in got["waiting"] and "working" not in got["waiting"].split("rm-name")[0]
    assert 'home-dot working' in got["working"] and 'home-dot working' in got["fresh"] and got["stale"] == [True, False, False]


@needs_node
def test_the_strip_of_commands_waits_for_the_lines_of_the_chat_so_it_never_loses_a_row_afterwards() -> None:
    got = _node("""
      const host={dataset:{},innerHTML:'',hidden:true,querySelectorAll:()=>[]};
      global.document.getElementById=(id)=>id==='inplace-cmds'?host:null;
      global.TALK={job:'j1',project:null,sub:null,items:[]};
      r.INPLACE.kids=undefined;
      const seen=[];
      r.inplaceStripPaint&&r.inplaceStripPaint(); seen.push(host.hidden);
      global.TALK.items=[{id:'1'}]; r.inplaceStripPaint&&r.inplaceStripPaint(); seen.push(host.hidden);
      process.stdout.write(JSON.stringify({exported:!!r.inplaceStripPaint, seen}));""")
    assert got["exported"] and got["seen"][0] is True            # no lines of the chat yet: nothing is drawn that could change
