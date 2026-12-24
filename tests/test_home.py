"""Home: how sessions read, what is put in front of the operator, and what is left out."""
# ruff: noqa: E501
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator.home import (
    happened,
    needs_you,
    read_home,
    read_jobs,
    record_visit,
    session_url,
    sessions,
)
from src.orchestrator.mailbox import send_message
from src.orchestrator.trigger import HarnessListUnreadable

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _job(state: str, hours_ago: float = 0, **kw: Any) -> dict[str, Any]:
    return {"state": state, "name": "[XX] ada", "cwd": "/w/tree",
            "updatedAt": (NOW - timedelta(hours=hours_ago)).isoformat(), **kw}


def _one(row: dict[str, Any] | None, job: dict[str, Any], listed: bool = True) -> dict[str, Any]:
    rows = sessions(([{"id": "a", **row}] if row else []) if listed else None,
                    {"a": job}, {}, NOW)
    return rows[0]


@pytest.mark.parametrize(("row", "job", "state", "line"), [
    ({"status": "busy", "state": "working"}, _job("working", detail="running tests"),
     "working", "running tests"),
    # just given a message: the saved status still says blocked and holds that message
    ({"status": "busy", "state": "working"}, _job("blocked", detail="fix the map"),
     "working", "Answering: fix the map"),
    ({"status": "busy"}, _job("blocked", detail="┌─ osiris mail · DM #1 ───\n│ from : jenny (x)"),
     "working", "Reading mail from jenny"),
    ({"status": "idle", "state": "blocked"}, _job("blocked", needs="pick a colour"),
     "waiting", "pick a colour"),
    ({"status": "idle", "state": "done"}, _job("done", output={"result": "shipped"}),
     "finished", "shipped"),
    (None, _job("done", output={"result": "shipped"}), "finished", "shipped"),
    (None, _job("working", detail="was busy"), "stopped", "was busy"),
])
def test_a_session_reads_as_what_it_is(
    row: dict[str, Any] | None, job: dict[str, Any], state: str, line: str,
) -> None:
    got = _one(row, job)
    assert (got["state"], got["line"], got["name"], got["project"]) == (state, line, "Ada", "tree")


def test_ended_sessions_leave_after_a_day_and_running_ones_never() -> None:
    jobs = {"old": _job("done", 30), "new": _job("done", 2), "run": _job("working", 90)}
    got = sessions([{"id": "run", "status": "busy"}], jobs, {"run": "osiris"}, NOW)
    assert [(s["id"], s["project"]) for s in got] == [("run", "osiris"), ("new", "tree")]


def test_an_unreadable_session_list_is_not_read_as_everyone_stopped() -> None:
    assert _one(None, _job("working"), listed=False)["state"] == "working"
    assert _one(None, _job("blocked"), listed=False)["state"] == "waiting"


def test_session_page_link() -> None:
    assert session_url({"bridgeSessionId": "cse_01Ab"}) == "https://claude.ai/code/session_01Ab"
    assert session_url({}) is None


def test_only_what_the_operator_can_move_needs_them() -> None:
    def card(sender: str, days: float, n: int) -> dict[str, Any]:
        return {"id": str(n), "from": sender, "from_project": "p", "body": f"**ask** {n}",
                "when": (NOW - timedelta(days=days)).isoformat()}

    rows = sessions([{"id": "w", "status": "idle", "state": "blocked"},
                     {"id": "r", "status": "busy"}],
                    {"w": _job("blocked"), "r": _job("working"), "s": _job("stopped", needs="key"),
                     "q": _job("stopped")}, {}, NOW)
    desk = {"needs_decision": [card("agent:x", 1, 1), card("system:prune", 1, 2),
                               card("agent:x", 9, 3)],
            "needs_hands": [card("cron:at_home", 1, 4)], "fyi": [card("agent:x", 0, 5)]}
    items, older = needs_you(rows, desk, [{"unit": "u.service", "what": "Backup"}], NOW)
    assert [(i["kind"], i.get("id")) for i in items] == [
        ("session", "w"), ("session", "s"), ("request", "1"), ("request", "4"),
        ("failure", None)]
    assert older == 1 and items[2]["title"] == "ask 1"


async def test_read_home_end_to_end(actions: Actions, tmp_path: Path) -> None:
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:here", "test")
    commit = await actions.create_or_find_object("Commit", "commit:h1", "git")
    await actions.create_link(commit, proj, "in_repo", "git", now, 0.9)
    thread = await actions.create_or_find_object("Thread", "thread:h1", "test")
    await actions.create_link(thread, proj, "in_repo", "test", now, 0.9)
    await actions.assert_property(thread, "status", "resolved", "test", now, 0.9)
    (tmp_path / "abc").mkdir()
    (tmp_path / "abc" / "state.json").write_text(json.dumps({**_job("working"),
                                                            "updatedAt": now.isoformat()}))
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "state.json").write_text("{half")
    assert list(read_jobs(tmp_path)) == ["abc"]

    async def none() -> list[dict[str, str]]:
        return []

    async def broken() -> list[dict[str, Any]]:
        raise HarnessListUnreadable("no")

    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
        "VALUES ('/h/.claude/jobs/abc', 'agent:12345678-ii', 'here', '/w')")
    await send_message(actions.pool, from_agent="agent:12345678", from_project="here",
                       to_project="operator", body="may I?", desk_kind="decision")
    agent = await actions.create_or_find_object("Agent", "agent:12345678-ii", "test")

    home = await read_home(actions.pool, list_sessions=broken, failures=none, jobs_root=tmp_path)
    assert home["unsure"] is True and [s["id"] for s in home["sessions"]] == ["abc"]
    # the map rings the session's own Agent object, found by the identity it mounted as
    assert [s["object"] for s in home["sessions"]] == [str(agent)]
    # the request opens the session that asked, whichever generation is in it now
    assert [n["command"] for n in home["needs_you"]] == ["claude attach abc"]
    assert home["happened"] == [{"project": "here", "commits": 1, "decisions": 0, "closed": 1}]
    assert await happened(actions.pool, now + timedelta(hours=1)) == []


def test_visits_are_noted_and_never_break_the_page(tmp_path: Path) -> None:
    log = tmp_path / "d" / "visits.jsonl"
    record_visit("home", log, NOW)
    record_visit("browse", log, NOW)
    assert [json.loads(x)["page"] for x in log.read_text().splitlines()] == ["home", "browse"]
    record_visit("home", tmp_path)  # a directory: cannot be written, and must not raise


def _js(expression: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const h=require({json.dumps(str(_STATIC / 'home.js'))});"
                      f"process.stdout.write(JSON.stringify({expression}))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_page_escapes_what_agents_write_and_says_when_nothing_is_wrong() -> None:
    base = {"needs_you": [], "older_requests": 0, "unsure": False, "happened": [],
            "since": NOW.isoformat(), "sessions": []}
    quiet = _js(f"h.homeHtml({json.dumps(base)}, Date.now())")
    assert "Nothing needs you" in quiet and "0 sessions running" in quiet
    hostile = {**_one({"status": "busy"}, _job("working", detail="<img src=x onerror=1>")),
               "name": '"><script>'}
    page = _js(f"h.homeHtml({json.dumps({**base, 'sessions': [hostile]})}, Date.now())")
    assert "<img" not in page and "<script>" not in page and "&lt;img" in page


@needs_node
def test_a_glance_away_does_not_empty_the_list_of_what_is_new() -> None:
    minute = 60000
    first = _js("h.homePeriod(null, 1e12)")
    assert first == {"since": 1e12 - 86400000, "seen": 1e12}
    soon = _js(f"h.homePeriod({{since: 5, seen: 1e12}}, 1e12 + {10 * minute})")
    assert soon["since"] == 5
    later = _js(f"h.homePeriod({{since: 5, seen: 1e12}}, 1e12 + {31 * minute})")
    assert later["since"] == 1e12


def _page(sessions: list[dict[str, Any]], needs: list[dict[str, Any]] | None = None,
          ui: str = "{drafts:{},busy:{},said:{}}") -> str:
    d = {"needs_you": needs or [], "older_requests": 0, "unsure": False, "happened": [],
         "since": NOW.isoformat(), "sessions": sessions}
    return str(_js(f"h.homeHtml({json.dumps(d)}, Date.now(), {ui})"))


def _row(i: str, state: str, can: list[str] | None, name: str = "Ada") -> dict[str, Any]:
    return {"id": i, "name": name, "state": state, "project": "p", "line": "x",
            "at": NOW.isoformat(), "url": None, "command": f"claude attach {i}",
            **({} if can is None else {"can": can})}


@needs_node
def test_a_button_shows_only_where_the_server_says_it_can() -> None:
    bare = _page([_row("a", "stopped", None), _row("b", "working", [])])
    assert 'data-do="' not in bare
    full = _page([_row("a", "stopped", ["resume", "send"])])
    assert 'data-do="resume"' in full and "Send work" in full and "Answer" not in full
    ask = _page([], [{"kind": "request", "label": "Decide", "id": 7, "title": "t", "text": "t",
                      "project": "p", "at": None, "can": ["answer"]}])
    assert 'data-do="answer"' in ask and 'data-id="7"' in ask and "Send work" not in ask


@needs_node
def test_resume_all_names_the_sessions_and_waits_for_one_confirmation() -> None:
    two = [_row("a", "stopped", ["resume"], "Ada"), _row("b", "stopped", ["resume"], "Bo")]
    ask = _page(two)
    assert 'data-do="confirm-all"' in ask and 'data-do="resume-all"' not in ask
    sure = _page(two, ui="{drafts:{},busy:{},said:{},confirmAll:true}")
    assert "Ada, Bo" in sure and "costs money" in sure and 'data-do="resume-all"' in sure
    # one stopped session has its own Resume button; no "all" for one
    assert "confirm-all" not in _page(two[:1])


@needs_node
def test_typed_text_is_kept_escaped_and_a_failure_is_shown_as_returned() -> None:
    ui = ('{drafts:{"send:a":"<b>keep me</b>"},busy:{},said:{"send:a":'
          '{ok:false,lines:["No seat is held <now>"]}}}')
    page = _page([_row("a", "idle", ["send"])], ui=ui)
    assert "&lt;b&gt;keep me&lt;/b&gt;" in page and "<b>" not in page
    assert 'role="alert"' in page and "No seat is held &lt;now&gt;" in page and " open>" in page
    busy = _page([_row("a", "idle", ["send"])], ui='{drafts:{},busy:{"send:a":true},said:{}}')
    assert "readonly" in busy and "disabled" in busy


def _run(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const h=require({json.dumps(str(_STATIC / 'home.js'))});"
                      f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_an_action_posts_once_shows_the_servers_words_and_never_throws() -> None:
    got = _run("""
      const calls=[]; global.fetch=async(u,o)=>{calls.push([u,JSON.parse(o.body)]);
        await new Promise(r=>setTimeout(r,20));
        return {ok:true,status:200,json:async()=>({results:[{id:'a',ok:true,detail:'resumed'},
                                                            {id:'b',ok:false,detail:'no seat'}]})}};
      let worked=0;
      const names={a:'Ada',b:'Bo'};
      const first=h.homeDo('resume:all','/home/resume',{sessions:['a','b']},names,()=>worked++);
      const second=h.homeDo('resume:all','/home/resume',{sessions:['a','b']},names,()=>worked++);
      await second; const said=await first;
      global.fetch=async()=>{throw new Error('connection refused')};
      const down=await h.homeDo('send:a','/home/send',{session:'a',text:'x'},{},()=>worked++);
      global.fetch=async()=>({ok:false,status:500,json:async()=>{throw new Error('html')}});
      const bad=await h.homeDo('answer:9','/home/answer',{request:9,text:'x'},{},()=>worked++);
      return {calls:calls.length,said,down,bad,worked,busy:h.HOME_UI.busy};
    """)
    assert got["calls"] == 1 and got["worked"] == 0 and got["busy"] == {}
    assert got["said"] == {"ok": False, "lines": ["Ada: resumed", "Bo: no seat"],
                           "each": [True, False]}
    assert not got["down"]["ok"] and "connection refused" in got["down"]["lines"][0]
    assert not got["bad"]["ok"] and "500" in got["bad"]["lines"][0]


@needs_node
def test_what_was_said_outlives_the_row_or_button_it_was_about() -> None:
    said = """{drafts:{},busy:{},said:{'answer:7':{ok:true,lines:['Answered.']},
               'resume:all':{ok:true,lines:['Ada: Running again.','Bo: Running again.']}}}"""
    page = _page([_row("a", "idle", ["send"])], ui=said)   # the request and the button are gone
    assert page.count("Answered.") == 1 and "Bo: Running again." in page
    ask = [{"kind": "request", "label": "Decide", "id": 7, "title": "t", "text": "t",
            "project": "p", "at": None, "can": ["answer"]}]
    assert _page([], ask, ui=said).count("Answered.") == 1  # still there: said once, beside it


@needs_node
def test_the_map_rings_only_running_agents_it_can_place() -> None:
    script = """
import { ringsFor } from './space.js';
import { readFileSync } from 'node:fs';
process.stdout.write(JSON.stringify(ringsFor(JSON.parse(readFileSync(0, 'utf8')))));
"""
    rows = [{"id": "a", "name": "Ada", "state": "working", "object": "o1"},
            {"id": "b", "name": "Bo", "state": "waiting", "object": "o2"},
            {"id": "c", "name": "Cy", "state": "idle", "object": "o3"},
            {"id": "d", "name": "Di", "state": "finished", "object": "o4"},
            {"id": "e", "name": "Ed", "state": "stopped", "object": "o5"},
            {"id": "f", "name": "Flo", "state": "working", "object": None}]
    assert _NODE is not None
    done = subprocess.run([_NODE, "--input-type=module", "-e", script], cwd=_STATIC,
                          input=json.dumps(rows), capture_output=True, text=True,
                          timeout=30, check=True)
    assert [(r["job"], r["state"]) for r in json.loads(done.stdout)] == [
        ("a", "working"), ("b", "waiting"), ("c", "idle")]


@needs_node
def test_agents_not_running_fold_under_the_running_ones_with_one_usage_note_and_no_double_start() -> None:
    seats = [{"id": "seat:a", "name": "Ada", "project": "osiris", "last_worked": NOW.isoformat()},
             {"id": "seat:b", "name": "Bo", "project": None, "last_worked": None}]
    d = {"needs_you": [], "older_requests": 0, "unsure": False, "happened": [], "since": NOW.isoformat(),
         "sessions": [], "startable": seats}
    page = str(_js(f"h.homeHtml({json.dumps(d)}, Date.now(), {{drafts:{{}},busy:{{}},said:{{}}}})"))
    assert "2 agents not running" in page and "Start Ada" in page and "First message (optional)" in page
    assert "Starting uses your usage." in page and "Has not worked yet" in page and "required" not in page.split("Start Ada")[0].split("<textarea")[-1]
    busy = str(_js(f"h.homeHtml({json.dumps(d)}, Date.now(), {{drafts:{{}},busy:{{'start:seat:a':true}},said:{{}}}})"))
    assert "Starting…" in busy and "disabled" in busy
    started = str(_js(f"h.homeHtml({json.dumps(d)}, Date.now(), {{drafts:{{}},busy:{{}},said:{{'start:seat:a':{{ok:true,lines:['Started Ada.']}}}}}})"))
    assert "Started Ada." in started and "Start Ada" not in started   # nothing left to press twice
    down = str(_js(f"h.homeHtml({json.dumps({**d, 'startable': None})}, Date.now(), {{drafts:{{}},busy:{{}},said:{{}}}})"))
    assert "could not be listed" in down
    assert "startable" not in str(_js(f"h.homeHtml({json.dumps({k: v for k, v in d.items() if k != 'startable'})}, Date.now(), {{drafts:{{}},busy:{{}},said:{{}}}})"))


def test_every_page_in_the_menu_can_be_noted_as_visited() -> None:
    import re
    from typing import get_args

    from src.api.app import VisitBody

    js = (Path(__file__).parent.parent / "src" / "ui" / "static" / "surfaces.js").read_text()
    menu = re.findall(r"\['(\w+)', '[A-Z]\w+', '\\u", js)
    assert menu == ["conversations", "browse", "backups", "settings"]
    # the server still knows the old names too, for visits noted by an older page
    assert set(menu) <= set(get_args(VisitBody.model_fields["page"].annotation))


@needs_node
def test_times_read_in_words_and_the_footer_counts_items() -> None:
    ago = _js("[h.homeAgo(new Date(Date.now()-92*864e5).toISOString(), Date.now()), "
              "h.homeAgo(new Date(Date.now()-3600e3).toISOString(), Date.now()), "
              "h.homeAgo(new Date().toISOString(), Date.now())]")
    assert ago == ["92 days ago", "1 hour ago", "just now"]
    d = {"needs_you": [{"kind": "request", "label": "To do", "id": 1, "title": "t", "text": "t", "project": "p", "at": NOW.isoformat()}],
         "older_requests": 0, "unsure": False, "happened": [], "since": NOW.isoformat(), "sessions": []}
    page = str(_js(f"h.homeHtml({json.dumps(d)}, Date.now())"))
    assert "1 item needs you" in page and "things" not in page


def test_a_finished_turn_in_a_session_that_still_runs_is_open_and_a_closed_one_is_not() -> None:
    jobs = {"still": _job("done", 2), "gone": _job("done", 2)}
    got = {s["id"]: s for s in sessions([{"id": "still", "status": "idle", "state": "done"}],
                                        jobs, {}, NOW)}
    assert got["still"]["state"] == "finished" and got["still"]["open"] is True
    assert got["gone"]["state"] == "finished" and got["gone"]["open"] is False


def test_a_session_waiting_only_to_reconnect_its_tools_is_not_a_question_for_a_person() -> None:
    from src.orchestrator.home import is_reconnect_advice, needs_you

    assert is_reconnect_advice("Waiting for you to run /mcp and reconnect osiris")
    assert is_reconnect_advice("the osiris tools are gone: /mcp reconnect osiris")
    assert not is_reconnect_advice("Should I merge the branch? (not /mcp related)")
    assert not is_reconnect_advice("")
    rows = [{"state": "waiting", "needs": "", "line": "/mcp reconnect osiris", "name": "A",
             "project": "p", "at": None, "url": "", "command": "", "id": "a", "can": []},
            {"state": "waiting", "needs": "", "line": "Which database?", "name": "B",
             "project": "p", "at": None, "url": "", "command": "", "id": "b", "can": []}]
    items, _older = needs_you(rows, {}, [], NOW)
    assert [i["id"] for i in items] == ["b"]          # only the one a person can answer
