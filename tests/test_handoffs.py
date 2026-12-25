# ruff: noqa: E501
"""A seat's handoff waits for the seat; a project's handoff may be taken on by anyone there."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.mcp_profile import shape_result
from src.orchestrator.agents import AgentIdentity
from src.orchestrator.compositions import seed_default_compositions
from src.orchestrator.recall import recall

NOW = datetime(2026, 1, 5, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _pool(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "_pool", actions.pool)
    monkeypatch.setattr(srv, "_agents", {})


def _as(agent: str, project: str | None = "widget", client: str = "crush") -> Any:
    live = SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name=client)))
    request = SimpleNamespace(headers={"mcp-session-id": agent})
    ctx = SimpleNamespace(session=live,
                          request_context=SimpleNamespace(request=request, session=live))
    srv._agents[f"sid:{agent}"] = AgentIdentity(
        agent_id=agent, session=agent, project=project, model=None, cwd=None)
    return ctx


async def _leave(agent: str, *, thread: bool = False) -> str:
    item = {"summary": f"{agent} stops here, the readme is left", "is_handoff": True,
            "repo": "widget"}
    if thread:
        out = await srv.settle(threads_open=[{**item, "kind": "task"}], ctx=_as(agent))
        return str(out["accepted"]["threads_opened"][0]["id"])
    out = await srv.settle(decisions=[item], ctx=_as(agent))
    return str(out["accepted"]["decisions"][0]["id"])


@pytest.mark.parametrize("thread", [False, True])
async def test_another_program_takes_on_a_project_handoff_and_orient_says_so(
    actions: Actions, thread: bool,
) -> None:
    await seed_default_compositions(actions.pool)
    ref = await _leave("agent:aa000001", thread=thread)
    out = await srv.ack_handoff(ref, ctx=_as("agent:bb000001", client="claude-code"))
    assert out["acknowledged"] is True
    seen = await srv.orient(ctx=_as("agent:cc000001"))
    if thread:  # its status is closed now, so it left the open list; it must not just vanish
        row = next(r for r in seen["handoffs_picked_up"] if r["id"] == ref)
    else:
        row = next(r for r in seen["recent_decisions"] if r["id"][:8] == ref)["picked_up"]
        assert "handoffs_picked_up" not in seen  # said once
    assert row["by"] == "agent:bb000001 (claude-code)" and row["at"]
    again = await srv.ack_handoff(ref, ctx=_as("agent:cc000001"))
    assert "already acknowledged" in again["error"]


async def test_reading_or_finishing_the_work_never_acknowledges_it(actions: Actions) -> None:
    ref = await _leave("agent:aa000001")
    ctx = _as("agent:bb000001")
    await srv.orient(ctx=ctx)
    await srv.recall(ref, ctx=ctx)
    await srv.settle(ctx=ctx)
    assert (await recall(actions.pool, ref))["is_handoff"] == "true"


@pytest.mark.parametrize("still_held", [True, False])
async def test_a_seats_handoff_stays_the_seats_even_after_it_was_vacated(
    actions: Actions, still_held: bool,
) -> None:
    ref = await _leave("agent:aa000001-ii")
    seat = await actions.create_or_find_object("Seat", "seat:x", "test")
    first = await actions.create_or_find_object("Agent", "agent:aa000001", "test")
    heir = await actions.create_or_find_object("Agent", "agent:aa000001-ii", "test")
    await actions.assert_property(heir, "succeeded_from", "agent:aa000001", "test", NOW, 0.9,
                                  evidence_class="direct_observation")
    # the seat was held by an ANCESTOR of the author, under another id
    await actions.create_link(first, seat, "holds", "test", NOW, 0.9,
                              evidence_class="self_declared")
    if not still_held:
        await actions.invalidate_link(first, seat, "holds", "test", datetime.now(UTC))
    out = await srv.ack_handoff(ref, ctx=_as("agent:bb000001"))
    assert "belongs to a seat" in out["error"]
    assert (await recall(actions.pool, ref))["is_handoff"] == "true"


async def test_who_is_not_in_the_project_may_not_take_it_on(actions: Actions) -> None:
    ref = await _leave("agent:aa000001")
    await actions.create_or_find_object("SoftwareProject", "repo:other", "test")
    assert "another project" in (
        await srv.ack_handoff(ref, ctx=_as("agent:bb000001", "other")))["error"]
    assert "mount in its project" in (
        await srv.ack_handoff(ref, ctx=_as("agent:bb000002", None)))["error"]
    assert "error" in await srv.ack_handoff(ref, ctx=None)


async def test_a_decision_that_only_mentions_the_word_is_nobody_elses_to_retire(
    actions: Actions,
) -> None:
    made = await srv.record_decision("The handoff format is plain text", repo="widget",
                                     ctx=_as("agent:aa000001"))
    out = await srv.ack_handoff(made["id"], ctx=_as("agent:bb000001"))
    assert "never marked" in out["error"]


async def _project(actions: Actions) -> Any:
    from src.orchestrator.capture import _resolve_repo

    return await _resolve_repo(actions.pool, "widget")


async def test_open_handoffs_leave_out_a_replaced_decision_a_closed_promise_and_count_a_twice_linked_one_once(
    actions: Actions,
) -> None:
    from src.orchestrator import handoffs

    await seed_default_compositions(actions.pool)
    old = await _leave("agent:aa000001")
    closed = await _leave("agent:aa000002", thread=True)
    kept = await _leave("agent:aa000003")
    twice = await _leave("agent:aa000004")
    ctx = _as("agent:aa000005")
    await srv.record_decision(summary="A newer handoff that replaces the first", kind="finding", repo="widget",
                              supersedes=old, ctx=ctx)
    await srv.thread(closed, action="resolve", because="done", ctx=ctx)
    project = await _project(actions)
    await actions.pool.execute(            # the same record linked to the project a second time
        "INSERT INTO links (from_id, to_id, type, properties, source_id, first_seen, last_seen, confidence, evidence_class) "
        "SELECT l.from_id, l.to_id, l.type, l.properties, l.source_id, l.first_seen, l.last_seen, l.confidence, l.evidence_class "
        "FROM links l WHERE l.type='in_repo' AND l.to_id=$1 AND l.from_id::text LIKE $2 || '%'",
        project, twice)
    rows, total = await handoffs.open_in(actions.pool, project)
    ids = [r["id"] for r in rows]
    assert old not in ids and closed not in ids                   # replaced, and closed: neither is open
    assert sorted(ids) == sorted([kept, twice]) and total == 2    # the twice-linked one is there once
    assert await handoffs.open_in(actions.pool, project, limit=0) == ([], 2)   # a count even when none are asked for


async def test_open_handoffs_leave_out_one_left_from_a_seat_even_through_its_ancestors(actions: Actions) -> None:
    from src.orchestrator import handoffs

    await seed_default_compositions(actions.pool)
    seated = await _leave("agent:aa000001-ii")        # its ancestor held a seat: the seat's own next session gets it
    anyone = await _leave("agent:aa000009")
    seat = await actions.create_or_find_object("Seat", "seat:x", "test")
    first = await actions.create_or_find_object("Agent", "agent:aa000001", "test")
    heir = await actions.create_or_find_object("Agent", "agent:aa000001-ii", "test")
    await actions.assert_property(heir, "succeeded_from", "agent:aa000001", "test", NOW, 0.9, evidence_class="direct_observation")
    await actions.create_link(first, seat, "holds", "test", NOW, 0.9, evidence_class="self_declared")
    rows, total = await handoffs.open_in(actions.pool, await _project(actions))
    assert [r["id"] for r in rows] == [anyone] and total == 1 and seated not in [r["id"] for r in rows]


async def test_a_handoff_read_in_from_a_file_shows_in_orient_marked_and_is_taken_on_once(
    actions: Actions,
) -> None:
    await seed_default_compositions(actions.pool)
    await _leave("agent:aa000001")                       # the project exists here
    proj = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='SoftwareProject' AND canonical LIKE '%widget'")
    d = await actions.create_or_find_object("Decision", "decision:fromafile01", "import:open-format")
    src = "imported(0123456789ab)/agent:far#self_declared@0.9"
    read_in = datetime.now(UTC) + timedelta(seconds=30)    # read in after the own handoff above
    for name, value in (("summary", "State of the board: the readme is left"),
                        ("rationale", "Start with the readme, then the tests"),
                        ("claimed_is_handoff", "true"), ("imported_from", "0123456789ab")):
        await actions.assert_property(d, name, value, src if name != "imported_from"
                                      else "import:open-format", read_in, 0.5,
                                      evidence_class="imported")
    await actions.create_link(d, proj, "in_repo", "import:open-format", NOW, 0.5)
    ledger = await actions.create_or_find_object(
        "Reference", "file-import:0123456789ab", "import:open-format")
    await actions.assert_property(ledger, "records_imported", "1", "import:open-format", NOW,
                                  0.5, evidence_class="imported")
    seen = await srv.orient(ctx=_as("agent:cc000001"))
    part = seen["came_from_a_file"]
    # a small install answers with fewer keys: this one must be among them
    assert shape_result("orient", seen)["came_from_a_file"] == part
    assert part["handoff"]["written_by_according_to_the_file"] == '"agent:far"'
    assert "readme, then the tests" in part["handoff"]["reason"]
    assert "handoff" not in seen or all(h["id"] != part["handoff"]["id"] for h in seen["handoff"])
    out = await srv.ack_handoff(part["handoff"]["id"], ctx=_as("agent:bb000001"))
    assert out["acknowledged"] is True and out["resolved"] is False
    after = await srv.orient(ctx=_as("agent:cc000001"))
    assert "came_from_a_file" not in after
    # taking it on records only who did: it is not made one of our own handoffs, its author and
    # its imported mark stay, and its words do not become the person's
    rows = {r["name"]: (r["value"], r["source_id"]) for r in await actions.pool.fetch(
        "SELECT name, value, source_id FROM current_assertions WHERE object_id=("
        "SELECT object_id FROM current_assertions WHERE name='claimed_is_handoff' LIMIT 1)")}
    assert "is_handoff" not in rows and "person_said" not in rows
    assert rows["summary"][1] == src and "imported_from" in rows
    assert not any(h["id"] == part["handoff"]["id"] for h in after.get("open_handoffs", []))
    again = await srv.ack_handoff(part["handoff"]["id"], ctx=_as("agent:cc000001"))
    assert "already acknowledged" in again["error"]


async def test_a_record_of_blanks_never_costs_a_session_its_bearings(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cut kept the words before the one it ran through and found none; the whole answer
    failed, in this project, from then on."""
    from src.orchestrator import about, from_file, handoffs

    assert handoffs.whole_words("one two three", 9) == "one two"
    assert handoffs.whole_words(" " * 500, 160) == handoffs.whole_words("", 160) == ""
    assert about._short(" " * 500 + "x", 300, "abc").strip().startswith("...")
    await seed_default_compositions(actions.pool)
    await _leave("agent:aa000001")
    proj = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='SoftwareProject' AND canonical LIKE '%widget'")
    d = await actions.create_or_find_object("Decision", "decision:blank0001", "import:open-format")
    late = datetime.now(UTC) + timedelta(seconds=30)
    for name, value in (("summary", " " * 500 + "x"), ("rationale", "\n" * 900 + "x"),
                        ("claimed_is_handoff", "true"), ("imported_from", "0123456789ab")):
        await actions.assert_property(d, name, value, "import:open-format", late, 0.5,
                                      evidence_class="imported")
    await actions.create_link(d, proj, "in_repo", "import:open-format", NOW, 0.5)
    ledger = await actions.create_or_find_object(
        "Reference", "file-import:0123456789ab", "import:open-format")
    await actions.assert_property(ledger, "records_imported", "1", "import:open-format", NOW,
                                  0.5, evidence_class="imported")
    seen = await srv.orient(ctx=_as("agent:cc000001"))
    assert "error" not in seen and seen["came_from_a_file"]["handoff"]["id"] == str(d)[:8]

    async def broken(*_a: Any) -> None:       # and whatever else a file may hold one day
        raise RuntimeError("no")

    monkeypatch.setattr(from_file, "came_from_a_file", broken)
    seen = await srv.orient(ctx=_as("agent:cc000001"))
    assert "error" not in seen and "came_from_a_file" not in seen and seen["recent_decisions"]
