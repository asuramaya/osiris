"""Orient at scale: the speed-ups must not change what is said. Real Postgres, small data,
the awkward cases (a winner that differs from another current row, a record with none of the
properties asked about, a take of a table)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.actions.core import Actions
from src.orchestrator import compositions as comp
from src.orchestrator import handoffs
from src.orchestrator.capture import open_thread, record_decision
from src.orchestrator.vitals import operator_debts

T0 = datetime(2026, 5, 1, tzinfo=UTC)


async def test_state_index_only_narrows_the_winner_still_decides(actions: Actions) -> None:
    pool = actions.pool
    proj = await actions.create_or_find_object("SoftwareProject", "scaleproj", "test")
    # a thread two sources disagree about: the higher-confidence one says it is closed
    t = await actions.create_or_find_object("Thread", "split-thread", "test")
    await actions.create_link(t, proj, "in_repo", "test", T0, 0.9)
    await actions.assert_property(t, "summary", "split", "src-a", T0, 0.9)
    await actions.assert_property(t, "status", "open", "src-a", T0, 0.5)
    await actions.assert_property(t, "status", "resolved", "src-b", T0, 0.9)
    await actions.assert_property(t, "owner", "operator", "src-a", T0, 0.5)
    await actions.assert_property(t, "owner", "somebody", "src-b", T0, 0.9)
    await actions.assert_property(t, "is_handoff", True, "src-a", T0, 0.5)
    await actions.assert_property(t, "is_handoff", False, "src-b", T0, 0.9)
    assert (await operator_debts(pool))["owed"] == 0
    rows, total = await handoffs.open_in(pool, proj, limit=5)
    assert total == 0 and rows == []
    # and one that really is the operator's open handoff
    real = await actions.create_or_find_object("Thread", "real-thread", "test")
    await actions.create_link(real, proj, "in_repo", "test", T0, 0.9)
    await actions.assert_property(real, "summary", "real", "src-a", T0, 0.9)
    await actions.assert_property(real, "status", "open", "src-a", T0, 0.9)
    await actions.assert_property(real, "owner", "operator", "src-a", T0, 0.9)
    await actions.assert_property(real, "is_handoff", True, "src-a", T0, 0.9)
    assert (await operator_debts(pool))["owed"] == 1
    rows, total = await handoffs.open_in(pool, proj, limit=5)
    assert total == 1


async def test_briefing_recent_decisions_are_the_newest_unreplaced_ones(
        actions: Actions) -> None:
    pool = actions.pool
    ids = []
    for i in range(20):
        ids.append(await record_decision(
            actions, f"decision number {i:02d}", kind="finding", repo="briefproj"))
    proj = await pool.fetchval("SELECT id FROM objects WHERE canonical LIKE '%briefproj'")
    # one withdrawn, one replaced: neither may appear
    await actions.assert_property(ids[19], "retracted", True, "test", T0, 0.9)
    await actions.assert_property(ids[18], "superseded_by", "x", "test", T0, 0.9)
    await open_thread(actions, "an open promise", repo="briefproj")
    out = await comp.run_spec(pool, comp.PROJECT_BRIEFING, proj, name="project-briefing")
    rows = out["items"]["recent_decisions"]
    texts = [r["summary"] for r in rows]
    assert len(texts) == 15
    assert "decision number 19" not in texts and "decision number 18" not in texts
    assert texts[0] == "decision number 17"  # newest first
    assert len(set(texts)) == 15
    _ = T0 + timedelta(0)
