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
