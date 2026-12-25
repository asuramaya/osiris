"""The repair for the replacements settle ignored: from a session file to the marks and back."""
from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.orchestrator import handoffs
from src.orchestrator.capture import record_decision
from src.orchestrator.replaced_by_settle import mark, plan, read_pairs, unmark


def _call(n: int, items: Any, became: list[str] | None,
          refused: list[str] | None = None) -> list[str]:
    ask = {"type": "tool_use", "id": f"t{n}", "name": "mcp__osiris__settle",
           "input": {"decisions": items}}
    lines = [{"timestamp": f"2026-08-{n:02}T00:00:00Z", "message": {"content": [ask]}}]
    if became is not None:
        said = {"accepted": {"decisions": [{"id": i} for i in became], "threads_opened": []},
                "rejected": [{"kind": "decision", "summary": s} for s in refused or []]}
        lines.append({"timestamp": "", "message": {"content": [{
            "type": "tool_result", "tool_use_id": f"t{n}",
            "content": [{"type": "text", "text": json.dumps(said)}]}]}})
    return [json.dumps(line) for line in lines]


async def _decide(actions: Actions, summary: str) -> str:
    return str(await record_decision(actions, summary, repo="widget", source="agent:one"))


async def test_the_ignored_replacements_are_marked_and_taken_back(actions: Actions) -> None:
    pool = actions.pool
    one, two, three, four = [await _decide(actions, f"State number {n}") for n in range(1, 5)]
    marked_since = await _decide(actions, "Marked since")
    await record_decision(actions, "Marks it", repo="widget", source="agent:one",
                          supersedes=marked_since)
    await actions.assert_property(uuid.UUID(one), "is_handoff", "true", "agent:one",
                                  srv.datetime.now(srv.UTC), 0.9, evidence_class="self_declared")

    def item(n: int, old: str) -> dict[str, str]:
        return {"summary": f"State number {n}", "supersedes": old}

    lines = [
        "not json, mcp__osiris__settle",
        # refused items have no id in the answer; a list may arrive as text
        *_call(1, json.dumps([{"summary": "Refused", "supersedes": one}, item(2, one[:8])]),
               [two[:8]], ["Refused"]),
        *_call(2, [item(3, two[:8])], [three[:8]]),
        *_call(3, [item(4, two[:8])], [four[:8]]),              # the later one counts
        *_call(4, [item(1, two[:8])], [one[:8]]),               # one -> two -> one
        *_call(5, [item(3, three[:8])], [three[:8]]),           # itself
        *_call(6, [item(4, marked_since[:8])], [four[:8]]),
        *_call(7, [item(4, "deadbeef")], [four[:8]]),
        *_call(8, [item(4, three[:8])], None),                  # no answer in the file
        *_call(9, [{"summary": "Said otherwise", "supersedes": three[:8]}], [four[:8]]),
        *_call(10, [{"summary": "State number 4"}], [four[:8]]),
    ]
    pairs = read_pairs(lines)
    assert len(pairs) == 9
    # the same call copied to another file, without its time or with its answer cut away
    call, answer = (json.loads(line) for line in lines[1:3])
    poorer = [json.dumps({**call, "timestamp": None}), json.dumps(answer | {"message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "threads_opened, cut"}]}})]
    assert read_pairs([*poorer, *lines]) == read_pairs([*lines, *poorer]) == pairs
    rows = await plan(pool, pairs)
    # the newest claim on a decision is looked at first, so the 4th call takes `two`
    todo = {(r["old"], r["new"]) for r in rows if not r["skip"]}
    assert todo == {(two, one)}
    why = [r["skip"] for r in rows]
    assert why[0] == "it would make a circle"
    assert all("a later call replaced it" in str(w) for w in why[1:3])
    assert why[4] == "it would make a circle"
    assert str(why[5]).startswith("already replaced by")
    assert why[6] == "the old decision is not there"
    assert "does not say which" in str(why[7]) and "something else" in str(why[8])

    rows = await plan(pool, pairs[:3])
    assert [r["skip"] is None for r in rows] == [True, False, True]
    assert rows[0]["handoff"] and rows[0]["old_summary"] == "State number 1"
    project = await pool.fetchval("SELECT id FROM objects WHERE type='SoftwareProject'")

    async def listed() -> tuple[int, int]:
        return ((await handoffs.open_in(pool, project))[1],
                (await srv.get_decision_list("widget", limit=0))["total"])

    before = await listed()
    events = await pool.fetchval("SELECT count(*) FROM assertions")
    assert await mark(actions, rows, "first") == 2
    assert await listed() == (before[0] - 1, before[1] - 2)
    assert all(r["skip"] for r in await plan(pool, pairs[:3]))  # a second run finds nothing
    assert await unmark(actions, "another") == 0
    assert await unmark(actions, "first") == 2
    assert await listed() == before
    assert await pool.fetchval("SELECT count(*) FROM assertions") == events + 12  # nothing deleted
    assert await unmark(actions, "first") == 0
    still = await pool.fetchval(
        "SELECT count(*) FROM current_assertions WHERE name='superseded_by' "
        "AND value #>> '{}' <> ''")
    assert still == 1  # the one somebody else marked


@pytest.fixture(autouse=True)
def _pool(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "_pool", actions.pool)
