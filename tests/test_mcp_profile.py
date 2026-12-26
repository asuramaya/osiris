# ruff: noqa: E501
"""The small profile of the MCP server: off by default, nine tools when on, the full server unchanged."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import pytest
from src import mcp_profile
from src import mcp_server as srv
from src.actions.core import Actions


@pytest.fixture
def core() -> object:
    srv.mcp.profile = "core"
    yield None
    srv.mcp.profile = "full"


async def test_the_default_is_the_whole_server_and_the_profile_is_off() -> None:
    assert srv.mcp.profile == "full" and srv.get_settings().osiris_mcp_profile == "full"
    names = {t.name for t in await srv.mcp.list_tools()}
    assert len(names) > 60 and {mcp_profile.real_name(n) for n in mcp_profile.CORE} <= names     # every core tool is a real tool of the full server


async def test_core_lists_eleven_tools_each_with_its_own_short_wording(core: object) -> None:
    tools = await srv.mcp.list_tools()
    assert sorted(t.name for t in tools) == sorted(mcp_profile.CORE) and len(tools) == 11
    for t in tools:
        assert t.description and len(t.description) < 700
        assert t.inputSchema["type"] == "object" and "title" not in json.dumps(t.inputSchema.get("properties", {}))
    schema = {t.name: t.inputSchema for t in tools}
    assert set(schema["record_decision"]["properties"]) == {"summary", "kind", "rationale", "grounds", "supersedes", "repo"}
    assert set(schema["acknowledge"]["properties"]) == {"ref"}
    # an agent here can write and read mail: the console offers messages, so the tools must be there
    assert set(schema["send"]["properties"]) == {"body", "to_agent", "to", "reply_to", "grade", "topic"} and schema["send"]["required"] == ["body"]
    assert set(schema["inbox"]["properties"]) == {"ack", "conversations", "conversation"}
    assert "ONLY what the person" in next(t.description for t in tools if t.name == "record_decision")   # an agent's own choice is a 'choice'
    assert schema["record_decision"]["required"] == ["summary"] and schema["mount"]["required"] == ["cwd"]


async def test_core_refuses_every_other_tool_by_name_and_full_answers_again(core: object) -> None:
    for other in ("seat", "fleet", "ack_handoff"):      # even the real name of acknowledge is not offered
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
            own = set(mcp_profile.OWN_PARAMETERS.get(t.name, ()))     # these the small profile answers itself
            assert set(t.inputSchema["properties"]) - own <= real[mcp_profile.real_name(t.name)], t.name
            assert own <= set(t.inputSchema["properties"]), t.name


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


async def test_an_agent_in_the_small_profile_writes_and_reads_mail_and_settles_it(
    actions: object, tmp_path: object, core: object,
) -> None:
    from pathlib import Path

    saved = srv._pool
    srv._pool = actions.pool  # type: ignore[attr-defined]
    try:
        root = Path(str(tmp_path))
        for n in ("a", "b"):
            (root / n).mkdir()
        ja, jb = str(root / "jobs" / "aaaa1111"), str(root / "jobs" / "bbbb2222")
        other = await srv.mount(cwd=str(root / "b"), job_dir=str(root / "jobs" / "bbbb2222"))
        await srv.mount(cwd=str(root / "a"), job_dir=str(root / "jobs" / "aaaa1111"))
        sent = await srv.send(body="Can you read the shed plan?", to_agent=other["agent"], grade="ask", session_anchor=ja)
        assert "sent" in sent, sent
        assert sent["conversation"] and sent["dm_to"] == other["agent"]
        await srv.mount(cwd=str(root / "b"), job_dir=str(root / "jobs" / "bbbb2222"))
        box = await srv.inbox(session_anchor=jb)
        assert [m["body"] for m in box["messages"]] == ["Can you read the shed plan?"]
        answered = await srv.send(body="Yes, it is fine.", reply_to=box["messages"][0]["id"], session_anchor=jb)
        assert answered["sent"] and answered["conversation"] == sent["conversation"]
        opened = await srv.inbox(conversation=sent["conversation"], session_anchor=jb)
        assert [i["text"] for i in opened["items"]] == ["Can you read the shed plan?", "Yes, it is fine."]
        assert (await srv.inbox(conversations=True, session_anchor=jb))["items"][0]["id"] == sent["conversation"]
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
    assert "took_on" in shaped["to_take_it_on"] and shaped["recent_decisions"] == [plain, taken]   # a lifted one is said once, at the top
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

async def test_an_unanswered_handoff_stays_in_orient_after_many_later_decisions_and_the_count_of_more_is_told(
    actions: object, monkeypatch: pytest.MonkeyPatch, core: object,
) -> None:
    from types import SimpleNamespace

    from src.orchestrator.agents import AgentIdentity

    monkeypatch.setattr(srv, "_pool", actions.pool)  # type: ignore[attr-defined]
    monkeypatch.setattr(srv, "_agents", {})
    live = SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name="crush")))
    ctx = SimpleNamespace(session=live, request_context=SimpleNamespace(
        request=SimpleNamespace(headers={"mcp-session-id": "agent:aa000009"}), session=live))
    srv._agents["sid:agent:aa000009"] = AgentIdentity(
        agent_id="agent:aa000009", session="agent:aa000009", project="widget", model=None, cwd=None)
    for n in range(7):
        await srv.record_decision(summary=f"Handoff number {n}: next step {n}", kind="handoff", rationale="why", repo="widget", ctx=ctx)
    for n in range(30):
        await srv.record_decision(summary=f"Later choice number {n}", kind="choice", rationale="why", repo="widget", ctx=ctx)
    out = await srv.orient(ctx=ctx)
    assert "Handoff number" not in str(out["recent_decisions"])                                    # cut off from the list
    assert len(out["open_handoffs"]) == 5 and out["open_handoffs_more"] == 2                      # the database still has them
    assert out["open_handoffs"][0]["summary"].startswith("Handoff number 6")                       # newest first
    shaped = mcp_profile.shape_result("orient", out)
    assert list(shaped)[0] == "handoff" and "open_handoffs" not in shaped and shaped["left_out"]["handoffs"] == 4 and len(shaped["handoff"]) == 3


def test_a_key_the_full_server_adds_later_does_not_reach_a_newcomer_but_an_error_always_does() -> None:
    for tool in ("mount", "orient", "record_decision", "open_thread", "settle"):
        got = mcp_profile.shape_result(tool, {"id": "a1", "project": "p", "invented_by_the_full_server": "word of the full server"})
        assert "invented_by_the_full_server" not in got, tool
    err = {"error": "a refusal", "why": "its reason", "invented_by_the_full_server": 1}
    for tool in ("mount", "orient", "settle", "thread"):
        assert "error" in mcp_profile.shape_result(tool, dict(err)), tool


def test_settle_writes_the_good_items_and_hands_the_bad_ones_back_word_for_word() -> None:
    args = {"decisions": [{"summary": "Keep it plain", "kind": "choice"}, {"summary": "  ", "kind": "choice"}, {"summary": "Odd one", "kind": "verdict"}],
            "threads_open": [{"summary": "Write the readme", "kind": "task"}]}
    kept, refused = mcp_profile.screen_settle(args)
    assert [d["summary"] for d in kept["decisions"]] == ["Keep it plain"] and len(kept["threads_open"]) == 1
    assert [r["item"] for r in refused] == [args["decisions"][1], args["decisions"][2]]           # as given, not reworded
    assert "needs a summary" in refused[0]["error"] and "not one of ruling, choice, finding or handoff" in refused[1]["error"]
    answered = mcp_profile.add_refused({"complete": True, "accepted": {}}, refused)
    assert answered["complete"] is False and len(answered["rejected"]) == 2 and "Nothing in 'rejected' was written" in answered["rejected_note"]
    assert mcp_profile.add_refused({"complete": True}, []) == {"complete": True}


def test_orient_on_a_heavy_project_stays_small_and_counts_what_it_left_out() -> None:
    long = "a decision with a long reason that goes on and on " * 12                     # about 600 characters
    got = {"you": "agent:x", "project": "p", "mail": "none",
           "recent_decisions": [{"id": f"d{n}", "summary": long, "kind": "choice"} for n in range(15)], "recent_decisions_more": 185,
           "open_threads": [{"id": f"t{n}", "summary": long, "kind": "task"} for n in range(40)],
           "open_handoffs": [{"id": f"h{n}", "kind": "decision", "summary": long, "at": "t"} for n in range(5)], "open_handoffs_more": 1}
    shaped = mcp_profile.shape_result("orient", got)
    import json as _json
    assert len(_json.dumps(shaped)) < 6000, len(_json.dumps(shaped))
    assert shaped["left_out"] == {"handoffs": 3, "older decisions": 194, "open promises": 32}
    assert [h["id"] for h in shaped["handoff"]] == ["h0", "h1", "h2"] and "recall with its id" in shaped["handoff"][0]["summary"]


def test_settle_says_which_ids_matched_nothing_and_both_kinds_of_refusal_arrive_together() -> None:
    got = {"complete": False, "missing_boxes": [], "note": "1 ref(s) that matched nothing",
           "accepted": {"decisions": [{"id": "a1", "is_handoff": False, "not_linked": ["feedface"], "repo_defaulted": {}}]},
           "rejected": [{"item": {"ref": "0000"}, "in": "threads_resolve", "error": "no open thread matches '0000'"}],
           "rejected_note": "Nothing in 'rejected' was written"}
    early = [{"item": {"summary": ""}, "in": "decisions", "error": "It needs a summary."}]
    out = mcp_profile.shape_result("settle", mcp_profile.add_refused(got, early))
    assert out["accepted"]["decisions"] == [{"id": "a1", "is_handoff": False, "not_linked": ["feedface"]}]
    assert "match nothing" in out["what_it_means"] and out["complete"] is False
    assert [r["in"] for r in out["rejected"]] == ["threads_resolve", "decisions"]
    fine = mcp_profile.shape_result("settle", {"complete": True, "accepted": {"decisions": [{"id": "a1"}]}, "missing_boxes": []})
    assert "match nothing" not in fine["what_it_means"]


def test_a_promise_that_was_closed_and_is_open_again_says_so_to_a_newcomer() -> None:
    again = {"closed_by": "agent:x", "at": "2026-01-05", "because": "done", "note": "this was closed and is open again"}
    one = mcp_profile.shape_result("open_thread", {"id": "t1", "summary": "Pay it", "status": "open", "reopened": again})
    assert one["reopened"] == again
    many = mcp_profile.shape_result("settle", {"complete": True, "missing_boxes": [], "accepted": {"threads_opened": [{"id": "t1", "reopened": again}]}})
    assert many["accepted"]["threads_opened"] == [{"id": "t1", "reopened": again}]


async def test_the_first_words_a_model_reads_name_only_tools_it_has(core: object) -> None:
    """A program may show a model nothing of a tool but its name until it asks: the server's text is what it reads."""
    small = srv.mcp._mcp_server.create_initialization_options().instructions or ""
    named = {t.name for t in srv.mcp._tool_manager.list_tools()} | set(mcp_profile.CORE)
    named -= {"stop", "project"}                   # plain words here, though the full server has tools of that name
    assert {w for w in re.findall(r"[a-z_]+", small) if w in named} == {
        "orient", "record_decision", "search", "settle"} <= set(mcp_profile.CORE)
    assert len(small) < 1200                       # some programs cut it at 2,048 characters
    srv.mcp.profile = "full"
    full = srv.mcp._mcp_server.create_initialization_options().instructions or ""
    assert full.startswith(small[:170]) and "get_status" in full and len(full) < 4096
    assert "took_on" not in full and "cwd set to its folder, then orient" in full     # its orient does not mount
    tools = {t.name for t in srv.mcp._tool_manager.list_tools()}
    assert "acknowledge" not in full and {"ack_handoff", "settle", "record_decision"} <= tools


async def test_settle_spells_out_the_fields_of_its_items_and_takes_each_of_them(core: object) -> None:
    lists = next(t for t in await srv.mcp.list_tools() if t.name == "settle").inputSchema["properties"]
    for key, tool in (("decisions", srv.record_decision), ("threads_open", srv.open_thread), ("threads_resolve", None)):
        spec = lists[key]["items"]
        item = {k: "x" for k in spec["properties"]}
        assert srv._settle_item(item, tool, spec["required"][0])[1] is None, key
    assert lists["threads_open"]["items"]["properties"]["kind"]["enum"] == ["obligation", "question", "task"]
    # closing one the way the thread tool closes it is no mistake
    assert srv._settle_item({"ref": "a1", "action": "resolve"}, None, "ref") == ({"ref": "a1"}, None)
    odd = {"ref": "a1", "action": "annotate"}
    assert srv._ignored(odd, srv._settle_item(odd, None, "ref")[0], None) == {"ignored": ["action"]}
    out = mcp_profile.shape_result("settle", {"complete": False, "missing_boxes": [], "accepted": {
        "decisions": [{"id": "a1", "ignored": ["reason"]}]}})
    assert out["accepted"]["decisions"][0]["ignored"] == ["reason"] and "'ignored'" in out["what_it_means"]


async def test_orient_shows_a_handoffs_reason_and_the_questions_an_agent_asked(core: object, actions: Actions) -> None:
    """Real sessions wrote what mattered into the reason, or as a question, and the next one was shown neither."""
    from src.orchestrator import capture, handoffs

    saved, srv._pool = srv._pool, actions.pool
    try:
        await capture.open_thread(actions, "Before a delete command is built, ask about the copy", repo="shelfproj", kind="question")
        long = "The folder is a network drive that refuses os.replace. " + "word " * 300 + "end"
        did = await capture.record_decision(actions, "Saving writes the file directly", rationale=long, repo="shelfproj", source="agent:first")
        await actions.assert_property(did, "is_handoff", "true", "agent:first", datetime.now(UTC), 0.9, evidence_class="self_declared")
        got = mcp_profile.shape_result("orient", await srv.orient(project="shelfproj"))
        full_profile, srv.mcp.profile = srv.mcp.profile, "full"
        wide = await srv.orient(project="shelfproj")
        srv.mcp.profile = full_profile
    finally:
        srv._pool = saved
    assert [q["summary"] for q in got["open_questions"]] == ["Before a delete command is built, ask about the copy"]
    (hand,) = got["handoff"]
    assert hand["reason"].startswith("The folder is a network drive") and len(hand["reason"]) < handoffs.REASON_CHARS + 80
    assert f"recall {str(did)[:8]} shows the other" in hand["reason"] and "wor ..." not in hand["reason"]
    assert wide["open_questions"] == got["open_questions"] and "reason" not in wide["open_handoffs"][0]
