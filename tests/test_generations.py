"""generations: the seat's own count, an offset said aloud, a line newest first, paged."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator.generations import began_words, lineage, running_generations

T0 = datetime(2026, 12, 1, tzinfo=UTC)
_SD = "self_declared"


async def _line(actions: Actions, seat: str, specs: list[dict[str, Any]]) -> None:
    seat_oid = await actions.create_or_find_object("Seat", seat, seat)
    for i, sp in enumerate(specs):
        a = await actions.create_or_find_object("Agent", sp["id"], sp["id"])
        at = T0 + timedelta(hours=i)
        await actions.create_link(a, seat_oid, "holds", "test", at, 0.9, evidence_class=_SD)
        for name in ("seat_generation", "minted_because", "source_model", "harness"):
            if sp.get(name):
                await actions.assert_property(a, name, sp[name], "test", at, 0.9,
                                              evidence_class=_SD)
        if sp.get("note"):
            t = await actions.create_or_find_object("Thread", f"thread:{sp['id']}", "t")
            await actions.assert_property(t, "summary", sp["note"], sp["id"], at, 0.9,
                                          evidence_class=_SD)
            await actions.assert_property(t, "is_handoff", "true", sp["id"], at, 0.9,
                                          evidence_class=_SD)
    for i in range(len(specs) - 1):                      # each one ends when the next begins
        await actions.pool.execute(
            "UPDATE links SET valid_until=$1 WHERE type='holds' AND valid_until IS NULL "
            "AND from_id=(SELECT id FROM objects WHERE canonical=$2) "
            "AND to_id=$3", T0 + timedelta(hours=i + 1), specs[i]["id"], seat_oid)


async def test_the_number_counts_distinct_holders_and_says_when_it_rests_on_an_offset(
        actions: Actions) -> None:
    await _line(actions, "seat:g1", [
        {"id": "agent:a", "seat_generation": "53", "minted_because": "compaction"},
        {"id": "agent:b", "seat_generation": "99", "minted_because": "compaction"},   # drift
        {"id": "agent:c", "minted_because": "compaction"},                      # never numbered
    ])
    got = await running_generations(actions.pool, ["agent:a", "agent:c", "agent:none"])
    assert got["agent:a"]["generation"] == 53 and got["agent:a"]["rests_on_offset"] is True
    assert got["agent:c"]["generation"] == 55 and got["agent:c"]["counted"] == 3
    assert got["agent:c"]["offset"] == 52
    assert "agent:none" not in got                       # never held a seat: no number


async def test_no_offset_when_nothing_proves_one_and_a_low_stored_number_is_drift(
        actions: Actions) -> None:
    await _line(actions, "seat:g2", [
        {"id": "agent:d", "seat_generation": "1"}, {"id": "agent:e", "seat_generation": "1"}])
    await _line(actions, "seat:g3", [{"id": "agent:f"}, {"id": "agent:g", "seat_generation": "1"}])
    got = await running_generations(actions.pool, ["agent:e", "agent:g"])
    assert got["agent:e"]["generation"] == 2 and got["agent:e"]["rests_on_offset"] is False
    assert got["agent:g"]["generation"] == 2 and got["agent:g"]["offset"] == 0


async def test_a_holder_that_held_the_seat_twice_counts_once(actions: Actions) -> None:
    await _line(actions, "seat:g4", [{"id": "agent:h"}, {"id": "agent:i"}])
    seat = await actions.pool.fetchval("SELECT id FROM objects WHERE canonical='seat:g4'")
    h = await actions.pool.fetchval("SELECT id FROM objects WHERE canonical='agent:h'")
    await actions.create_link(h, seat, "holds", "test", T0 + timedelta(hours=9), 0.9,
                              evidence_class=_SD)
    got = await lineage(actions.pool, "seat:g4")
    assert got is not None and got["counted"] == 2 and got["total"] == 2
    assert [r["number"] for r in got["rows"]] == [2, 1]
    assert [r["held_twice"] for r in got["rows"]] == [False, True]


async def test_lineage_newest_first_with_model_harness_why_and_handoff(
        actions: Actions) -> None:
    await _line(actions, "seat:g5", [
        {"id": "agent:j", "seat_generation": "3", "source_model": "m-one",
         "harness": "claude-code", "minted_because": "office-birth", "note": "Pick up the chin."},
        {"id": "agent:k", "source_model": "m-one", "harness": "claude-code",
         "minted_because": "compaction"},
        {"id": "agent:l", "source_model": "m-two", "harness": "claude-code",
         "minted_because": "compaction"},
        {"id": "agent:m", "source_model": "m-two", "harness": "other",
         "minted_because": "compaction"},
    ])
    got = await lineage(actions.pool, "agent:k", limit=50)
    assert got is not None
    rows = got["rows"]
    assert [r["number"] for r in rows] == [6, 5, 4, 3]
    assert [r["began"] for r in rows] == ["harness changed", "model changed", "condensed",
                                          "new conversation"]
    assert [r["ended"] for r in rows] == [None, "harness changed", "model changed", "condensed"]
    assert rows[0]["holds_now"] is True and rows[0]["until"] is None
    assert rows[1]["until"] == rows[0]["since"]
    assert rows[3]["handoff"] == "Pick up the chin." and rows[2]["handoff"] is None
    assert rows[3]["model"] == "m-one" and rows[0]["harness"] == "other"
    assert got["earlier"] == {"count": 2, "words": "2 earlier generations, no record here"}
    assert got["rests_on_offset"] is True and got["next_before"] is None


async def test_paging_never_skips_or_repeats_and_the_earlier_line_comes_last(
        actions: Actions) -> None:
    await _line(actions, "seat:g6", [{"id": f"agent:p{i}"} for i in range(5)])
    await _line(actions, "seat:g7", [{"id": "agent:q0", "seat_generation": "4"}]
                + [{"id": f"agent:q{i}"} for i in range(1, 5)])
    seen: list[int] = []
    before = None
    pages = 0
    while True:
        got = await lineage(actions.pool, "seat:g7", limit=2, before=before)
        assert got is not None
        seen += [r["number"] for r in got["rows"]]
        pages += 1
        if got["next_before"] is None:
            assert got["earlier"]["count"] == 3          # only on the last page
            break
        assert got["earlier"] is None
        before = got["next_before"]
    assert seen == [8, 7, 6, 5, 4] and pages == 3
    plain = await lineage(actions.pool, "seat:g6", limit=100)
    assert plain is not None and plain["earlier"] is None and plain["offset"] == 0
    assert await lineage(actions.pool, "agent:nobody") is None


def test_why_a_generation_began_uses_what_was_seen_before_what_was_said() -> None:
    assert began_words("compaction", False, False) == "condensed"
    assert began_words("backfill:compaction", False, False) == "condensed"
    assert began_words("compaction", True, False) == "model changed"
    assert began_words("compaction", True, True) == "harness changed"
    assert began_words("live-swap", False, False) == "model changed"
    assert began_words("reanimation-of-retired", False, False) == "taken over"
    assert began_words("launch_seat: bind-before-spawn", False, False) == "new conversation"
    assert began_words(None, False, False) == "not recorded"


async def test_route_reads_for_this_computer_only_and_404s_a_stranger(
        actions: Actions) -> None:
    await _line(actions, "seat:g8", [{"id": "agent:r0"}, {"id": "agent:r1"}])
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def get(path: str, host: str = "127.0.0.1") -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)),
                base_url="http://127.0.0.1:8011") as c:
            return await c.get(path)

    ok = await get("/agents/lineage?ref=agent:r1&limit=1")
    assert ok.status_code == 200 and ok.json()["rows"][0]["number"] == 2
    assert ok.json()["next_before"] == 2
    assert (await get("/agents/lineage?ref=agent:ghost")).status_code == 404
    assert (await get("/agents/lineage?ref=agent:r1", host="10.0.0.9")).status_code == 403


async def test_running_sessions_get_their_number_by_job_folder(actions: Actions) -> None:
    from src.orchestrator.generations import for_jobs

    await _line(actions, "seat:g9", [{"id": "agent:s0", "seat_generation": "10"},
                                     {"id": "agent:s1"}])
    for job, agent, at in (("jobone", "agent:s1", T0 + timedelta(1)),
                           ("jobtwo", "agent:lonely", T0)):
        await actions.pool.execute(
            "INSERT INTO agent_mounts (session_key, agent_id, job_dir, mounted_at, last_seen, cwd) "
            "VALUES ($1,$2,$3,$4,$4,$5)", f"{job}{agent}", agent,
            f"/h/.claude/jobs/{job}", at, "/h")
    got = await for_jobs(actions.pool, ["jobone", "jobtwo", "jobthree"])
    assert got == {"jobone": {"number": 11, "rests_on_offset": True, "seat": "seat:g9",
                               "agent": "agent:s1"}}
    assert await for_jobs(actions.pool, []) == {}


async def test_every_agents_seat_is_read_at_once_and_is_the_same_seat_as_one_by_one(
        actions: Actions) -> None:
    """/agents/status read one seat per running agent in turn (86 reads, 0.4 s every 8 s). One
    read now answers for all of them, and picks the same seat `_seat_of_agent` picks."""
    from src.orchestrator.generations import _seat_of_agent

    await _line(actions, "seat:g7", [{"id": "agent:p1"}, {"id": "agent:p2"}])
    await _line(actions, "seat:g8", [{"id": "agent:p3"}])
    agents = ["agent:p1", "agent:p2", "agent:p3", "agent:nobody"]
    got = await running_generations(actions.pool, agents)
    for a in agents:
        seat = await _seat_of_agent(actions.pool, a)
        assert (got[a]["seat"] if a in got else None) == seat

    reads = 0
    real = actions.pool.fetch

    async def counted(*a: object, **k: object) -> object:
        nonlocal reads
        reads += 1
        return await real(*a, **k)  # type: ignore[arg-type]

    actions.pool.fetch = counted  # type: ignore[method-assign]
    try:
        await running_generations(actions.pool, agents)
    finally:
        actions.pool.fetch = real  # type: ignore[method-assign]
    assert reads <= 5, reads    # one for the seats, then two per seat (not 1 + 3 per agent)
