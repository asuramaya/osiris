# ruff: noqa: E501
"""What each session has going on (agent_status.py) and the page that shows it: numbers come from
the files Claude Code and the status line keep, nothing is claimed that they do not say, and only
a session's own helpers and commands can be read."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import agent_status as st

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node is not installed")
SID = "0a1b2c3d-0000-4000-8000-00000000abcd"
NOW = time.time()


def _render(root: Path, out: str, *, at: float = NOW, limits: Any = (46, 55)) -> None:
    sig = json.dumps(["/code/yard", "claude-opus-5-6", 52, 1000000, limits, "/t.jsonl"])
    (root / f"{SID}.json").write_text(json.dumps({"sig": sig, "ts": at, "out": out}))


def test_the_status_line_is_read_back_as_numbers(tmp_path: Path) -> None:
    _render(tmp_path, "\x1b]8;;http://x\x1b\\◈ ada·yard\x1b]8;;\x1b\\ \x1b[2m│\x1b[0m \x1b[2mowe 3"
                      "\x1b[0m │ \x1b[31m✉︎ 5\x1b[0m │ team 4/4\nctx 52%")
    got = st.status_line(SID, tmp_path)
    assert got == {"context": 52, "model": "claude-opus-5-6", "owes": 3, "mail": 5, "team": [4, 4],
                   "five_hour": 46, "seven_day": 55, "at": NOW}
    # a line drawn without an answer says nothing about what is owed: not zero
    _render(tmp_path, "◈ yard │ graph: no answer", limits=None)
    got = st.status_line(SID, tmp_path)
    assert got and got["owes"] is None and got["mail"] is None and got["five_hour"] is None
    assert st.status_line("../../etc/passwd", tmp_path) is None


def _session(tmp_path: Path, fan: list[dict[str, Any]], state: str = "working") -> dict[str, Any]:
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    helpers.mkdir(parents=True)
    (tmp_path / "projects" / "yard" / f"{SID}.jsonl").write_text("{}\n")
    for name, days in (("aa11", 0), ("bb22", 3)):
        (helpers / f"agent-{name}.meta.json").write_text(
            json.dumps({"description": f"Read {name}"}))
        log = helpers / f"agent-{name}.jsonl"
        log.write_text(json.dumps({"type": "assistant", "isSidechain": True, "message": {
            "role": "assistant", "content": [{"type": "text", "text": "Found it"}]}}) + "\n")
        os.utime(log, (NOW - days * 86400,) * 2)
    job = {"sessionId": SID, "state": state, "fan": fan, "updatedAt": "2026-12-23T12:00:00Z"}
    (tmp_path / "jobs" / "0a1b2c3d").mkdir(parents=True)
    (tmp_path / "jobs" / "0a1b2c3d" / "state.json").write_text(json.dumps(job))
    return job


FAN = [{"id": "sh1", "kind": "shell", "label": "pytest -q", "startedAt": 5000},
       {"id": "sh2", "kind": "shell", "label": "ls", "startedAt": 5000, "doneAt": 6000},
       {"id": "todo:1", "kind": "todo", "label": "x"}, {"id": "../x", "kind": "shell"}]


def test_running_commands_and_recent_helpers_hang_under_their_session(tmp_path: Path) -> None:
    job = _session(tmp_path, FAN)
    got = st.children(job, running=True, projects=tmp_path / "projects", now=NOW)
    assert [(c["id"], c["kind"], c["name"], c["running"]) for c in got] == [
        ("sh1", "shell", "Running tests", True), ("aa11", "helper", "Read aa11", False)]
    # a session that is not running has nothing running, whatever its file still says
    got = st.children(job, running=False, projects=tmp_path / "projects", now=NOW)
    assert [c["id"] for c in got] == ["aa11"]


def test_usage_is_the_newest_reading_and_an_old_one_is_not_shown(tmp_path: Path) -> None:
    _session(tmp_path, [])
    renders = tmp_path / "renders"
    renders.mkdir()
    where = {"jobs_root": tmp_path / "jobs", "projects": tmp_path / "projects",
             "renders": renders, "now": NOW}
    _render(renders, "✉︎ 0")
    got = st.read_status({"0a1b2c3d"}, **where)
    assert got["usage"] == {"five_hour": 46, "seven_day": 55, "at": NOW}
    assert got["sessions"]["0a1b2c3d"]["status"]["owes"] == 0
    _render(renders, "✉︎ 0", at=NOW - 7200)
    assert st.read_status({"0a1b2c3d"}, **where)["usage"] is None


def test_a_helpers_own_words_are_readable_and_stay_out_of_the_main_conversation(
        tmp_path: Path) -> None:
    from src.orchestrator import conversation

    job = _session(tmp_path, [])
    found = st.helper_transcript(job, "aa11", tmp_path / "projects")
    assert found is not None and found[1] == "Read aa11"
    page = conversation.read_page(found[0], helper=True)
    assert [i["text"] for i in page["items"]] == ["Found it"]
    assert conversation.read_page(found[0])["items"] == []
    assert conversation.events_after(found[0], 0, helper=True)[0][0][1]["text"] == "Found it"
    for bad in ("nope", "../../../jobs/x", ""):
        assert st.helper_transcript(job, bad, tmp_path / "projects") is None


def test_only_the_end_of_this_sessions_own_command_is_read(tmp_path: Path) -> None:
    job = _session(tmp_path, FAN)
    tasks = tmp_path / "tmp" / "yard" / SID / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "sh1.output").write_text("x" * st.OUTPUT_LIMIT + "\x1b[31mthe end\x1b[0m")
    got = st.shell_output(job, "sh1", tmp_path / "tmp")
    assert got and got["cut"] and got["running"] and got["text"].endswith("the end")
    (tmp_path / "secret").write_text("private")
    (tasks / "sh3.output").symlink_to(tmp_path / "secret")
    for bad in ("sh3", "sh9", "../sh1"):
        assert st.shell_output(job, bad, tmp_path / "tmp") is None


def _js(expression: str) -> Any:
    assert _NODE is not None
    script = (f"const c=require({json.dumps(str(_STATIC / 'crew.js'))});"
              "c.LIST.loaded=true;"  # the saved list view has been read
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_tree_has_every_project_agent_helper_and_who_can_be_started() -> None:
    sessions = [{"id": "j1", "name": "Ada", "project": "yard", "state": "working", "line": "<b>"}]
    seats = [{"id": "seat:1", "name": "Ada", "project": "yard"},
             {"id": "seat:2", "name": "Bo", "project": "yard"},
             {"id": "seat:3", "name": "Cy", "project": "dock"}]
    ui = {"live": {"sessions": {"j1": {"status": {"context": 90, "owes": 2, "mail": 0},
                   "children": [{"id": "h1", "kind": "helper", "name": "Look", "running": True}]}},
                   "usage": {"five_hour": 40, "seven_day": None}},
          "counts": {"yard": 7}, "said": {}, "busy": {}}
    page = _js(f"c.crewTreeHtml({json.dumps(sessions)},{json.dumps(seats)},{json.dumps(ui)},"
               "{job:'j1',sub:'h1'})")
    # one line per agent: a dot and the name; everything else is said in words in the row's title
    assert "7 open" not in page and "owes" not in page and "crew-what" not in page
    assert "Its memory is 90% full. 1 helper or command running" in page
    for glyph in ("crew-run", "crew-num", "crew-role", "ring", "\u25c6", "\u25c7", "\u2691"):
        assert glyph not in page.replace("String", ""), glyph
    assert 'class="crew-count"' not in page
    # a helper that runs stands under its agent, as a row of its own, and it is the one that is open
    assert page.count('data-crew="helper"') == 1 and 'data-of="j1" data-id="h1" aria-current="true"' in page
    assert 'class="crew-caret"' in page and 'aria-expanded="true"' in page
    assert 'aria-current="true"' not in page.split("crew-agent", 1)[0]
    # agents that are not running stand in their place, dimmed, with Start: no "not running" fold
    assert page.count('data-crew="start"') == 2 and 'data-id="seat:1"' not in page
    assert "not running</summary>" not in page
    assert "quiet" not in page and "crew-more\"" not in page
    assert "<b>" not in page and "7 days" not in page


@needs_node
def test_a_projects_work_can_be_acted_on_only_as_the_server_allows() -> None:
    work = {"piles": [{"key": "yours", "name": "Needs you", "count": 3},
                      {"key": "old", "name": "Old", "count": 0}],
            "items": [{"id": "t1", "title": "<i>Pick a name</i>", "pile": "yours", "why": "Yours.",
                       "can": ["answer", "close"]}]}
    ui = {"said": {"t1": "Closed by someone else"}, "busy": {}, "drafts": {"t1": "Mari"}}
    page = _js(f"c.crewWorkHtml({json.dumps(work)},{json.dumps(ui)},0)")
    assert 'data-act="close"' in page and 'data-act="keep"' not in page
    assert ">Mari</textarea>" in page
    assert "Closed by someone else" in page and "<i>" not in page and "more are" not in page   # the pile counts the row it shows and points nowhere
    assert "Old" not in page
    names = ["claude-opus-5-6", "claude-haiku-4-5-20251001", "claude-opus-5-6[1m]"]
    assert _js(f"{json.dumps(names)}.map(c.crewModel)") == ["Opus 5.6", "Haiku 4.5", "Opus 5.6"]


@needs_node
def test_stopping_asks_first_and_a_helper_or_an_own_window_has_no_such_button() -> None:
    def acts(can: list[str], acting: Any = None) -> str:
        row = {"id": "j1", "name": "Ada", "can": can}
        return str(_js(f"c.crewActsHtml({json.dumps(row)},{json.dumps({'acting': acting})})"))

    assert 'data-act="stop"' in acts(["send"]) and 'data-act="restart"' in acts(["send"])
    assert 'data-act="remove"' in acts(["resume"]) and 'data-act="stop"' not in acts(["resume"])
    assert acts([]) == ""
    asked = acts(["resume"], {"job": "j1", "ask": "remove"})
    assert "cannot be brought back" in asked and 'data-crew="sure"' in asked and "Cancel" in asked
    assert 'data-crew="sure"' not in acts(["send"], {"job": "other", "ask": "stop"})


@needs_node
def test_trust_is_asked_for_one_named_folder() -> None:
    seats = [{"id": "seat:3", "name": "Cy", "project": "dock"}]
    said = {"start:seat:3": {"ok": False, "detail": "x", "trust": {
        "folder": "/code/<dock>", "brings": ["tool servers: osiris"]}}}
    page = str(_js(f"c.crewTreeHtml([],{json.dumps(seats)},"
                   f"{json.dumps({'counts': {}, 'said': said, 'busy': {}})},{{}})"))
    assert "/code/&lt;dock&gt;" in page and "tool servers: osiris" in page
    assert 'data-crew="trust" data-id="seat:3"' in page and "Not now" in page


def test_a_command_nothing_could_name_is_marked_generic_so_an_overview_can_leave_it_out() -> None:
    from src.orchestrator import agent_status

    state = {"fan": [
        {"id": "b1aaaaaaa", "kind": "shell", "label": "for i in 1 2; do sleep 1; done; cd /tmp"},
        {"id": "b2aaaaaaa", "kind": "shell", "label": "pytest tests -q"}]}
    rows = {r["id"]: r for r in agent_status.children(state, running=True)}
    assert rows["b1aaaaaaa"]["name"] == "Waiting a moment" and rows["b1aaaaaaa"]["generic"] is False
    assert rows["b2aaaaaaa"]["name"] == "Running tests" and rows["b2aaaaaaa"]["generic"] is False
    state2 = {"fan": [{"id": "b3aaaaaaa", "kind": "shell", "label": "cd /tmp"}]}
    only = agent_status.children(state2, running=True)[0]
    assert only["name"] == "Running a script" and only["generic"] is True


def test_every_helper_that_is_not_running_says_when_it_ended(tmp_path: Path) -> None:
    fan = [{"id": "hp1", "kind": "agent", "label": "Read the logs", "startedAt": 5000},
           {"id": "hp2", "kind": "agent", "label": "Check the tests", "startedAt": 5000,
            "doneAt": 9000}]
    job = _session(tmp_path, fan)
    # a helper known only by its file: it began at the time on its first line, its last word is
    # when it ended
    log = tmp_path / "projects" / "yard" / SID / "subagents" / "agent-cc33.jsonl"
    log.write_text(json.dumps({"timestamp": "2026-12-23T11:59:00Z"}) + "\n" + "{}\n")
    log.with_name("agent-cc33.meta.json").write_text(json.dumps({"description": "Read cc33"}))
    os.utime(log, (NOW - 100,) * 2)
    # a first line that is broken, one with no time, and an empty file: no start is made up
    for name, text in (("dd44", "this is not json\n"), ("ee55", '{"type": "user"}\n'),
                       ("ff66", "")):
        (log.parent / f"agent-{name}.jsonl").write_text(text)
        (log.parent / f"agent-{name}.meta.json").write_text(json.dumps({"description": name}))
    got = {c["id"]: c for c in st.children(job, running=True, projects=tmp_path / "projects",
                                           now=NOW)}
    assert got["hp1"]["running"] is True and got["hp1"]["ended"] is None
    assert got["hp2"]["running"] is False and got["hp2"]["ended"] == 9      # written done
    assert got["aa11"]["running"] is False and got["aa11"]["ended"] == NOW   # its last word
    assert got["aa11"]["started"] is None               # no time on its first line: not guessed
    assert got["cc33"]["started"] == 1798027140.0 and got["cc33"]["ended"] == NOW - 100
    assert all(got[n]["started"] is None and got[n]["ended"] for n in ("dd44", "ee55", "ff66"))
    # a session that is not running: nothing runs under it; an end that is not known is not made up
    over = {c["id"]: c for c in st.children(job, running=False, projects=tmp_path / "projects",
                                            now=NOW)}
    assert all(c["running"] is False for c in over.values())
    assert over["hp1"]["ended"] is None and over["hp2"]["ended"] == 9
    # finished ones come newest ended first
    ids = [c["id"] for c in st.children(job, running=False, projects=tmp_path / "projects",
                                        now=NOW) if c["kind"] == "helper"]
    assert ids.index("aa11") < ids.index("cc33") < ids.index("hp2")
    # the harness panel passes them on as they are
    from src.orchestrator import harness_panel
    assert "ended" in harness_panel.read(job, None, projects=tmp_path / "projects")["helpers"][0]


def test_what_the_page_says_at_the_top_of_a_helpers_conversation_comes_from_its_own_file(
        tmp_path: Path) -> None:
    job = _session(tmp_path, [])
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    (helpers / "agent-cc33.meta.json").write_text(json.dumps(
        {"description": "Count the rows", "finished": True, "spawnDepth": 2, "model": "haiku"}))
    rows = [
        {"type": "user", "timestamp": "2026-12-26T10:00:00.000Z",
         "message": {"role": "user", "content": "<fork-boilerplate>\nYou are a worker.\n</fork-boilerplate>\n\n"
                     "Your directive: Count the rows of the table and say how many."}},
        {"type": "assistant", "timestamp": "2026-12-26T10:00:05.000Z", "message": {
            "role": "assistant", "model": "claude-haiku-5-5", "content": [],
            "usage": {"input_tokens": 100, "output_tokens": 20, "cache_creation_input_tokens": 30,
                      "cache_read_input_tokens": 9000}}},
        {"type": "user", "timestamp": "2026-12-26T10:00:06.000Z", "toolUseResult": {},
         "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
        {"type": "assistant", "timestamp": "2026-12-26T10:00:40.000Z", "message": {
            "role": "assistant", "model": "claude-haiku-5-5", "content": [],
            "usage": {"input_tokens": 10, "output_tokens": 5}}},
    ]
    (helpers / "agent-cc33.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    job["name"] = "[OS] Ada"
    got = st.helper_facts(job, "cc33", tmp_path / "projects")
    assert got is not None
    assert got["task"] == "Count the rows of the table and say how many."
    assert got["model"] == "claude-haiku-5-5" and got["name"] == "Count the rows"
    # what was new each time, not what was read again
    assert got["tokens"] == 165 and got["finished"] is True and got["depth"] == 2
    assert got["parent"] == "Ada" and got["last"] - got["started"] == 40
    where = tmp_path / "projects"
    assert st.helper_facts(job, "../x", where) is None
    assert st.helper_facts(job, "zz99", where) is None


@needs_node
def test_a_helper_opens_with_how_it_stands_and_does_not_repeat_what_it_was_asked() -> None:
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});"
        "global.crewModel=id=>id.replace(/^claude-/,'');global.sideLong=(a,b)=>Math.round((Date.parse(b)-Date.parse(a))/60000)+' min';global.netNow=()=>Date.parse('2026-12-26T10:10:00Z');"
        "const talk={job:'j1',sub:{kind:'helper',id:'h1'},helperInfo:{name:'Count <rows>',task:'Count the <rows>.\\nThen say how many.',model:'claude-haiku-5-5',tokens:12400,started:Date.parse('2026-12-26T10:00:00Z')/1000,last:Date.parse('2026-12-26T10:04:00Z')/1000}};"
        "const run=c.talkHelperHeadHtml(talk,{id:'h1',running:true,started:Date.parse('2026-12-26T10:00:00Z')/1000},'Ada');"
        "const done=c.talkHelperHeadHtml(talk,{id:'h1',running:false,ended:Date.parse('2026-12-26T10:04:00Z')/1000},'Ada');"
        "const none=c.talkHelperHeadHtml({sub:{kind:'helper',id:'h1'},helperInfo:null},null,'Ada');"
        "process.stdout.write(JSON.stringify({run,done,none,tok:[c.talkTokens(950),c.talkTokens(1500),c.talkTokens(12400),c.talkTokens(2500000)]}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    run, done = got["run"], got["done"]
    assert "hd-back" not in run and "Back to" not in run and "<rows>" not in run   # the way back is the path in the page head
    assert "Count the" not in run and "Then say how many." not in run and "Asked" not in run   # what was asked is its first message below, never said twice
    assert "haiku-5-5" in run and "12k tokens" in run and "10 min so far" in run and "hd-hstate working" in run
    assert "ran 4 min" in done and "hd-hstate finished" in done and "so far" not in done
    assert got["none"] == "" and got["tok"] == ["950", "1.5k", "12k", "2.5M"]


def test_words_to_a_helper_stand_handed_over_then_passed_on_then_answered_by_the_records_alone(
        tmp_path: Path) -> None:
    job = _session(tmp_path, [])
    where = tmp_path / "projects"
    parent = where / "yard" / f"{SID}.jsonl"
    helper = where / "yard" / SID / "subagents" / "agent-aa11.jsonl"
    words = st.helper_words("Read aa11", "aa11", "  Use the second file.  ")
    assert 'Read aa11" (id aa11)' in words and "SendMessage" in words and words.endswith("Use the second file.")
    t = 1798200000.0

    def iso(at: float) -> str:
        from datetime import UTC, datetime
        return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def call(to: str, at: float) -> str:
        return json.dumps({"type": "assistant", "timestamp": iso(at), "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "SendMessage", "input": {"to": to, "message": "x"}}]}})

    assert st.helper_handoff(job, "aa11", t, where) == {"passed": None, "answered": None}
    parent.write_text("{}\n" + call("aa11", t - 60) + "\n" + call("bb22", t + 5) + "\n")
    assert st.helper_handoff(job, "aa11", t, where)["passed"] is None          # before, or to another helper
    parent.write_text(parent.read_text() + call("aa11", t + 10) + "\n")
    got = st.helper_handoff(job, "aa11", t, where)
    assert got["passed"] == t + 10 and got["answered"] is None                   # passed on, not yet answered
    with helper.open("a") as fh:
        fh.write(json.dumps({"type": "assistant", "timestamp": iso(t + 30),
                             "message": {"role": "assistant", "content": []}}) + "\n")
    assert st.helper_handoff(job, "aa11", t, where) == {"passed": t + 10, "answered": t + 30}
    assert st.helper_handoff(job, "../x", t, where) == {"passed": None, "answered": None}
    # a helper started by a helper: its own starter's record says when it was passed on, not the session's
    (helper.parent / "agent-bb22.meta.json").write_text(json.dumps({"description": "Above"}))
    above = helper.parent / "agent-bb22.jsonl"
    above.write_text("{}\n")
    (helper.parent / "agent-aa11.meta.json").write_text(json.dumps({"description": "Read aa11", "parentAgentId": "bb22"}))
    assert st.helper_handoff(job, "aa11", t, where)["passed"] is None
    above.write_text("{}\n" + call("aa11", t + 20) + "\n")
    assert st.helper_handoff(job, "aa11", t, where) == {"passed": t + 20, "answered": t + 30}


@needs_node
def test_the_box_of_a_helper_says_in_one_line_whether_it_can_be_written_to_and_never_claims_more_than_the_records_show() -> None:
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});"
        "global.homeCan=(a,w)=>(a.can||[]).includes(w);global.netNow=()=>Date.parse('2026-12-26T10:10:00Z');"
        "global.CREW={live:{sessions:{j1:{children:[{id:'h1',kind:'helper',running:true}]}}}};"
        "const a={id:'j1',of:'Ada <x>',can:['send']}, T=(extra)=>Object.assign({job:'j1',sub:{kind:'helper',id:'h1'},drafts:{},handed:{'j1/h1':[]}},extra||{});"
        "const at=Date.parse('2026-12-26T10:08:00Z')/1000;"
        "const none=c.talkHelperBoxHtml(a,T({drafts:{'h:h1':'my <words>'}}));"
        "const h=c.talkHelperBoxHtml(a,T({handed:{'j1/h1':[{text:'Use <b>the second</b> file',at,passed:null,answered:null}]}}));"
        "const p=c.talkHelperBoxHtml(a,T({handed:{'j1/h1':[{text:'x',at,passed:at+10,answered:null}]}}));"
        "const d=c.talkHelperBoxHtml(a,T({handed:{'j1/h1':[{text:'x',at,passed:at+10,answered:at+40}]}}));"
        "const off=c.talkHelperBoxHtml({id:'j1',of:'Ada',can:[]},T());"
        "const busy=c.talkHelperBoxHtml(Object.assign({},a,{state:'working'}),T());"
        "const wake=c.talkHelperBoxHtml({id:'j1',of:'Ada',can:['resume']},T());"
        "const deep=c.talkHelperBoxHtml({id:'j1',of:'Ada',can:['send']},T({helperInfo:{way:[{id:'b1',name:'Ben the checker'},{id:'c1',name:'Cy'}]}}));"
        "const bad=c.talkHelperBoxHtml(a,T({helperSaid:'Not sent. That session is not running. Resume it first.'}));"
        "global.CREW={live:{sessions:{j1:{children:[{id:'h1',kind:'helper',running:false}]}}}};"
        "const ended=c.talkHelperBoxHtml(a,T({handed:{'j1/h1':[{text:'one more thing',at,passed:null,answered:null}]}}));"
        "process.stdout.write(JSON.stringify({none,h,p,d,off,bad,busy,wake,deep,ended}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert "You can write to this helper." in got["none"] and "Ada &lt;x&gt; passes your words on." in got["none"]   # one plain line, the passing on said once, small
    assert "<summary>" not in got["none"] and "details" not in got["none"] and "in the middle of a turn" not in got["none"]
    assert "passes your words on, after its current step." in got["busy"] and "<textarea" in got["busy"]
    assert "Ada is not running. Sending starts it again." in got["wake"] and "<textarea" in got["wake"]
    assert "Ada passes your words on, through Ben the checker, then Cy." in got["deep"]
    assert ">my &lt;words&gt;</textarea>" in got["none"] and "<b>" not in got["none"]          # the draft is kept, as text
    assert "Handed to Ada &lt;x&gt; 2 minutes ago, not yet passed on" in got["h"] and "Use &lt;b&gt;the second&lt;/b&gt; file" in got["h"]
    assert "Passed on to the helper 2 minutes ago, not answered yet" in got["p"] and "Answered " not in got["p"] and "Handed to" not in got["p"]
    assert "Answered " in got["d"] and "not answered" not in got["d"]
    assert "can only be read here" in got["off"] and "cannot be written to from here at the moment" in got["off"] and "<textarea" not in got["off"] and "data-job=\"j1\"" in got["off"]
    assert "Not sent. That session is not running." in got["bad"] and 'role="alert"' in got["bad"]
    assert "This helper has finished." in got["ended"] and "<textarea" not in got["ended"] and "Go on in Ada &lt;x&gt;'s conversation" in got["ended"]   # the one thing that works
    assert "one more thing" in got["ended"]                                                   # what was said to it stays in sight


def test_the_words_to_a_helper_are_inside_a_sentence_so_they_can_never_be_a_command_and_name_the_way_down(
        tmp_path: Path) -> None:
    for text in ("/clear", "!rm -rf x", "# heading", "/model opus"):
        words = st.helper_words("Read aa11", "aa11", text)
        assert words.startswith("The operator wrote to the helper") and words.endswith(text)
    job = _session(tmp_path, [])
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    (helpers / "agent-aa11.meta.json").write_text(json.dumps({"description": "Read aa11", "parentAgentId": "bb22"}))
    (helpers / "agent-bb22.meta.json").write_text(json.dumps({"description": "Check the rows", "parentAgentId": "aa11"}))   # a loop ends
    way = st.helper_way(job, "aa11", tmp_path / "projects")
    assert [w["id"] for w in way] == ["bb22"] and way[0]["name"] == "Check the rows"
    words = st.helper_words("Read aa11", "aa11", "go", way)
    assert 'the way is "Check the rows" (id bb22), then the helper itself' in words and "SendMessage" in words
    assert st.helper_way(job, "../x", tmp_path / "projects") == []


@needs_node
def test_a_session_with_no_seat_is_said_in_calm_words_not_as_a_name_to_check() -> None:
    assert _NODE is not None
    script = (f"const d=require({json.dumps(str(_STATIC / 'details.js'))});"
              "process.stdout.write(JSON.stringify([d.detPlainError(\"no agent named 'Ada', check the name or use the agent id\"), d.detPlainError('Failed to fetch')]))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got == ["Ada has no seat yet, so there is no work, mail or history of its to show here.", ""]


@needs_node
def test_words_to_a_helper_of_a_running_agent_are_sent_and_no_running_agent_is_started_again() -> None:
    """The helper's own row can do nothing; whether its agent can be written to stands in the agent's row."""
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});"
        "global.window={};global.localStorage={setItem(){},getItem(){return null}};"
        "const field={id:'helper-say',value:'Trial',style:{},closest(){return null}};"
        "global.document={getElementById:i=>i==='helper-say'?field:null,querySelector:()=>null,addEventListener(){},activeElement:null};"
        "global.setInterval=()=>0;global.setTimeout=()=>0;const calls=[];"
        "global.fetch=async(u)=>{calls.push(String(u));return {ok:true,status:200,json:async()=>({ok:true,at:1}),text:async()=>'{\"ok\":true,\"at\":1}'}};"
        "global.HOME_DATA={sessions:[{id:'j1',name:'Ada',can:['send']}]};"
        "Object.assign(c.TALK,{job:'j1',sub:{kind:'helper',id:'h1'},about:{id:'j1',can:[],of:'Ada'},drafts:{},handed:{}});"
        "(async()=>{await c.talkHelperSay();process.stdout.write(JSON.stringify({calls,said:c.TALK.helperSaid,kept:(c.TALK.handed['j1/h1']||[]).length}));process.exit(0)})()")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert not any("resume" in u for u in got["calls"]), got
    assert any("/sessions/j1/helper/h1/say" in u for u in got["calls"]) and got["said"] == "" and got["kept"] == 1


@needs_node
def test_helpers_and_commands_live_in_the_running_tab_and_a_cleared_finished_one_stays_cleared() -> None:
    assert _NODE is not None
    script = (
        f"const s=require({json.dumps(str(_STATIC / 'side.js'))});"
        "const store={};global.localStorage={getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=v}};"
        "const now=Date.parse('2026-12-26T12:00:00Z');global.netNow=()=>now;"
        "const kid=(id,x)=>Object.assign({id,kind:'helper',name:'Part '+id,running:false,started:now/1000-900,ended:now/1000-300,model:'haiku'},x);"
        "const kids=[kid('a',{running:true,ended:null}),kid('b',{}),kid('c',{}),kid('old',{ended:now/1000-90000}),{id:'s1',kind:'shell',name:'Tests',running:false,ended:now/1000-60,started:now/1000-120}];"
        "const ctx={live:{sessions:{j:{children:kids}}},sessions:[{id:'j',name:'Ada',project:'yard',can:['send']}],startable:[]};"
        "const st={scope:{kind:'agent',id:'j',name:'Ada'},base:{kind:'agent',id:'j',name:'Ada'},data:{},filter:'running',loaded:true};"
        "global.document={getElementById:()=>null};"
        "const before=s.sideRunning(st,ctx); const html=before.on.map(r=>s.sideEntryHtml(r,st,now)).join('');"
        "s.sideClear([['j','b']]); const one=s.sideRunning(st,ctx).done.map(r=>r.raw.id);"
        "s.sideClear(s.sideRunning(st,ctx).done.map(r=>[r.raw.job,r.raw.id])); const all=s.sideRunning(st,ctx);"
        "const tabs=s.sideTabsHtml(st,ctx);"
        "process.stdout.write(JSON.stringify({run:before.runN,doneBefore:before.done.map(r=>r.raw.id),html,one,after:all.done.length,afterOn:all.on.length,tabs,kept:Object.keys(JSON.parse(store['osiris.helperCleared']))}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["run"] == 1 and got["doneBefore"] == ["b", "c", "s1"]     # one runs; the one that ended over a day ago hides by itself
    assert got["html"].count('class="sd-x"') == 3 and "haiku" in got["html"] and "ran 10 min" in got["html"] and got["html"].index("Part a") < got["html"].index("Finished")
    assert got["one"] == ["c", "s1"] and got["after"] == 0 and got["afterOn"] == 2 and got["kept"] == ["j"]   # a cross hides one, "Clear finished" the rest, only running ones remain (and the heading that says how many were cleared, with Undo)
    assert 'aria-label="1 running"' in got["tabs"]                          # the number on the tab counts the running ones only


@needs_node
def test_the_strip_in_the_middle_has_no_tab_for_a_helper_it_opens_like_a_conversation_with_a_head() -> None:
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});global.filesTabsHtml=()=>'';global.FILES={{open:null}};"
        "const ui={live:{sessions:{j:{children:[{id:'h1',kind:'helper',name:'Look',running:true},{id:'h2',kind:'helper',name:'Done one',running:false}]}}}};"
        "const none=c.talkStripHtml({job:'j',about:{name:'Ada'}},ui,null);"
        "const open=c.talkStripHtml({job:'j',sub:{kind:'helper',id:'h1'},about:{name:'Ada',of:'Ada'},helperInfo:{started:1,last:2}},ui,null);"
        "process.stdout.write(JSON.stringify({none,open}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["none"] == ""                                                       # nothing open: no strip
    assert "hd-tab" not in got["open"] and "data-helper-x" not in got["open"] and "fv-tab" not in got["open"]   # no row of tabs, no cross
    assert "hd-hstate working" in got["open"] and "Done one" not in got["open"]    # the head of the helper stands


@needs_node
def test_work_nobody_has_taken_is_waiting_with_nobody_yet_and_what_programs_wrote_is_not_work() -> None:
    assert _NODE is not None
    script = (
        f"const d=require({json.dumps(str(_STATIC / 'details.js'))}), c=require({json.dumps(str(_STATIC / 'crew.js'))});"
        "const S=(x)=>d.detWorkState(x);"
        "const live={piles:[{key:'yours',count:48,automatic:9,by_default:30},{key:'working',count:79,automatic:1},{key:'waiting',count:184,automatic:5},{key:'finished',count:50,automatic:0},{key:'old',count:122,automatic:21}]};"
        "process.stdout.write(JSON.stringify({asked:S({pile:'yours',default_owner:false}),dflt:S({pile:'yours',default_owner:true}),old:S({pile:'old'}),prog:S({pile:'waiting',automatic:true}),going:S({pile:'working'}),done:S({pile:'finished'}),"
        "counts:['yours','working','waiting','finished'].map(k=>c.crewPileCount(live,k))}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["asked"] == {"state": "yours", "nobody": False, "hidden": False}
    assert got["dflt"] == {"state": "waiting", "nobody": True, "hidden": False} and got["old"] == {"state": "waiting", "nobody": True, "hidden": False}
    assert got["prog"]["hidden"] is True and got["going"]["state"] == "working" and got["done"]["state"] == "finished"
    # the live numbers of today: 483 open pieces, 36 written by programs; none is lost, none is counted twice
    assert got["counts"] == [9, 78, 310, 50] and sum(got["counts"]) == 483 - 36


@needs_node
def test_a_row_nobody_has_taken_says_nobody_yet_and_can_be_given_to_somebody() -> None:
    assert _NODE is not None
    script = (
        f"const s=require({json.dumps(str(_STATIC / 'side.js'))});global.homeAgo=()=>'3 days ago';"
        "const st={scope:{kind:'project',id:'yard'},base:{kind:'project',id:'yard'},data:{}};"
        "const row=(n)=>({key:'w:t1',kind:'work',title:'Paint the gate',pile:'waiting',project:'yard',who:'operator',opened:'2026-12-20T00:00:00Z',nobody:n,raw:{id:'t1',can:['give','close']}});"
        "process.stdout.write(JSON.stringify({no:s.sideEntryHtml(row(true),st,Date.parse('2026-12-26T00:00:00Z')),yes:s.sideEntryHtml(row(false),st,Date.parse('2026-12-26T00:00:00Z'))}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert "nobody yet" in got["no"] and 'data-side-give="w:t1"' in got["no"] and "Done" in got["no"]
    assert "nobody yet" not in got["yes"] and "data-side-give" not in got["yes"]


def test_a_command_that_finished_stays_in_the_list_for_a_day_so_it_can_be_read_and_cleared(
        tmp_path: Path) -> None:
    now = time.time()
    fan = [{"id": "s1", "kind": "shell", "label": "pytest -q", "startedAt": int((now - 900) * 1000), "doneAt": int((now - 300) * 1000)},
           {"id": "s2", "kind": "shell", "label": "ls", "startedAt": 1000, "doneAt": 2000},
           {"id": "s3", "kind": "shell", "label": "sleep 100", "startedAt": int((now - 60) * 1000)}]
    job = _session(tmp_path, fan)
    got = {c["id"]: c for c in st.children(job, running=True, projects=tmp_path / "projects", now=now)}
    assert got["s1"]["running"] is False and round(got["s1"]["ended"] - got["s1"]["started"]) == 600   # finished lately: kept, with when it began and ended
    assert "s2" not in got and got["s3"]["running"] is True                                               # a day old: gone; the running one is there
    ended = {c["id"]: c for c in st.children(job, running=False, projects=tmp_path / "projects", now=now)}
    assert "s3" not in ended and ended["s1"]["running"] is False         # a session that ended leaves nothing running; a command with no end time is not guessed at


@needs_node
def test_who_needs_you_is_said_in_the_words_of_the_work_tab_and_the_numbers_are_one_number() -> None:
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'crew.js'))});"
        "global.CHIN={data:{needs_you:15},standIn:false};let painted=0;global.chinPaint=()=>{painted++};"
        "const sessions=[{id:'a',name:'Ada',state:'waiting'},{id:'b',name:'Bo',state:'waiting'},{id:'c',name:'Cy',state:'working'}];"
        "const before=sessions.map(s=>c.crewNeeds(s));"          # nothing read yet: a waiting agent needs you
        "c.CREW.needs={count:14,flags:{a:2,c:1}};"
        "const after=sessions.map(s=>[c.crewNeeds(s),c.crewAsked(s)]);"
        "c.crewNeedsShare(14);"
        "const html=c.crewAgentHtml(sessions[0],{sessions:{}},{job:null},{});"
        "process.stdout.write(JSON.stringify({before,after,bar:CHIN.data.needs_you,painted,html}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["before"] == [True, True, False]
    assert got["after"] == [[True, 2], [False, 0], [True, 1]]      # what is asked of you in its name counts, a bare wait that asks nothing does not
    assert got["bar"] == 14 and got["painted"] == 1                # the bar at the foot takes the number the list just read
    assert "needs you: 2 for you" in got["html"]


def test_what_a_finished_helper_reported_is_the_first_sentence_of_its_last_reply(tmp_path: Path) -> None:
    job = _session(tmp_path, [])
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    log = helpers / "agent-aa11.jsonl"
    log.write_text(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Found it. The table has 4 rows; two have no amount."}]}}) + "\n"
                   + json.dumps({"type": "user", "message": {"role": "user", "content": "thanks"}}) + "\n")
    got = {c["id"]: c for c in st.children(job, running=False, projects=tmp_path / "projects", now=NOW)}
    assert got["aa11"]["did"] == "Found it."
    assert st._helper_did(helpers / "agent-nope.jsonl", 1.0) is None


@needs_node
def test_history_stands_in_one_timeline_helpers_under_their_agent_and_programs_one_line_a_day() -> None:
    assert _NODE is not None
    script = (
        f"const s=require({json.dumps(str(_STATIC / 'side.js'))});global.homeAgo=()=>'x';global.netNow=()=>Date.parse('2026-12-26T12:00:00Z');"
        "const t=(h)=>Date.parse('2026-12-26T'+h+':00Z')/1000, iso=(h)=>'2026-12-26T'+h+':00Z';"
        "const kids=[{id:'h1',kind:'helper',name:'Count the rows',running:false,started:t('10:00'),ended:t('10:20'),did:'Four rows.'},{id:'h2',kind:'helper',name:'Old one',running:false,started:t('01:00'),ended:t('01:10'),did:'Fine.'}];"
        "const ctx={live:{sessions:{j:{children:kids}}},sessions:[{id:'j',name:'Ada',project:'yard'}]};"
        "const st={scope:{kind:'agent',id:'j',name:'Ada'},base:{kind:'agent',id:'j',name:'Ada'},data:{lineage:{rows:[{number:2,since:iso('09:00'),holds_now:true},{number:1,since:iso('00:00'),until:iso('09:00')}]}},filter:'history',loaded:true};"
        "const list=s.sideList(st,ctx).map(r=>r.kind+':'+(r.key));"
        "const proj={scope:{kind:'project',id:'yard'},base:{kind:'project',id:'yard'},data:{since:{projects:[]},work:{items:[{id:'a',title:'Heartbeat',automatic:true,project:'yard',opened:'2026-12-26T08:00:00'},{id:'b',title:'Sweep',automatic:true,project:'yard',opened:'2026-12-26T09:00:00'},{id:'c',title:'Other',automatic:true,project:'dock',opened:'2026-12-26T09:00:00'},{id:'d',title:'Real work',project:'yard',opened:'2026-12-26T09:00:00'}]}},filter:'history',loaded:true};"
        "const rows=s.sideList(proj,ctx), prog=rows.filter(r=>r.kind==='prog');"
        "const html=s.sideEntryHtml(prog[0],proj,Date.parse('2026-12-26T12:00:00Z')), did=s.sideEntryHtml({key:'d',kind:'did',title:'Count the rows',raw:Object.assign({job:'j'},kids[0])},st,Date.parse('2026-12-26T12:00:00Z'));"
        "process.stdout.write(JSON.stringify({list,prog:prog.map(r=>[r.day,r.items]),html,did}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["list"][0].startswith("lineage:") and got["list"][1].startswith("did:d:j:h1") and got["list"][2].startswith("lineage:") and len(got["list"]) == 4
    assert got["list"][3].startswith("did:d:j:h2")                      # a helper stands under the generation in whose time it finished
    assert got["prog"] == [["2026-12-26", ["Heartbeat", "Sweep"]]]      # only this project's programs, only what programs wrote
    assert "<details>" in got["html"] and "programs wrote 2 things" in got["html"] and "Heartbeat" in got["html"] and "Real work" not in got["html"]
    assert 'data-crew="helper"' in got["did"] and "Four rows." in got["did"] and "ran 20 min" in got["did"]


def test_a_helper_started_by_another_helper_says_so_in_its_row(tmp_path: Path) -> None:
    job = _session(tmp_path, [])
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    (helpers / "agent-aa11.meta.json").write_text(json.dumps({"description": "Read aa11", "parentAgentId": "bb22"}))
    got = {c["id"]: c for c in st.children(job, running=False, projects=tmp_path / "projects", now=NOW)}
    assert got["aa11"]["parent"] == "bb22"


def test_a_helper_whose_model_is_only_inherit_shows_no_model(tmp_path: Path) -> None:
    assert st._meta_model({"model": "inherit"}) is None and st._meta_model({"model": "haiku"}) == "haiku"
    job = _session(tmp_path, [])
    helpers = tmp_path / "projects" / "yard" / SID / "subagents"
    (helpers / "agent-aa11.meta.json").write_text(json.dumps({"description": "Read aa11", "model": "inherit"}))
    got = {c["id"]: c for c in st.children(job, running=False, projects=tmp_path / "projects", now=NOW)}
    assert got["aa11"]["model"] is None


def test_the_words_of_the_stop_button_ask_the_agent_to_stop_that_helper_and_carry_no_text() -> None:
    words = st.helper_words("Read aa11", "aa11", "", stop=True)
    assert "asks you to stop the helper" in words and "(id aa11)" in words and "TaskStop" in words
    way = [{"id": "bb22", "name": "Check the rows"}]
    assert 'the way is "Check the rows" (id bb22)' in st.helper_words("Read aa11", "aa11", "", way, stop=True)


@needs_node
def test_stop_stands_in_the_head_of_a_running_helper_only_when_its_agent_can_be_written_to_and_sends_no_words() -> None:
    assert _NODE is not None
    script = (
        f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});"
        "global.window={};global.localStorage={setItem(){},getItem(){return null}};"
        "global.document={getElementById:()=>null,querySelector:()=>null,addEventListener(){},activeElement:null};"
        "global.setInterval=()=>0;global.setTimeout=()=>0;const calls=[];"
        "global.fetch=async(u,o)=>{calls.push([String(u),o&&o.body]);return {ok:true,status:200,json:async()=>({ok:true,at:1}),text:async()=>'{\"ok\":true,\"at\":1}'}};"
        "global.crewModel=id=>id;global.sideLong=()=>'1 min';"
        "const info={name:'x',task:'t',started:1,last:2};"
        "global.HOME_DATA={sessions:[{id:'j1',name:'Ada',can:['send']}]};"
        "Object.assign(c.TALK,{job:'j1',sub:{kind:'helper',id:'h1'},about:{id:'j1',can:[],of:'Ada'},drafts:{},handed:{},helperInfo:info});"
        "const run=c.talkHelperHeadHtml(c.TALK,{id:'h1',running:true},'Ada'), done=c.talkHelperHeadHtml(c.TALK,{id:'h1',running:false},'Ada');"
        "global.HOME_DATA={sessions:[{id:'j1',name:'Ada',can:[]}]};c.TALK.about={id:'j1',can:[]};"
        "const ended=c.talkHelperHeadHtml(c.TALK,{id:'h1',running:true},'Ada');"
        "global.HOME_DATA={sessions:[{id:'j1',name:'Ada',can:['send']}]};c.TALK.about={id:'j1',can:[],of:'Ada'};"
        "(async()=>{await c.talkHelperStop();process.stdout.write(JSON.stringify({run,done,ended,calls,kept:(c.TALK.handed['j1/h1']||[]).map(m=>m.text)}));process.exit(0)})()")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert "data-helper-stop" in got["run"] and "data-helper-stop" not in got["done"] and "data-helper-stop" not in got["ended"]
    assert len(got["calls"]) == 1 and got["calls"][0][0].endswith("/sessions/j1/helper/h1/say") and json.loads(got["calls"][0][1]) == {"stop": True}
    assert got["kept"] == ["Stop this helper"]                                  # it stands in the trail with the same three states


@needs_node
def test_clear_finished_can_be_taken_back_until_the_tab_is_left_and_a_helper_of_a_helper_stands_under_its_starter() -> None:
    assert _NODE is not None
    script = (
        f"const s=require({json.dumps(str(_STATIC / 'side.js'))});"
        "const store={};global.localStorage={getItem:k=>store[k]??null,setItem:(k,v)=>{store[k]=v}};"
        "const now=Date.parse('2026-12-26T12:00:00Z');global.netNow=()=>now;global.document={getElementById:()=>null};"
        "const kid=(id,x)=>Object.assign({id,kind:'helper',name:'Part '+id,running:false,started:now/1000-900,ended:now/1000-300},x);"
        "const kids=[kid('r1',{running:true,ended:null}),kid('r2',{running:true,ended:null,parent:'r3'}),kid('r3',{running:true,ended:null}),kid('d1',{}),kid('d2',{parent:'d1'}),kid('d0',{})];"
        "const ctx={live:{sessions:{j:{children:kids}}},sessions:[{id:'j',name:'Ada',project:'yard',can:['send']}],startable:[]};"
        "const st={scope:{kind:'agent',id:'j',name:'Ada'},base:{kind:'agent',id:'j',name:'Ada'},data:{},filter:'running',loaded:true};"
        "const order=s.sideRunning(st,ctx).on.filter(r=>r.raw&&r.raw.id).map(r=>r.raw.id);"
        "s.sideClear(s.sideRunning(st,ctx).done.map(r=>[r.raw.job,r.raw.id]));"
        "const gone=s.sideRunning(st,ctx), goneHtml=gone.on.filter(r=>r.kind==='heading').map(r=>s.sideEntryHtml(r,st,now)).join('');"
        "s.sideUndo(); const back=s.sideRunning(st,ctx);"
        "s.sideClear([['j','d0']]); s.sideGo&&0; s.SIDE.undo=null; const left=s.sideRunning(st,ctx).done.map(r=>r.raw.id);"
        "process.stdout.write(JSON.stringify({order,goneDone:gone.done.length,goneHtml,backDone:back.done.map(r=>r.raw.id),left}))")
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert got["order"] == ["r1", "r3", "r2", "d1", "d2", "d0"]                  # the nested one stands right under the one that started it
    assert got["goneDone"] == 0 and "3 cleared" in got["goneHtml"] and "data-side-undo" in got["goneHtml"] and "data-side-clear-all" not in got["goneHtml"]
    assert got["backDone"] == ["d1", "d2", "d0"]                                  # Undo brings back exactly what was cleared
    assert got["left"] == ["d1", "d2"]                                            # once the tab is left there is no Undo, the clear stays


@pytest.mark.parametrize(("command", "name"), [
    ("umask 077; exec docker logs -f --since 1m lamp-box >> /var/tmp/l.txt 2>&1", "Following the log of lamp-box"),
    ("tail -n 5 -f /var/log/lamp.log", "Following the log of lamp.log"),
    ("tail -5 /var/log/lamp.log", "Looking through files"),
    ("docker logs lamp-box | grep -f words", "Working with containers"),
    ("journalctl --user -u lamp -f", "Following the log of lamp"),
    ("umask 077; while true; do timeout 5 ls; sleep 600; done", "Checking every 10 minutes"),
    ("cd /a; until [ -f x ]; do sleep 1; done; exec node y/wrangler.js dev --ip 127.0.0.1 --port 5170", "Server on port 5170"),
    ("exec node /a/serve.mjs 8840 /b", "Server on port 8840"),
    ("python3 - <<'E'\nopen('server.py 8840')\nE", "Running a script"),
    ("umask 077 && ruff check src", "Checking the code"),
    ("sleep 30; date", "Waiting a moment"),
])
def test_a_command_that_stays_running_is_named_by_what_it_does_not_by_how_it_begins(command: str, name: str) -> None:
    from src.orchestrator import home

    assert home._step_of(command) == name


def test_a_command_that_began_long_ago_keeps_the_words_its_agent_gave_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The end of a long chat that is read for the words does not reach back to it: it is found by its time."""
    from datetime import UTC, datetime

    monkeypatch.setattr(st, "_NOTES_TAIL", 8000)
    monkeypatch.setattr(st, "_LOOK", 4000)
    monkeypatch.setattr(st, "_OLD_NOTES", {})
    first, rows = 1_798_000_000, []
    for i in range(3000):
        stamp = datetime.fromtimestamp(first + i * 60, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        content: list[dict[str, Any]] = [{"type": "text", "text": "The shed is dry. " * 5}]
        if i % 100 == 0:
            content = [{"type": "tool_use", "name": "Bash", "input": {"command": f"umask 077; look {i}", "description": f"Look at lamp {i}"}}]
        rows.append(json.dumps({"timestamp": stamp, "message": {"content": content}, "quotes": {"timestamp": "2020-01-01T00:00:00.000Z"}}, separators=(",", ":")))
    rows.insert(1500, json.dumps({"long": "x" * 30_000}))      # one line without a time, longer than a piece that is read
    fan = [{"id": f"b{i}", "kind": "shell", "label": f"umask 077; look {i}", "startedAt": (first + i * 60 + 2) * 1000} for i in (0, 700, 1500, 2900)]
    chat = tmp_path / "chat.jsonl"
    chat.write_text("\n".join(rows) + "\n")
    monkeypatch.setattr(st.conversation, "find_transcript", lambda *_a, **_k: chat)
    names = {c["id"]: c["name"] for c in st.children({"fan": fan, "sessionId": SID}, running=True, projects=tmp_path)}
    assert names == {f"b{i}": f"Look at lamp {i}" for i in (0, 700, 1500, 2900)}
    reads: list[int] = []
    monkeypatch.setattr(st, "_time_after", lambda *_a: reads.append(1))
    st.children({"fan": fan, "sessionId": SID}, running=True, projects=tmp_path)
    assert not reads        # what was found is kept: the file is not searched again
