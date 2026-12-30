# ruff: noqa: E501
"""Condense this chat, and a new chat in the same place: each only on the person's click, refused
in words in the middle of a turn, and nothing sent or started by anything else."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import agent_chat

from tests.node_page import NODE, js

SID = "dead0001"
FULL = "dead0001-0000-4000-8000-000000000001"


def _row(**kw: Any) -> dict[str, Any]:
    return {"id": SID, "sessionId": FULL, "name": "[osiris] Ada", "cwd": "/work/ada",
            "state": "working", "status": "idle",
            "pid": None if kw.get("state") in ("stopped", "done") else 7, **kw}


def _listing(*rows: dict[str, Any]) -> Any:
    async def listing() -> list[dict[str, Any]]:
        return list(rows)
    return listing


class _Program:
    """A made-up program for these two choices: it records what it was asked."""

    name = "pocket"

    def __init__(self, takes: bool = True) -> None:
        self.said: list[tuple[str, str]] = []
        self.started: list[str] = []
        self.takes = takes

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        self.said.append((session_id, keep))
        return {"said": self.takes, "why": "" if self.takes else "Claude Code did not take the message."}

    async def spawn(self, *, repo: str, **kw: Any) -> dict[str, Any]:
        self.started.append(repo)
        return {"spawned": True, "repo": repo} if self.takes else {"error": "no room to start"}


async def test_condense_goes_to_a_running_session_between_turns_and_says_what_to_keep(actions: Actions) -> None:
    program = _Program()
    got = await agent_chat.compact(actions.pool, SID, "  the plan\nand the open\tbugs ",
                                   list_sessions=_listing(_row()), adapter=program)
    assert got["ok"] and got["detail"] == "Asked Ada to condense its chat, keeping: the plan and the open bugs. It does it between turns."
    assert program.said == [(FULL, "the plan and the open bugs")]
    audit = await actions.pool.fetchrow("SELECT payload FROM audit_log WHERE action='operator_compact_session'")
    assert audit is not None


async def test_condense_is_refused_in_words_in_a_turn_when_stopped_or_when_not_taken(actions: Actions) -> None:
    program = _Program()
    busy = await agent_chat.compact(actions.pool, SID, "", list_sessions=_listing(_row(status="busy")), adapter=program)
    assert busy == {"ok": False, "detail": "Ada is in the middle of a turn. Wait until that ends."}
    stopped = await agent_chat.compact(actions.pool, SID, "", list_sessions=_listing(_row(state="stopped")), adapter=program)
    assert stopped["ok"] is False and "not running" in stopped["detail"]
    long = await agent_chat.compact(actions.pool, SID, "x" * 501, list_sessions=_listing(_row()), adapter=program)
    assert long["ok"] is False and "over 500" in long["detail"]
    nobody = await agent_chat.compact(actions.pool, "zzzzzzzz", "", list_sessions=_listing(_row()), adapter=program)
    assert nobody["ok"] is False
    assert program.said == []                      # nothing was sent in any of them
    refused = await agent_chat.compact(actions.pool, SID, "", list_sessions=_listing(_row()), adapter=_Program(takes=False))
    assert refused == {"ok": False, "detail": "Claude Code did not take the message."}


async def test_a_new_chat_stops_the_running_one_and_starts_another_in_the_same_folder(actions: Actions) -> None:
    program, calls = _Program(), []
    state = {"up": True}

    async def listing() -> list[dict[str, Any]]:
        return [_row(state="working" if state["up"] else "stopped")]

    async def run(argv: list[str]) -> tuple[int, str]:
        calls.append(argv)
        state["up"] = False
        return 0, ""

    async def nobody(row: dict[str, Any]) -> bool:
        return False

    got = await agent_chat.new_chat(actions.pool, SID, list_sessions=listing, run=run, attached=nobody,
                                    adapter=program, wait=1)
    assert got == {"ok": True, "detail": "Started a new chat for Ada in the same place. The earlier chat stays readable."}
    assert calls == [["stop", SID]] and program.started == ["/work/ada"]


async def test_a_new_chat_is_refused_in_a_turn_and_starts_nothing_when_the_old_one_will_not_stop(actions: Actions) -> None:
    program = _Program()

    async def nobody(row: dict[str, Any]) -> bool:
        return False

    async def run(argv: list[str]) -> tuple[int, str]:
        return 1, "it would not"

    busy = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(_row(status="busy")), adapter=program)
    assert busy == {"ok": False, "detail": "Ada is in the middle of a turn. Wait until that ends."}
    stuck = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(_row()), run=run, attached=nobody,
                                      adapter=program, wait=1)
    assert stuck["ok"] is False and "No new chat was started." in stuck["detail"]
    nowhere = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(_row(cwd="")), adapter=program)
    assert nowhere["ok"] is False and "folder Ada works in is not known" in nowhere["detail"]
    assert program.started == []


async def test_a_new_chat_that_does_not_come_up_says_the_old_one_is_stopped(actions: Actions) -> None:
    async def nobody(row: dict[str, Any]) -> bool:
        return False

    got = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(_row(state="stopped")), run=None,  # type: ignore[arg-type]
                                    attached=nobody, adapter=_Program(takes=False), wait=1)
    assert got["ok"] is False
    assert got["detail"] == "Ada's earlier chat was not running, but the new chat did not start. no room to start Start it again from Home."


async def test_only_the_console_on_this_machine_can_ask_for_either(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    seen: list[Any] = []

    async def compact(pool: Any, session: str, keep: str = "", **kw: Any) -> dict[str, Any]:
        seen.append(("compact", session, keep))
        return {"ok": True, "detail": "done"}

    async def new_chat(pool: Any, session: str, **kw: Any) -> dict[str, Any]:
        seen.append(("new", session))
        return {"ok": True, "detail": "done"}

    from src.orchestrator import condense_act

    monkeypatch.setattr(condense_act, "start", compact)
    monkeypatch.setattr(agent_chat, "new_chat", new_chat)

    async def call(path: str, body: Any, host: str = "127.0.0.1", **h: str) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.post(path, json=body, headers=h)

    assert (await call("/agents/compact", {"session": SID, "keep": "the plan"})).json()["ok"]
    assert (await call("/agents/new-chat", {"session": SID})).json()["ok"]
    for path, body in (("/agents/compact", {"session": SID}), ("/agents/new-chat", {"session": SID})):
        assert (await call(path, body, host="10.0.0.9")).status_code == 403
        assert (await call(path, body, origin="https://evil.example")).status_code == 403
    assert seen == [("compact", SID, "the plan"), ("new", SID)]


def test_nothing_but_the_two_routes_condenses_or_starts_a_new_chat() -> None:
    root = Path(__file__).resolve().parents[1]
    callers = {p.relative_to(root).as_posix() for d in ("src", "scripts") for p in (root / d).rglob("*.py")
               if "agent_chat" in p.read_text() or ".compact(" in p.read_text()}
    # condense_act.py is the Condense now button's act (hand-over first, then the condensing)
    assert callers == {"src/api/app.py", "src/orchestrator/agent_chat.py",
                       "src/orchestrator/condense_act.py"}


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_menu_offers_both_as_real_choices_and_asks_before_a_new_chat() -> None:
    def run(expression: str) -> Any:
        return js("harness.js", expression)

    ada = "{id:'j1',name:'Ada',can:['send']}"
    assert run("h.harnessChatHtml({id:'j1',name:'Ada',can:[]})") == ""          # not running: nothing offered
    closed = run(f"h.harnessChatHtml({ada})")
    assert "This chat" in closed and "Condense now" not in closed
    opened = run(f"(h.HARN.chatOpen='j1', h.harnessChatHtml({ada}))")
    assert "Condense now" in opened and "New chat in the same place" in opened and "Start the new chat" not in opened
    sure = run(f"(h.HARN.chatOpen='j1', h.HARN.chatSure='j1', h.harnessChatHtml({ada}))")
    assert "Start the new chat" in sure and "stays readable" in sure and "Not now" in sure
    assert "\u25BE" not in closed and "arrow" not in closed          # no arrow on the button
    mins = run("(globalThis.netNow=()=>1000000*1000, [h.harnessRunsWords([]), h.harnessRunsWords([{running:false,started:1}]), "
               "h.harnessRunsWords([{running:true,started:1000000-720}]), h.harnessRunsWords([{running:true,started:1000000-20}]), "
               "h.harnessRunsWords([{running:true,started:1000000-720},{running:true,started:1000000-60}]), h.harnessRunsWords([{running:true}])])")
    assert mins == ["", "", " Its running command, 12 minutes in, is stopped too.", " Its running command, just started, is stopped too.",
                    " Its 2 running commands, the longest 12 minutes in, are stopped too.", " Its running command, is stopped too."]
    asked = run(f"(globalThis.netNow=()=>1000000*1000, h.HARN.chatOpen='j1', h.HARN.chatSure='j1', h.harnessChatHtml({ada}, [{{running:true,started:1000000-720}}]))")
    assert "A new one starts in the same folder. Its running command, 12 minutes in, is stopped too." in asked
    said = run(f"(h.HARN.chatOpen='j1', h.HARN.chatSay.j1={{ok:false,detail:'Ada is in the middle of a turn. Wait until that ends.'}}, h.harnessChatHtml({ada}))")
    assert "in the middle of a turn" in said and 'role="alert"' in said


class _Forking(_Program):
    """A made-up program that can continue a chat from a message: it records what it was asked."""

    def __init__(self, *, refuse: str | None = None) -> None:
        super().__init__()
        self.refuse, self.order, self.first_words = refuse, [], ""

    async def fork(self, *, session_id: str, at: str, repo: str, notice: Any = "",
                   model: str | None = None, before_start: Any = None) -> dict[str, Any]:
        from src.orchestrator.transcript_cut import Cut

        self.order.append("copy written")
        if self.refuse:
            return {"forked": False, "why": self.refuse}
        cut = Cut(end=10, inside_turn=True, ended_at="2026-12-29T05:01:00+00:00", lines=3)
        if before_start is not None and (why := await before_start(cut)):
            return {"forked": False, "why": why}
        self.first_words = await notice(cut) if callable(notice) else notice
        self.order.append("started")
        return {"forked": True, "session_id": "beef0002-0000-4000-8000-000000000002",
                "inside_turn": True, "ended_at": cut.ended_at, "lines": 3}


async def _seat_of_ada(actions: Actions) -> str:
    from src.orchestrator.seats import bind_holder, ensure_seat

    seat = (await ensure_seat(actions, house="osiris", handle="Ada", source="test"))["seat_id"]
    await actions.create_or_find_object("Agent", "agent:aaaa1111", "test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:aaaa1111")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, project, agent_id, seat_id, last_seen) "
        "VALUES ($1, '/work/ada', 'osiris', 'agent:aaaa1111', $2, now())", f"/home/x/.claude/jobs/{SID}", seat)
    return str(seat)


async def test_continue_from_a_message_stops_the_running_chat_only_after_the_copy_is_checked(actions: Actions) -> None:
    await _seat_of_ada(actions)
    program, calls = _Forking(), []
    state = {"up": True}

    async def listing() -> list[dict[str, Any]]:
        return [_row(state="working" if state["up"] else "stopped")]

    async def run(argv: list[str]) -> tuple[int, str]:
        calls.append(argv)
        program.order.append("stopped")
        state["up"] = False
        return 0, ""

    async def nobody(row: dict[str, Any]) -> bool:
        return False

    got = await agent_chat.continue_from(actions.pool, SID, "120.0", list_sessions=listing, run=run, attached=nobody,
                                         adapter=program, wait=1)
    assert got["ok"] is True and got["session"].startswith("beef0002")
    clock = datetime.fromisoformat("2026-12-29T05:01:00+00:00").astimezone().strftime("%H:%M")
    assert got["detail"] == f"Ada continues in a new chat from a message of {clock}. The earlier chat stays readable."
    assert program.order == ["copy written", "stopped", "started"]          # the stop comes after the copy and before the start
    assert calls == [["stop", SID]]
    words = program.first_words
    assert words.startswith("System notice: this chat is a copy of an earlier one, up to 2026-12-29T05:01:00+00:00.")
    assert "The folder was not set back" in words
    # the copy is the seat's next session: filed in the ledger and mounted for the same agent
    filed = await actions.pool.fetchval("SELECT 1 FROM current_assertions WHERE name = 'anchor_sid:beef0002'")
    mount = await actions.pool.fetchrow("SELECT agent_id FROM agent_mounts WHERE job_dir LIKE '%/jobs/beef0002'")
    assert filed == 1 and mount is not None and mount["agent_id"] == "agent:aaaa1111"
    audit = await actions.pool.fetchrow("SELECT 1 FROM audit_log WHERE action='operator_continue_session'")
    assert audit is not None


async def test_continue_from_is_refused_in_a_turn_and_stops_nothing_when_the_copy_cannot_be_made(actions: Actions) -> None:
    calls: list[list[str]] = []

    async def run(argv: list[str]) -> tuple[int, str]:
        calls.append(argv)
        return 0, ""

    busy = await agent_chat.continue_from(actions.pool, SID, "0.0", list_sessions=_listing(_row(status="busy")), adapter=_Forking())
    assert busy == {"ok": False, "detail": "Ada is in the middle of a turn. Wait until that ends."}
    refused = await agent_chat.continue_from(actions.pool, SID, "0.0", list_sessions=_listing(_row()), run=run,
                                             adapter=_Forking(refuse="That turn has not finished yet. Wait until it ends."))
    assert refused == {"ok": False, "detail": "That turn has not finished yet. Wait until it ends."}
    assert calls == []                                    # nothing was stopped: the copy never came to be
    nowhere = await agent_chat.continue_from(actions.pool, SID, "0.0", list_sessions=_listing(_row(cwd="")), adapter=_Forking())
    assert nowhere["ok"] is False and "not known" in nowhere["detail"]


async def test_a_chat_that_will_not_stop_is_left_running_and_the_copy_unused(actions: Actions) -> None:
    program = _Forking()

    async def run(argv: list[str]) -> tuple[int, str]:
        return 1, "it would not"

    async def nobody(row: dict[str, Any]) -> bool:
        return False

    got = await agent_chat.continue_from(actions.pool, SID, "0.0", list_sessions=_listing(_row()), run=run, attached=nobody,
                                         adapter=program, wait=1)
    assert got["ok"] is False and "Nothing was started." in got["detail"] and "started" not in program.order


async def test_the_first_words_name_the_mail_the_earlier_chat_read_after_the_cut(actions: Actions) -> None:
    from datetime import UTC, datetime, timedelta

    from src.orchestrator.mailbox import send_message

    await actions.create_or_find_object("Agent", "agent:aaaa1111", "test")
    cut = datetime(2026, 12, 29, 5, 0, tzinfo=UTC)
    early = await send_message(actions.pool, from_agent="agent:bbbb2222", from_project=None,
                               to_agent="agent:aaaa1111", body="before the cut", grade="fyi")
    later = await send_message(actions.pool, from_agent="agent:bbbb2222", from_project=None,
                               to_agent="agent:aaaa1111", body="after the cut", grade="ask")
    await actions.pool.execute("UPDATE fleet_messages SET read_at = $2 WHERE id = $1", early["id"], cut - timedelta(minutes=5))
    await actions.pool.execute("UPDATE fleet_messages SET read_at = $2 WHERE id = $1", later["id"], cut + timedelta(minutes=5))
    unseen = await agent_chat._unseen_mail(actions.pool, "agent:aaaa1111", cut.isoformat())
    assert unseen == [(int(later["id"]), "agent:bbbb2222")]

    class Names:
        def of(self, who: str) -> str:
            return {"agent:bbbb2222": "Bo"}[who]

    words = agent_chat.notice_words(cut.isoformat(), unseen, Names())
    assert words.startswith("System notice: this chat is a copy of an earlier one, up to 2026-12-29T05:00:00+00:00.")
    assert f"which you have not seen: {later['id']} from Bo." in words
    assert "Mail the earlier chat read" not in agent_chat.notice_words(cut.isoformat(), [], Names())


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_continue_from_asks_a_short_question_with_the_time_and_only_what_applies() -> None:
    def run(expression: str) -> Any:
        return js("harness.js", f"(globalThis.netNow=()=>1000000*1000, {expression})")

    ada, it = "{id:'j1',name:'Ada',can:['send']}", "{id:'120.0'}"
    assert run(f"h.harnessForkLinkHtml({{id:'j1',name:'Ada',can:[]}}, {it})") == ""      # not running: no offer
    link = run(f"h.harnessForkLinkHtml({ada}, {it})")
    assert 'data-fork="open"' in link and "Continue from here" in link and "\u25BE" not in link
    assert run(f"h.harnessForkBoxHtml({ada}, {it}, [])") == ""                         # nothing is asked before the click
    wait = run(f"(h.FORK.at='120.0', h.FORK.plan=null, h.harnessForkBoxHtml({ada}, {it}, []))")
    assert "Looking where the copy would end" in wait and 'data-fork="go"' not in wait
    plan = "{ok:true,running:true,ended_at:'2026-12-29T14:32:00+00:00',inside_turn:true}"
    box = run(f"(h.FORK.at='120.0', h.FORK.plan={plan}, h.harnessForkBoxHtml({ada}, {it}, [{{running:true,started:1000000-720}}]))")
    assert "Continue Ada\u2019s chat from this message" in box
    assert "Ada\u2019s chat is stopped and stays readable. A copy up to 2026-12-29T14:32:00+00:00 goes on as a new chat." in box
    assert "Files and changes made after that stay as they are." in box
    assert "Its running command, 12 minutes in, is stopped too." in box
    assert "Stop Ada and continue from here" in box and "Not now" in box and box.count("<p ") == 4
    stopped = run(f"(h.FORK.at='120.0', h.FORK.plan={{ok:true,running:false,ended_at:'x'}}, h.harnessForkBoxHtml({ada}, {it}, [{{running:true,started:1}}]))")
    assert "is stopped and" not in stopped and "running command" not in stopped and ">Continue from here<" in stopped
    refused = run(f"(h.FORK.at='120.0', h.FORK.plan={{ok:false,detail:\"This agent's program cannot do that.\"}}, h.harnessForkBoxHtml({ada}, {it}, []))")
    assert "This agent&#39;s program cannot do that." in refused or "This agent's program cannot do that." in refused
    assert 'data-fork="go"' not in refused and 'role="alert"' in refused
    after = run(f"(h.FORK.at='120.0', h.FORK.say={{ok:true,detail:'Ada continues in a new chat.'}}, h.harnessForkBoxHtml({ada}, {it}, []))")
    assert "Ada continues in a new chat." in after and 'data-fork="go"' not in after
    assert run(f"(h.FORK.at='999.0', h.harnessForkBoxHtml({ada}, {it}, []))") == ""     # only under the message that was chosen


async def test_the_plan_and_the_continue_routes_answer_this_console_only(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    seen: list[Any] = []

    async def plan(pool: Any, session: str, at: str, **kw: Any) -> dict[str, Any]:
        seen.append(("plan", session, at))
        return {"ok": True, "who": "Ada", "running": False, "ended_at": None, "inside_turn": False}

    async def go(pool: Any, session: str, at: str, **kw: Any) -> dict[str, Any]:
        seen.append(("go", session, at))
        return {"ok": True, "detail": "done"}

    monkeypatch.setattr(agent_chat, "continue_plan", plan)
    monkeypatch.setattr(agent_chat, "continue_from", go)

    async def call(method: str, path: str, host: str = "127.0.0.1", **kw: Any) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.request(method, path, **kw)

    assert (await call("GET", f"/agents/continue/plan?session={SID}&at=120.0")).json()["ok"]
    assert (await call("POST", "/agents/continue", json={"session": SID, "at": "120.0"})).json()["ok"]
    assert (await call("GET", f"/agents/continue/plan?session={SID}&at=1", host="10.0.0.9")).status_code == 403
    assert (await call("POST", "/agents/continue", host="10.0.0.9", json={"session": SID, "at": "1"})).status_code == 403
    assert (await call("POST", "/agents/continue", json={"session": SID, "at": "1"}, headers={"origin": "https://evil.example"})).status_code == 403
    assert seen == [("plan", SID, "120.0"), ("go", SID, "120.0")]


async def test_the_plan_for_one_message_makes_nothing_and_refuses_in_a_turn(actions: Actions) -> None:
    class Plans:
        name = "pocket"

        async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]:
            return {"possible": at == "120.0", "ended_at": "2026-12-29T14:32:00+00:00", "inside_turn": True,
                    "why": "That turn has not finished yet. Wait until it ends."}

    ok = await agent_chat.continue_plan(actions.pool, SID, "120.0", list_sessions=_listing(_row()), adapter=Plans())
    assert ok == {"ok": True, "who": "Ada", "running": True, "ended_at": "2026-12-29T14:32:00+00:00", "inside_turn": True}
    no = await agent_chat.continue_plan(actions.pool, SID, "5.0", list_sessions=_listing(_row()), adapter=Plans())
    assert no == {"ok": False, "detail": "That turn has not finished yet. Wait until it ends."}
    busy = await agent_chat.continue_plan(actions.pool, SID, "120.0", list_sessions=_listing(_row(status="busy")), adapter=Plans())
    assert busy == {"ok": False, "detail": "Ada is in the middle of a turn. Wait until that ends."}
