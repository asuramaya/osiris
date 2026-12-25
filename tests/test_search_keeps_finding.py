"""What search finds today by id, by exact words or by a rare name, it must keep finding.

About twenty cases shaped like real queries (measured on the search log: short ids, keyword
bags, quoted phrases, one rare word, file and branch names, a typo). Made-up records only: a
small graph with ordinary decisions, a few long hand-off documents that mention many things,
and one target per case. Every case must keep the target in the first three hits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from src.actions.core import Actions
from src.orchestrator import compositions as comp

NOW = datetime.now(UTC)

TARGETS = {  # key -> (summary, rationale)
    "quorel": ("Quorel numbering is the encoding the recipe planner uses for tray names",
              "plain integers, no hashing"),
    "branch": ("Swap command tipped on branch ada-swap-cli, off the released head",
               "review requested"),
    "file": ("render_sheet.py keeps the grid at 30 fps when the preview is paused",
             "see the paint loop"),
    "box": ("Access to test-rig-1 is read-only for the examiner and goes through the gateway",
            "ask the keeper for a pass"),
    "phrase": ("Garden gate may be opened from the yard, never from a letter",
               "the yard shows who asked"),
    "install": ("One-step setup: the planner checks, shows a plan, asks for a typed yes",
                "nothing is written before the yes"),
    "bag": ("Cook picks basil by choice; the flavour mix detector stays quiet",
            "the choice is recorded once"),
    "story": ("The tray test counts oven memory per hour of baking, not per loaf",
              "numbers per hour"),
    "typo": ("The formulation engine takes a spec of plain steps and returns rows",
             "no code is run"),
    "hash": ("Landed as commit 5be07a1c with the tray queue holding plain data only",
             "a second reviewer read it"),
    "uuid": ("Rotating the pantry key re-labels jars in bounded batches", "resumable"),
    "short": ("The shift lease runs out by its own timestamp, no job needed", "tested"),
    "pr": ("PR 786 merged: the tray settings are per oven and baker",
           "admin reads only"),
    "rare2": ("The zorbel section is missing from the second stage, so the loader refuses it",
              "found with the vault tag log"),
    "two": ("Copies of the write-through ledger are forced to disk before an old one is removed",
            "fsync, then unlink"),
    "three": ("Retention of the shelf list keeps thirty days and tally rows only when they add "
              "something", "measured size"),
}

HANDOFFS = [
    "STATE OF THE BOARD, night shift. Live is main. The console, the worker, the pantry key, the "
    "queue, the branch list, the setup, the ledger copies, the tray settings, the test rig, "
    "the recipe planner, the garden gate, the tray test, the formulation engine, the "
    "cook, the flavour mix detector, the shift lease and the retention are all mentioned "
    "here once in passing so that the next session knows where things stand. " * 3
    for _ in range(4)]


async def _decision(a: Actions, summary: str, rationale: str, age_days: float = 3.0) -> str:
    oid = await a.create_or_find_object("Decision", f"decision:{uuid.uuid4().hex[:12]}", "t")
    when = NOW - timedelta(days=age_days)
    await a.assert_property(oid, "summary", summary, "agent:t", when, 0.9,
                            evidence_class="self_declared")
    if rationale:
        await a.assert_property(oid, "rationale", rationale, "agent:t", when, 0.9,
                                evidence_class="self_declared")
    return str(oid)


@pytest.fixture
async def world(actions: Actions) -> dict[str, str]:
    ids = {}
    for key, (s, r) in TARGETS.items():
        ids[key] = await _decision(actions, s, r, age_days=5 + len(ids))
    for i, text in enumerate(HANDOFFS):
        await _decision(actions, text, "", age_days=0.1 * (i + 1))
    for i in range(40):
        await _decision(actions, f"Routine decision {i}: the weekly report was sent and nobody "
                                 f"objected to item {i}", "ordinary", age_days=1 + i)
    from src.orchestrator import semantics

    semantics.set_embedder_for_tests(None)
    return ids


async def _hits(a: Actions, q: str) -> list[str]:
    res = await comp.run_spec(a.pool, {"op": "function", "name": "search",
                                       "args": {"q": q, "limit": 10}}, None, name="search")
    return [h["id"] for h in res["items"]["hits"]]


CASES = [  # (key, query): found today, must stay found (first three)
    ("quorel", "quorel"),
    ("quorel", "quorel numbering"),
    ("branch", "ada-swap-cli"),
    ("file", "render_sheet.py"),
    ("box", "test-rig-1"),
    ("box", "test-rig-1 read-only examiner"),
    ("phrase", '"Garden gate may be opened from the yard"'),
    ("phrase", "Garden gate may be opened from the yard"),
    ("install", "one-step setup"),
    ("bag", "cook picks basil by choice flavour mix detector"),
    ("story", "tray test oven memory"),
    ("hash", "5be07a1c"),
    ("pr", "PR 786 tray settings"),
    ("rare2", "zorbel loader"),
    ("two", "write-through ledger fsync"),
    ("three", "shelf retention thirty days"),
]


@pytest.mark.parametrize("key,query", CASES)
async def test_found_today_stays_found(
        actions: Actions, world: dict[str, str], key: str, query: str) -> None:
    got = await _hits(actions, query)
    assert world[key] in got[:3], (query, got[:3])


async def test_found_by_id_in_every_shape(actions: Actions, world: dict[str, str]) -> None:
    target = world["uuid"]
    for q in (target[:8], target[:12], target, f"pantry key {target[:8]}"):
        assert (await _hits(actions, q))[:1] == [target], q


async def test_a_typo_is_still_found_somewhere_in_the_first_ten(
        actions: Actions, world: dict[str, str]) -> None:
    assert world["typo"] in (await _hits(actions, "formulaton"))[:10]
