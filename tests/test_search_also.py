"""`also`: other words for the same thing, written by whoever asks. Without it search answers as
before; with it the any-word route also looks for them, at less weight than the question's own
words, and strict hits still lead."""

from __future__ import annotations

from datetime import UTC, datetime

from src.actions.core import Actions
from src.orchestrator import compositions as comp
from src.orchestrator import semantics

NOW = datetime.now(UTC)


async def _d(a: Actions, key: str, summary: str, rationale: str = "") -> str:
    oid = await a.create_or_find_object("Decision", f"decision:{key}", "t")
    await a.assert_property(oid, "summary", summary, "agent:t", NOW, 0.9,
                            evidence_class="self_declared")
    if rationale:
        await a.assert_property(oid, "rationale", rationale, "agent:t", NOW, 0.9,
                                evidence_class="self_declared")
    return str(oid)


async def _hits(a: Actions, q: str, also: list[str] | None = None) -> list[str]:
    args: dict[str, object] = {"q": q, "limit": 10}
    if also is not None:
        args["also"] = also
    res = await comp.run_spec(a.pool, {"op": "function", "name": "search", "args": args},
                              None, name="search")
    return [h["id"] for h in res["items"]["hits"]]


async def test_without_also_the_answer_is_the_same_and_with_it_the_missing_word_is_found(
        actions: Actions) -> None:
    semantics.set_embedder_for_tests(None)
    target = await _d(actions, "cents", "The price is stored in cents, never as a decimal number",
                      "integers avoid rounding")
    for i in range(12):
        await _d(actions, f"noise{i}", f"Report {i}: the weekly figures were sent to the team")
    q = "how is the amount in euros kept"
    plain = await _hits(actions, q)
    assert plain == await _hits(actions, q, [])        # an empty list changes nothing
    assert target not in plain[:3]                      # the words are not in the record
    assert target in (await _hits(actions, q, ["cents", "integer"]))[:3]


async def test_a_strict_hit_leads_and_the_also_words_follow(actions: Actions) -> None:
    semantics.set_embedder_for_tests(None)
    exact = await _d(actions, "exact", "Backups of the notes folder run nightly at three")
    other = await _d(actions, "other", "The copy of the diary files goes to a second disk")
    got = await _hits(actions, "backups notes folder", ["copy", "diary", "disk"])
    assert got[0] == exact and other in got


async def test_also_words_are_cleaned_and_capped() -> None:
    from src.orchestrator.compositions import _ALSO_MAX, _clean_also

    assert _clean_also(None, ["a"]) == [] and _clean_also("cents", []) == []
    out = _clean_also(["Cents", "cents", "price list", "euro"], ["euro"])
    assert out == ["cents", "price", "list"]            # lower case, no repeats, own words out
    assert len(_clean_also([f"word{i}" for i in range(40)], [])) == _ALSO_MAX


def test_the_tool_and_the_small_profile_offer_also() -> None:
    import inspect

    from src import mcp_profile, mcp_server

    assert "also" in inspect.signature(mcp_server.search).parameters
    assert "3 to 8 other words" in " ".join((mcp_server.search.__doc__ or "").split())
    assert "also" in mcp_profile.CORE["search"][1]["properties"]


async def test_a_clear_hit_brings_at_most_five_weaker_ones_and_marks_them(
        actions: Actions) -> None:
    semantics.set_embedder_for_tests(None)
    exact = await _d(actions, "exact2", "Rotate the vault key quarterly with the courier script")
    for i in range(12):
        await _d(actions, f"weak{i}", f"Notes {i}: the vault was inspected, the courier late")
    res = await comp.run_spec(
        actions.pool,
        {"op": "function", "name": "search",
         "args": {"q": "rotate vault key quarterly courier script", "limit": 15}},
        None, name="search")
    hits = res["items"]["hits"]
    assert hits[0]["id"] == exact and "match" not in hits[0]       # the strict hit, unmarked
    weak = [h for h in hits[1:] if h.get("match") == "some of the words"]
    assert 1 <= len(weak) <= 5 and len(hits) == 1 + len(weak)      # never more than five follow
    quoted = await comp.run_spec(
        actions.pool,
        {"op": "function", "name": "search",
         "args": {"q": '"vault key quarterly"', "limit": 15}}, None, name="search")
    assert [h["id"] for h in quoted["items"]["hits"]] == [exact]   # a quoted phrase adds none
