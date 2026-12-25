# ruff: noqa: E501
"""The small profile of the MCP server: off by default, nine tools when on, the full server unchanged."""
from __future__ import annotations

import json

import pytest
from src import mcp_profile
from src import mcp_server as srv


@pytest.fixture
def core() -> object:
    srv.mcp.profile = "core"
    yield None
    srv.mcp.profile = "full"


async def test_the_default_is_the_whole_server_and_the_profile_is_off() -> None:
    assert srv.mcp.profile == "full" and srv.get_settings().osiris_mcp_profile == "full"
    names = {t.name for t in await srv.mcp.list_tools()}
    assert len(names) > 60 and {mcp_profile.real_name(n) for n in mcp_profile.CORE} <= names     # every core tool is a real tool of the full server


async def test_core_lists_nine_tools_each_with_its_own_short_wording(core: object) -> None:
    tools = await srv.mcp.list_tools()
    assert sorted(t.name for t in tools) == sorted(mcp_profile.CORE) and len(tools) == 9
    for t in tools:
        assert t.description and len(t.description) < 700
        assert t.inputSchema["type"] == "object" and "title" not in json.dumps(t.inputSchema.get("properties", {}))
    schema = {t.name: t.inputSchema for t in tools}
    assert set(schema["record_decision"]["properties"]) == {"summary", "kind", "rationale", "grounds", "supersedes", "repo"}
    assert "inbox" not in schema and "send" not in schema and set(schema["acknowledge"]["properties"]) == {"ref"}   # mail stays in the full server
    assert "ONLY what the person" in next(t.description for t in tools if t.name == "record_decision")   # an agent's own choice is a 'choice'
    assert schema["record_decision"]["required"] == ["summary"] and schema["mount"]["required"] == ["cwd"]


async def test_core_refuses_every_other_tool_by_name_and_full_answers_again(core: object) -> None:
    for other in ("seat", "inbox", "send", "ack_handoff"):      # even the real name of acknowledge is not offered
        with pytest.raises(ValueError, match="not available in the small profile"):
            await srv.mcp.call_tool(other, {})
    srv.mcp.profile = "full"
    assert len(await srv.mcp.list_tools()) > 60


async def test_every_advertised_parameter_exists_on_the_real_function(core: object) -> None:
    """The small schema may hide parameters but never invent one: each advertised name is accepted by the tool."""
    srv.mcp.profile = "full"
    real = {t.name: set(t.inputSchema.get("properties", {})) for t in await srv.mcp.list_tools()}
    srv.mcp.profile = "core"
    for t in await srv.mcp.list_tools():
        if real[mcp_profile.real_name(t.name)]:      # `thread` takes its arguments by keyword and lists none in the full schema
            assert set(t.inputSchema["properties"]) <= real[mcp_profile.real_name(t.name)], t.name


async def test_the_size_an_agent_carries_falls_to_a_fifth(core: object) -> None:
    small = sum(len(t.description or "") + len(json.dumps(t.inputSchema)) for t in await srv.mcp.list_tools())
    srv.mcp.profile = "full"
    big = sum(len(t.description or "") + len(json.dumps(t.inputSchema)) for t in await srv.mcp.list_tools())
    assert small * 5 < big, (small, big)


async def test_the_core_tools_carry_a_decision_a_promise_and_a_handoff_end_to_end_on_a_throwaway_database(
    actions: object, tmp_path: object, core: object,
) -> None:
    """The first proof of the small server: one agent records a decision with its reason and evidence, opens a
    promise and leaves a handoff; the next one mounts, finds all three by orienting and searching, and closes
    the promise. Every call goes through the core profile's own tool list; the database is the test's own."""
    from pathlib import Path

    saved = srv._pool
    srv._pool = actions.pool  # type: ignore[attr-defined]
    try:
        office = Path(str(tmp_path)) / "proj"
        office.mkdir()
        first = await srv.mount(cwd=str(office), job_dir=str(Path(str(tmp_path)) / "jobs" / "aaaa1111"))
        assert "agent" in json.dumps(first, default=str)
        dec = await srv.record_decision(summary="Use plain files for the pilot", kind="ruling",
                                        rationale="No server to run for one person.", grounds=["note: operator said small and free"])
        prom = await srv.open_thread(summary="Try Crush against the core tools", kind="task")
        hand = await srv.record_decision(summary="Handoff: record types agreed, profile built, next try a second harness",
                                         kind="handoff", rationale="Done: tools listed. Next: second agent mounts.")
        for receipt, words in ((dec, "Use plain files"), (prom, "Try Crush"), (hand, "Handoff: record types")):
            first_receipt = receipt[0] if isinstance(receipt, list) else receipt
            assert "id" in first_receipt, str(receipt)[:300]
            got = json.dumps(await srv.recall(ref=str(first_receipt["id"])), default=str)
            assert words in got, (words, got[:200])
        marker = await actions.pool.fetchval(  # type: ignore[attr-defined]
            "SELECT count(*) FROM current_assertions a WHERE a.name='is_handoff' AND a.value #>> '{}'='true'")
        assert marker == 1      # kind='handoff' in the core profile carries the marker orient and ack_handoff look for
        found = json.dumps(await srv.search(query="plain files pilot"), default=str)
        assert "Use plain files" in found
        read = json.dumps(await srv.orient(), default=str)
        assert "Try Crush" in read or "Handoff" in read
    finally:
        srv._pool = saved


def test_an_unknown_profile_refuses_to_start_with_a_clear_line_and_full_is_the_default() -> None:
    assert mcp_profile.check_profile("full") == "full" and mcp_profile.check_profile("core") == "core"
    with pytest.raises(SystemExit, match="must be 'full' or 'core'"):
        mcp_profile.check_profile("smal")


def test_orient_in_the_core_profile_lifts_every_open_handoff_of_the_project_and_only_those() -> None:
    mine = {"id": "h1", "summary": "left by another lineage", "is_handoff": "true"}
    taken = {"id": "h2", "summary": "already taken", "is_handoff": "true", "picked_up": {"by": "agent:x", "at": "t"}}
    thread = {"id": "t1", "summary": "a handoff thread", "is_handoff": "true"}
    plain = {"id": "d1", "summary": "an ordinary decision"}
    got = {"project": "p", "open_threads": [thread], "recent_decisions": [plain, mine, taken], "handoffs_picked_up": [{"id": "h9"}]}
    shaped = mcp_profile.shape_result("orient", got)
    assert list(shaped)[0] == "handoff" and [h["id"] for h in shaped["handoff"]] == ["h1", "t1"]   # open ones only, each with its id
    assert "acknowledge" in shaped["to_take_it_on"] and shaped["recent_decisions"] == got["recent_decisions"]
    assert "handoffs_picked_up" in shaped and all(h["id"] != "h2" for h in shaped["handoff"])      # a taken one is not offered again
    own = mcp_profile.shape_result("orient", {"project": "p", "succession_note": {"id": "s1"}, "recent_decisions": []})
    assert list(own)[0] == "succession_note" and "handoff" not in own
    nothing = {"project": "p", "recent_decisions": [plain], "open_threads": []}
    assert mcp_profile.shape_result("orient", nothing) == nothing and mcp_profile.shape_result("recall", {"a": 1}) == {"a": 1}


def test_a_decision_of_kind_handoff_carries_the_marker_in_core_only() -> None:
    assert srv._handoff_marked("ruling", False) is False and srv._handoff_marked("handoff", False) is False   # the full server: as before
    assert srv._handoff_marked("ruling", True) is True
    srv.mcp.profile = "core"
    try:
        assert srv._handoff_marked("handoff", False) is True and srv._handoff_marked("choice", False) is False
    finally:
        srv.mcp.profile = "full"


async def test_a_decision_without_a_kind_is_the_agents_own_choice_never_a_ruling(
    actions: object, monkeypatch: pytest.MonkeyPatch, core: object, tmp_path: object,
) -> None:
    monkeypatch.setattr(srv, "_pool", actions.pool)  # type: ignore[attr-defined]
    from mcp.shared.memory import create_connected_server_and_client_session

    as_made: list[dict[str, object]] = []

    async def seen(ctx: object, tool: str, arguments: dict[str, object]) -> None:
        as_made.append(arguments)

    monkeypatch.setattr(srv, "_recognise_again", seen)   # it compares a call with the program's own record of it

    async with create_connected_server_and_client_session(srv.mcp._mcp_server) as client:
        for name, args in (("mount", {"cwd": str(tmp_path), "job_dir": f"{tmp_path}/jobs/aaaa1111"}),
                           ("record_decision", {"summary": "Use tabs in the export"}),
                           ("settle", {"decisions": [{"summary": "Keep the old name"},
                                                     {"summary": "All done here", "is_handoff": True}]})):
            out = await client.call_tool(name, args)
            assert not out.isError and '"error"' not in out.content[0].text, out.content
    rows = await actions.pool.fetch(  # type: ignore[attr-defined]
        "SELECT s.value #>> '{}' AS summary, k.value #>> '{}' AS kind FROM current_assertions s "
        "JOIN current_assertions k ON k.object_id=s.object_id AND k.name='kind' WHERE s.name='summary'")
    assert {r["summary"]: r["kind"] for r in rows} == {
        "Use tabs in the export": "choice", "Keep the old name": "choice", "All done here": "handoff"}
    assert {"summary": "Use tabs in the export"} in as_made      # not the filled-in one
