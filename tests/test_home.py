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
    rows = sessions(([{"id": "a", "pid": 1, **row}] if row else []) if listed else None,
                    {"a": job}, {}, NOW)
    return rows[0]


@pytest.mark.parametrize(("row", "job", "state", "line"), [
    ({"status": "busy", "state": "working"}, _job("working", detail="running tests"),
     "working", "running tests"),
    # at work again: the saved status is still the question or the wait of the turn before
    ({"status": "busy", "state": "working"}, _job("blocked", detail="Should I build it?"),
     "working", ""),
    ({"status": "busy"}, _job("done", detail="all is sent"), "working", ""),
    # a message it was given is not a status
    ({"status": "idle"}, _job("blocked", detail="<pasted_content id=1> a key"), "waiting", ""),
    ({"status": "idle"}, _job("blocked", detail="Summary: 1. Primary Request"), "waiting", ""),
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
    got = sessions([{"id": "run", "pid": 1, "status": "busy"}], jobs, {"run": "osiris"}, NOW)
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

    rows = sessions([{"id": "w", "pid": 1, "status": "idle", "state": "blocked"},
                     {"id": "r", "pid": 1, "status": "busy"}],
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
def test_what_agents_write_is_escaped_before_it_is_drawn() -> None:
    assert _js("h.homeText('\"><script>x</script> & <img src=x onerror=1>')") == (
        "&quot;&gt;&lt;script&gt;x&lt;/script&gt; &amp; &lt;img src=x onerror=1&gt;")
    assert _js("h.homeText(null)") == "" and _js("h.homeText(7)") == "7"


def _run(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const h=require({json.dumps(str(_STATIC / 'home.js'))});"
                      f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_a_post_never_throws_and_says_what_went_wrong_in_words() -> None:
    got = _run("""
      global.fetch=async(u,o)=>({ok:true,status:200,json:async()=>({ok:true,detail:'sent'})});
      const good=await h.homePost('/home/send',{session:'a',text:'x'});
      global.fetch=async()=>{throw new Error('connection refused')};
      const down=await h.homePost('/home/send',{session:'a',text:'x'});
      global.fetch=async()=>({ok:false,status:500,json:async()=>{throw new Error('html')}});
      const bad=await h.homePost('/home/answer',{request:9,text:'x'});
      global.fetch=async()=>({ok:false,status:409,json:async()=>({detail:'No seat is held.'})});
      const refused=await h.homePost('/home/resume',{sessions:['a']});
      return {good,down,bad,refused};
    """)
    assert got["good"]["ok"] is True
    assert not got["down"]["ok"] and "did not answer" in got["down"]["detail"]
    assert not got["bad"]["ok"] and "ran into a problem" in got["bad"]["detail"]
    assert "refused" not in got["down"]["detail"] and "500" not in got["bad"]["detail"]
    assert got["refused"]["ok"] is False and got["refused"]["detail"] == "No seat is held."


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


def test_every_page_in_the_menu_can_be_noted_as_visited() -> None:
    import re
    from typing import get_args

    from src.api.app import VisitBody

    js = (Path(__file__).parent.parent / "src" / "ui" / "static" / "surfaces.js").read_text()
    menu = re.findall(r"\['(\w+)', '[A-Z]\w+', '\w+'\]", js)
    assert menu == ["conversations", "messages", "browse", "backups", "settings"]
    # the server still knows the old names too, for visits noted by an older page
    assert set(menu) <= set(get_args(VisitBody.model_fields["page"].annotation))


@needs_node
def test_times_read_in_words() -> None:
    ago = _js("[h.homeAgo(new Date(Date.now()-92*864e5).toISOString(), Date.now()), "
              "h.homeAgo(new Date(Date.now()-3600e3).toISOString(), Date.now()), "
              "h.homeAgo(new Date().toISOString(), Date.now())]")
    assert ago == ["92 days ago", "1 hour ago", "just now"]


def test_a_finished_turn_in_a_session_that_still_runs_is_open_and_a_closed_one_is_not() -> None:
    jobs = {"still": _job("done", 2), "gone": _job("done", 2)}
    got = {s["id"]: s for s in sessions([{"id": "still", "pid": 1, "status": "idle", "state": "done"}],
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


def test_a_wait_nobody_can_answer_is_a_quiet_mark_never_needs_you() -> None:
    """A session stood under Needs you with 'restore the osiris MCP server so settle can run' and 'You have
    hit your 5-hour limit, resets 3:20am'. Not a list of phrases: a line that speaks of the memory server
    or its tools being away, and a line that speaks of the usage limit, are waits no answer helps."""
    from datetime import datetime, timedelta

    from src.orchestrator.home import is_reconnect_advice, quiet_wait

    for away in ("restore the osiris MCP server so settle can run",
                 "the osiris tools are gone, please reconnect",
                 "osiris MCP server is down: waiting for it to come back",
                 "/mcp reconnect osiris"):
        assert is_reconnect_advice(away), away
    for real in ("Should I restore the database from last night's backup?",
                 "Merge the MCP spec change into main?", "Which server should I deploy to?"):
        assert not is_reconnect_advice(real), real
    now = datetime(2026, 12, 24, 3, 0).astimezone()          # 3:00 on this computer's clock
    stopped = now - timedelta(hours=1)
    before = quiet_wait("You have hit your 5-hour limit, resets 3:20am", stopped, now)
    assert before and before["kind"] == "paused" and "until 3:20 AM" in before["words"]
    later = quiet_wait("You have hit your 5-hour limit, resets 3:20am", stopped,
                       now.replace(hour=4, minute=0))
    assert later and "can go on now" in later["words"] and "uses your usage" in later["words"]
    assert quiet_wait("You have hit your limit", stopped, now)["until"] is None       # type: ignore[index]
    assert quiet_wait("Which database should I use?", stopped, now) is None


def test_a_command_whose_first_word_is_a_glob_a_pipe_or_an_id_says_nothing() -> None:
    from src.orchestrator.home import _step_of

    for nothing in ("ab12cd*.jsonl null |", "8f3a9c run", "> out.txt", "(cd x && ./run)",
                    "/tmp/a/ab12cd.jsonl x"):
        assert _step_of(nothing) == "Running a script", nothing
    assert _step_of("wrangler dev --ip 1.2.3.4") == "wrangler dev"


async def test_a_request_from_a_retired_seat_is_not_needs_you_and_one_from_a_living_seat_is(
        actions: Any) -> None:
    """A request whose sender's seat is retired asks nobody any more: nobody is left to act on the
    answer. It leaves Needs you and its count; it stays in Mail, unread as it is."""
    from src.orchestrator.home import needs_you, retired_senders
    from src.orchestrator.seats import bind_holder, ensure_seat

    for handle, agent in (("gone", "agent:rrrr1111"), ("here", "agent:llll2222")):
        seat = (await ensure_seat(actions, house="osiris", handle=handle, source="test"))["seat_id"]
        await actions.create_or_find_object("Agent", agent, "test")
        await bind_holder(actions, seat_id=seat, agent_id=agent)
        if handle == "gone":
            await actions.pool.execute("UPDATE objects SET status='retired' WHERE canonical=$1", seat)
    retired = await retired_senders(
        actions.pool, ["agent:rrrr1111", "agent:llll2222", "agent:nobody0"])
    assert retired == {"agent:rrrr1111"}      # a living seat, and an agent that never held one, stay
    when = datetime.now(UTC).isoformat()
    card = {"id": 1, "body": "please decide", "from_project": "p", "when": when}
    desk = {"needs_decision": [{**card, "id": 1, "from": "agent:rrrr1111"},
                               {**card, "id": 2, "from": "agent:llll2222"}]}
    items, older = needs_you([], desk, [], datetime.now(UTC), retired)
    assert [i["id"] for i in items] == [2] and older == 0


def test_a_record_that_says_working_but_wrote_nothing_for_an_hour_is_idle_not_at_work() -> None:
    def state(hours: float, kind: str = "working") -> str:
        job = _job(kind, hours)
        row = {"id": "x", "pid": 1, "status": "busy" if kind == "working" else "idle"}
        return str(sessions([row], {"x": job}, {"x": "osiris"}, NOW)[0]["state"])

    assert state(0.1) == "working" and state(0.8) == "working"          # a long step is still at work
    assert state(1.2) == "idle" and state(10) == "idle"              # nothing written for hours: a dead record
    assert state(10, "blocked") == "waiting"                        # what waits for the operator is not touched


def test_an_agent_whose_turn_is_over_but_whose_own_command_runs_is_awaiting_not_idle() -> None:
    def one(kinds: list[str], tasks: int = 1, hours: float = 0.1, status: str = "busy", doing: str = "") -> dict[str, Any]:
        job = {**_job("working", hours), "tempo": "idle", "inFlight": {"tasks": tasks, "queued": 0, "kinds": kinds}}
        row = {"id": "x", "pid": 1, "status": status}
        return sessions([row], {"x": job}, {"x": "osiris"}, NOW, doing=lambda _j: doing)[0]

    got = one(["local_bash"], doing="Running tests")
    assert got["state"] == "awaiting" and got["waits"] == "Waiting for its tests" and got["since"]
    assert one(["local_bash"])["waits"] == "Waiting for a running command"
    assert one(["local_agent"])["waits"] == "Waiting for a helper"
    assert one(["monitor"])["state"] == "idle"                      # a monitor watches and holds nothing
    assert one(["local_bash"], tasks=0)["state"] == "idle"           # nothing counted in flight
    assert one(["local_bash"], status="idle")["state"] == "idle"     # the list does not say busy


def test_a_command_that_has_run_for_hours_does_not_keep_an_agent_looking_busy() -> None:
    from src.orchestrator import home

    job = {**_job("working", 0.1), "tempo": "idle", "inFlight": {"tasks": 1, "queued": 0, "kinds": ["local_bash"]}}
    home._FIRST_AWAITED["x"] = NOW - timedelta(hours=3)
    got = sessions([{"id": "x", "pid": 1, "status": "busy"}], {"x": job}, {"x": "osiris"}, NOW)[0]
    assert got["state"] == "idle" and "x" not in home._FIRST_AWAITED
