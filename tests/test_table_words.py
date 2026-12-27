"""The table's filter by words: a rare word is looked up in an index, a common or a short one row by
row, and both find the same things. A line carries what the table shows and nothing more."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import compositions
from src.orchestrator.compositions import list_objects_scoped, run_spec


async def _made(actions: Actions) -> None:
    now = datetime.now(UTC)
    for name, facts in {
        "decision:a1": {"summary": "The mast is oiled", "rationale": "A quokka sat on the roadmap"},
        "decision:b2": {"summary": "The hinge is oiled", "rationale": "No reason was given"},
        "decision:c3": {"summary": "A quokka again", "alias": "mast"},
        "commit:quokka9": {"subject": "Nothing of it in the words", "title": "50% done"},
    }.items():
        kind = "Commit" if name.startswith("commit") else "Decision"
        oid = await actions.create_or_find_object(kind, name, "agent:ada")
        for k, v in facts.items():
            await actions.assert_property(oid, k, v, "agent:ada", now, 0.9)


@pytest.mark.parametrize("cap", [0, 2000])
async def test_words_find_the_same_whether_they_are_looked_up_or_read_row_by_row(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, cap: int,
) -> None:
    await _made(actions)
    monkeypatch.setattr(compositions, "_COMMON_WORD", cap)       # 0: every word is a common one
    monkeypatch.setattr(compositions, "_common_words", {})

    async def found(q: str, **kw: Any) -> set[str]:
        rows = await list_objects_scoped(actions.pool, q=q, sort="made", **kw)
        return {r["canonical"] for r in rows}

    assert await found("QUOKKA") == {"decision:a1", "decision:c3", "commit:quokka9"}
    assert await found("map quokka") == {"decision:a1"}          # each word anywhere, in any order
    assert await found("mast") == {"decision:a1"}                # only in what is written about it
    assert await found("quokka sa") == {"decision:a1"}           # a word too short for the index
    assert await found("quokka zebra") == set()
    assert await found("quokka", object_types=["Commit"]) == {"commit:quokka9"}


async def test_the_words_of_the_table_stand_in_two_indexes(actions: Actions) -> None:
    made = {r["n"]: r["d"] for r in await actions.pool.fetch(
        "SELECT indexname AS n, indexdef AS d FROM pg_indexes "
        "WHERE indexname IN ('assertions_words', 'objects_canonical_words')")}
    assert len(made) == 2 and all("gin_trgm_ops" in d for d in made.values())
    assert "is_current" in made["assertions_words"]


async def test_a_line_of_the_table_carries_no_long_text(actions: Actions) -> None:
    now = datetime.now(UTC)
    oid = await actions.create_or_find_object("Decision", "decision:long", "agent:ada")
    await actions.assert_property(oid, "summary", "The mast is oiled. " + "w " * 3000, "agent:ada",
                                  now, 0.9)
    scope = {"sort": "made", "context": True, "types": ["Decision"]}
    full = (await run_spec(actions.pool, {"op": "select", "scope": scope}))["items"][0]
    line = (await run_spec(
        actions.pool, {"op": "select", "scope": {**scope, "lines": True}}))["items"][0]
    assert "props" in full and "props" not in line and len(str(line)) < 700
    assert line["title"] == full["title"] and line["title"].startswith("The mast is oiled")
    assert {k: v for k, v in full.items() if k in line} == line


async def test_the_agents_of_the_table_are_those_with_a_seat_and_words_are_looked_for_in_them(
    actions: Actions,
) -> None:
    now = datetime.now(UTC)
    seat = await actions.create_or_find_object("Seat", "seat:s1", "agent:ada")
    for name, held in (("agent:ada", True), ("agent:bea", False), ("agent:cy", True)):
        oid = await actions.create_or_find_object("Agent", name, "agent:ada")
        await actions.assert_property(oid, "name", f"Oiler {name[6:]}", "agent:ada", now, 0.9)
        if held:
            await actions.create_link(oid, seat, "holds", "agent:ada", now, 0.9)
    await actions.pool.execute(          # this one gave its seat back
        "UPDATE links SET valid_until = now() - interval '1 hour' WHERE type = 'holds' "
        "AND from_id = (SELECT id FROM objects WHERE canonical = 'agent:cy')")

    async def found(**kw: Any) -> set[str]:
        rows = await list_objects_scoped(actions.pool, sort="made", quiet=True, **kw)
        return {r["canonical"] for r in rows}

    group = ["Agent", "Seat", "Person"]
    assert await found(object_types=group) == {"agent:ada", "seat:s1"}
    assert await found(object_types=["Agent"]) == {"agent:ada"}
    assert await found(object_types=group, q="oiler") == {"agent:ada"}
    assert await found(object_types=group, q="hinge") == set()
    assert {"agent:ada", "seat:s1"} == {
        c for c in await found() if c.startswith(("agent:", "seat:"))}      # as with everything


async def test_a_common_word_is_counted_once_and_not_for_every_page(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _made(actions)
    known: dict[str, float] = {}
    monkeypatch.setattr(compositions, "_COMMON_WORD", 2)
    monkeypatch.setattr(compositions, "_common_words", known)
    first = await compositions._ids_with_words(actions.pool, ["oiled", "hinge"])
    assert first == await compositions._ids_with_words(actions.pool, ["oiled", "hinge"])
    assert first[0] and first[1] == ["oiled"]
    assert list(known) == ["oiled"]


@pytest.mark.parametrize("sort", ["made", "moved"])
async def test_a_notice_of_the_system_is_no_line_of_the_table_in_either_order(
    actions: Actions, sort: str,
) -> None:
    from src.orchestrator.mailbox import send_message

    now = datetime.now(UTC)
    ids = {}
    for key, body, event in (
            ("notice", "Ada's memory was condensed; it goes on as generation 3.", True),
            ("plain", "The lamp is bright again.", False)):
        sent = await send_message(actions.pool, from_agent="agent:ada", from_project="barnyard",
                                  to_agent="agent:bo", body=body, grade="fyi", event=event)
        oid = await actions.create_or_find_object("Message", f"message:{sent['id']}", "agent:ada")
        await actions.assert_property(oid, "summary", body, "agent:ada", now, 0.9)
        ids[key] = f"message:{sent['id']}"
    rows = await list_objects_scoped(actions.pool, sort=sort, quiet=True, object_types=["Message"])
    got = {r["canonical"] for r in rows}
    assert ids["plain"] in got and ids["notice"] not in got
    every = await list_objects_scoped(
        actions.pool, sort=sort, quiet=False, object_types=["Message"])
    assert ids["notice"] in {r["canonical"] for r in every}      # still there for the search
