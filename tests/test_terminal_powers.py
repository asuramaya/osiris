# ruff: noqa: E501
"""What a terminal could do for a chat and the console could not: choose how hard a running agent
thinks, and look at what is connected to the program. Both through the adapter, so another program
says what it can or that it cannot. Made-up names and folders; no real program, login or file."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import agent_terminal
from src.orchestrator import harness_process as hp

from tests.node_page import NODE, js

SID = "dead0001"
FULL = "dead0001-0000-4000-8000-000000000001"


def _row(**kw: Any) -> dict[str, Any]:
    return {"id": SID, "sessionId": FULL, "name": "[osiris] Ada", "cwd": "/work/ada",
            "state": "working", "status": "idle", "pid": 7, **kw}


def _listing(*rows: dict[str, Any]) -> Any:
    async def listing() -> list[dict[str, Any]]:
        return list(rows)
    return listing


class _Program:
    name = "pocket"

    def __init__(self, takes: bool = True) -> None:
        self.asked: list[tuple[str, str]] = []
        self.takes = takes

    def effort_levels(self) -> list[str]:
        return ["low", "high"]

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]:
        self.asked.append((session_id, level))
        return {"said": self.takes, "why": "" if self.takes else "The program did not take it."}


async def test_a_level_is_asked_only_of_a_running_agent_between_turns_and_only_a_known_one(actions: Actions) -> None:
    program = _Program()
    done = await agent_terminal.set_effort(actions.pool, SID, "high", list_sessions=_listing(_row()), adapter=program)
    assert done["ok"] is True and done["detail"] == "Asked Ada to think at high from its next turn."
    assert program.asked == [(FULL, "high")]
    audit = await actions.pool.fetchrow("SELECT payload FROM audit_log WHERE action='operator_effort_session'")
    assert audit is not None and audit["payload"]["ok"] is True
    busy = await agent_terminal.set_effort(actions.pool, SID, "low", list_sessions=_listing(_row(status="busy")), adapter=program)
    assert busy["ok"] is False and "middle of a turn" in busy["detail"]
    off = await agent_terminal.set_effort(actions.pool, SID, "low", list_sessions=_listing(_row(state="stopped", pid=None)), adapter=program)
    assert off["ok"] is False and "not running" in off["detail"]
    odd = await agent_terminal.set_effort(actions.pool, SID, "turbo", list_sessions=_listing(_row()), adapter=program)
    assert odd["ok"] is False and "no such level" in odd["detail"]
    assert len(program.asked) == 1                      # none of the refusals sent anything
    refused = await agent_terminal.set_effort(actions.pool, SID, "low", list_sessions=_listing(_row()), adapter=_Program(takes=False))
    assert refused["ok"] is False and refused["detail"] == "The program did not take it."


async def test_a_program_with_no_levels_or_nothing_to_show_says_so_in_words() -> None:
    adapters = [hp.DshAdapter(), hp.CrushAdapter()]
    for adapter in adapters:
        assert adapter.effort_levels() == []
        assert (await adapter.set_effort(session_id=FULL, level="high"))["said"] is False
        shown = await adapter.connected()
        assert shown["known"] is False and shown["why"].startswith("This agent's program")


def test_the_levels_of_the_program_are_the_ones_it_names() -> None:
    assert hp.ClaudeAdapter().effort_levels() == ["low", "medium", "high", "xhigh", "max"]


def test_tools_are_read_from_files_and_never_show_a_secret(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    folder = tmp_path / "work"
    folder.mkdir()
    (home / ".claude.json").write_text(json.dumps({
        "mcpServers": {"maps": {"command": "/opt/tools/bin/mapserver", "args": ["--token", "SECRETARG"], "env": {"KEY": "SECRETENV"}},
                       "notes": {"url": "https://notes.example.test/v1/mcp?key=SECRETQUERY", "headers": {"x": "SECRETHEAD"}}},
        "projects": {str(folder): {"mcpServers": {"local": {"command": "localtool"}}}}}))
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": {"asked": {"command": "./run-it.sh"}}}))
    rows = hp.servers_of(str(folder), home=home)
    assert [(r["name"], r["how"], r["what"], r["where"]) for r in rows] == [
        ("maps", "a program on this computer", "mapserver", "set up by you"),
        ("notes", "an address", "notes.example.test", "set up by you"),
        ("local", "a program on this computer", "localtool", "set up by you for this folder"),
        ("asked", "a program on this computer", "run-it.sh", "asked for by the folder")]
    assert "SECRET" not in json.dumps(rows)
    assert hp.servers_of(None, home=tmp_path / "nowhere") == []


def test_plugins_come_from_the_programs_own_json_and_junk_gives_none() -> None:
    raw = json.dumps([{"name": "tidy@market", "version": "1.2.0", "enabled": True, "marketplace": "market"},
                      {"id": "bright@market", "enabled": False}, "junk", {"nothing": 1}]).encode()
    got = hp.plugins_of(raw)
    assert [(p["name"], p["version"], p["on"]) for p in got] == [("bright", "", False), ("tidy", "1.2.0", True)]
    assert hp.plugins_of(json.dumps({"installed": [{"name": "solo"}]}).encode())[0]["name"] == "solo"
    assert hp.plugins_of(b"not json") == [] and hp.plugins_of(b"{}") == []


async def test_what_is_connected_asks_the_program_for_plugins_and_starts_no_tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.orchestrator import programs

    asked: list[tuple[str, ...]] = []

    async def printed(*argv: str, limit: float) -> bytes:
        asked.append(argv)
        return json.dumps([{"name": "tidy", "version": "1"}]).encode()

    monkeypatch.setattr(programs, "printed", printed)
    monkeypatch.setattr(hp.Path, "home", classmethod(lambda cls: tmp_path))
    out = await hp.ClaudeAdapter().connected(None)
    assert out["known"] is True and out["plugins"][0]["name"] == "tidy" and out["tools"] == []
    assert asked == [tuple(hp.plugin_list_argv())] and "mcp" not in asked[0]       # never `mcp list`: it starts each tool

    async def slow(*argv: str, limit: float) -> bytes:
        raise TimeoutError

    monkeypatch.setattr(programs, "printed", slow)
    late = await hp.ClaudeAdapter().connected(None)
    assert late["plugins"] == [] and "could not be read" in late["why"]


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_chat_menu_offers_the_levels_and_settings_shows_what_is_connected() -> None:
    ada = "{id:'j1',name:'Ada',can:['send']}"
    assert js("harness.js", f"h.effortRowHtml({ada})") == ""            # the program did not say its levels
    html = js("harness.js", f"(h.HARN.by.j1={{effort:'high',effort_levels:['low','high','xhigh']}}, h.effortRowHtml({ada}))")
    assert 'data-effort="set"' in html and '<option value="high" selected>High</option>' in html and ">Extra high</option>" in html
    assert "How hard Ada thinks" in html
    assert js("settings.js", "h.setConnectedHtml(null)") == ""
    shown = js("settings.js", "h.setConnectedHtml({known:true,tools:[{name:'maps',how:'an address',what:'maps.example.test',where:'set up by you'}],plugins:[{name:'tidy',version:'1',on:true,from:'market'}]})")
    assert "maps" in shown and "maps.example.test" in shown and "tidy" in shown and "nothing is started to ask" in shown


# --- the mode a NEW chat may start in --------------------------------------------------------------

def test_only_the_modes_of_the_list_can_be_started_in_and_never_the_one_that_skips_every_question() -> None:
    from src.orchestrator import harness_panel

    assert [harness_panel.start_word(m) for m in ("manual", "edits", "plan", "auto")] == [
        "default", "acceptEdits", "plan", "auto"]
    assert harness_panel.start_word(None) is None and harness_panel.start_word("") is None
    for bad in ("bypassPermissions", "bypass", "dontAsk", "skip", "acceptEdits "):
        with pytest.raises(ValueError):
            harness_panel.start_word(bad)


def test_a_mode_goes_on_a_new_start_and_a_resume_refuses_any_option() -> None:
    assert hp.background_argv(name="n", permission_mode="plan")[-2:] == ["--permission-mode", "plan"] or \
        "--permission-mode" in hp.background_argv(name="n", permission_mode="plan")
    assert "--permission-mode" not in hp.background_argv(name="n")
    with pytest.raises(ValueError):
        hp.background_argv(resume_session="abcd1234", permission_mode="plan")


class _Starter:
    name = "pocket"

    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []

    async def spawn(self, *, repo: str, **kw: Any) -> dict[str, Any]:
        self.started.append({"repo": repo, **kw})
        return {"spawned": True, "repo": repo}


async def test_a_new_chat_starts_in_the_chosen_mode_or_none_and_refuses_a_mode_it_does_not_offer(
    actions: Actions,
) -> None:
    from src.orchestrator import agent_chat

    stopped = _row(state="stopped", pid=None)
    program = _Starter()
    got = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(stopped), adapter=program, mode="plan")
    assert got["ok"] is True and program.started == [{"repo": "/work/ada", "permission_mode": "plan"}]
    plain = _Starter()
    await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(stopped), adapter=plain)
    assert plain.started == [{"repo": "/work/ada"}]                     # no choice: nothing is passed
    odd = _Starter()
    refused = await agent_chat.new_chat(actions.pool, SID, list_sessions=_listing(stopped), adapter=odd, mode="bypassPermissions")
    assert refused["ok"] is False and "not a mode a new chat can start in" in refused["detail"] and odd.started == []


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_question_of_a_new_chat_offers_four_modes_and_never_the_one_that_skips_questions() -> None:
    ada = "{id:'j1',name:'Ada',can:['send']}"
    html = js("harness.js", f"(h.HARN.chatOpen='j1', h.HARN.chatSure='j1', h.harnessChatHtml({ada}))")
    assert 'data-chat="mode"' in html and "As the program starts it" in html
    for words in ("Ask first", "Edit freely", "Plan only", "Automatic"):
        assert f">{words}</option>" in html
    low = html.lower()
    assert "bypass" not in low and "skip" not in low and "dangerous" not in low


# --- an earlier chat the program no longer lists ---------------------------------------------------

async def test_a_chat_the_program_no_longer_lists_can_still_be_copied_from_its_file(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    import json

    from src.orchestrator import agent_chat

    home = tmp_path / "home"
    folder = home / ".claude" / "projects" / "-work-ada"
    folder.mkdir(parents=True)
    sid = "ab12cd34-0000-4000-8000-000000000001"
    chat = folder / f"{sid}.jsonl"
    chat.write_text(json.dumps({"type": "user", "cwd": "/work/ada", "message": {"content": "hello"}}) + "\n")
    from src.orchestrator import conversation

    monkeypatch.setattr(conversation, "PROJECTS", home / ".claude" / "projects")
    made = agent_chat._chat_file_row(sid[:8])
    assert made is not None and made["cwd"] == "/work/ada" and made["sessionId"] == sid and made["pid"] is None
    assert agent_chat._chat_file_row("zzzzzzzz") is None and agent_chat._chat_file_row("ab12cd34-x") is None

    async def empty() -> list[dict[str, Any]]:
        return []                                                     # the program's list does not know it

    row, why = await agent_chat._row_for_copy(sid[:8], empty)
    assert why is None and row is not None and row["sessionId"] == sid

    class Program:
        async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]:
            return {"possible": True, "ended_at": "2026-12-30T01:00:00+00:00", "inside_turn": False}

    plan = await agent_chat.continue_plan(actions.pool, sid[:8], "0.0", list_sessions=empty, adapter=Program())
    assert plan["ok"] is True and plan["running"] is False
    assert hp.ClaudeAdapter._chat_file(sid[:8]) == chat               # and the adapter finds the file too
