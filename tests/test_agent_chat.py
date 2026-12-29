# ruff: noqa: E501
"""Condense this chat, and a new chat in the same place: each only on the person's click, refused
in words in the middle of a turn, and nothing sent or started by anything else."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import agent_chat

from tests.node_page import NODE, js

SID = "4481a964"
FULL = "4481a964-7cdd-45c4-96bf-3cfbad982d45"


def _row(**kw: Any) -> dict[str, Any]:
    return {"id": SID, "sessionId": FULL, "name": "[osiris] Ada", "cwd": "/work/ada",
            "state": "working", "status": "idle", **kw}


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

    monkeypatch.setattr(agent_chat, "compact", compact)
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
    assert callers == {"src/api/app.py", "src/orchestrator/agent_chat.py"}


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
