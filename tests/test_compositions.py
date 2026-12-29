"""Compositions, the composer's primitive. The key claim: an opinionated read-model
(`discrepancy`) is just a composition of neutral ops, so opinion leaves the engine and
becomes a saved, forkable spec the user owns. Also proves the ops and persistence.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from src.actions.core import Actions
from src.ontology.catalog import ensure_type
from src.orchestrator.compositions import (
    DEFAULT_COMPOSITIONS,
    _eval,
    _fn_census,
    _fn_closure_health,
    _fn_desk_overview,
    _fn_desk_project,
    _fn_echoes,
    _fn_lint,
    _fn_practices,
    _fn_project,
    _fn_triage,
    _fn_wall,
    create_room,
    list_compositions,
    run_composition,
    run_spec,
    save_composition,
    seed_default_compositions,
)
from src.orchestrator.discrepancy import footprint_discrepancy

NOW = datetime(2026, 6, 27, tzinfo=UTC)


async def _scenario(actions: Actions):
    """A US-disclosed company running a trial at a UAE site (2 hops) + a US site."""
    co = await actions.create_or_find_object("Organization", "cik:1", "edgar")
    await actions.assert_property(co, "name", "Acme Neuro", "edgar", NOW, 0.85)
    await actions.assert_property(co, "incorporation_state", "CA", "edgar", NOW, 0.85)
    src = "clinicaltrials"
    trial = await actions.create_or_find_object("ClinicalTrial", "nct:1", src)
    await actions.create_link(co, trial, "sponsors", src, NOW, 0.85)
    uae = await actions.create_or_find_object("Organization", "ctgov-org:ccad", src)
    await actions.assert_property(uae, "location", "Abu Dhabi, United Arab Emirates",
                                  src, NOW, 0.85)
    await actions.create_link(trial, uae, "site", src, NOW, 0.85)
    us = await actions.create_or_find_object("Organization", "ctgov-org:miami", src)
    await actions.assert_property(us, "location", "Miami, Florida, United States", src, NOW, 0.85)
    await actions.create_link(trial, us, "site", src, NOW, 0.85)
    return co


# --- #20: orient's scoped briefing IS a composition + recency ordering -------

async def test_order_by_recency_sorts_by_object_birth(actions: Actions) -> None:
    a = await actions.create_or_find_object("Thread", "thread:rec-a", "session")
    b = await actions.create_or_find_object("Thread", "thread:rec-b", "session")
    # force a distinct birth order (a is older) so the assertion can't flake on equal timestamps
    await actions.pool.execute(
        "UPDATE objects SET created_at = now() - interval '1 hour' WHERE id=$1", a)
    spec = {"op": "order", "by": "recency", "dir": "desc",
            "from": {"op": "select", "object_type": "Thread", "canonical_prefix": "thread:rec-"}}
    assert (await _eval(actions.pool, spec, None)).objects == [b, a]      # newest first
    spec["dir"] = "asc"
    assert (await _eval(actions.pool, spec, None)).objects == [a, b]      # oldest first


async def test_project_briefing_composition_scopes_to_its_subject(actions: Actions) -> None:
    proj = await actions.create_or_find_object("SoftwareProject", "repo:demo", "session")
    await actions.assert_property(proj, "name", "demo", "session", NOW, 0.9)
    t = await actions.create_or_find_object("Thread", "thread:demo-1", "session")
    await actions.assert_property(t, "summary", "the demo open thread", "session", NOW, 0.9)
    await actions.assert_property(t, "status", "open", "session", NOW, 0.9)
    await actions.create_link(t, proj, "in_repo", "session", NOW, 0.9)
    d = await actions.create_or_find_object("Decision", "decision:demo-1", "session")
    await actions.assert_property(d, "summary", "the demo ruling", "session", NOW, 0.9)
    await actions.assert_property(d, "kind", "ruling", "session", NOW, 0.9)
    await actions.create_link(d, proj, "in_repo", "session", NOW, 0.9)
    foreign = await actions.create_or_find_object("Thread", "thread:foreign", "session")
    await actions.assert_property(foreign, "summary", "a foreign thread", "session", NOW, 0.9)
    await actions.assert_property(foreign, "status", "open", "session", NOW, 0.9)

    await seed_default_compositions(actions.pool)
    items = (await run_composition(actions.pool, "project-briefing", proj))["items"]
    assert set(items) == {"open_threads", "recent_decisions", "tensions", "blind_spots"}
    threads = [r["summary"] for r in items["open_threads"]]
    assert "the demo open thread" in threads
    assert "a foreign thread" not in threads       # scoped OUT of the project's neighbourhood
    assert "the demo ruling" in [r["summary"] for r in items["recent_decisions"]]


async def test_table_op_id_property_returns_the_rows_own_short_id(actions: Actions) -> None:
    """A truncated summary must stay addressable: `id` is a
    row's own identity, never an assertion, so `_table` special-cases it rather than
    looking it up in `_props`."""
    d = await actions.create_or_find_object("Decision", "decision:idtest-1", "session")
    await actions.assert_property(d, "summary", "an id-bearing ruling", "session", NOW, 0.9)
    spec = {"op": "table", "columns": [{"property": "id"}, {"property": "summary"}],
            "from": {"op": "select", "object_type": "Decision",
                     "canonical_prefix": "decision:idtest-"}}
    rows = (await _eval(actions.pool, spec, None)).rows
    assert rows == [{"id": str(d)[:8], "summary": "an id-bearing ruling"}]


# --- the headline: discrepancy IS a composition -----------------------------

async def test_discrepancy_is_just_a_composition(actions: Actions) -> None:
    co = await _scenario(actions)
    await seed_default_compositions(actions.pool)

    res = await run_composition(actions.pool, "operational-vs-disclosed-geography", co)
    # the composition surfaces the foreign operational country: the SAME signal the
    # hardcoded read-model produced, now a forkable spec instead of engine code.
    assert res["kind"] == "values"
    assert res["items"] == ["United Arab Emirates"]

    # equivalence with the (now-vestigial) engine read-model
    legacy = await footprint_discrepancy(actions.pool, co)
    assert set(res["items"]) == {x["country"] for x in legacy["discrepancies"]}


# --- the neutral ops --------------------------------------------------------

async def test_select_op(actions: Actions) -> None:
    await _scenario(actions)
    spec = {"op": "select", "object_type": "ClinicalTrial"}
    res = await run_composition(
        actions.pool, await _save(actions, "trials", spec)
    )
    assert res["kind"] == "objects" and res["count"] == 1


async def test_traverse_then_collect(actions: Actions) -> None:
    co = await _scenario(actions)
    spec = {"op": "collect", "transform": "country", "properties": ["location"],
            "from": {"op": "traverse", "from": {"op": "subject"}, "hops": 2}}
    res = await run_composition(actions.pool, await _save(actions, "geo", spec), co)
    assert set(res["items"]) == {"United States", "United Arab Emirates"}


# --- P1 ops: union / intersect / aggregate / order / take -------------------

async def test_intersect_neighbourhood_with_type(actions: Actions) -> None:
    """'Organizations within 2 hops of the subject' = intersect(neighbourhood, orgs).
    The trial (a ClinicalTrial) and the subject itself fall out: set algebra, no join."""
    co = await _scenario(actions)
    spec = {"op": "intersect", "sets": [
        {"op": "traverse", "from": {"op": "subject"}, "hops": 2},
        {"op": "select", "object_type": "Organization"}]}
    res = await run_composition(actions.pool, await _save(actions, "orgs-near", spec), co)
    assert res["kind"] == "objects" and res["count"] == 2  # uae + us


async def test_union_dedups(actions: Actions) -> None:
    await _scenario(actions)
    spec = {"op": "union", "sets": [
        {"op": "select", "object_type": "Organization"},
        {"op": "select", "object_type": "ClinicalTrial"}]}
    res = await run_composition(actions.pool, await _save(actions, "everything", spec))
    assert res["count"] == 4  # 3 orgs + 1 trial, no double-count


async def _filings(actions: Actions) -> None:
    for cik, sector, amt in [("10", "ai", "100"), ("11", "ai", "300"), ("12", "bio", "50")]:
        o = await actions.create_or_find_object("Organization", f"cik:{cik}", "edgar")
        await actions.assert_property(o, "sector", sector, "edgar", NOW, 0.85)
        await actions.assert_property(o, "amount", amt, "edgar", NOW, 0.85)


async def test_aggregate_order_take(actions: Actions) -> None:
    """count per sector → order desc → take top 1: 'ai' wins with 2 (Palantir groupBy)."""
    await _filings(actions)
    spec = {"op": "take", "n": 1, "from": {
        "op": "order", "dir": "desc", "from": {
            "op": "aggregate", "group_by": ["sector"], "metric": {"type": "count"},
            "from": {"op": "select", "object_type": "Organization"}}}}
    res = await run_composition(actions.pool, await _save(actions, "top-sector", spec))
    assert res["kind"] == "rows" and res["count"] == 1
    assert res["items"][0]["group"]["sector"] == "ai"
    assert res["items"][0]["metric"] == 2


async def test_aggregate_sum_over_field(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "aggregate", "group_by": ["sector"],
            "metric": {"type": "sum", "field": "amount"},
            "from": {"op": "select", "object_type": "Organization"}}
    res = await run_composition(actions.pool, await _save(actions, "sum-amt", spec))
    by = {r["group"]["sector"]: r["metric"] for r in res["items"]}
    assert by["ai"] == 400.0 and by["bio"] == 50.0


async def test_aggregate_dimension_cap(actions: Actions) -> None:
    """Palantir's <=3-dimension cap is enforced: a 4-dim aggregate is rejected."""
    await _filings(actions)
    spec = {"op": "aggregate", "group_by": ["a", "b", "c", "d"], "metric": {"type": "count"},
            "from": {"op": "select", "object_type": "Organization"}}
    with pytest.raises(ValueError, match="dimension"):
        await run_composition(actions.pool, await _save(actions, "too-wide", spec))


# --- `group`: the dynamic-titled sibling of `sections`,
# and the middle `aggregate` never had. One section PER DISTINCT VALUE, keeping members. ------

async def test_group_is_a_dynamic_sections_keeping_members(actions: Actions) -> None:
    """One partition per distinct sector, each holding its own real objects (not a metric):
    exactly what aggregate discards and sections can't produce (no static titles here)."""
    await _filings(actions)
    spec = {"op": "group", "by": "sector", "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "table", "from": {"op": "these"}, "columns": [{"property": "amount"}]}}
    res = await run_composition(actions.pool, await _save(actions, "by-sector", spec))
    assert res["kind"] == "data"
    assert {r["amount"] for r in res["items"]["ai"]} == {"100", "300"}
    assert {r["amount"] for r in res["items"]["bio"]} == {"50"}


async def test_group_untagged_objects_bucket_as_none(actions: Actions) -> None:
    """A missing property value groups under the SAME literal osiris.js's own aggregate
    renderer already uses for a missing group dimension: one convention, not two."""
    org = await actions.create_or_find_object("Organization", "cik:99", "edgar")
    await actions.assert_property(org, "amount", "10", "edgar", NOW, 0.85)  # no `sector`
    spec = {"op": "group", "by": "sector", "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "table", "from": {"op": "these"}, "columns": [{"property": "amount"}]}}
    res = await run_composition(actions.pool, await _save(actions, "untagged", spec))
    assert list(res["items"].keys()) == ["(none)"]


async def test_group_nests_via_its_own_body(actions: Actions) -> None:
    """arc->status->owner IS just group-in-group's-body, nothing more: proved with sector
    then a second dimension, each {"op":"these"} resolving to the RIGHT enclosing partition."""
    for cik, sector, amt in [("20", "ai", "1"), ("21", "ai", "2"), ("22", "bio", "3")]:
        o = await actions.create_or_find_object("Organization", f"cik:{cik}", "edgar")
        await actions.assert_property(o, "sector", sector, "edgar", NOW, 0.85)
        await actions.assert_property(o, "band", "hi" if amt != "3" else "lo", "edgar", NOW, 0.85)
    spec = {"op": "group", "by": "sector", "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "group", "by": "band", "from": {"op": "these"},
                     "body": {"op": "table", "from": {"op": "these"},
                              "columns": [{"property": "id"}]}}}
    res = await run_composition(actions.pool, await _save(actions, "nested", spec))
    assert len(res["items"]["ai"]["hi"]) == 2
    assert len(res["items"]["bio"]["lo"]) == 1
    assert "ai" not in res["items"].get("bio", {})  # sibling partitions never leak into each other


async def test_group_depth_is_capped(actions: Actions) -> None:
    """The same closed-set discipline as aggregate's own <=3-dimension cap (MAX_AGGREGATE_DIMS):
    group nesting must not become an unbounded recursion an author can accidentally write."""
    from src.orchestrator.compositions import MAX_GROUP_DEPTH

    def _nested(n: int) -> dict:
        leaf = {"op": "table", "from": {"op": "these"}, "columns": [{"property": "sector"}]}
        node = leaf
        for _ in range(n):
            node = {"op": "group", "by": "sector", "from": {"op": "these"}, "body": node}
        return node

    await _filings(actions)
    spec = _nested(MAX_GROUP_DEPTH)  # MAX_GROUP_DEPTH nested groups, each depth 0..N-1: fine
    spec["from"] = {"op": "select", "object_type": "Organization"}  # the outermost anchors for real
    await run_composition(actions.pool, await _save(actions, "at-cap", spec))  # must not raise

    too_deep = _nested(MAX_GROUP_DEPTH + 1)
    too_deep["from"] = {"op": "select", "object_type": "Organization"}
    with pytest.raises(ValueError, match="nesting"):
        await run_composition(actions.pool, await _save(actions, "over-cap", too_deep))


async def test_these_outside_a_group_is_empty_not_an_error(actions: Actions) -> None:
    """A fragment tested standalone (the inline composer) gets an empty set, never a
    crash: same 'a guess never poisons a real answer' spirit as the rest of this dispatcher."""
    res = await run_composition(actions.pool, await _save(actions, "bare-these", {"op": "these"}))
    assert res["kind"] == "objects" and res["count"] == 0


async def test_group_requires_by_and_body(actions: Actions) -> None:
    await _filings(actions)
    base = {"from": {"op": "select", "object_type": "Organization"}}
    with pytest.raises(ValueError, match="'by'"):
        await run_composition(actions.pool, await _save(
            actions, "no-by", {"op": "group", "body": {"op": "these"}, **base}))
    with pytest.raises(ValueError, match="'body'"):
        await run_composition(actions.pool, await _save(
            actions, "no-body", {"op": "group", "by": "sector", **base}))


# --- Function output re-entering the op-tree: a
# Function's own output is no longer a dead-end leaf. group/order/take can consume a
# `{"op":"function"}` node whose data is a flat list of dicts. Proven against `desk_decisions`,
# a real registered Function, not a test-only stand-in. ---------------------------------------

async def _desk_decision(actions: Actions, from_agent: str, body: str) -> None:
    from src.orchestrator.mailbox import send_message

    await send_message(actions.pool, from_agent=from_agent, from_project="osiris",
                        to_project="operator", body=body, desk_kind="decision")


async def test_function_output_is_reclassified_as_rows_when_list_of_dicts(
    actions: Actions,
) -> None:
    """The shape-based promotion in the `function` op handler: a list-of-dicts Function
    output becomes kind="rows" (order/take-able), not kind="data" (a leaf)."""
    await _desk_decision(actions, "agent:x", "a real call")
    res = await run_composition(actions.pool, await _save(
        actions, "fn-rows", {"op": "function", "name": "desk_decisions"}))
    assert res["kind"] == "rows"


async def test_dict_shaped_function_output_stays_data_not_rows(actions: Actions) -> None:
    """The reclassification is shape-based, not a blanket promotion: a Function returning a
    dict (sections-like output, e.g. `wall`) stays kind="data"; nothing there is list-shaped
    to group/order/take over."""
    res = await run_composition(actions.pool, await _save(
        actions, "fn-data", {"op": "function", "name": "wall", "args": {"me": ["operator"]}}))
    assert res["kind"] == "data"


async def test_group_consumes_a_function_node_yielding_a_list(actions: Actions) -> None:
    """The proof case: a Function's output can be the `from` of a `group`, partitioned in
    Python from the already-materialized rows, no re-query of the (nonexistent) objects."""
    await _desk_decision(actions, "agent:x", "call A")
    await _desk_decision(actions, "agent:y", "call B")
    spec = {"op": "group", "by": "from", "from": {"op": "function", "name": "desk_decisions"},
            "body": {"op": "these"}}
    res = await run_composition(actions.pool, await _save(actions, "fn-group", spec))
    assert res["kind"] == "data"
    assert {d["summary"] for d in res["items"]["agent:x"]} == {"call A"}
    assert {d["summary"] for d in res["items"]["agent:y"]} == {"call B"}


# --- group's `sequence`: a caller-given key
# ORDER over `group`'s dynamic titles, distinct from `order` (which sorts by a derived
# property value, never a caller-literal sequence). The three absent-case tests cover
# the cases where a reordering bug is most likely to hide.

async def test_group_sequence_orders_titles_and_appends_unlisted_ones_alphabetically(
    actions: Actions,
) -> None:
    await _filings(actions)
    o = await actions.create_or_find_object("Organization", "cik:30", "edgar")
    await actions.assert_property(o, "sector", "zz-unlisted", "edgar", NOW, 0.85)
    await actions.assert_property(o, "amount", "9", "edgar", NOW, 0.85)
    spec = {"op": "group", "by": "sector", "sequence": ["bio", "ai"],
            "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "table", "from": {"op": "these"}, "columns": [{"property": "amount"}]}}
    res = await run_composition(actions.pool, await _save(actions, "seq-basic", spec))
    # listed titles first, IN THE GIVEN ORDER: reversed from insertion/alphabetical
    assert list(res["items"].keys()) == ["bio", "ai", "zz-unlisted"]


async def test_group_sequence_key_with_no_matching_data_is_a_silent_skip(
    actions: Actions,
) -> None:
    """A sequence naming a title that doesn't exist in this run's data must not appear, and
    must not error: same as an ordinary empty group today (the first of the absent-key cases)."""
    await _filings(actions)  # only "ai" and "bio" sectors exist
    spec = {"op": "group", "by": "sector", "sequence": ["nonexistent", "bio", "ai"],
            "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "table", "from": {"op": "these"}, "columns": [{"property": "amount"}]}}
    res = await run_composition(actions.pool, await _save(actions, "seq-absent-key", spec))
    assert list(res["items"].keys()) == ["bio", "ai"]  # "nonexistent" never appears, no error


async def test_group_key_absent_from_sequence_appends_visibly_not_dropped(
    actions: Actions,
) -> None:
    """A data value the sequence never anticipated (a typo, a new category) must still
    render, appended after the sequenced titles, never silently lost (the second
    absent-key case, the no-silent-caps rule applied to reordering)."""
    await _filings(actions)  # "ai", "bio"
    o = await actions.create_or_find_object("Organization", "cik:31", "edgar")
    await actions.assert_property(o, "sector", "biotech-typo", "edgar", NOW, 0.85)
    await actions.assert_property(o, "amount", "7", "edgar", NOW, 0.85)
    spec = {"op": "group", "by": "sector", "sequence": ["ai"],  # "bio"/"biotech-typo" unlisted
            "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "table", "from": {"op": "these"}, "columns": [{"property": "amount"}]}}
    res = await run_composition(actions.pool, await _save(actions, "seq-unlisted-key", spec))
    # "ai" first (sequenced); the two unlisted titles appended, alphabetically
    assert list(res["items"].keys()) == ["ai", "bio", "biotech-typo"]


async def test_group_sequence_is_independent_per_nesting_level(actions: Actions) -> None:
    """A nested group's own `sequence` (or lack of one) never leaks to its parent's, and
    vice versa (the third absent-key case): each `group` node reads its own `node`."""
    for cik, sector, band in [("40", "ai", "hi"), ("41", "ai", "lo"),
                              ("42", "bio", "hi"), ("43", "bio", "lo")]:
        o = await actions.create_or_find_object("Organization", f"cik:{cik}", "edgar")
        await actions.assert_property(o, "sector", sector, "edgar", NOW, 0.85)
        await actions.assert_property(o, "band", band, "edgar", NOW, 0.85)
    spec = {"op": "group", "by": "sector", "sequence": ["bio", "ai"],
            "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "group", "by": "band", "sequence": ["lo", "hi"], "from": {"op": "these"},
                     "body": {"op": "table", "from": {"op": "these"},
                              "columns": [{"property": "band"}]}}}
    res = await run_composition(actions.pool, await _save(actions, "seq-nested", spec))
    assert list(res["items"].keys()) == ["bio", "ai"]                 # outer's own sequence
    assert list(res["items"]["bio"].keys()) == ["lo", "hi"]           # inner's own, independent
    assert list(res["items"]["ai"].keys()) == ["lo", "hi"]


async def test_docs_composition_renders_sections_in_the_fixed_topic_order(
    actions: Actions,
) -> None:
    """The real payoff: DOCS's own `sequence` (folded in from the former route-level
    DOCS_SECTION_ORDER re-sort) produces getting-started/concepts/reference/deployment/
    history in that order straight from the composition, no post-step needed anywhere."""
    from src.orchestrator.compositions import DOCS

    for topic in ("history", "getting-started", "reference"):  # deliberately out of order
        ref = await actions.create_or_find_object("Reference", f"ref:{topic}", "docs")
        await actions.assert_property(ref, "topic", topic, "docs", NOW, 0.85)
        await actions.assert_property(ref, "name", topic, "docs", NOW, 0.85)
    await save_composition(actions.pool, "docs", DOCS)
    res = await run_composition(actions.pool, "docs")
    assert list(res["items"].keys()) == ["getting-started", "reference", "history"]


async def test_order_and_take_already_worked_over_a_function_node(actions: Actions) -> None:
    """order/take needed NO code changes for this: they already branched on Result.kind.
    Pins that a function-sourced "rows" result orders/takes exactly like `table`'s does."""
    await _desk_decision(actions, "agent:x", "zzz-last")
    await _desk_decision(actions, "agent:x", "aaa-first")
    spec = {"op": "take", "n": 1, "from": {
        "op": "order", "by": "summary", "from": {"op": "function", "name": "desk_decisions"}}}
    res = await run_composition(actions.pool, await _save(actions, "fn-order-take", spec))
    assert len(res["items"]) == 1
    assert res["items"][0]["summary"] == "aaa-first"


async def test_nested_ops_work_inside_a_function_sourced_partition(actions: Actions) -> None:
    """The real payoff of widening `_THESE` to hold the partition's raw Result, not a bare
    UUID list: a Function-sourced partition's own body can itself order/take further, not
    just render its rows flat via a bare `{"op":"these"}`."""
    await _desk_decision(actions, "agent:x", "zzz-x-last")
    await _desk_decision(actions, "agent:x", "aaa-x-first")
    await _desk_decision(actions, "agent:y", "only-y")
    spec = {"op": "group", "by": "from", "from": {"op": "function", "name": "desk_decisions"},
            "body": {"op": "take", "n": 1, "from": {
                "op": "order", "by": "summary", "from": {"op": "these"}}}}
    res = await run_composition(actions.pool, await _save(actions, "fn-nested", spec))
    assert len(res["items"]["agent:x"]) == 1
    assert res["items"]["agent:x"][0]["summary"] == "aaa-x-first"
    assert res["items"]["agent:y"][0]["summary"] == "only-y"


# --- projection/pagination: a caller who knows they want 3 rows
# of 2 fields must never have to receive 53 full rows and pay the trim after. Proven against
# the SAME nested shape (group-by-arc-then-owner) that produced a real, very large roadmap
# payload historically. -----------------------------------------------------------------

async def _arc_owner_threads(actions: Actions) -> None:
    for cik, arc, owner, amt in [
        ("30", "ai", "agent:x", "1"), ("31", "ai", "agent:x", "2"),
        ("32", "ai", "agent:y", "3"), ("33", "bio", "agent:x", "4"),
    ]:
        o = await actions.create_or_find_object("Organization", f"cik:{cik}", "edgar")
        await actions.assert_property(o, "sector", arc, "edgar", NOW, 0.85)
        await actions.assert_property(o, "owner_field", owner, "edgar", NOW, 0.85)
        await actions.assert_property(o, "amount", amt, "edgar", NOW, 0.85)


async def test_no_bound_params_is_a_byte_identical_no_op(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "select", "object_type": "Organization"}
    name = await _save(actions, "no-bound", spec)
    plain = await run_composition(actions.pool, name)
    bounded_but_unset = await run_composition(actions.pool, name, fields=None, take=None,
                                              depth=None)
    assert plain == bounded_but_unset
    assert "_projected" not in plain


async def test_take_caps_a_flat_list_and_reports_the_real_total(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "select", "object_type": "Organization"}
    res = await run_composition(actions.pool, await _save(actions, "take-flat", spec), take=1)
    assert len(res["items"]) == 1
    assert res["_projected"]["dropped"]["(root)"] == {"shown": 1, "of": 3}


# --- offset: `take` alone can only ever show a list's FIRST N, forever. This is
# the real gap behind the historical workaround of hand-building dozens of narrower
# compositions just to see past a trim. ---


async def test_offset_pages_past_the_first_take_with_no_overlap(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "order", "by": "id", "dir": "asc",
            "from": {"op": "select", "object_type": "Organization"}}
    name = await _save(actions, "offset-flat", spec)

    page1 = await run_composition(actions.pool, name, take=1)
    page2 = await run_composition(actions.pool, name, take=1, offset=1)
    page3 = await run_composition(actions.pool, name, take=1, offset=2)

    ids = [page1["items"][0]["id"], page2["items"][0]["id"], page3["items"][0]["id"]]
    assert len(set(ids)) == 3  # three DIFFERENT rows, not the same one three times
    assert page2["_projected"]["dropped"]["(root)"] == {"shown": 1, "of": 3, "offset": 1}
    # the SAME stable ordering the op-tree produced, just walked further: page2 picks up
    # exactly where page1 left off, matching a plain take=2 read from the start
    whole = await run_composition(actions.pool, name, take=2)
    assert [r["id"] for r in whole["items"]] == ids[:2]


async def test_offset_past_the_end_reports_zero_shown_not_an_error(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "select", "object_type": "Organization"}
    name = await _save(actions, "offset-overrun", spec)

    res = await run_composition(actions.pool, name, take=5, offset=10)
    assert res["items"] == []
    assert res["_projected"]["dropped"]["(root)"] == {"shown": 0, "of": 3, "offset": 10}


async def test_fields_keeps_only_the_named_columns_per_row(actions: Actions) -> None:
    await _filings(actions)
    spec = {"op": "table", "from": {"op": "select", "object_type": "Organization"},
            "columns": [{"property": "sector"}, {"property": "amount"}]}
    res = await run_composition(actions.pool, await _save(actions, "fields-flat", spec),
                                fields=["sector"])
    assert res["items"]
    assert all(set(row) == {"sector"} for row in res["items"])


async def test_depth_collapses_below_the_requested_level_to_an_honest_count(
    actions: Actions,
) -> None:
    await _arc_owner_threads(actions)
    spec = {"op": "group", "by": "sector",
            "from": {"op": "select", "object_type": "Organization"},
            "body": {"op": "group", "by": "owner_field", "from": {"op": "these"},
                     "body": {"op": "table", "from": {"op": "these"},
                              "columns": [{"property": "amount"}]}}}
    name = await _save(actions, "depth-nested", spec)

    full = await run_composition(actions.pool, name)
    assert full["items"]["ai"]["agent:x"] == [{"amount": "1"}, {"amount": "2"}]

    depth1 = await run_composition(actions.pool, name, depth=1)
    assert depth1["items"]["ai"] == {"_count": 3}   # ai: agent:x(2) + agent:y(1)
    assert depth1["items"]["bio"] == {"_count": 1}
    assert depth1["_projected"]["dropped"]["ai"] == {"shown": 0, "of": 3}

    # depth=2 walks BOTH dict levels this shape has (sector, owner_field): nothing left to
    # collapse, so the leaf lists come through intact; `depth` bounds dict STRUCTURE only,
    # `take` bounds LIST length (composed together in the roadmap-shaped test below).
    depth2 = await run_composition(actions.pool, name, depth=2)
    assert depth2["items"]["ai"]["agent:x"] == [{"amount": "1"}, {"amount": "2"}]
    assert "_projected" not in depth2

    depth2_take1 = await run_composition(actions.pool, name, depth=2, take=1)
    assert depth2_take1["items"]["ai"]["agent:x"] == [{"amount": "1"}]


async def test_fields_take_and_depth_compose_on_the_real_roadmap_shape(
    actions: Actions,
) -> None:
    """The actual proof case: arc->owner->threads, asked for narrow AND
    small in one call, not the full nested tree, not a flat post-processed dump."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    for i in range(5):
        await open_thread(actions, f"duty {i}", repo="osiris", arc="Fleet-Hygiene",
                          owner="agent:x", source="agent:me")
    await save_composition(actions.pool, "roadmap", ROADMAP)

    res = await run_composition(actions.pool, "roadmap", proj,
                                fields=["id", "summary"], take=2, depth=3)
    open_arc = res["items"]["open"]["Fleet-Hygiene"]["agent:x"]
    assert len(open_arc) == 2
    assert all(set(row) == {"id", "summary"} for row in open_arc)
    assert res["_projected"]["dropped"]["open.Fleet-Hygiene.agent:x"] == {"shown": 2, "of": 5}


async def test_the_mcp_run_composition_tool_wires_bound_params_through(
    actions: Actions,
) -> None:
    """srv._pool swap (mirrors test_describe.py's own pattern): proves the ACTUAL tool
    passes fields/take/depth to the core function, not just that the core function works."""
    from src import mcp_server as srv

    await _filings(actions)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.run_composition("all-orgs-live", take=1)
    finally:
        srv._pool = saved_pool
    # a nonexistent composition name still round-trips cleanly through the wiring
    assert out == {"error": "no composition 'all-orgs-live'"}
    await save_composition(actions.pool, "orgs-mcp", {"op": "select",
                                                       "object_type": "Organization"})
    srv._pool = actions.pool
    try:
        out = await srv.run_composition("orgs-mcp", take=1)
    finally:
        srv._pool = saved_pool
    assert len(out["items"]) == 1
    assert out["_projected"]["dropped"]["(root)"]["of"] == 3


# --- persistence / forkability ----------------------------------------------

async def test_save_run_fork_roundtrip(actions: Actions) -> None:
    spec = {"op": "select", "object_type": "Organization"}
    await save_composition(actions.pool, "all-orgs", spec)
    # fork = save the same spec under a new name; both coexist
    await save_composition(actions.pool, "my-orgs", spec)
    names = {c["name"] for c in await list_compositions(actions.pool)}
    assert {"all-orgs", "my-orgs"} <= names
    # update-by-name (not a dup)
    await save_composition(actions.pool, "all-orgs", {"op": "select", "object_type": "Person"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "all-orgs"]
    assert len(rows) == 1 and rows[0]["spec"]["object_type"] == "Person"


async def test_default_compositions_seeded(actions: Actions) -> None:
    n = await seed_default_compositions(actions.pool)
    assert n == len(DEFAULT_COMPOSITIONS)
    names = {c["name"] for c in await list_compositions(actions.pool)}
    assert "operational-vs-disclosed-geography" in names


async def test_projects_composition_surfaces_canonical_and_on_disk_path(
    actions: Actions,
) -> None:
    """The `projects` browser composition already enumerated every
    active SoftwareProject by NAME, but named alone isn't addressable: no canonical id
    to act on, no on_disk_path to tell a real repo from registry noise. `canonical` and
    `status` are object COLUMNS, not assertions (`_OBJ_COLS`); `_table`'s per-object loop
    only ever read `winning_props` (assertions), so a bare `{"property": "canonical"}`
    column would have silently resolved to None without wiring object columns in too."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:regtest", "test")
    await actions.assert_property(proj, "name", "regtest", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(proj, "on_disk_path", "/home/asuramaya/code/regtest",
                                  "test", now, 0.9, evidence_class="self_declared")

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["project"] == "regtest")
    assert row["canonical"] == "repo:regtest"
    assert row["on_disk_path"] == "/home/asuramaya/code/regtest"

    # a project with no on_disk_path asserted degrades to None, never a crash or a
    # stale/wrong value borrowed from another row
    bare = await actions.create_or_find_object("SoftwareProject", "repo:bareproj", "test")
    await actions.assert_property(bare, "name", "bareproj", "test", now, 0.9,
                                  evidence_class="self_declared")
    out2 = await run_composition(actions.pool, "projects")
    bare_row = next(r for r in out2["items"] if r["project"] == "bareproj")
    assert bare_row["canonical"] == "repo:bareproj"
    assert bare_row["on_disk_path"] is None


# select's opt-in `status` arg: the
# projects composition's active/all toggle needed a real "all" to filter, and every
# composition before this shared ONE hardcoded `status='active'`. OPT-IN, never a silent
# behavior change: omitted resolves to the exact `['active']` list the old hardcoded
# clause always produced.


async def test_select_status_omitted_is_byte_identical_to_the_old_active_only_default(
    actions: Actions,
) -> None:
    now = datetime.now(UTC)
    active = await actions.create_or_find_object("SoftwareProject", "repo:selstat-active",
                                                  "test")
    await actions.assert_property(active, "name", "selstat-active", "test", now, 0.9,
                                  evidence_class="self_declared")
    retired = await actions.create_or_find_object("SoftwareProject", "repo:selstat-retired",
                                                   "test")
    await actions.assert_property(retired, "name", "selstat-retired", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", retired)

    spec = {"op": "select", "object_type": "SoftwareProject"}
    out = await run_composition(actions.pool, await _save(actions, "sel-default", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(active) in ids
    assert str(retired) not in ids  # unchanged: still excluded by default


async def test_select_status_any_lifts_the_filter_entirely(actions: Actions) -> None:
    now = datetime.now(UTC)
    retired = await actions.create_or_find_object("SoftwareProject", "repo:selstat-any-retired",
                                                   "test")
    await actions.assert_property(retired, "name", "selstat-any-retired", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", retired)

    spec = {"op": "select", "object_type": "SoftwareProject", "status": "any"}
    out = await run_composition(actions.pool, await _save(actions, "sel-any", spec))
    assert str(retired) in {i["id"] for i in out["items"]}


async def test_select_status_explicit_list_narrows(actions: Actions) -> None:
    now = datetime.now(UTC)
    merged = await actions.create_or_find_object("SoftwareProject", "repo:selstat-merged", "test")
    await actions.assert_property(merged, "name", "selstat-merged", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='merged' WHERE id=$1", merged)
    active = await actions.create_or_find_object("SoftwareProject", "repo:selstat-list-active",
                                                  "test")
    await actions.assert_property(active, "name", "selstat-list-active", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "object_type": "SoftwareProject", "status": ["merged"]}
    out = await run_composition(actions.pool, await _save(actions, "sel-list", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(merged) in ids
    assert str(active) not in ids


async def test_select_scope_is_inert_when_absent(actions: Actions) -> None:
    """The Browse tab cutover extraction piece: `scope` is
    OPT-IN, same discipline as `status`/`subject_link`. Absent leaves the row fetch
    exactly as it always was (the pre-existing select tests above already prove this by
    never declaring `scope` at all; this one is the explicit byte-identical proof)."""
    now = datetime.now(UTC)
    obj = await actions.create_or_find_object("Thread", "thread:scope-absent", "test")
    await actions.assert_property(obj, "summary", "no scope declared", "test", now, 0.9,
                                  evidence_class="self_declared")
    spec = {"op": "select", "object_type": "Thread"}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-absent", spec))
    assert str(obj) in {i["id"] for i in out["items"]}


async def test_select_scope_project_narrows_to_that_repo(actions: Actions) -> None:
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:scope-proj", "test")
    inside = await actions.create_or_find_object("Thread", "thread:scope-proj-inside", "test")
    await actions.assert_property(inside, "summary", "in scope-proj", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.create_link(inside, proj, "in_repo", "test", now, 0.9)
    outside = await actions.create_or_find_object("Thread", "thread:scope-proj-outside", "test")
    await actions.assert_property(outside, "summary", "not in scope-proj", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread", "scope": {"project": ["scope-proj"]}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-project", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(inside) in ids
    assert str(outside) not in ids


async def test_select_scope_case_id_narrows(actions: Actions) -> None:
    case_id = await actions.pool.fetchval(
        "INSERT INTO cases (name, owner) VALUES ('sel-scope-case', 'test') RETURNING id")
    now = datetime.now(UTC)
    inside = await actions.create_or_find_object("Thread", "thread:scope-case-inside", "test")
    await actions.assert_property(inside, "summary", "in the case", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute(
        "INSERT INTO case_objects (case_id, object_id) VALUES ($1, $2)", case_id, inside)
    outside = await actions.create_or_find_object("Thread", "thread:scope-case-outside", "test")
    await actions.assert_property(outside, "summary", "not in the case", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread",
            "scope": {"case_id": str(case_id)}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-case", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(inside) in ids
    assert str(outside) not in ids


async def test_select_scope_search_is_word_order_proof(actions: Actions) -> None:
    now = datetime.now(UTC)
    obj = await actions.create_or_find_object("Thread", "thread:scope-search", "test")
    await actions.assert_property(obj, "summary", "the atomic claim uses a partial index",
                                  "test", now, 0.9, evidence_class="self_declared")
    other = await actions.create_or_find_object("Thread", "thread:scope-search-other", "test")
    await actions.assert_property(other, "summary", "unrelated content entirely", "test",
                                  now, 0.9, evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread", "scope": {"q": "claim atomic"}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-search", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(obj) in ids
    assert str(other) not in ids


async def test_select_scope_exclude_types_drops_the_matching_type(actions: Actions) -> None:
    now = datetime.now(UTC)
    thread = await actions.create_or_find_object("Thread", "thread:scope-excl", "test")
    await actions.assert_property(thread, "summary", "a thread", "test", now, 0.9,
                                  evidence_class="self_declared")
    agent = await actions.create_or_find_object("Agent", "agent:scope-excl", "test")

    spec = {"op": "select", "scope": {"exclude_types": ["Agent"]}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-excl", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(thread) in ids
    assert str(agent) not in ids


async def test_select_scope_types_narrows_to_the_multi_select(actions: Actions) -> None:
    """THE TABLE FILTER QUERY SHAPE: the browse table's pill bar allows more than one type
    selected at once. `scope.types` is that multi-select's own server-side lever, sibling to
    the node-level singular `object_type` (which stays untouched, still equality-only)."""
    now = datetime.now(UTC)
    thread = await actions.create_or_find_object("Thread", "thread:scope-types", "test")
    await actions.assert_property(thread, "summary", "a thread", "test", now, 0.9,
                                  evidence_class="self_declared")
    decision = await actions.create_or_find_object("Decision", "decision:scope-types", "test")
    await actions.assert_property(decision, "summary", "a decision", "test", now, 0.9,
                                  evidence_class="self_declared")
    other = await actions.create_or_find_object("Reference", "ref:scope-types", "test")
    await actions.assert_property(other, "summary", "a reference", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "scope": {"types": ["Thread", "Decision"]}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-types", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(thread) in ids
    assert str(decision) in ids
    assert str(other) not in ids


async def test_select_scope_status_narrows_on_top_of_the_terminal_status_exclusion(
    actions: Actions,
) -> None:
    """`scope.status` is an EXTRA equality narrowing, layered on top of, never replacing,
    list_objects_scoped's own unconditional "not archived/merged/retired" rule: a
    proposed Thread matches `status: 'proposed'`, an active one does not, and an archived
    one matches neither (the base exclusion still wins)."""
    now = datetime.now(UTC)
    proposed = await actions.create_or_find_object("Thread", "thread:scope-status-proposed",
                                                    "test")
    await actions.assert_property(proposed, "summary", "proposed one", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='proposed' WHERE id=$1", proposed)
    active = await actions.create_or_find_object("Thread", "thread:scope-status-active", "test")
    await actions.assert_property(active, "summary", "active one", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread", "scope": {"status": "proposed"}}
    out = await run_composition(actions.pool, await _save(actions, "sel-scope-status", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(proposed) in ids
    assert str(active) not in ids


async def test_select_scope_cursor_paginates_strictly_older(actions: Actions) -> None:
    base = datetime.now(UTC)
    older = await actions.create_or_find_object("Thread", "thread:scope-cursor-older", "test")
    await actions.pool.execute(
        "UPDATE objects SET created_at = $1 WHERE id=$2", base - timedelta(hours=2), older)
    newer = await actions.create_or_find_object("Thread", "thread:scope-cursor-newer", "test")
    await actions.pool.execute(
        "UPDATE objects SET created_at = $1 WHERE id=$2", base, newer)

    page1_spec = {"op": "select", "object_type": "Thread", "scope": {"limit": 1}}
    page1 = await run_composition(actions.pool, await _save(actions, "sel-scope-p1", page1_spec))
    assert [i["id"] for i in page1["items"]] == [str(newer)]

    row = await actions.pool.fetchrow("SELECT created_at FROM objects WHERE id=$1", newer)
    page2_spec = {"op": "select", "object_type": "Thread",
                  "scope": {"limit": 1, "cursor": {
                      "before_created_at": row["created_at"].isoformat(),
                      "before_id": str(newer)}}}
    page2 = await run_composition(actions.pool, await _save(actions, "sel-scope-p2", page2_spec))
    assert [i["id"] for i in page2["items"]] == [str(older)]


async def test_select_scope_composes_with_subject_link_post_filter(actions: Actions) -> None:
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:scope-subj", "test")
    linked = await actions.create_or_find_object("Thread", "thread:scope-subj-linked", "test")
    await actions.assert_property(linked, "summary", "linked to subject", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.create_link(linked, proj, "in_repo", "test", now, 0.9)
    unlinked = await actions.create_or_find_object("Thread", "thread:scope-subj-unlinked",
                                                    "test")
    await actions.assert_property(unlinked, "summary", "not linked to subject", "test", now,
                                  0.9, evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread", "scope": {},
            "subject_link": {"link_type": "in_repo", "direction": "in"}}
    saved = await _save(actions, "sel-scope-subj", spec)
    out = await run_composition(actions.pool, saved, proj)
    ids = {i["id"] for i in out["items"]}
    assert ids == {str(linked)}


async def test_select_scope_items_carry_status_and_created_at(actions: Actions) -> None:
    """The browse-swap shape gap: `object_items`'
    packaging normally carries neither `status` nor `created_at`, they're objects-table
    columns, not winning_props assertions, and no consumer before browse's own keyset
    Load More ever needed them back off a composition run. A `scope`-driven select is the
    ONE path that does (the cursor it needs IS created_at/id), proven here as an opt-in
    that rides along automatically with `scope`, never a separate flag callers forget."""
    await actions.create_or_find_object("Thread", "thread:scope-cols", "test")
    spec = {"op": "select", "object_type": "Thread", "scope": {}}
    saved = await _save(actions, "sel-scope-cols", spec)
    out = await run_composition(actions.pool, saved)
    assert out["items"], "expected at least one Thread"
    for item in out["items"]:
        assert "status" in item and item["status"]
        assert "created_at" in item and item["created_at"]


async def test_select_without_scope_carries_no_object_cols(actions: Actions) -> None:
    """The inverse of the above: every select before `scope` existed (and every select
    that still doesn't use it) is byte-identical: no status/created_at on its items."""
    await actions.create_or_find_object("Thread", "thread:no-scope-cols", "test")
    spec = {"op": "select", "object_type": "Thread"}
    saved = await _save(actions, "sel-no-scope-cols", spec)
    out = await run_composition(actions.pool, saved)
    assert out["items"], "expected at least one Thread"
    for item in out["items"]:
        assert "status" not in item
        assert "created_at" not in item


def test_only_projects_opts_into_a_non_default_select_status() -> None:
    """Static proof that the opt-in is honored fleet-wide, not just by the primitive's own
    default: walks every DEFAULT_COMPOSITIONS spec for a "select" node and asserts none
    but "projects" declares a status: every other composition's behavior is therefore
    unchanged by construction, without having to run all 30 of them (several need
    subjects/args this test has no business fabricating)."""
    def _select_statuses(node: Any) -> list[Any]:
        found: list[Any] = []
        if isinstance(node, dict):
            if node.get("op") == "select" and "status" in node:
                found.append(node["status"])
            for v in node.values():
                found.extend(_select_statuses(v))
        elif isinstance(node, list):
            for item in node:
                found.extend(_select_statuses(item))
        return found

    for name, spec in DEFAULT_COMPOSITIONS.items():
        statuses = _select_statuses(spec)
        if name == "projects":
            assert statuses == ["any"]
        else:
            assert statuses == [], f"{name!r} unexpectedly opts into select status={statuses}"


async def test_projects_composition_surfaces_status_and_includes_retired_rows(
    actions: Actions,
) -> None:
    """renderProjects()'s active/all toggle reads `status`
    client-side over ONE fetch: the composition now opts into status="any" so a
    retired/merged project reaches the client at all, same shape the hardcoded /projects
    route already fetches (every status, filtered client-side)."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    active = await actions.create_or_find_object("SoftwareProject", "repo:statustest-active",
                                                  "test")
    await actions.assert_property(active, "name", "statustest-active", "test", now, 0.9,
                                  evidence_class="self_declared")
    retired = await actions.create_or_find_object("SoftwareProject", "repo:statustest-retired",
                                                   "test")
    await actions.assert_property(retired, "name", "statustest-retired", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", retired)

    out = await run_composition(actions.pool, "projects")
    active_row = next(r for r in out["items"] if r["project"] == "statustest-active")
    retired_row = next(r for r in out["items"] if r["project"] == "statustest-retired")
    assert active_row["status"] == "active"
    assert retired_row["status"] == "retired"


async def test_projects_composition_surfaces_object_count(actions: Actions) -> None:
    """Before the projects swap: the old /projects
    route's own object_count column, every object reached via in_repo, ANY type, not
    just commits/files (the two rollups the composition already had)."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:objcounttest", "test")
    await actions.assert_property(proj, "name", "objcounttest", "test", now, 0.9,
                                  evidence_class="self_declared")
    commit = await actions.create_or_find_object("Commit", "commit:objcounttest@abc", "test")
    thread = await actions.create_or_find_object("Thread", "thread:objcounttest-obj", "test")
    await actions.create_link(commit, proj, "in_repo", "test", now, 0.9)
    await actions.create_link(thread, proj, "in_repo", "test", now, 0.9)

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["project"] == "objcounttest")
    assert row["object_count"] == 2       # both a Commit and a Thread, no type filter
    assert row["commits"] == 1            # unchanged: the type-filtered rollup still works


# table's new "function" column: a column
# whose value comes from a registered Function's own row-shaped output, real domain
# logic (triage's bucket classification) no property/rollup can express.


async def test_projects_composition_surfaces_the_triage_bucket(actions: Actions) -> None:
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    orphan = await actions.create_or_find_object("SoftwareProject", "repo:buckettest-orphan",
                                                  "test")
    await actions.assert_property(orphan, "name", "buckettest-orphan", "test", now, 0.9,
                                  evidence_class="self_declared")
    linked = await actions.create_or_find_object("SoftwareProject", "repo:buckettest-linked",
                                                  "test")
    await actions.assert_property(linked, "name", "buckettest-linked", "test", now, 0.9,
                                  evidence_class="self_declared")
    commit = await actions.create_or_find_object("Commit", "commit:buckettest@abc", "test")
    await actions.create_link(commit, linked, "in_repo", "test", now, 0.9)

    out = await run_composition(actions.pool, "projects")
    orphan_row = next(r for r in out["items"] if r["project"] == "buckettest-orphan")
    linked_row = next(r for r in out["items"] if r["project"] == "buckettest-linked")
    assert orphan_row["bucket"] == "orphan"       # zero live links, triage's own rule
    assert linked_row["bucket"] != "orphan"       # a real link, never a false orphan


async def test_projects_composition_bucket_and_contradicted_on_share_one_triage_call(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bucket and contradicted_on both declare the SAME function+args: _table must call
    triage ONCE for the whole table, not once per column (the batching discipline the
    mechanism's own docstring promises)."""
    from src.orchestrator import compositions as comp_mod

    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:sharedcalltest", "test")
    await actions.assert_property(proj, "name", "sharedcalltest", "test", now, 0.9,
                                  evidence_class="self_declared")

    calls = 0
    real_triage = comp_mod._fn_triage

    async def _counting_triage(pool: Any, subject: Any, args: dict[str, Any]) -> Any:
        nonlocal calls
        calls += 1
        return await real_triage(pool, subject, args)

    monkeypatch.setitem(comp_mod._FUNCTIONS, "triage", _counting_triage)
    await run_composition(actions.pool, "projects")
    assert calls == 1


async def test_projects_composition_retired_project_bucket_degrades_to_none(
    actions: Actions,
) -> None:
    """triage buckets defaults to status="active" (no "any" of its own yet): a retired
    project is honestly absent from that read, never a stale or fabricated bucket."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    retired = await actions.create_or_find_object("SoftwareProject", "repo:bucketretired",
                                                   "test")
    await actions.assert_property(retired, "name", "bucketretired", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", retired)

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["project"] == "bucketretired")
    assert row["bucket"] is None


async def test_projects_composition_surfaces_worktrees(actions: Actions) -> None:
    """The old /projects route's own nested worktree
    sub-rows, grouped by parent via worktree_of, name+branch per Worktree."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    parent = await actions.create_or_find_object("SoftwareProject", "repo:wttest", "test")
    await actions.assert_property(parent, "name", "wttest", "test", now, 0.9,
                                  evidence_class="self_declared")
    wt = await actions.create_or_find_object("Worktree", "worktree:wttest-feature", "test")
    await actions.assert_property(wt, "name", "feature-branch-checkout", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(wt, "branch", "feature/x", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.create_link(wt, parent, "worktree_of", "test", now, 0.9)

    lonely = await actions.create_or_find_object("SoftwareProject", "repo:wtlonely", "test")
    await actions.assert_property(lonely, "name", "wtlonely", "test", now, 0.9,
                                  evidence_class="self_declared")

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["project"] == "wttest")
    assert row["worktrees"] == [{"name": "feature-branch-checkout", "branch": "feature/x"}]
    lonely_row = next(r for r in out["items"] if r["project"] == "wtlonely")
    assert lonely_row["worktrees"] is None  # no worktree_of edges, honest absence


async def test_select_subject_link_is_inert_without_a_subject_bound(actions: Actions) -> None:
    """`subject_link` is OPT-IN the same way
    `status` was: declaring it on a `select` node must not change an unsubjected run's
    result at all (browse's own default load, every caller before this one)."""
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:sublink-noop", "test")
    await actions.assert_property(proj, "name", "sublink-noop", "test", now, 0.9,
                                  evidence_class="self_declared")
    thread = await actions.create_or_find_object("Thread", "thread:sublink-unlinked", "test")
    await actions.assert_property(thread, "summary", "unrelated to any project", "test", now,
                                  0.9, evidence_class="self_declared")

    spec = {"op": "select", "subject_link": {"link_type": "in_repo", "direction": "in"}}
    out = await run_composition(actions.pool, await _save(actions, "sel-sublink-noop", spec))
    ids = {i["id"] for i in out["items"]}
    assert str(proj) in ids and str(thread) in ids  # no subject bound, nothing narrowed


async def test_select_subject_link_narrows_to_the_subject_neighborhood_when_bound(
    actions: Actions,
) -> None:
    """With a subject bound, `subject_link` narrows to the one-hop in_repo neighborhood:
    same convention _rollup/traverse already use ("in" = a link pointing INTO the subject)."""
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:sublink-narrow", "test")
    await actions.assert_property(proj, "name", "sublink-narrow", "test", now, 0.9,
                                  evidence_class="self_declared")
    inside = await actions.create_or_find_object("Thread", "thread:sublink-inside", "test")
    await actions.assert_property(inside, "summary", "belongs to sublink-narrow", "test", now,
                                  0.9, evidence_class="self_declared")
    await actions.create_link(inside, proj, "in_repo", "test", now, 0.9)
    outside = await actions.create_or_find_object("Thread", "thread:sublink-outside", "test")
    await actions.assert_property(outside, "summary", "belongs to nothing", "test", now, 0.9,
                                  evidence_class="self_declared")

    spec = {"op": "select", "object_type": "Thread",
            "subject_link": {"link_type": "in_repo", "direction": "in"}}
    saved = await _save(actions, "sel-sublink-narrow", spec)
    out = await run_composition(actions.pool, saved, proj)
    ids = {i["id"] for i in out["items"]}
    assert ids == {str(inside)}  # exactly the neighborhood, the project itself excluded too


async def test_browse_composition_subject_bound_narrows_to_that_projects_objects(
    actions: Actions,
) -> None:
    """The motivating case: browse run with a SoftwareProject as subject
    (the projects click-through's target) shows only that project's own in_repo set, same
    population the `object_count` column already counts, not a re-derived notion."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:browse-sub", "test")
    await actions.assert_property(proj, "name", "browse-sub", "test", now, 0.9,
                                  evidence_class="self_declared")
    inside = await actions.create_or_find_object("Commit", "commit:browse-sub-inside", "test")
    await actions.create_link(inside, proj, "in_repo", "test", now, 0.9)
    other_proj = await actions.create_or_find_object("SoftwareProject", "repo:browse-sub-other",
                                                      "test")
    await actions.assert_property(other_proj, "name", "browse-sub-other", "test", now, 0.9,
                                  evidence_class="self_declared")
    outside = await actions.create_or_find_object("Commit", "commit:browse-sub-outside", "test")
    await actions.create_link(outside, other_proj, "in_repo", "test", now, 0.9)

    out = await run_composition(actions.pool, "browse", proj)
    ids = {i["id"] for i in out["items"]}
    assert ids == {str(inside)}


async def test_projects_composition_row_action_binds_subject_to_browse(
    actions: Actions,
) -> None:
    """The old /projects route's own
    openProjectInBrowse click-through. `bind_subject`, not `args`: browse is an op-tree,
    not a Function, so there's nothing to drill into via run-spec's function wrapping."""
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:rowact-bind", "test")
    await actions.assert_property(proj, "name", "rowact-bind", "test", now, 0.9,
                                  evidence_class="self_declared")

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["project"] == "rowact-bind")
    assert row["_action"] == {"action": "run:browse", "subject": str(proj)}


async def test_property_name_column_resolves_through_the_label_chain_generically(
    actions: Actions,
) -> None:
    """A `property:"name"` column is TYPE-NEUTRAL: the same
    resolve_label rule/chain tiers /objects itself uses, for ANY object type, not just
    SoftwareProject. A named object resolves through the chain (here: `summary`, since Thread
    has no `name` property but LABEL_CHAIN falls through to it)."""
    now = datetime.now(UTC)
    thread = await actions.create_or_find_object("Thread", "thread:namecol-chain", "test")
    await actions.assert_property(thread, "summary", "a real summary, no name property", "test",
                                  now, 0.9, evidence_class="self_declared")

    spec = {"op": "table", "from": {"op": "select", "object_type": "Thread"},
            "columns": [{"name": "n", "property": "name"}]}
    out = await run_composition(actions.pool, await _save(actions, "namecol-chain-test", spec))
    row = next(r for r in out["items"] if r["n"] == "a real summary, no name property")
    assert row["n"] == "a real summary, no name property"


async def test_property_name_column_returns_raw_unstripped_canonical_on_no_match(
    actions: Actions,
) -> None:
    """Nothing in the LABEL_CHAIN resolved: the shared `property:"name"` path returns the
    RAW canonical, honestly, with no type-specific prefix-stripping: that policy is
    `name_fallback`'s own opt-in (see the projects-composition tests below), never baked
    into this generic path."""
    now = datetime.now(UTC)
    bare = await actions.create_or_find_object("SoftwareProject", "repo:namecol-bare", "test")
    await actions.pool.execute("UPDATE objects SET created_at=$1 WHERE id=$2", now, bare)

    spec = {"op": "table", "from": {"op": "select", "object_type": "SoftwareProject"},
            "columns": [{"name": "n", "property": "name"},
                        {"name": "c", "property": "canonical"}]}
    out = await run_composition(actions.pool, await _save(actions, "namecol-bare-test", spec))
    row = next(r for r in out["items"] if r["c"] == "repo:namecol-bare")
    assert row["n"] == "repo:namecol-bare"  # unstripped, the shared path never trims it


async def test_projects_composition_unnamed_project_strips_the_repo_prefix_and_flags_unnamed(
    actions: Actions,
) -> None:
    """SoftwareProject's own "never show a bare
    repo: canonical" policy, opt-in on the projects composition via `name_fallback`, not the
    shared property path. A project with no LABEL_CHAIN property at all falls to the
    canonical tier, gets `repo:` stripped, and is flagged `unnamed`."""
    await seed_default_compositions(actions.pool)
    await actions.create_or_find_object("SoftwareProject", "repo:swap-unnamed", "test")

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["canonical"] == "repo:swap-unnamed")
    assert row["project"] == "swap-unnamed"  # repo: stripped, not the raw canonical
    assert row["unnamed"] is True


async def test_projects_composition_named_project_is_not_flagged_unnamed(
    actions: Actions,
) -> None:
    await seed_default_compositions(actions.pool)
    now = datetime.now(UTC)
    named = await actions.create_or_find_object("SoftwareProject", "repo:swap-named", "test")
    await actions.assert_property(named, "name", "swap-named", "test", now, 0.9,
                                  evidence_class="self_declared")

    out = await run_composition(actions.pool, "projects")
    row = next(r for r in out["items"] if r["canonical"] == "repo:swap-named")
    assert row["project"] == "swap-named"
    assert row["unnamed"] is False


async def test_seeding_gives_only_mail_fleet_strip_and_fleet_live_a_refresh_secs(
    actions: Actions,
) -> None:
    """Mail and the fleet strip want seconds; docs, design-canon and the
    decision log want never. Absent/None is the default for every OTHER composition, not
    just the named ones. The same rule was later extended to "fleet-live": a fleet
    roster that must be manually re-run is a fleet roster that lies by default. A future
    addition to DEFAULT_COMPOSITIONS that forgets to stay out of _COMP_REFRESH_SECS would
    silently start auto-polling; this pins the set."""
    await seed_default_compositions(actions.pool)
    by_name = {c["name"]: c["refresh_secs"] for c in await list_compositions(actions.pool)}
    assert by_name["mail"] == 8
    assert by_name["fleet-strip"] == 8
    assert by_name["fleet-live"] == 8
    assert by_name["docs"] is None
    assert by_name["design-canon"] is None
    assert by_name["decision-log"] is None
    assert sum(1 for v in by_name.values() if v is not None) == 3


async def test_save_composition_round_trips_refresh_secs(actions: Actions) -> None:
    await save_composition(actions.pool, "wm-comp", {"op": "select"}, refresh_secs=15)
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-comp"]
    assert rows[0]["refresh_secs"] == 15


async def test_save_composition_omitting_refresh_secs_keeps_the_prior_value(
    actions: Actions,
) -> None:
    """Same COALESCE-keeps-prior contract as description/section: a
    re-save that doesn't mention refresh_secs must never silently clear it."""
    await save_composition(actions.pool, "wm-comp2", {"op": "select"}, refresh_secs=20)
    await save_composition(actions.pool, "wm-comp2", {"op": "select", "object_type": "X"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-comp2"]
    assert rows[0]["refresh_secs"] == 20
    assert rows[0]["spec"]["object_type"] == "X"  # the actual edit still landed


async def test_save_composition_defaults_refresh_secs_to_none(actions: Actions) -> None:
    """Manual only, the default: a plain save/fork never inherits a tick
    it wasn't given."""
    await save_composition(actions.pool, "wm-comp3", {"op": "select"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-comp3"]
    assert rows[0]["refresh_secs"] is None


# --- MUST BE SECTIONED (task #94): the invariant the orphan class needed --------------------

async def test_save_composition_defaults_missing_section_to_more_on_create(
    actions: Actions,
) -> None:
    """Neither the MCP save_composition tool nor the HTTP /compositions route ever pass
    section: a fresh create through either must never land with section=NULL (the exact
    room=NULL + section=NULL shape that rendered nowhere)."""
    await save_composition(actions.pool, "wm-nosec", {"op": "select"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-nosec"]
    assert rows[0]["section"] == "_more"  # the client's own existing fallback label, reused


async def test_save_composition_explicit_section_wins_on_create(actions: Actions) -> None:
    await save_composition(actions.pool, "wm-sec", {"op": "select"}, section="engine")
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-sec"]
    assert rows[0]["section"] == "engine"


async def test_save_composition_omitting_section_keeps_the_prior_value_on_resave(
    actions: Actions,
) -> None:
    """The default-to-_more guard must only fire on a genuine CREATE: a re-save that omits
    section keeps the COALESCE-keeps-prior contract the docstring already promises for it."""
    await save_composition(actions.pool, "wm-resec", {"op": "select"}, section="fleet")
    await save_composition(actions.pool, "wm-resec", {"op": "select", "object_type": "X"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-resec"]
    assert rows[0]["section"] == "fleet"          # not overwritten to _more
    assert rows[0]["spec"]["object_type"] == "X"  # the actual edit still landed


# --- room_id GETS THE SAME TREATMENT: the identical invisibility defect,
# the identical Postgres NOT-NULL-on-INSERT-tuple trap, the identical fix shape, with one
# deliberate difference (no DB-level NOT NULL; see save_composition's own docstring for why
# ON DELETE SET NULL makes that unsafe here) that these tests exercise directly. -------------

async def test_save_composition_defaults_missing_room_to_the_engineer_room_on_create(
    actions: Actions,
) -> None:
    room_id = await create_room(actions.pool, "engineer")
    await save_composition(actions.pool, "wm-noroom", {"op": "select"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-noroom"]
    assert rows[0]["room_id"] == str(room_id)


async def test_save_composition_leaves_room_unassigned_when_no_engineer_room_exists(
    actions: Actions,
) -> None:
    """The fallback degrades gracefully rather than fabricating a room that would fail its
    own foreign key: every test DB starts with zero rooms, so this is also the default
    coverage for that shape, not a contrived edge case."""
    await save_composition(actions.pool, "wm-noroomatall", {"op": "select"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-noroomatall"]
    assert rows[0]["room_id"] is None


async def test_save_composition_explicit_room_wins_on_create(actions: Actions) -> None:
    await create_room(actions.pool, "engineer")
    other = await create_room(actions.pool, "analyst")
    await save_composition(actions.pool, "wm-room", {"op": "select"}, room_id=other)
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-room"]
    assert rows[0]["room_id"] == str(other)  # never silently redirected to the fallback


async def test_save_composition_omitting_room_keeps_the_prior_value_on_resave(
    actions: Actions,
) -> None:
    await create_room(actions.pool, "engineer")
    mine = await create_room(actions.pool, "mine")
    await save_composition(actions.pool, "wm-reroom", {"op": "select"}, room_id=mine)
    await save_composition(actions.pool, "wm-reroom", {"op": "select", "object_type": "X"})
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == "wm-reroom"]
    assert rows[0]["room_id"] == str(mine)        # not redirected to 'engineer'
    assert rows[0]["spec"]["object_type"] == "X"  # the actual edit still landed


async def test_a_composition_with_former_room_id_set_still_lists_and_runs(
    actions: Actions,
) -> None:
    """ROOM RETIREMENT step (v): migration 0070
    backfills room_id -> former_room_id on the 31 pre-existing scoped compositions,
    leaving room_id NULL. Neither list_compositions (an explicit room_id=None param
    means "every room", not "only unassigned") nor run_composition (looks up by name/id,
    never touches room_id at all) may treat a former_room_id-carrying row any
    differently from one that was never roomed in the first place."""
    name = await _save(actions, "wm-retired-room", {"op": "select"})
    room_id = await create_room(actions.pool, "a-retired-stance")
    await actions.pool.execute(
        "UPDATE compositions SET room_id=NULL, former_room_id=$2 WHERE name=$1",
        name, room_id,
    )
    rows = [c for c in await list_compositions(actions.pool) if c["name"] == name]
    assert rows[0]["room_id"] is None

    result = await run_composition(actions.pool, name)
    assert "error" not in result


async def _save(actions: Actions, name: str, spec: dict) -> str:
    await save_composition(actions.pool, name, spec)
    return name


async def _seed_project(pool: object, project: str) -> None:
    """send_message refuses a to_project nobody has ever mounted under: alive=False
    registers `project` as existing without a live pulse, matching
    test_mailbox.py's own `_seed()` idiom."""
    from src.orchestrator.mounts import save_mount

    await save_mount(pool, job_dir=f"/test/seed/{project}", agent_id=f"agent:seed-{project}",
                     project=project, cwd="/test", model=None, session_key=None, alive=False)


async def test_object_items_resolves_props_by_grade_not_recency(actions: Actions) -> None:
    """Resolver-unify regression: object_items (the composer's object-list / Table renderer)
    resolved each property by RECENCY ONLY: a fresh DERIVED re-assertion buried an older
    SELF_DECLARED (the stuck-open-threads bug class). It now routes through winning_props (grade,
    THEN recency) like _props, so the cross-source winner ordering is one definition, not five."""
    from src.orchestrator.compositions import object_items
    from src.parsers.base import EvidenceClass
    from src.parsers.evidence import confidence_for

    older, newer = datetime(2026, 6, 26, tzinfo=UTC), datetime(2026, 6, 28, tzinfo=UTC)
    sd, dv = EvidenceClass.SELF_DECLARED, EvidenceClass.DERIVED
    o = await actions.create_or_find_object("Thread", "thread:grade-bulk", "session")
    # an OLDER SELF_DECLARED status=resolved, then a NEWER DERIVED status=open (a miner re-open)
    await actions.assert_property(o, "status", "resolved", "session", older,
                                  confidence_for(sd), evidence_class=sd.value)
    await actions.assert_property(o, "status", "open", "session-miner", newer,
                                  confidence_for(dv), evidence_class=dv.value)
    items = await object_items(actions.pool, [o])
    status = next(it["props"]["status"] for it in items if it["id"] == str(o))
    assert status == "resolved"   # GRADE wins over the fresher DERIVED re-open (was "open")


async def test_object_items_labels_a_tension_via_its_rule_and_disambiguates_the_set(
    actions: Actions,
) -> None:
    """object_items now shares resolve_label/disambiguate_labels
    with every other consumer (search, etc.) instead of its own fourth hand-rolled
    chain: a Tension (pole_a/pole_b/lean_why, none of which match the universal
    chain) needs the RULE tier to avoid falling to its raw canonical hash, and a
    genuine label collision within one result set must stay distinguishable."""
    from src.orchestrator.compositions import object_items

    t = await actions.create_or_find_object("Tension", "tension:t1", "session")
    await actions.assert_property(t, "pole_a", "bounded recall", "session", NOW, 0.9)
    await actions.assert_property(t, "pole_b", "complete memory", "session", NOW, 0.9)
    dup1 = await actions.create_or_find_object("Person", "person:dup1", "session")
    await actions.assert_property(dup1, "name", "duplicate", "session", NOW, 0.9)
    dup2 = await actions.create_or_find_object("Person", "person:dup2", "session")
    await actions.assert_property(dup2, "name", "duplicate", "session", NOW, 0.9)

    items = await object_items(actions.pool, [t, dup1, dup2])
    by_id = {it["id"]: it for it in items}
    assert by_id[str(t)]["label"] == "bounded recall"
    assert by_id[str(t)]["subtitle"] == "complete memory"
    assert by_id[str(dup1)]["label"] == by_id[str(dup2)]["label"] == "duplicate"
    # two distinct objects with the identical resolved label must not display identically
    assert by_id[str(dup1)]["display_label"] != by_id[str(dup2)]["display_label"]


# --- the migrated ROADMAP: the proof case for the
# Function/op line. `open` stays a Function (echo-filter, a real domain gap), `resolved`/
# `retracted` are pure `group`-by-arc-then-owner over live data. ---------------------------

async def test_roadmap_composition_open_section_is_echo_filtered_and_arc_grouped(
    actions: Actions,
) -> None:
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    await open_thread(actions, "a real duty", repo="osiris", arc="Fleet-Hygiene",
                      owner="agent:x", source="agent:me")
    # a miner echo: derived-only, never touched by a self_declared assertion
    echo = await actions.create_or_find_object("Thread", "thread:echo-rm", "session-miner")
    for n, v in (("summary", "a guessed duty nobody touched"), ("status", "open"),
                 ("kind", "obligation")):
        await actions.assert_property(echo, n, v, "session-miner", NOW, 0.4,
                                      evidence_class="derived")
    await actions.create_link(echo, proj, "in_repo", "session-miner", NOW, 0.4,
                              evidence_class="derived")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    open_data = res["items"]["open"]
    assert "Fleet-Hygiene" in open_data
    assert any(t["summary"] == "a real duty" for t in open_data["Fleet-Hygiene"]["agent:x"])
    # the echo never appears anywhere in the open section: the filter is real, not cosmetic
    assert "a guessed duty nobody touched" not in str(open_data)


async def test_roadmap_open_section_names_its_own_dropped_tail(actions: Actions) -> None:
    """A live finding from 2026-07-27: rank_open_threads' cap (ORIENT_OPEN_THREADS)
    was silently dropping everything past 25, a "no silent caps" violation. The Function
    must stay list-shaped for `group` to consume it, so the honest count rides
    IN the list as one distinctly-tagged trailing row rather than a sidecar dict key
    (`_fn_wall`'s own pattern, unavailable here), forming its own visible bucket, never
    mixed into a real arc/owner's own threads."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import ORIENT_OPEN_THREADS, ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    total = ORIENT_OPEN_THREADS + 2
    for i in range(total):
        await open_thread(actions, f"duty {i}", repo="osiris", arc="Fleet-Hygiene",
                          owner="agent:x", source="agent:me")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    open_data = res["items"]["open"]
    real_shown = len(open_data["Fleet-Hygiene"]["agent:x"])
    assert real_shown == ORIENT_OPEN_THREADS
    more_row = open_data["(more)"]["(more)"][0]
    assert "2 more open threads not shown" in more_row["summary"]


async def test_roadmap_composition_resolved_is_pure_op_tree_group(actions: Actions) -> None:
    from src.orchestrator.capture import open_thread, resolve_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "shipped work", repo="osiris", arc="Token-Cost",
                            owner="agent:builder", source="agent:me")
    await resolve_thread(actions, str(tid), because="done", source="agent:me")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    resolved = res["items"]["resolved"]
    assert list(resolved["Token-Cost"]["agent:builder"])[0]["summary"] == "shipped work"
    assert res["items"]["retracted"] == {}  # nothing retracted, an empty group, not missing


async def test_roadmap_open_section_shows_the_corrected_summary_by_default(
    actions: Actions,
) -> None:
    """Roadmap ledger-rot stage 3.5: the reader must get the
    corrected text by default, not the original with a footnote. open_thread_wall feeds
    the OPEN section (roadmap AND orient's own wall, _fn_wall); the corrected text must
    win there without the caller asking for it."""
    from src.orchestrator.capture import correct_thread_summary, open_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "six seats pinned to dead project names",
                            repo="osiris", arc="Fleet-Hygiene", owner="agent:x",
                            source="agent:me")
    await correct_thread_summary(
        actions, str(tid), "almost entirely different population once re-measured")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    open_data = res["items"]["open"]
    rows = open_data["Fleet-Hygiene"]["agent:x"]
    assert rows[0]["summary"] == "almost entirely different population once re-measured"
    assert "six seats pinned to dead project names" not in str(open_data)


async def test_roadmap_resolved_section_shows_the_corrected_summary_by_default(
    actions: Actions,
) -> None:
    """Same law for the RESOLVED section: a different code path (_col_value's `table` op,
    not open_thread_wall's raw SQL) must not disagree with the OPEN section on which text
    is current."""
    from src.orchestrator.capture import correct_thread_summary, open_thread, resolve_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:osiris", "test")
    await actions.assert_property(proj, "name", "osiris", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "docs compile from the graph, live accretion",
                            repo="osiris", arc="Token-Cost", owner="agent:builder",
                            source="agent:me")
    await correct_thread_summary(
        actions, str(tid), "shipped from the static schema manifest, never live accretion")
    await resolve_thread(actions, str(tid), because="done", source="agent:me")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    resolved = res["items"]["resolved"]
    row = list(resolved["Token-Cost"]["agent:builder"])[0]
    assert row["summary"] == "shipped from the static schema manifest, never live accretion"


async def test_fn_wall_orient_surface_shows_the_corrected_summary_by_default(
    actions: Actions,
) -> None:
    """orient()'s own wall (`_fn_wall`, docstring: "exactly as orient renders it") reuses
    open_thread_wall directly, proving the fix once at that shared function covers both
    surfaces, not just roadmap's."""
    from src.orchestrator.capture import correct_thread_summary, open_thread
    from src.orchestrator.compositions import _fn_wall

    proj = await actions.create_or_find_object("SoftwareProject", "repo:rmwall", "test")
    await actions.assert_property(proj, "name", "rmwall", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "the pulse numbers disagree with the census",
                            repo="rmwall", owner="agent:x", source="agent:me")
    await correct_thread_summary(actions, str(tid), "the census undercounts, not the pulse")

    out = await _fn_wall(actions.pool, proj, {})
    assert out["wall"][0]["summary"] == "the census undercounts, not the pulse"


async def test_fn_wall_never_shows_a_legacy_off_scope_arc_on_a_non_osiris_project(
    actions: Actions,
) -> None:
    """ARC IS OSIRIS-ONLY VOCABULARY: the write gate
    (open_thread/reclassify_thread) never SET an arc on a non-osiris thread going forward,
    but it also never STRIPS one a pre-gate write already left ("additive, never a strip",
    a set of 219 legacy rows). A read surface must still not display an osiris arc
    label on a client project's own wall, so simulate one of those legacy rows directly
    (bypassing the write gate, exactly like the pre-existing data would) and prove it never
    surfaces."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import _fn_wall

    proj = await actions.create_or_find_object("SoftwareProject", "repo:clientco", "test")
    await actions.assert_property(proj, "name", "clientco", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "clientco's own duty, no arc taxonomy here",
                            repo="clientco", owner="agent:x", source="agent:me")
    # a legacy off-scope stamp, pre-dating the write gate: asserted directly, the write
    # door would refuse to create this today
    await actions.assert_property(tid, "arc", "Fleet-Hygiene", "test", NOW, 0.9,
                                  evidence_class="self_declared")

    out = await _fn_wall(actions.pool, proj, {})
    assert "arc" not in out["wall"][0]


async def test_roadmap_open_never_shows_a_legacy_off_scope_arc_on_a_non_osiris_project(
    actions: Actions,
) -> None:
    """Same law, the roadmap's own OPEN section (`_fn_roadmap_open`'s separate `_arc_map`
    lookup, not `open_thread_wall`'s own arc column): a distinct leak point, proven
    separately rather than assumed covered by the `_fn_wall` fix above."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import ROADMAP

    proj = await actions.create_or_find_object("SoftwareProject", "repo:clientco2", "test")
    await actions.assert_property(proj, "name", "clientco2", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "clientco2's own duty, no arc taxonomy here",
                            repo="clientco2", owner="agent:x", source="agent:me")
    await actions.assert_property(tid, "arc", "Token-Cost", "test", NOW, 0.9,
                                  evidence_class="self_declared")

    await save_composition(actions.pool, "roadmap", ROADMAP)
    res = await run_composition(actions.pool, "roadmap", proj)
    open_data = res["items"]["open"]
    assert "Token-Cost" not in open_data
    assert list(open_data["unsorted"]["agent:x"])[0]["summary"] == \
        "clientco2's own duty, no arc taxonomy here"


async def test_open_thread_wall_never_double_counts_a_thread_with_a_retracted_in_repo_link(
    actions: Actions,
) -> None:
    """THE IN-REPO JOIN AUDIT: `open_thread_wall`'s own main JOIN onto
    `links` (the single-project wall `_fn_wall(pool, subject, {})` renders, same surface
    orient() shows) had no `valid_until` filter, the same defect class as a prior
    double-thread specimen bug, on a DIFFERENT implementation of a near-
    identical query than get_thread_list's own (already fixed). A thread whose `in_repo`
    edge was retracted and re-created must appear on the wall exactly once."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.compositions import _fn_wall

    proj = await actions.create_or_find_object("SoftwareProject", "repo:wallrefile", "test")
    await actions.assert_property(proj, "name", "wallrefile", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    tid = await open_thread(actions, "a thread whose repo link gets refiled",
                            repo="wallrefile", source="agent:me")
    await actions.invalidate_link(tid, proj, "in_repo", "agent:me", NOW)
    await actions.create_link(tid, proj, "in_repo", "agent:me", NOW, 0.9)

    out = await _fn_wall(actions.pool, proj, {})
    assert len(out["wall"]) == 1  # exactly once, not twice
    assert out["wall"][0]["summary"] == "a thread whose repo link gets refiled"


# The end-to-end proof that a composition's own output fed chrome.py's render_composition
# with no adapter RETIRED alongside it. The shared
# {kind,items} contract now runs solely through osiris.js's table()/renderResult, exercised
# live in /ui, not this suite.


# --- the migrated DOCS: the simpler proof case, no
# Function at all, one `group by=topic` level, subject-free. ---------------------------------

async def test_docs_composition_groups_by_topic_and_excludes_untopiced(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import DOCS

    doc = await actions.create_or_find_object("Reference", "ref:some-doc", "test")
    await actions.assert_property(doc, "name", "Some Doc", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(doc, "topic", "concepts", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    stray = await actions.create_or_find_object("Reference", "ref:no-topic", "test")
    await actions.assert_property(stray, "name", "Stray Doc", "test", NOW, 0.9,
                                  evidence_class="self_declared")  # deliberately no topic

    await save_composition(actions.pool, "docs", DOCS)
    res = await run_composition(actions.pool, "docs")  # no subject needed
    assert res["kind"] == "data"
    assert res["items"]["concepts"][0]["name"] == "Some Doc"
    assert "Stray Doc" not in str(res["items"])  # untopiced -> excluded, not a catch-all


# --- desk_decisions: the live-desk composition's
# 'decisions-awaiting-a-call' leg, a Function, since fleet_messages isn't the object graph.

async def test_desk_decisions_function_finds_unresolved_decision_briefs(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await send_message(actions.pool, from_agent="agent:x", from_project="osiris",
                       to_project="operator", body="needs your call: which approach?",
                       desk_kind="decision")
    await send_message(actions.pool, from_agent="agent:x", from_project="osiris",
                       to_project="operator", body="fyi, all done here", desk_kind="fyi")

    spec = {"op": "function", "name": "desk_decisions"}
    res = await run_composition(actions.pool, await _save(actions, "decisions", spec))
    # "rows", not "data" (the function-output-re-entering-the-op-tree follow-on):
    # a list-of-dicts Function output is reclassified so group/order/take can reach it:
    # `items` itself is unchanged, `_package` passes rows/data through identically.
    assert res["kind"] == "rows"
    bodies = [d["summary"] for d in res["items"]]
    assert any("which approach" in b for b in bodies)
    assert not any("all done here" in b for b in bodies)  # fyi, not a decision, excluded


# --- LIVE_DESK end to end: the wedge that ends the
# briefs rot, "what's actionable for the operator right now," built with existing ops +
# Functions, no `group` needed. Resolved/stale fall out by construction (status=open).

async def test_live_desk_composition_end_to_end(actions: Actions) -> None:
    from src.orchestrator.capture import open_thread, resolve_thread
    from src.orchestrator.compositions import LIVE_DESK
    from src.orchestrator.deploy_guard import alarm_schema_drift
    from src.orchestrator.mailbox import send_message

    # owed_to_you: open, owner=operator
    await open_thread(actions, "operator must pick a direction", owner="operator",
                      source="agent:me")
    # NOT owed_to_you: someone else's open thread
    await open_thread(actions, "not the operator's", owner="agent:builder", source="agent:me")
    # resolved/stale: must fall out by construction (still owner=operator, but closed)
    stale = await open_thread(actions, "an old operator debt, now closed", owner="operator",
                              source="agent:me")
    await resolve_thread(actions, str(stale), because="handled", source="agent:me")
    # decisions_awaiting_a_call
    await send_message(actions.pool, from_agent="agent:x", from_project="osiris",
                       to_project="operator", body="which design should we ship?",
                       desk_kind="decision")
    # drift_alarms
    await alarm_schema_drift(actions.pool, "code expects '0036', DB is at '0034'",
                             service="osiris-worker")

    await save_composition(actions.pool, "live-desk", LIVE_DESK)
    res = await run_composition(actions.pool, "live-desk")
    assert res["kind"] == "data"
    owed = str(res["items"]["owed_to_you"])
    assert "operator must pick a direction" in owed
    assert "not the operator's" not in owed
    assert "now closed" not in owed  # resolved -- fell out by construction, no extra logic
    assert "which design should we ship" in str(res["items"]["decisions_awaiting_a_call"])
    assert "SCHEMA DRIFT" in str(res["items"]["drift_alarms"])


# --- fleet_live_agents / fleet_pulse_line / FLEET_STRIP: the /ui migration pilot:
# a Composition + two Functions, zero UI code. Both
# are Functions because liveness/seatedness are derived at read time from agent_mounts,
# never stored graph properties on Agent (see _fn_fleet_live_agents's own docstring).

async def test_fleet_live_agents_lists_only_live_seated_agents_on_one_project(
    actions: Actions,
) -> None:
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    await save_mount(p, job_dir="/jobs/aaaa0001", agent_id="agent:deadbeef",
                     project="osiris", cwd="/w/osiris", model="claude-sonnet-5",
                     session_key="sid:realconn")
    # a different project's live agent must never leak into the osiris strip
    await save_mount(p, job_dir="/jobs/bbbb0002", agent_id="agent:c0ffee01",
                     project="neo", cwd="/w/neo", model="claude-opus-5",
                     session_key="sid:otherconn")

    spec = {"op": "function", "name": "fleet_live_agents"}
    res = await run_composition(p, await _save(actions, "fleet-agents", spec))
    assert res["kind"] == "rows"          # the function-output reclassification, proven above
    agents = [r["agent"] for r in res["items"]]
    assert any("deadbeef" in a for a in agents)
    assert not any("c0ffee01" in a for a in agents)


async def test_fleet_live_agents_degrades_honestly_on_a_pool_failure() -> None:
    """A broken pool must say so, never silently render an empty table:
    degrade-honestly, renderer-independent, the same law build_inbox already follows."""
    from src.orchestrator.compositions import _fn_fleet_live_agents

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_fleet_live_agents(_BrokenPool(), None, {})  # type: ignore[arg-type]
    # {"error": ...} (kind="data"), never a fake row indistinguishable from real data
    assert out == {"error": "fleet data unavailable"}


async def test_fleet_pulse_line_returns_the_same_string_orient_shows(actions: Actions) -> None:
    from src.orchestrator.compositions import _fn_fleet_pulse_line
    from src.orchestrator.mounts import fleet_pulse

    expected = await fleet_pulse(actions.pool)
    line = await _fn_fleet_pulse_line(actions.pool, None, {})
    assert line == expected


async def test_fleet_pulse_line_degrades_to_a_distinguishable_error_on_a_pool_failure() -> None:
    """The success case is a bare string; a same-typed failure string would be identical
    by shape. The failure must be a DIFFERENT type, not just
    different wording, so a programmatic reader can tell them apart without parsing text."""
    from src.orchestrator.compositions import _fn_fleet_pulse_line

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_fleet_pulse_line(_BrokenPool(), None, {})  # type: ignore[arg-type]
    assert out == {"error": "fleet pulse unavailable"}
    assert not isinstance(out, str)


async def test_fleet_strip_composition_end_to_end(actions: Actions) -> None:
    from src.orchestrator.compositions import FLEET_STRIP
    from src.orchestrator.mounts import save_mount

    await save_mount(actions.pool, job_dir="/jobs/cccc0003", agent_id="agent:feedface",
                     project="osiris", cwd="/w/osiris", model="claude-sonnet-5",
                     session_key="sid:realconn2")

    await save_composition(actions.pool, "fleet-strip", FLEET_STRIP)
    res = await run_composition(actions.pool, "fleet-strip")
    assert res["kind"] == "data"           # a `sections` op always packages as data
    assert isinstance(res["items"]["pulse (fleet-wide)"], str)
    assert "live" in res["items"]["pulse (fleet-wide)"]
    assert "agent:feedface" in str(res["items"]["live_agents (this project only)"])


# --- fleet_live / "fleet-live": /fleet's
# full-fidelity port: additive, the route stays live beside it. UNLIKE fleet_live_agents
# (ranked, one project, live+seated only), this is the whole roster: every project, every
# soul the mount registry knows, with doors/ancestors FLATTENED to readable prose rather
# than a nested list a table cell can't render (see _fn_fleet_live's own docstring).

async def test_fleet_live_lists_the_full_cross_project_roster(actions: Actions) -> None:
    """The one property fleet_live_agents deliberately does NOT have: no project filter,
    no live/seated-only cut. A dead soul on a different project must still show up."""
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    await save_mount(p, job_dir="/jobs/aaaa0001", agent_id="agent:deadbeef",
                     project="osiris", cwd="/w/osiris", model="claude-sonnet-5",
                     session_key="sid:realconn")
    await save_mount(p, job_dir="/jobs/bbbb0002", agent_id="agent:c0ffee01",
                     project="neo", cwd="/w/neo", model="claude-opus-5",
                     session_key="sid:otherconn")
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '2 days' "
                    "WHERE agent_id='agent:c0ffee01'")  # stale, still must appear

    spec = {"op": "function", "name": "fleet_live"}
    res = await run_composition(p, await _save(actions, "fleet-live-t1", spec))
    assert res["kind"] == "data"
    projects = {r.get("project") for r in res["items"]["unreconciled"]}
    assert projects == {"osiris", "neo"}         # both projects, live AND stale, both present


async def test_fleet_live_degrades_honestly_on_a_pool_failure() -> None:
    """A broken pool must say so, never a silent empty roster (the same degrade-honestly
    law fleet_live_agents/mail_overview already follow)."""
    from src.orchestrator.compositions import _fn_fleet_live

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_fleet_live(_BrokenPool(), None, {})  # type: ignore[arg-type]
    # the WHOLE dict becomes {"error": ...}: roster/unreconciled/wake_ledger are equally
    # unavailable, never left implying only "pulse" failed
    assert out == {"error": "fleet data unavailable"}


async def test_fleet_live_flattens_doors_to_readable_prose_not_a_repr(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import _fn_fleet_live
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    o = await actions.create_or_find_object("Agent", "agent:cafe99aa", "agent:cafe99aa")
    await actions.assert_property(o, "handle", "Cafe", "agent:cafe99aa", NOW, 0.9,
                                  evidence_class="self_declared")
    await save_mount(p, job_dir="/jobs/aaaa0001", agent_id="agent:cafe99aa",
                     project="osiris", cwd="/w/osiris", model="claude-opus-4-8",
                     session_key="sid:realconn")
    await save_mount(p, job_dir="/jobs/bbbb0002", agent_id="agent:cafe99aa",
                     project="osiris", cwd="/w/osiris", model="claude-fable-5",
                     session_key="view-of:aaaa0001")

    out = await _fn_fleet_live(p, None, {})
    mine = next(r for r in out["roster"] if r["seat"] == "Cafe I")
    assert "{" not in mine["doors"] and "[" not in mine["doors"]   # no repr leaked through
    assert mine["doors"].startswith("2 doors (")
    assert "tab→aaaa0001" in mine["doors"] and "session aaaa0001" in mine["doors"]


async def test_fleet_live_flattens_ancestors_to_readable_prose_not_a_repr(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import _fn_fleet_live
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    for gen, handle_gen in (("agent:3e7a0001", 1), ("agent:3e7a0001-ii", 2),
                            ("agent:3e7a0001-iii", 3)):
        o = await actions.create_or_find_object("Agent", gen, gen)
        await actions.assert_property(o, "handle", "Metra", gen, NOW, 0.9,
                                      evidence_class="self_declared")
        await actions.assert_property(o, "seat_generation", str(handle_gen), gen, NOW, 0.9,
                                      evidence_class="self_declared")
        await save_mount(p, job_dir=f"/jobs/{gen.removeprefix('agent:')}", agent_id=gen,
                         project="metrahouse", cwd="/w/metra", model=None, session_key=None)
    # ages must be UNAMBIGUOUS, not just "old": -i strictly older than -ii, so the
    # "freshest ancestor" pick isn't a coin flip between two rows aged in one UPDATE
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '3 days' "
                    "WHERE agent_id='agent:3e7a0001'")
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '2 days' "
                    "WHERE agent_id='agent:3e7a0001-ii'")

    out = await _fn_fleet_live(p, None, {})
    mine = next(r for r in out["roster"] if r["seat"] == "Metra III")
    assert "{" not in mine["ancestors"] and "[" not in mine["ancestors"]
    assert mine["ancestors"] == "2 earlier lives, most recent Metra II 2d ago"


async def test_fleet_live_pulse_and_wake_ledger(actions: Actions) -> None:
    from src.orchestrator.compositions import _fn_fleet_live
    from src.orchestrator.mounts import save_mount

    p = actions.pool
    await save_mount(p, job_dir="/jobs/aaaa0003", agent_id="agent:feedface",
                     project="osiris", cwd="/w/osiris", model="claude-sonnet-5",
                     session_key="sid:realconn3")
    await p.execute("INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ('osiris', 'agent:x', 9, 'mint')")

    out = await _fn_fleet_live(p, None, {})
    assert "live" in out["pulse"] and "wakes" in out["pulse"]
    assert any(w["project"] == "osiris" and w["by"] == "agent:x" for w in out["wake_ledger"])


async def test_browse_composition_is_registered_and_runs_newest_first(
    actions: Actions,
) -> None:
    """BROWSE'S FIRST PROOF: the
    entity explorer's own object-set load, proven as a composition, kind="objects",
    newest-first, so it renders through Osiris.renderResult exactly like any other saved
    composition (piece 2's composer shell already runs/renders any saved spec)."""
    older = await actions.create_or_find_object("Thread", "thread:browse-comp-older", "test")
    await actions.pool.execute(
        "UPDATE objects SET created_at = now() - interval '2 hours' WHERE id=$1", older)
    newer = await actions.create_or_find_object("Thread", "thread:browse-comp-newer", "test")

    await save_composition(actions.pool, "browse", DEFAULT_COMPOSITIONS["browse"])
    res = await run_composition(actions.pool, "browse")
    assert res["kind"] == "objects"
    ids = [str(i["id"]) for i in res["items"]]
    assert str(newer) in ids and str(older) in ids
    assert ids.index(str(newer)) < ids.index(str(older))  # newest first
    assert len(res["items"]) <= 200


async def test_fleet_live_composition_is_registered_and_runs_end_to_end(
    actions: Actions,
) -> None:
    from src.orchestrator.mounts import save_mount

    await save_mount(actions.pool, job_dir="/jobs/dddd0004", agent_id="agent:0ddba11",
                     project="osiris", cwd="/w/osiris", model="claude-sonnet-5",
                     session_key="sid:realconn4")
    await save_composition(actions.pool, "fleet-live", DEFAULT_COMPOSITIONS["fleet-live"])
    res = await run_composition(actions.pool, "fleet-live")
    assert res["kind"] == "data"
    assert "agent:0ddba11" in str(res["items"]["unreconciled"])


# --- mail_overview / mail_threads / MAIL_OVERVIEW: /mail's overview half ported
# as a Function + Composition. Both
# Functions wrap chrome.py's own mail_overview/mail_threads verbatim, never re-deriving
# the soul-fold or the box-routing logic.

async def test_mail_overview_function_lists_boxes_with_traffic(actions: Actions) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview"}
    res = await run_composition(actions.pool, await _save(actions, "mail-ov", spec))
    assert res["kind"] == "rows"          # the function-output reclassification
    boxes = [r["box"] for r in res["items"]]
    assert "neo" in boxes


async def test_mail_overview_degrades_honestly_on_a_pool_failure() -> None:
    """A broken pool must say so, never a silent empty table (the same degrade-honestly
    law fleet_live_agents/fleet_pulse_line already follow)."""
    from src.orchestrator.compositions import _fn_mail_overview

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_mail_overview(_BrokenPool(), None, {})  # type: ignore[arg-type]
    assert out == {"error": "mail data unavailable"}


async def test_mail_threads_function_lists_one_boxs_threads_via_args_box(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await _seed_project(actions.pool, "other")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="hello neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="other", body="not this box")

    spec = {"op": "function", "name": "mail_threads", "args": {"box": "neo"}}
    res = await run_composition(actions.pool, await _save(actions, "mail-th", spec))
    assert res["kind"] == "rows"
    latest = [r["latest"] for r in res["items"]]
    assert any("hello neo" in v for v in latest)
    assert not any("not this box" in v for v in latest)


async def test_mail_threads_names_the_missing_box_honestly() -> None:
    from src.orchestrator.compositions import _fn_mail_threads

    rows = await _fn_mail_threads(None, None, {})  # type: ignore[arg-type]
    assert "no box given" in rows[0]["thread"]


async def test_mail_threads_degrades_honestly_on_a_pool_failure() -> None:
    from src.orchestrator.compositions import _fn_mail_threads

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_mail_threads(_BrokenPool(), None, {"box": "neo"})  # type: ignore[arg-type]
    assert out == {"error": "mail data unavailable"}


async def test_mail_composition_end_to_end(actions: Actions) -> None:
    from src.orchestrator.compositions import MAIL_OVERVIEW
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    await save_composition(actions.pool, "mail", MAIL_OVERVIEW)
    res = await run_composition(actions.pool, "mail")
    assert res["kind"] == "rows"
    assert "neo" in [r["box"] for r in res["items"]]


async def test_mail_composition_rows_carry_the_drill_in_run_action(actions: Actions) -> None:
    """Each box's own row runs mail_threads for THAT box via
    the "run:" navigation dispatch, not a fixed/shared action across every row."""
    from src.orchestrator.compositions import MAIL_OVERVIEW
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    await save_composition(actions.pool, "mail", MAIL_OVERVIEW)
    res = await run_composition(actions.pool, "mail")
    row = next(r for r in res["items"] if r["box"] == "neo")
    assert row["_action"] == {"action": "run:mail_threads", "args": {"box": "neo"}}


# --- overhead: /overhead ported as one Function, two
# data sources (TranscriptStore's harness-cost accounting, TelemetryStore's retained-events
# forensics) composed once in Python. Wraps overhead_fleet/summary verbatim.

async def test_overhead_function_shows_zero_totals_with_no_sessions_ingested(
    actions: Actions,
) -> None:
    """Nothing eaten yet is an honest empty totals dict, not an error: same 'absence, never
    a zero-row pretence' law TelemetryStore.summary's own docstring states."""
    from src.orchestrator.compositions import _fn_overhead

    data = await _fn_overhead(actions.pool, None, {})
    assert data["totals"]["sessions"] == 0
    assert data["top_sessions"] == []
    assert "nothing retained yet" in data["telemetry"]


async def test_overhead_degrades_honestly_on_a_pool_failure() -> None:
    from src.orchestrator.compositions import _fn_overhead

    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    data = await _fn_overhead(_BrokenPool(), None, {})  # type: ignore[arg-type]
    assert data == {"error": "overhead data unavailable"}


async def test_overhead_telemetry_partial_failure_carries_the_reserved_unavailable_marker(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial-failure case: totals/top_sessions succeed, only
    telemetry's own read breaks: a PARTIAL failure, distinguished from the outer
    connection-failure test above by its `_unavailable` shape, never the fleet-wide
    `{"error": ...}` refusal idiom (real data sits right beside it in the same result)."""
    import src.orchestrator.compositions as compositions_mod
    from src.ingest.telemetry import TelemetryStore

    async def boom(self: TelemetryStore) -> None:
        raise RuntimeError("telemetry store exploded")

    monkeypatch.setattr(TelemetryStore, "summary", boom)

    data = await compositions_mod._fn_overhead(actions.pool, None, {})
    assert data["totals"]["sessions"] == 0          # real data, unaffected by the break
    assert data["telemetry"] == compositions_mod._unavailable(
        "retained-telemetry data unavailable")


async def test_overhead_composition_end_to_end(actions: Actions) -> None:
    await save_composition(actions.pool, "overhead", {"op": "function", "name": "overhead"})
    res = await run_composition(actions.pool, "overhead")
    assert res["kind"] == "data"          # a dict, not a list, no rows reclassification
    assert res["items"]["totals"]["sessions"] == 0


# --- _fn_practices: `id` (bypasses ranking), `recent` (last-touched first) --------------
# The default confirmed-first ranking
# systematically hides exactly the practices most in need of a second look.

async def test_practices_id_bypasses_the_ranked_window(
    actions: Actions,
) -> None:
    """The shape amend_practice's own receipt uses: a single practice by id, found
    regardless of its confirmed rank (a just-
    amended practice is the least-confirmed shape by construction, so it sorted
    outside the default limit=50 window on the very next read)."""
    from src.orchestrator.capture import record_practice

    # buried past the default limit=50 window by a pile of well-confirmed practices
    for i in range(60):
        p = await record_practice(actions, f"a well-confirmed baseline practice #{i}")
        witness = await actions.create_or_find_object(
            "Thread", f"thread:practices-id-baseline-{i}", "test")
        await actions.create_link(p, witness, "witnesses", "test", NOW, 0.9)
    low_rank = await record_practice(
        actions, "a freshly-minted practice nobody has confirmed yet", surface="deploy")

    default_window = await _fn_practices(actions.pool, None, {})
    assert str(low_rank) not in {r["id"] for r in default_window}, (
        "sanity check: the default ranked window really does bury the unconfirmed row")

    rows = await _fn_practices(actions.pool, None, {"id": str(low_rank)})
    assert len(rows) == 1
    assert rows[0]["id"] == str(low_rank)


async def test_practices_id_matching_nothing_returns_an_empty_list(actions: Actions) -> None:
    import uuid as uuid_mod

    rows = await _fn_practices(actions.pool, None, {"id": str(uuid_mod.uuid4())})
    assert rows == []


async def test_practices_recent_orders_by_last_touch_not_confirmed(
    actions: Actions,
) -> None:
    """A heavily-witnessed old practice must NOT out-rank a just-amended one under
    `recent=True`: the exact reversal the default confirmed-first ranking can't give."""
    from src.orchestrator.capture import amend_practice, record_practice

    old_well_confirmed = await record_practice(
        actions, "an old, well-established practice everyone already knows")
    t = await actions.create_or_find_object("Thread", "thread:practices-recent-witness", "test")
    await actions.create_link(old_well_confirmed, t, "witnesses", "test", NOW, 0.9)

    fresh = await record_practice(actions, "a brand new practice, zero confirmations")
    await amend_practice(actions, str(fresh), "narrowed moments after minting", source="test")

    default_order = await _fn_practices(actions.pool, None, {})
    default_ids = [r["id"] for r in default_order]
    assert default_ids.index(str(old_well_confirmed)) < default_ids.index(str(fresh)), (
        "sanity check: the default ranking really does put the confirmed one first")

    recent_order = await _fn_practices(actions.pool, None, {"recent": True})
    recent_ids = [r["id"] for r in recent_order]
    assert recent_ids.index(str(fresh)) < recent_ids.index(str(old_well_confirmed)), (
        "recent=True must surface the just-amended practice first"
    )
    fresh_row = next(r for r in recent_order if r["id"] == str(fresh))
    assert fresh_row["last_touch"] is not None


async def test_amend_practice_mcp_receipt_carries_the_amended_row(actions: Actions) -> None:
    """`practice(action='amend')`'s own receipt is never
    invisible on itself: it carries the row `practices()` would render, fetched via
    `id=` so it lands regardless of confirmed rank."""
    from src import mcp_server as srv
    from src.orchestrator.capture import record_practice

    p = await record_practice(actions, "always run the full suite before a hub-module commit")

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv._practice_impl(
            "amend", ref=str(p), amendment="confirmed live, gate_hook's own fan-out cap")
    finally:
        srv._pool = saved_pool

    assert out["status"] == "amended"
    assert "practice" in out
    assert out["practice"]["id"] == str(p)
    assert out["practice"]["amendments"] == [
        "confirmed live, gate_hook's own fan-out cap"]


# --- desk_overview / desk_project: /desk's READ side
# only. The four action verbs (done/not mine/later/settle) are a further gap, tracked
# separately, not built here, see _fn_desk_overview's own docstring.

async def test_desk_overview_lists_projects_with_asks(actions: Actions) -> None:
    from src.orchestrator.mailbox import send_message

    await send_message(actions.pool, from_agent="agent:a", from_project="neo",
                       to_project="operator", body="pick a signing strategy",
                       desk_kind="decision")

    data = await _fn_desk_overview(actions.pool, None, {})
    assert data["owed"] >= 0
    projects = {p["project"]: p for p in data["by_project"]}
    assert "neo" in projects
    assert projects["neo"]["asks"] == 1


async def test_desk_overview_degrades_honestly_on_a_pool_failure() -> None:
    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    data = await _fn_desk_overview(_BrokenPool(), None, {})  # type: ignore[arg-type]
    assert data == {"error": "desk data unavailable"}


async def test_desk_project_function_lists_one_projects_asks_via_args_project(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await send_message(actions.pool, from_agent="agent:a", from_project="neo",
                       to_project="operator", body="pick a signing strategy",
                       desk_kind="decision")
    await send_message(actions.pool, from_agent="agent:a", from_project="other",
                       to_project="operator", body="not this project", desk_kind="decision")

    rows = await _fn_desk_project(actions.pool, None, {"project": "neo"})
    debts = [r["debt"] for r in rows]
    assert any("pick a signing strategy" in d for d in debts)
    assert not any("not this project" in d for d in debts)


async def test_desk_project_ask_row_carries_the_settle_action(actions: Actions) -> None:
    """Measured against chrome.py's own render_desk_project:
    an ASK row (a brief message) gets ONE action, settle: the same /act verb chrome's own
    /desk/settle route wraps (ack_messages), same single-id shape _settle([m["id"]]) sends."""
    from src.orchestrator.mailbox import send_message

    sent = await send_message(actions.pool, from_agent="agent:a", from_project="neo",
                              to_project="operator", body="pick a signing strategy",
                              desk_kind="decision")

    rows = await _fn_desk_project(actions.pool, None, {"project": "neo"})
    row = next(r for r in rows if r["kind"] == "ask")
    assert row["_action"] == {"action": "settle", "args": {"ids": [sent["id"]]}}


async def test_desk_project_debt_row_carries_the_three_triage_actions(
    actions: Actions,
) -> None:
    """A DEBT row (an open Thread owned by 'operator') gets THREE actions, done/not mine/
    later, matching chrome.py's own _verbs() exactly: resolve_thread/assign_thread/
    defer_thread through the SAME /act registry chrome's /threads/triage route wraps."""
    from src.orchestrator.capture import open_thread

    tid = await open_thread(actions, "refill the gemini key for #37", kind="obligation",
                            owner="operator", repo="neo", source="agent:a")
    short = str(tid)[:8]  # _operator_queue's own "id" is truncated, same as chrome.py's tid

    rows = await _fn_desk_project(actions.pool, None, {"project": "neo"})
    row = next(r for r in rows if r["kind"] == "obligation")
    assert row["id"] == short
    assert row["_actions"] == [
        {"label": "done", "action": "resolve_thread",
         "args": {"ref": short, "because": "operator: done"}},
        {"label": "not mine", "action": "assign_thread",
         "args": {"ref": short, "owner": "neo",
                  "because": "operator: not mine, neo owns this"}},
        {"label": "later", "action": "defer_thread",
         "args": {"ref": short, "days": 30, "because": "operator: not now"}},
    ]


async def test_echoes_row_carries_the_three_triage_actions(actions: Actions) -> None:
    """Replacing index.html's own bespoke checkbox+bulk-triage bar (renderWallView's
    third branch) with the same row_actions mechanism task #91 armed for desk's debt rows.
    An untouched miner echo gets THREE per-row actions matching the Function's own `verbs`
    field, which documented this exact interaction model ("triage with testimony, never bulk
    writes") before the UI ever caught up to it: resolve/adopt/question, through the same
    /act registry chrome's old triage route wrapped."""
    proj = await actions.create_or_find_object("SoftwareProject", "repo:echotest", "test")
    await actions.assert_property(proj, "name", "echotest", "test", NOW, 0.9,
                                  evidence_class="self_declared")
    echo = await actions.create_or_find_object("Thread", "thread:echo-actions", "session-miner")
    for n, v in (("summary", "an untouched miner guess"), ("status", "open"),
                 ("kind", "obligation")):
        await actions.assert_property(echo, n, v, "session-miner", NOW, 0.4,
                                      evidence_class="derived")
    await actions.create_link(echo, proj, "in_repo", "session-miner", NOW, 0.4,
                              evidence_class="derived")
    short = str(echo)[:8]  # same 8-char truncation _fn_echoes has always used

    result = await _fn_echoes(actions.pool, None, {})
    row = next(r for r in result["echoes"] if r["id"] == short)
    assert row["_actions"] == [
        {"label": "resolve", "action": "resolve_thread",
         "args": {"ref": short, "because": "operator: resolved from the echo pile"}},
        {"label": "adopt", "action": "reclassify_thread",
         "args": {"ref": short, "kind": "obligation"}},
        {"label": "question", "action": "reclassify_thread",
         "args": {"ref": short, "kind": "question"}},
    ]


async def test_desk_project_names_the_missing_project_honestly() -> None:
    rows = await _fn_desk_project(None, None, {})  # type: ignore[arg-type]
    assert "no project given" in rows[0]["debt"]


async def test_desk_project_degrades_honestly_on_a_pool_failure() -> None:
    class _BrokenPool:
        def __getattr__(self, name: str) -> object:
            async def _raise(*args: object, **kwargs: object) -> None:
                raise ConnectionError("pool gone")
            return _raise

    out = await _fn_desk_project(_BrokenPool(), None, {"project": "neo"})  # type: ignore[arg-type]
    assert out == {"error": "desk data unavailable"}


async def test_desk_composition_end_to_end(actions: Actions) -> None:
    from src.orchestrator.mailbox import send_message

    await send_message(actions.pool, from_agent="agent:a", from_project="neo",
                       to_project="operator", body="pick a signing strategy",
                       desk_kind="decision")

    await save_composition(actions.pool, "desk", {"op": "function", "name": "desk_overview"})
    res = await run_composition(actions.pool, "desk")
    assert res["kind"] == "data"
    assert "neo" in [p["project"] for p in res["items"]["by_project"]]


# --- row_action on a `function` node: SERVER HALF
# ONLY. A Function's row is already its own facts, so args resolve via row.get(property)
# directly, no `_props`/`_col_value` indirection the way `_table`'s object-backed version
# needs. Not wired into any real composition's own saved spec yet, the client half
# (table() recognizing `_action` as a control, a "run:" dispatch) isn't built. UPDATE:
# the singular client now IS built and browser-verified, see the row_actions
# (plural) block below for what's still not.

async def test_function_row_action_resolves_args_from_the_rows_own_keys(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview",
            "row_action": {"action": "run:mail_threads", "args": {"box": {"property": "box"}}}}
    res = await run_composition(actions.pool, await _save(actions, "mail-drill", spec))
    assert res["kind"] == "rows"
    row = next(r for r in res["items"] if r["box"] == "neo")
    assert row["_action"] == {"action": "run:mail_threads", "args": {"box": "neo"}}


async def test_function_row_action_is_absent_without_a_declared_row_action(
    actions: Actions,
) -> None:
    """No row_action on the node -> no `_action` key at all (never a default, never
    inferred): the same opt-in discipline `table`'s own row_action already follows."""
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview"}
    res = await run_composition(actions.pool, await _save(actions, "mail-no-drill", spec))
    assert all("_action" not in r for r in res["items"])


async def test_function_row_action_does_not_apply_to_dict_shaped_output(
    actions: Actions,
) -> None:
    """A dict-shaped Function (kind stays "data") has no rows to attach a
    per-row control to: row_action is silently a no-op there, never an error."""
    spec = {"op": "function", "name": "fleet_pulse_line",
            "row_action": {"action": "run:whatever", "args": {}}}
    res = await run_composition(actions.pool, await _save(actions, "pulse-drill", spec))
    assert res["kind"] == "data"
    assert isinstance(res["items"], str)


# --- row_actions (plural) on a `function` node: SERVER GRAMMAR ONLY.
# A row that affords more than one verb (chrome.py's /desk: done/not
# mine/later, three DIFFERENT actions on one debt row) needs more than row_action's single
# {action, args}. `row_actions` is a list of {label, action, args}; each row gets
# `_actions: [...]`. Its own arg templates add `{"literal": v}` alongside `{"property": p}`
# (via `_row_action_arg`), refusing loudly on either malformed shape rather than picking a
# silent winner. NOT wired into any saved composition's own spec, the client has no case
# for `_actions` (plural) yet, same "don't arm a control with no client" discipline
# row_action's own build already followed for the singular form.

async def test_function_row_actions_produces_a_labeled_action_list_per_row(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview",
            "row_actions": [
                {"label": "done", "action": "resolve_thread",
                 "args": {"ref": {"property": "box"}, "because": {"literal": "operator: done"}}},
                {"label": "later", "action": "defer_thread",
                 "args": {"ref": {"property": "box"}, "days": {"literal": 30}}},
            ]}
    res = await run_composition(actions.pool, await _save(actions, "mail-triage", spec))
    row = next(r for r in res["items"] if r["box"] == "neo")
    assert row["_actions"] == [
        {"label": "done", "action": "resolve_thread",
         "args": {"ref": "neo", "because": "operator: done"}},
        {"label": "later", "action": "defer_thread", "args": {"ref": "neo", "days": 30}},
    ]


async def test_function_row_actions_label_falls_back_to_the_action_name(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview",
            "row_actions": [{"action": "resolve_thread", "args": {}}]}
    res = await run_composition(actions.pool, await _save(actions, "mail-nolabel", spec))
    row = next(r for r in res["items"] if r["box"] == "neo")
    assert row["_actions"][0]["label"] == "resolve_thread"


async def test_function_row_actions_is_absent_without_a_declared_row_actions(
    actions: Actions,
) -> None:
    from src.orchestrator.mailbox import send_message

    await _seed_project(actions.pool, "neo")
    await send_message(actions.pool, from_agent="agent:a", from_project="osiris",
                       to_project="neo", body="a project lane message")

    spec = {"op": "function", "name": "mail_overview"}
    res = await run_composition(actions.pool, await _save(actions, "mail-no-triage", spec))
    assert all("_actions" not in r for r in res["items"])


async def test_row_action_arg_resolves_a_literal_constant() -> None:
    from src.orchestrator.compositions import _row_action_arg

    assert _row_action_arg({"box": "neo"}, {"literal": "operator: done"}) == "operator: done"
    assert _row_action_arg({"box": "neo"}, {"literal": 30}) == 30


async def test_row_action_arg_resolves_a_property_lookup_including_list_values() -> None:
    from src.orchestrator.compositions import _row_action_arg

    row = {"box": "neo", "thread_folded_ids": [1, 2, 3]}
    assert _row_action_arg(row, {"property": "box"}) == "neo"
    # a list-valued property passes through unchanged, no separate bulk-arg primitive
    assert _row_action_arg(row, {"property": "thread_folded_ids"}) == [1, 2, 3]


async def test_row_action_arg_refuses_when_both_literal_and_property_are_given() -> None:
    from src.orchestrator.compositions import _row_action_arg

    with pytest.raises(ValueError, match="BOTH literal and property"):
        _row_action_arg({"box": "neo"}, {"literal": "x", "property": "box"})


async def test_row_action_arg_refuses_on_an_unknown_spec_key() -> None:
    from src.orchestrator.compositions import _row_action_arg

    with pytest.raises(ValueError, match="unknown key"):
        _row_action_arg({"box": "neo"}, {"value": "box"})


async def test_row_action_arg_refuses_on_an_empty_spec() -> None:
    from src.orchestrator.compositions import _row_action_arg

    with pytest.raises(ValueError, match="needs literal or property"):
        _row_action_arg({"box": "neo"}, {})


async def test_desk_project_composition_run_is_armed_end_to_end(actions: Actions) -> None:
    """THE GUARD, FLIPPED: the client now has a case for
    `_actions`; the risk this test originally caught (a control declared with no way to
    render it) no longer exists, so a negative "nothing is armed" assertion would just rot
    into dead friction. Replaced with a POSITIVE guard: run desk_project through the actual
    composer engine (run_spec, not a raw _fn_desk_project call) with real seeded debt+ask
    data, and assert the returned rows carry properly-shaped `_actions`/`_action`, the same
    round trip a real /ui click depends on, so this keeps guarding the thing that matters
    (the ARMED composition actually renders its buttons) instead of guarding its absence."""
    from src.orchestrator.capture import open_thread
    from src.orchestrator.mailbox import send_message

    tid = await open_thread(actions, "refill the gemini key for #37", kind="obligation",
                            owner="operator", repo="neo", source="agent:a")
    sent = await send_message(actions.pool, from_agent="agent:a", from_project="neo",
                              to_project="operator", body="pick a signing strategy",
                              desk_kind="decision")

    res = await run_spec(actions.pool,
                         {"op": "function", "name": "desk_project", "args": {"project": "neo"}})
    assert res["kind"] == "rows"
    debt = next(r for r in res["items"] if r["kind"] == "obligation")
    assert debt["_actions"][0] == {"label": "done", "action": "resolve_thread",
                                   "args": {"ref": str(tid)[:8], "because": "operator: done"}}
    assert len(debt["_actions"]) == 3
    ask = next(r for r in res["items"] if r["kind"] == "ask")
    assert ask["_action"] == {"action": "settle", "args": {"ids": [sent["id"]]}}


async def test_no_default_composition_arms_row_actions_declaratively() -> None:
    """The NODE-LEVEL `row_actions` grammar (as opposed to a Function embedding `_actions`
    directly, see desk_project's own docstring for why it took that path instead) still has
    no real caller: nothing DECLARES `row_actions` on a saved composition's spec yet. Kept as
    a narrower, still-true guard: not "nothing is armed" (desk_project is, now), but "this
    ONE mechanism specifically isn't exercised by a saved spec yet," so arming it that way
    later doesn't silently skip verification."""

    def _has_row_actions(node: Any) -> bool:
        if isinstance(node, dict):
            if "row_actions" in node:
                return True
            return any(_has_row_actions(v) for v in node.values())
        if isinstance(node, list):
            return any(_has_row_actions(v) for v in node)
        return False

    armed = [name for name, spec in DEFAULT_COMPOSITIONS.items() if _has_row_actions(spec)]
    assert armed == []


# --- triage-as-a-primitive (task #98) ---------------------------------------------------

async def test_triage_census_reports_n_orphans_thin_median_and_max_per_type_status(
    actions: Actions,
) -> None:
    orphan = await actions.create_or_find_object("Organization", "org:orphan", "test")
    thin1 = await actions.create_or_find_object("Organization", "org:thin1", "test")
    thin2 = await actions.create_or_find_object("Organization", "org:thin2", "test")
    p1 = await actions.create_or_find_object("Person", "person:1", "test")
    p2 = await actions.create_or_find_object("Person", "person:2", "test")
    p3 = await actions.create_or_find_object("Person", "person:3", "test")
    await actions.create_link(thin1, p1, "owns", "test", NOW, 0.9)
    await actions.create_link(thin2, p2, "owns", "test", NOW, 0.9)
    await actions.create_link(thin2, p3, "owns", "test", NOW, 0.9)
    del orphan  # exists only to be counted, never linked

    rows = await _fn_triage(actions.pool, None, {"mode": "census"})
    row = next(r for r in rows if r["type"] == "Organization" and r["status"] == "active")
    assert row["n"] == 3
    assert row["orphans"] == 1
    assert row["thin"] == 2
    assert row["median_links"] == 1.0
    assert row["max_links"] == 2
    # objects.created_at is DB-generated at insert (DEFAULT now()), not the fixture's own
    # NOW constant, which only stamps assertions/links, so "born" is checked for shape,
    # not an exact value the test can control.
    assert datetime.fromisoformat(row["born"]).year >= 2026


async def test_triage_buckets_flags_orphan_and_hub(actions: Actions) -> None:
    orphan = await actions.create_or_find_object("Organization", "org:orphan", "test")
    hub = await actions.create_or_find_object("Organization", "org:hub", "test")
    del orphan
    for i in range(15):
        p = await actions.create_or_find_object("Person", f"person:hub{i}", "test")
        await actions.create_link(hub, p, "owns", "test", NOW, 0.9)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["org:orphan"] == "orphan"
    assert by_canon["org:hub"] == "hub"


async def test_triage_buckets_flags_thin_and_normal(actions: Actions) -> None:
    thin = await actions.create_or_find_object("Organization", "org:thin", "test")
    normal = await actions.create_or_find_object("Organization", "org:normal", "test")
    people = [await actions.create_or_find_object("Person", f"person:{i}", "test")
              for i in range(5)]
    await actions.create_link(thin, people[0], "owns", "test", NOW, 0.9)
    for p in people[1:]:
        await actions.create_link(normal, p, "owns", "test", NOW, 0.9)  # 4 links: not thin

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["org:thin"] == "thin"
    assert by_canon["org:normal"] == "normal"


async def test_triage_buckets_flags_stale_when_linked_but_long_untouched(
    actions: Actions,
) -> None:
    stale = await actions.create_or_find_object("Organization", "org:stale", "test")
    p = await actions.create_or_find_object("Person", "person:stale-link", "test")
    await actions.create_link(stale, p, "owns", "test", NOW, 0.9)
    # last_touch is GREATEST of THREE created_at-shaped columns (the object's own, the
    # link's own): both DB-generated at insert (always "now"), so an object can never
    # read as stale on its own creation/link timestamps. Backdating both directly is the
    # only way to manufacture a genuinely old, genuinely untouched-since object here.
    await actions.pool.execute("UPDATE objects SET created_at=$1 WHERE id=$2", NOW, stale)
    await actions.pool.execute(
        "UPDATE links SET created_at=$1, first_seen=$1, last_seen=$1 "
        "WHERE from_id=$2 OR to_id=$2", NOW, stale)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 1})
    row = next(r for r in rows if r["canonical"] == "org:stale")
    assert row["bucket"] == "stale"


async def test_triage_buckets_flags_duplicate_suspect_on_basename_collision(
    actions: Actions,
) -> None:
    a = await actions.create_or_find_object("Organization", "repo:conker", "test")
    b = await actions.create_or_find_object("Organization", "file:/x/conker", "test")
    c = await actions.create_or_find_object("Organization", "repo:unique-thing", "test")
    del a, b, c

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["repo:conker"] == "duplicate_suspect"
    assert by_canon["file:/x/conker"] == "duplicate_suspect"
    assert by_canon["repo:unique-thing"] == "orphan"  # distinct basename, zero links


async def test_triage_buckets_flags_contradicted_when_two_sources_disagree(
    actions: Actions,
) -> None:
    """Two DIFFERENT
    sources asserting DIFFERENT values on the same property, neither superseding the
    other: current_assertions already holds this as live disagreement; this proves the
    bucket NAMES it, and names WHICH property, without touching the underlying data."""
    obj = await actions.create_or_find_object("Organization", "org:contra", "test")
    await actions.assert_property(obj, "status", "active", "agent:alice", NOW, 0.9)
    await actions.assert_property(obj, "status", "dissolved", "agent:bob", NOW, 0.9)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    row = next(r for r in rows if r["canonical"] == "org:contra")
    assert row["bucket"] == "contradicted"
    assert row["contradicted_on"] == ["status"]


async def test_triage_buckets_does_not_flag_agreeing_sources_as_contradicted(
    actions: Actions,
) -> None:
    """SAME tag, SAME data: two sources corroborating one fact must never render as a
    conflict (a categorical distinction, not a similarity threshold)."""
    obj = await actions.create_or_find_object("Organization", "org:agree", "test")
    await actions.assert_property(obj, "status", "active", "agent:alice", NOW, 0.9)
    await actions.assert_property(obj, "status", "active", "agent:bob", NOW, 0.9)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    row = next(r for r in rows if r["canonical"] == "org:agree")
    assert row["bucket"] != "contradicted"
    assert "contradicted_on" not in row


async def test_triage_buckets_contradicted_outranks_duplicate_suspect(
    actions: Actions,
) -> None:
    """MARK, DO NOT RESOLVE: but among the marks, priority still has to pick ONE bucket
    per object: a confirmed live disagreement outranks a structural naming suspicion."""
    a = await actions.create_or_find_object("Organization", "repo:bothflags", "test")
    b = await actions.create_or_find_object("Organization", "file:/x/bothflags", "test")
    del b
    await actions.assert_property(a, "status", "active", "agent:alice", NOW, 0.9)
    await actions.assert_property(a, "status", "dissolved", "agent:bob", NOW, 0.9)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    row = next(r for r in rows if r["canonical"] == "repo:bothflags")
    assert row["bucket"] == "contradicted"


async def test_triage_buckets_flags_bulk_import_cohort(actions: Actions) -> None:
    ids = []
    for i in range(3):
        oid = await actions.create_or_find_object("Organization", f"org:bulk{i}", "test")
        p = await actions.create_or_find_object("Person", f"person:bulk-link{i}", "test")
        await actions.create_link(oid, p, "owns", "test", NOW, 0.9)
        ids.append(oid)
    # pin all three to the SAME calendar second: a real bulk import's actual signature,
    # not left to luck that the test happens to execute fast enough to land in one second.
    for oid in ids:
        await actions.pool.execute("UPDATE objects SET created_at=$1 WHERE id=$2", NOW, oid)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["org:bulk0"] == "bulk_import"
    assert by_canon["org:bulk1"] == "bulk_import"
    assert by_canon["org:bulk2"] == "bulk_import"


async def test_triage_buckets_does_not_flag_a_pair_below_the_default_cohort_min(
    actions: Actions,
) -> None:
    ids = []
    for i in range(2):
        oid = await actions.create_or_find_object("Organization", f"org:pair{i}", "test")
        p = await actions.create_or_find_object("Person", f"person:pair-link{i}", "test")
        await actions.create_link(oid, p, "owns", "test", NOW, 0.9)
        ids.append(oid)
    for oid in ids:
        await actions.pool.execute("UPDATE objects SET created_at=$1 WHERE id=$2", NOW, oid)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["org:pair0"] == "thin"  # cohort_min defaults to 3, a pair isn't enough
    assert by_canon["org:pair1"] == "thin"


async def test_triage_buckets_cohort_min_arg_lowers_the_bulk_import_threshold(
    actions: Actions,
) -> None:
    ids = []
    for i in range(2):
        oid = await actions.create_or_find_object("Organization", f"org:pair{i}", "test")
        p = await actions.create_or_find_object("Person", f"person:pair-link{i}", "test")
        await actions.create_link(oid, p, "owns", "test", NOW, 0.9)
        ids.append(oid)
    for oid in ids:
        await actions.pool.execute("UPDATE objects SET created_at=$1 WHERE id=$2", NOW, oid)

    rows = await _fn_triage(actions.pool, None,
                            {"mode": "buckets", "object_type": "Organization",
                             "stale_days": 999_999, "cohort_min": 2})
    by_canon = {r["canonical"]: r["bucket"] for r in rows}
    assert by_canon["org:pair0"] == "bulk_import"
    assert by_canon["org:pair1"] == "bulk_import"


async def test_triage_buckets_flags_undescribed_type(actions: Actions) -> None:
    """Task #97 workstream 2's gap surface: a bare accretion stub (no description) must
    bucket 'undescribed', not the generic 'orphan' every Type would trivially get."""
    await ensure_type(actions, name="GapUndescribed", kind="object", actor="test")

    rows = await _fn_triage(actions.pool, None, {"mode": "buckets", "object_type": "Type"})
    row = next(r for r in rows if r["canonical"] == "type:object:GapUndescribed")
    assert row["bucket"] == "undescribed"
    assert row["kind"] == "object"


async def test_triage_buckets_flags_no_label_rule_for_described_object_type(
    actions: Actions,
) -> None:
    """A described object-kind type with no label_field is a narrower, later-stage gap
    than 'undescribed': must not be conflated with it."""
    await ensure_type(actions, name="GapNoLabel", kind="object", actor="test",
                      description="has a description but no label_field")

    rows = await _fn_triage(actions.pool, None, {"mode": "buckets", "object_type": "Type"})
    row = next(r for r in rows if r["canonical"] == "type:object:GapNoLabel")
    assert row["bucket"] == "no_label_rule"


async def test_triage_buckets_type_normal_when_described_and_labeled(
    actions: Actions,
) -> None:
    await ensure_type(actions, name="GapComplete", kind="object", actor="test",
                      description="fully described", label_field="handle")

    rows = await _fn_triage(actions.pool, None, {"mode": "buckets", "object_type": "Type"})
    row = next(r for r in rows if r["canonical"] == "type:object:GapComplete")
    assert row["bucket"] == "normal"


async def test_triage_buckets_link_kind_type_never_flagged_no_label_rule(
    actions: Actions,
) -> None:
    """label_field is an OBJECT-kind concept (a data field an object shows as its label):
    a link type has no field of its own to label, so a described link type with no
    label_field is 'normal', never 'no_label_rule'."""
    await ensure_type(actions, name="gap_link_rel", kind="link", actor="test",
                      description="a described link type, no label_field ever expected")

    rows = await _fn_triage(actions.pool, None, {"mode": "buckets", "object_type": "Type"})
    row = next(r for r in rows if r["canonical"] == "type:link:gap_link_rel")
    assert row["bucket"] == "normal"
    assert row["kind"] == "link"


async def test_triage_buckets_flags_type_metadata_contradiction(actions: Actions) -> None:
    """Deliberately scoped out at build time originally: the generic
    path's own `contradicted` bucket (GROUP BY (object_id, name) HAVING count(DISTINCT
    value) > 1) is a SEPARATE branch from Type's own gap surface, so two sources'
    differing `description` on the same Type never surfaced here before. The reader
    just silently saw whichever won by confidence/recency, the exact "storage layer
    holds it correctly, nothing NAMED it" gap this test closes for every other type.

    RETIRES ITS OWN SPECIMEN AFTER ASSERTING (unlike ordinary Organization-type
    contradiction tests elsewhere in this file): Type rows are DELIBERATELY SPARED from
    the per-test reset (conftest.py's own catalog-survives-the-reset design, `actions`
    fixture) so the seeded ontology persists across the whole suite. A genuine,
    unhealed multi-source contradiction left on an ACTIVE Type row would otherwise leak
    into every later test in the same worker that scans `_fn_lint`'s own generic
    contradiction check (which is also `o.status='active'`-scoped), a real cross-test
    pollution this test caught live before landing."""
    await ensure_type(actions, name="GapContradicted", kind="object", actor="source-a",
                      description="described one way", label_field="handle")
    await ensure_type(actions, name="GapContradicted", kind="object", actor="source-b",
                      description="described a DIFFERENT way")
    try:
        rows = await _fn_triage(actions.pool, None,
                                {"mode": "buckets", "object_type": "Type"})
        row = next(r for r in rows if r["canonical"] == "type:object:GapContradicted")
        assert row["bucket"] == "contradicted"
        assert row["contradicted_on"] == ["description"]
    finally:
        await actions.pool.execute(
            "UPDATE objects SET status='retired' WHERE canonical='type:object:GapContradicted'")


async def test_triage_buckets_type_contradiction_outranks_no_label_rule(
    actions: Actions,
) -> None:
    """A Type in live disagreement about its own description never quietly falls back
    to 'no_label_rule' just because label_field also happens to be genuinely missing:
    contradicted ranks first, same priority tier the generic path's own `contradicted`
    bucket sits at. Retires its own specimen after asserting, see the sibling test
    above for why (Type rows are never reset between tests)."""
    await ensure_type(actions, name="GapPriority", kind="object", actor="source-a",
                      description="one telling")
    await ensure_type(actions, name="GapPriority", kind="object", actor="source-b",
                      description="a different telling")  # label_field left unset by both
    try:
        rows = await _fn_triage(actions.pool, None,
                                {"mode": "buckets", "object_type": "Type"})
        row = next(r for r in rows if r["canonical"] == "type:object:GapPriority")
        assert row["bucket"] == "contradicted"
        assert row["contradicted_on"] == ["description"]
    finally:
        await actions.pool.execute(
            "UPDATE objects SET status='retired' WHERE canonical='type:object:GapPriority'")


async def test_triage_buckets_names_valid_types_when_object_type_missing_or_unknown(
    actions: Actions,
) -> None:
    await actions.create_or_find_object("Organization", "org:exists", "test")

    missing = await _fn_triage(actions.pool, None, {"mode": "buckets"})
    assert "requires args.object_type" in missing[0]["note"]
    assert "Organization" in missing[0]["valid_types"]

    unknown = await _fn_triage(actions.pool, None,
                               {"mode": "buckets", "object_type": "NotARealType"})
    assert "no objects of type" in unknown[0]["note"]


async def test_triage_unknown_mode_names_the_valid_choices(actions: Actions) -> None:
    rows = await _fn_triage(actions.pool, None, {"mode": "bogus"})
    assert "unknown mode" in rows[0]["note"]


async def test_type_census_composition_end_to_end(actions: Actions) -> None:
    await actions.create_or_find_object("SoftwareProject", "repo:census-e2e", "test")

    await save_composition(actions.pool, "type-census", DEFAULT_COMPOSITIONS["type-census"])
    res = await run_composition(actions.pool, "type-census")
    assert res["kind"] == "rows"
    row = next(r for r in res["items"]
              if r["type"] == "SoftwareProject" and r["status"] == "active")
    assert row["n"] == 1
    assert row["orphans"] == 1


# --- closure_health: the four numbers as a standing surface -------

async def test_closure_health_classifies_five_mutually_exclusive_buckets(
    actions: Actions,
) -> None:
    closed = await actions.create_or_find_object("Thread", "thread:closed", "test")
    await actions.assert_property(closed, "status", "resolved", "test", NOW, 0.9)
    d = await actions.create_or_find_object("Decision", "decision:witness", "test")
    await actions.create_link(closed, d, "resolved_by", "test", NOW, 0.9)

    edgeless = await actions.create_or_find_object("Thread", "thread:edgeless", "test")
    await actions.assert_property(edgeless, "status", "resolved", "test", NOW, 0.9)

    disagree = await actions.create_or_find_object("Thread", "thread:disagree", "test")
    await actions.assert_property(disagree, "status", "open", "test", NOW, 0.9)
    d2 = await actions.create_or_find_object("Decision", "decision:witness2", "test")
    await actions.create_link(disagree, d2, "resolved_by", "test", NOW, 0.9)

    open_thread = await actions.create_or_find_object("Thread", "thread:open", "test")
    await actions.assert_property(open_thread, "status", "open", "test", NOW, 0.9)

    retracted = await actions.create_or_find_object("Thread", "thread:retracted", "test")
    await actions.assert_property(retracted, "status", "retracted", "test", NOW, 0.9)

    no_status = await actions.create_or_find_object("Thread", "thread:no-status", "test")
    del no_status  # exists only to be counted, no status assertion at all

    out = await _fn_closure_health(actions.pool, None, {})
    assert out["total"] == 6
    assert out["closed_by_topology"]["total"] == 1
    assert out["closed_by_topology"]["strong"] == 1   # a resolved_by edge, not closed_by
    assert out["closed_by_topology"]["weak"] == 0
    assert out["resolved_edgeless"]["total"] == 1
    assert out["disagree"] == [str(disagree)[:8]]
    assert out["open_both"] == 1
    assert out["retracted_or_no_status"] == 2


async def test_closure_health_closed_by_topology_splits_strong_vs_weak(
    actions: Actions,
) -> None:
    """A `closed_by` fallback edge is
    still a real, findable closure (`closed_by_topology`), but it names WHO closed the
    thread, not WHAT closed it: `weak`, distinct from a `resolved_by`/`answers` edge that
    points at a specific commit or decision (`strong`)."""
    strong = await actions.create_or_find_object("Thread", "thread:strong-close", "test")
    await actions.assert_property(strong, "status", "resolved", "test", NOW, 0.9)
    d = await actions.create_or_find_object("Decision", "decision:strong-witness", "test")
    await actions.create_link(strong, d, "resolved_by", "test", NOW, 0.9)

    weak = await actions.create_or_find_object("Thread", "thread:weak-close", "test")
    await actions.assert_property(weak, "status", "resolved", "test", NOW, 0.9)
    agent = await actions.create_or_find_object("Agent", "agent:closer", "test")
    await actions.create_link(weak, agent, "closed_by", "test", NOW, 0.9)

    out = await _fn_closure_health(actions.pool, None, {})
    assert out["closed_by_topology"] == {"total": 2, "strong": 1, "weak": 1}


async def test_closure_health_resolved_edgeless_splits_pre_and_post_fix(
    actions: Actions,
) -> None:
    """A mechanical watch on Phase 1a's own fix, not a report card on the
    past: post_fix_regression must read zero on ordinary data and only counts a thread
    whose status was observed AT OR AFTER the fix landed."""
    old = await actions.create_or_find_object("Thread", "thread:old-sediment", "test")
    # NOW (2026-06-27) predates _PHASE_1A_FIX_AT (2026-08-01T03:41:38Z): old sediment
    await actions.assert_property(old, "status", "resolved", "test", NOW, 0.9)

    fresh = await actions.create_or_find_object("Thread", "thread:new-regression", "test")
    after_fix = datetime(2026, 8, 2, tzinfo=UTC)
    await actions.assert_property(fresh, "status", "resolved", "test", after_fix, 0.9)

    out = await _fn_closure_health(actions.pool, None, {})
    edgeless = out["resolved_edgeless"]
    assert edgeless["total"] == 2
    assert edgeless["pre_fix_sediment"] == 1
    assert edgeless["post_fix_regression"] == 1


async def test_closure_health_resolved_edgeless_splits_commit_closeable_vs_needs_human(
    actions: Actions,
) -> None:
    target = await actions.create_or_find_object("Decision", "decision:real-target", "test")

    closeable = await actions.create_or_find_object("Thread", "thread:closeable", "test")
    await actions.assert_property(closeable, "status", "resolved", "test", NOW, 0.9)
    await actions.assert_property(
        closeable, "resolved_artifact", str(target)[:8], "test", NOW, 0.9)

    dud = await actions.create_or_find_object("Thread", "thread:dud-citation", "test")
    await actions.assert_property(dud, "status", "resolved", "test", NOW, 0.9)
    await actions.assert_property(
        dud, "resolved_artifact", "src/nowhere/nothing.py:1", "test", NOW, 0.9)

    bare = await actions.create_or_find_object("Thread", "thread:bare-close", "test")
    await actions.assert_property(bare, "status", "resolved", "test", NOW, 0.9)

    out = await _fn_closure_health(actions.pool, None, {})
    edgeless = out["resolved_edgeless"]
    assert edgeless["total"] == 3
    assert edgeless["commit_closeable"] == 1
    assert edgeless["needs_human"] == 2
    assert edgeless["cited"] == 2          # closeable + dud both gave a citation
    assert edgeless["uncited"] == 1        # bare gave none at all


async def test_closure_health_scopes_by_repo_arg(actions: Actions) -> None:
    proj = await actions.create_or_find_object("SoftwareProject", "repo:scoped-health", "test")
    await actions.assert_property(proj, "name", "scoped-health", "test", NOW, 0.9)
    inside = await actions.create_or_find_object("Thread", "thread:inside-repo", "test")
    await actions.assert_property(inside, "status", "open", "test", NOW, 0.9)
    await actions.create_link(inside, proj, "in_repo", "test", NOW, 0.9)

    outside = await actions.create_or_find_object("Thread", "thread:outside-repo", "test")
    await actions.assert_property(outside, "status", "open", "test", NOW, 0.9)

    scoped = await _fn_closure_health(actions.pool, None, {"repo": "scoped-health"})
    assert scoped["total"] == 1
    assert scoped["repo"] == "scoped-health"

    unknown = await _fn_closure_health(actions.pool, None, {"repo": "no-such-project"})
    assert "no SoftwareProject named" in unknown["note"]


async def test_closure_health_repo_echo_names_the_subject_not_just_args(
    actions: Actions,
) -> None:
    """run_composition resolves `subject='osiris'` to a real object id
    BEFORE this Function ever sees it: echoing `args.get('repo')` alone reported null on a
    call that had, in fact, scoped correctly. The echo must reflect what actually ran."""
    proj = await actions.create_or_find_object("SoftwareProject", "repo:via-subject", "test")
    await actions.assert_property(proj, "name", "via-subject", "test", NOW, 0.9)
    t = await actions.create_or_find_object("Thread", "thread:via-subject-1", "test")
    await actions.assert_property(t, "status", "open", "test", NOW, 0.9)
    await actions.create_link(t, proj, "in_repo", "test", NOW, 0.9)

    out = await _fn_closure_health(actions.pool, proj, {})  # subject set, args EMPTY
    assert out["total"] == 1
    assert out["repo"] == "via-subject"  # not null, even though args never named it


async def test_closure_health_repo_echo_is_starred_fleet_not_null_when_unscoped(
    actions: Actions,
) -> None:
    """A dropped argument and a deliberate fleet-wide scope are different facts and must
    not render identically."""
    out = await _fn_closure_health(actions.pool, None, {})
    assert out["repo"] == "*fleet*"


# --- EDGELESS-CLOSURE-GROWTH: the ratchet -----------------

async def test_lint_edgeless_closure_growth_clean_on_a_fresh_tree(actions: Actions) -> None:
    """A fresh tree has zero resolved-with-no-edge threads, trivially under the real
    (measured-against-production) ceiling: no finding, the check reports clean."""
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["edgeless-closure-growth"] == 0
    assert "edgeless-closure-growth" in result["clean"]


async def test_lint_edgeless_closure_growth_flags_past_the_ceiling(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ceiling constant is measured against production (949 fleet-wide) so a real test
    fixture can't organically exceed it: monkeypatch it down instead of minting 950
    threads. One thread, status='resolved', no closure edge of any kind (simulating the
    pre-Phase-1a case thread_closure.py's own tests already cover) must trip it."""
    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "EDGELESS_CLOSURE_CEILING", 0)

    t = await actions.create_or_find_object("Thread", "thread:edgeless-ratchet-test", "test")
    await actions.assert_property(t, "summary", "no closure edge at all", "test", NOW, 0.9)
    await actions.assert_property(t, "status", "resolved", "test", NOW, 0.9)

    result = await compositions_mod._fn_lint(actions.pool, None, {})
    assert result["counts"]["edgeless-closure-growth"] == 1
    assert "edgeless-closure-growth" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "edgeless-closure-growth")
    assert finding["severity"] == "error"
    assert finding["count"] >= 1
    assert "bypass" in finding["detail"]


async def test_lint_rot_candidate_unscoped_clean_on_a_fresh_tree(actions: Actions) -> None:
    """No repo-less open threads yet: the boundary check has nothing to declare."""
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["rot-candidate-unscoped"] == 0
    assert "rot-candidate-unscoped" in result["clean"]


async def test_lint_rot_candidate_unscoped_counts_a_repo_less_open_thread(
    actions: Actions,
) -> None:
    """rot-candidate INNER JOINs in_repo by structural necessity
    (no repo means no commit corpus to compare against): the fix is declaring how many
    open threads it structurally cannot evaluate, not pretending to evaluate them."""
    from src.orchestrator.capture import open_thread

    await open_thread(actions, "a thread nobody ever filed under a repo", source="agent:me")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["rot-candidate-unscoped"] == 1
    assert "rot-candidate-unscoped" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "rot-candidate-unscoped")
    assert finding["severity"] == "info"


async def test_lint_kindless_open_thread_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["kindless-open-thread"] == 0
    assert "kindless-open-thread" in result["clean"]


async def test_lint_kindless_open_thread_flags_a_thread_with_no_kind(
    actions: Actions,
) -> None:
    """The write-time law refuses this going forward (open_thread's own
    MCP tool); this is the standing audit for anything that slipped past it: an
    internal caller, or a pre-law row migration 0060 hasn't reached yet."""
    from src.orchestrator.capture import open_thread

    await open_thread(actions, "a kindless thread from before the law", source="agent:me")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["kindless-open-thread"] == 1
    assert "kindless-open-thread" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "kindless-open-thread")
    assert finding["severity"] == "warn"
    assert "no kind" in finding["detail"]


async def test_lint_kindless_open_thread_never_flags_a_thread_with_a_kind(
    actions: Actions,
) -> None:
    from src.orchestrator.capture import open_thread

    await open_thread(actions, "a properly kinded thread", kind="task", source="agent:me")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["kindless-open-thread"] == 0


async def test_lint_unresolvable_owner_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["unresolvable-owner"] == 0
    assert "unresolvable-owner" in result["clean"]


async def test_lint_unresolvable_owner_flags_a_bare_string_nobody_holds(
    actions: Actions,
) -> None:
    """The owner law: an owner must resolve to an active seat or
    'operator': a bare handle nobody holds is exactly what this check catches."""
    from src.orchestrator.capture import open_thread

    await open_thread(actions, "a duty owned by a bare string nobody holds",
                      kind="obligation", owner="nosuchhandleatall", source="agent:me")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["unresolvable-owner"] == 1
    assert "unresolvable-owner" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "unresolvable-owner")
    assert finding["severity"] == "warn"
    assert "nosuchhandleatall" in finding["detail"]


async def test_lint_unresolvable_owner_never_flags_operator_or_a_real_seat(
    actions: Actions,
) -> None:
    from src.orchestrator.capture import open_thread
    from src.orchestrator.seats import ensure_seat

    seat = await ensure_seat(actions, house="lintownertest", handle="Lintownertest",
                             source="test")
    await open_thread(actions, "a duty owned by the operator", kind="obligation",
                      owner="operator", source="agent:me")
    await open_thread(actions, "a duty owned by a real seat id", kind="obligation",
                      owner=seat["seat_id"], source="agent:me")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["unresolvable-owner"] == 0


async def test_lint_zero_recipient_dm_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["zero-recipient-dm"] == 0
    assert "zero-recipient-dm" in result["clean"]


async def test_lint_zero_recipient_dm_flags_a_dm_with_no_recipient_row(
    actions: Actions,
) -> None:
    """A DM (to_agent set) that never
    got a message_recipients row is the exact silent-loss shape a prior fix closed one
    cause of: this is the standing tripwire for any other cause."""
    await actions.pool.execute(
        "INSERT INTO fleet_messages (from_agent, to_agent, body) "
        "VALUES ('agent:sender', 'agent:lost-recipient', 'nobody will ever read this')")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["zero-recipient-dm"] == 1
    assert "zero-recipient-dm" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "zero-recipient-dm")
    assert finding["severity"] == "warn"
    assert finding["subject"] == "agent:lost-recipient"
    assert "agent:lost-recipient" in finding["detail"]


async def test_lint_zero_recipient_dm_never_flags_a_broadcast(actions: Actions) -> None:
    """A project broadcast (to_agent IS NULL) is not a DM: every agent in the project
    is its own implicit recipient, so no message_recipients row is expected until one
    of them actually reads it."""
    await actions.pool.execute(
        "INSERT INTO fleet_messages (from_agent, to_project, body) "
        "VALUES ('agent:sender', 'widget', 'group chat, everyone sees this')")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["zero-recipient-dm"] == 0


async def test_lint_zero_recipient_dm_never_flags_a_dm_with_a_recipient_row(
    actions: Actions,
) -> None:
    row = await actions.pool.fetchrow(
        "INSERT INTO fleet_messages (from_agent, to_agent, body) "
        "VALUES ('agent:sender', 'agent:real-recipient', 'this one was delivered') "
        "RETURNING id")
    await actions.pool.execute(
        "INSERT INTO message_recipients (message_id, agent_id, delivered_at) "
        "VALUES ($1, 'agent:real-recipient', now())", row["id"])

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["zero-recipient-dm"] == 0


# --- ORPHAN (THE ORPHAN LAWS item 1) ------------

async def test_lint_orphan_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 0
    assert "orphan" in result["clean"]
    assert result["orphan_by_type"] == {}
    assert result["orphan_abstained_total"] == 0


async def test_lint_orphan_flags_a_fully_disconnected_object(actions: Actions) -> None:
    """No incoming link, no outgoing link, no abstention on record: the genuinely
    unexamined shape this check exists to surface."""
    await actions.create_or_find_object("SoftwareProject", "repo:orphan-fresh", "test")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 1
    assert "orphan" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "orphan")
    assert finding["severity"] == "warn"
    assert finding["subject"] == "repo:orphan-fresh"
    assert "type=SoftwareProject" in finding["detail"]
    assert "never linked, never abstained" in finding["detail"]
    assert result["orphan_by_type"] == {"SoftwareProject": {"count": 1, "abstained": 0}}
    assert result["orphan_abstained_total"] == 0


async def test_lint_orphan_marks_an_acknowledged_abstention_differently(
    actions: Actions,
) -> None:
    """A live `derivation_abstained_<link_type>` record on an otherwise-unlinked object
    is a mind (or a miner) having already looked and found nothing: a materially
    different fact from one nobody has ever examined."""
    obj = await actions.create_or_find_object("Thread", "thread:orphan-abstained", "test")
    await actions.assert_property(
        obj, "derivation_abstained_in_repo",
        {"link_type": "in_repo", "candidate_count": 0, "reason": "no candidate found",
         "candidates": []},
        "test", datetime.now(UTC), 0.6, evidence_class="derived")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 1
    finding = next(f for f in result["findings"] if f["check"] == "orphan")
    assert finding["subject"] == "thread:orphan-abstained"
    assert "derivation_abstained record already explains this" in finding["detail"]
    assert result["orphan_by_type"] == {"Thread": {"count": 1, "abstained": 1}}
    assert result["orphan_abstained_total"] == 1


async def test_lint_orphan_never_counts_a_resolved_abstention_as_live(
    actions: Actions,
) -> None:
    """`derive_or_abstain`'s later successful mint
    supersedes a live abstention with a `resolved: true` marker: a since-answered
    abstention must never masquerade as an unresolved one, the same
    `NOT (value ? 'resolved')` predicate `backfill_lineage_repo_links` already checks."""
    obj = await actions.create_or_find_object("Thread", "thread:orphan-resolved", "test")
    await actions.assert_property(
        obj, "derivation_abstained_in_repo",
        {"link_type": "in_repo", "resolved": True, "resolved_to": "repo:whatever"},
        "test", datetime.now(UTC), 0.6, evidence_class="derived")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 1
    finding = next(f for f in result["findings"] if f["check"] == "orphan")
    assert finding["subject"] == "thread:orphan-resolved"
    assert "never linked, never abstained" in finding["detail"]
    assert result["orphan_by_type"] == {"Thread": {"count": 1, "abstained": 0}}
    assert result["orphan_abstained_total"] == 0


async def test_lint_orphan_never_flags_an_object_with_a_live_link(actions: Actions) -> None:
    a = await actions.create_or_find_object("Agent", "agent:orphan-linked", "test")
    proj = await actions.create_or_find_object("SoftwareProject", "repo:orphan-linked", "test")
    await actions.create_link(a, proj, "works_in", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 0
    assert "agent:orphan-linked" not in {f["subject"] for f in result["findings"]
                                        if f["check"] == "orphan"}
    assert "repo:orphan-linked" not in {f["subject"] for f in result["findings"]
                                       if f["check"] == "orphan"}


async def test_lint_orphan_excludes_type_nodes(actions: Actions) -> None:
    """A Type object is a taxonomy entry, never meant to carry an edge of its own:
    excluded outright, never counted as an unexamined disconnection."""
    await actions.create_or_find_object("Type", "type:orphan-taxonomy-entry", "test")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["orphan"] == 0
    assert "Type" not in result["orphan_by_type"]


async def test_lint_a_clean_run_carries_no_could_not_evaluate_key_at_all(
    actions: Actions,
) -> None:
    """A healthy pass, every check actually ran, must not carry `could_not_evaluate`
    at all (present ONLY when non-empty), so a caller can gate on the key's mere
    presence rather than checking it's an empty dict."""
    result = await _fn_lint(actions.pool, None, {})
    assert "could_not_evaluate" not in result


async def test_seat_holder_census_flags_a_borrowed_job_dir(
    actions: Actions,
) -> None:
    """`osiris lint --check seat-holders`: a seat whose holder is actually a different
    agent's own live job_dir slug is flagged in the `borrowed` arm, naming the real owner."""
    from src.orchestrator import mounts as mounts_module
    from src.orchestrator.compositions import seat_holder_census
    from src.orchestrator.seats import bind_holder, ensure_seat

    seat = await ensure_seat(actions, house="osiris", handle="Censusborrowed1",
                             source="test")
    borrowed_id = "agent:censusborrowed1"
    await actions.create_or_find_object("Agent", borrowed_id, "test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=borrowed_id)
    await actions.create_or_find_object("Agent", "agent:censusrealowner-vii", "test")
    await mounts_module.save_mount(
        actions.pool, job_dir="/home/asuramaya/.claude/jobs/censusborrowed1",
        agent_id="agent:censusrealowner-vii", project="osiris",
        cwd="/home/asuramaya/code/osiris", model=None, session_key=None)

    census = await seat_holder_census(actions.pool)
    hit = next((r for r in census["borrowed"] if r["seat"] == seat["seat_id"]), None)
    assert hit is not None
    assert hit["holder"] == borrowed_id
    assert hit["borrowed_from"] == "agent:censusrealowner-vii"
    assert not any(r["seat"] == seat["seat_id"] for r in census["unprovenanced"])


async def test_seat_holder_census_flags_an_unprovenanced_holder(
    actions: Actions,
) -> None:
    """A holder with no minted_because/handle/succeeded_from of its own, never
    borrowed from anyone, just never actually minted, lands in the `unprovenanced`
    arm, a WARN for a human to verify, not proof of corruption."""
    from src.orchestrator.compositions import seat_holder_census
    from src.orchestrator.seats import bind_holder, ensure_seat

    seat = await ensure_seat(actions, house="osiris", handle="Censusbare1", source="test")
    bare_id = "agent:censusbare1"
    await actions.create_or_find_object("Agent", bare_id, "test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=bare_id)

    census = await seat_holder_census(actions.pool)
    assert not any(r["seat"] == seat["seat_id"] for r in census["borrowed"])
    hit = next((r for r in census["unprovenanced"] if r["seat"] == seat["seat_id"]), None)
    assert hit is not None
    assert hit["holder"] == bare_id


async def test_seat_holder_census_clears_a_genuinely_minted_holder(
    actions: Actions,
) -> None:
    """A holder with real provenance (minted_because, the ordinary _bind_before_spawn
    no-ancestor shape) and no job_dir collision with anyone else: the healthy case,
    flagged in neither arm."""
    from datetime import UTC, datetime

    from src.orchestrator.compositions import seat_holder_census
    from src.orchestrator.seats import bind_holder, ensure_seat
    from src.parsers.base import EvidenceClass

    seat = await ensure_seat(actions, house="osiris", handle="Censusclean1", source="test")
    clean_id = "agent:censusclean1"
    oid = await actions.create_or_find_object("Agent", clean_id, "test")
    await actions.assert_property(
        oid, "minted_because", "launch_seat: bind-before-spawn, no prior holder",
        "test", datetime.now(UTC), 0.9, evidence_class=EvidenceClass.DIRECT_OBSERVATION.value)
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=clean_id)

    census = await seat_holder_census(actions.pool)
    assert not any(r["seat"] == seat["seat_id"] for r in census["borrowed"])
    assert not any(r["seat"] == seat["seat_id"] for r in census["unprovenanced"])


async def test_lint_check_seat_holders_reaches_the_composition(actions: Actions) -> None:
    """The `_LINT_CHECK_NAMES` wiring end to end: `osiris lint --check seat-holders`
    (graph_lint's own `--check` filter) surfaces a borrowed-job_dir finding."""
    from src.orchestrator import mounts as mounts_module
    from src.orchestrator.compositions import _fn_lint
    from src.orchestrator.seats import bind_holder, ensure_seat

    seat = await ensure_seat(actions, house="osiris", handle="Censuswired1", source="test")
    borrowed_id = "agent:censuswired1"
    await actions.create_or_find_object("Agent", borrowed_id, "test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=borrowed_id)
    await actions.create_or_find_object("Agent", "agent:censuswiredowner-vii", "test")
    await mounts_module.save_mount(
        actions.pool, job_dir="/home/asuramaya/.claude/jobs/censuswired1",
        agent_id="agent:censuswiredowner-vii", project="osiris",
        cwd="/home/asuramaya/code/osiris", model=None, session_key=None)

    result = await _fn_lint(actions.pool, None, {"check": "seat-holders"})
    assert result["counts"]["seat-holders"] >= 1
    assert any(f["subject"] == seat["seat_id"] and "borrowed" in f["detail"]
              for f in result["findings"])


async def test_lint_isolates_one_broken_check_from_every_other(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check whose own query breaks
    must not crash the whole lint call OR silently read as counts[check]==0 (a clean
    pass): it lands in `could_not_evaluate` with the real exception as its reason.
    Every check that already ran before the break (contradiction, first in run order)
    keeps its real findings; the broken check itself (orphan) AND every check still to
    come after it (contested-summary, one of several later in run order) are both
    named: genuinely true, since neither one ever got the chance to run."""
    import src.orchestrator.compositions as compositions_mod

    async def boom(pool: object) -> None:
        raise RuntimeError("orphan_census exploded")

    monkeypatch.setattr(compositions_mod, "orphan_census", boom)

    result = await compositions_mod._fn_lint(actions.pool, None, {})
    assert "contradiction" in result["counts"]        # ran before the break, untouched
    assert "orphan" not in result["counts"]            # the broken check itself
    assert "contested-summary" not in result["counts"]  # never reached, after the break
    assert "orphan_census exploded" in result["could_not_evaluate"]["orphan"]
    assert "orphan_census exploded" in result["could_not_evaluate"]["contested-summary"]
    # the epilogue (ran_at/orphan_by_type) must still be safely returned, not a NameError
    assert result["ran_at"]
    assert result["orphan_by_type"] == {}


async def test_orphan_census_agent_bucket_deflates_visit_class(actions: Actions) -> None:
    """An orphaned visit-class Agent (a doorbell ring nobody ever linked to
    anything, exactly the shape most likely to end up here) must not read as an
    unexplained orphan indistinguishable from a real, forgotten mind. `visit` rides
    beside `count` on the Agent bucket only; every other type's bucket carries no such
    key at all."""
    from src.orchestrator.compositions import orphan_census

    now = datetime.now(UTC)
    named = await actions.create_or_find_object("Agent", "agent:orphan-named", "test")
    await actions.assert_property(named, "handle", "OrphanNamed", "test", now, 0.9,
                                  evidence_class="self_declared")
    visit = await actions.create_or_find_object("Agent", "agent:orphan-visit", "test")
    await actions.assert_property(visit, "agent_class", "visit", "test", now, 0.9,
                                  evidence_class="self_declared")
    thread = await actions.create_or_find_object("Thread", "thread:orphan-plain", "test")
    await actions.assert_property(thread, "summary", "an orphaned thread", "test", now,
                                  0.9, evidence_class="self_declared")

    result = await orphan_census(actions.pool)
    assert result["by_type"]["Agent"] == {"count": 2, "abstained": 0, "visit": 1}
    assert result["by_type"]["Thread"] == {"count": 1, "abstained": 0}  # no `visit` key


# --- _fn_lint: untraceable-output, THE TRACEABILITY INVARIANT (Graph-Engineering) --------

async def test_lint_untraceable_output_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["untraceable-output"] == 0
    assert "untraceable-output" in result["clean"]
    assert result["untraceable_by_type"] == {}


async def test_lint_untraceable_output_flags_all_four_legs_missing(actions: Actions) -> None:
    """No producing run, no source, no evaluator: the genuinely unexamined shape."""
    await actions.create_or_find_object("Artifact", "artifact:untraceable-fresh", "test")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["untraceable-output"] == 1
    assert "untraceable-output" not in result["clean"]
    finding = next(f for f in result["findings"] if f["check"] == "untraceable-output")
    assert finding["severity"] == "warn"
    assert finding["subject"] == "artifact:untraceable-fresh"
    assert "type=Artifact" in finding["detail"]
    for leg in ("run", "plan", "source", "evaluator"):
        assert leg in finding["detail"]
    assert "already confessed" not in finding["detail"]
    assert result["untraceable_by_type"] == {"Artifact": {"count": 1}}


async def test_lint_untraceable_output_run_and_plan_satisfied_via_live_edges(
    actions: Actions,
) -> None:
    """A real `produced` edge from an Agent generation, and that generation's own
    `authorized_by` edge to a Decision, satisfy the run and plan legs without any
    confession: source and evaluator remain genuinely missing."""
    art = await actions.create_or_find_object("Artifact", "artifact:untraceable-partial",
                                               "test")
    run = await actions.create_or_find_object("Agent", "agent:untraceable-partial", "test")
    plan = await actions.create_or_find_object("Decision", "decision:untraceable-plan", "test")
    await actions.create_link(run, art, "produced", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")
    await actions.create_link(run, plan, "authorized_by", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")

    result = await _fn_lint(actions.pool, None, {})
    finding = next(f for f in result["findings"] if f["check"] == "untraceable-output"
                  and f["subject"] == "artifact:untraceable-partial")
    assert "missing: source, evaluator" in finding["detail"]
    assert "already confessed" not in finding["detail"]


async def test_lint_untraceable_output_a_confession_on_every_leg_excludes_the_row(
    actions: Actions,
) -> None:
    """A live confession on EVERY leg fully satisfies the invariant: the row disappears
    from findings entirely, matching the rule that acceptance is zero rows after
    confession."""
    art = await actions.create_or_find_object("Artifact", "artifact:untraceable-confessed",
                                               "test")
    run = await actions.create_or_find_object("Agent", "agent:untraceable-confessed", "test")
    await actions.create_link(run, art, "produced", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")
    for obj_id, link_type in ((run, "authorized_by"), (art, "derived_from"),
                              (art, "evaluated_by")):
        await actions.assert_property(
            obj_id, f"derivation_abstained_{link_type}",
            {"link_type": link_type, "candidate_count": 0, "reason": "no candidate found",
             "candidates": []},
            "test", datetime.now(UTC), 0.6, evidence_class="derived")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["untraceable-output"] == 0
    assert "artifact:untraceable-confessed" not in {
        f["subject"] for f in result["findings"] if f["check"] == "untraceable-output"}


async def test_lint_untraceable_output_a_resolved_confession_still_counts_as_missing(
    actions: Actions,
) -> None:
    """A `resolved: true` marker means the run
    was FOUND elsewhere: the leg's own real edge must exist now, never the stale marker
    on trust. A resolved-only confession does NOT excuse the leg."""
    art = await actions.create_or_find_object("Artifact", "artifact:untraceable-resolved",
                                               "test")
    await actions.assert_property(
        art, "derivation_abstained_produced",
        {"link_type": "produced", "resolved": True, "resolved_to": "run:whatever"},
        "test", datetime.now(UTC), 0.6, evidence_class="derived")

    result = await _fn_lint(actions.pool, None, {})
    finding = next(f for f in result["findings"] if f["check"] == "untraceable-output"
                  and f["subject"] == "artifact:untraceable-resolved")
    assert "run" in finding["detail"]


async def test_lint_untraceable_output_missing_run_makes_plan_missing_too(
    actions: Actions,
) -> None:
    """With no producing run at all, there is no run whose `authorized_by` edge could
    ever be checked or confessed: plan is unconditionally missing alongside run."""
    await actions.create_or_find_object("Artifact", "artifact:untraceable-no-run", "test")

    result = await _fn_lint(actions.pool, None, {})
    finding = next(f for f in result["findings"] if f["check"] == "untraceable-output"
                  and f["subject"] == "artifact:untraceable-no-run")
    assert "run" in finding["detail"]
    assert "plan" in finding["detail"]


# --- _fn_project: a Decision's own in_repo edge, not just its cited commit's -------------

async def test_fn_project_decisions_includes_an_uncited_ruling(actions: Actions) -> None:
    """record_decision(repo=...) already mints a direct in_repo
    edge on the Decision itself (link_repo, at birth). The old query only ever found
    decisions via decided_in -> Commit -> in_repo, so a ruling filed under a repo but
    citing no commit sha (the common case) was invisible in its own project's browser."""
    from src.orchestrator.capture import record_decision

    proj = await actions.create_or_find_object("SoftwareProject", "repo:proj1", "session")
    await actions.assert_property(proj, "name", "proj1", "session", NOW, 0.9)

    await record_decision(actions, "an uncited ruling nobody ever cited a commit for",
                          repo="proj1")

    out = await _fn_project(actions.pool, None, {"repo": "proj1"})
    decisions = out["proj1: decisions"]
    assert any("uncited ruling" in (d["decision"] or "") for d in decisions)


async def test_fn_project_decisions_still_finds_one_reachable_only_via_its_commit(
    actions: Actions,
) -> None:
    """UNION, not replace: a decision reachable ONLY through decided_in -> Commit ->
    in_repo (no direct edge of its own) must keep working exactly as before."""
    proj = await actions.create_or_find_object("SoftwareProject", "repo:proj2", "session")
    await actions.assert_property(proj, "name", "proj2", "session", NOW, 0.9)
    commit = await actions.create_or_find_object("Commit", "commit:cited123", "git")
    await actions.create_link(commit, proj, "in_repo", "git", NOW, 0.9)

    decision = await actions.create_or_find_object("Decision", "decision:standalone", "session")
    await actions.assert_property(decision, "summary", "cited via its commit only",
                                  "session", NOW, 0.9, evidence_class="self_declared")
    await actions.create_link(decision, commit, "decided_in", "session", NOW, 0.9)

    out = await _fn_project(actions.pool, None, {"repo": "proj2"})
    decisions = out["proj2: decisions"]
    assert any("cited via its commit only" in (d["decision"] or "") for d in decisions)


# --- _fn_wall: totals.unfiled --------------------------------

async def test_fn_wall_totals_declares_unfiled_repo_less_threads(actions: Actions) -> None:
    """`projects[]` structurally can't file a repo-less thread (no project to group it
    under); `totals.open` already counted it correctly. What was missing was saying so:
    this is the root cause of a number quoted without anyone knowing why
    ('N open for osiris out of M active')."""
    from src.orchestrator.capture import open_thread

    proj = await actions.create_or_find_object("SoftwareProject", "repo:wallproj", "session")
    await actions.assert_property(proj, "name", "wallproj", "session", NOW, 0.9)
    filed = await actions.create_or_find_object("Thread", "thread:filed", "session")
    await actions.assert_property(filed, "summary", "a filed thread", "session", NOW, 0.9)
    await actions.assert_property(filed, "status", "open", "session", NOW, 0.9)
    await actions.create_link(filed, proj, "in_repo", "session", NOW, 0.9)

    await open_thread(actions, "a thread nobody ever filed under a repo", source="agent:me")

    out = await _fn_wall(actions.pool, None, {})
    assert out["totals"]["unfiled"] == 1
    assert out["totals"]["open"] == 2                      # both threads counted
    project_row = next(p for p in out["projects"] if p["project"] == "repo:wallproj")
    assert project_row["open"] == 1                        # only the filed one, by construction
    assert "unfiled" in out["totals"]["reads"]


async def test_fn_wall_never_double_counts_a_thread_with_a_retracted_in_repo_link(
    actions: Actions,
) -> None:
    """THE IN-REPO JOIN AUDIT: `_fn_wall`'s per-project GROUP BY and
    its fleet-wide `totals` both JOIN onto `links` with no `valid_until` filter, the same
    defect class as a prior double-thread specimen bug, one level up:
    there it duplicated a LIST, here it would have inflated a COUNT that feeds the exact
    'the numbers don't add up' complaint this module's own totals
    were built to end. A thread whose `in_repo` edge was retracted and re-created (an
    ordinary fold/re-file) must count exactly once, in exactly one project's bucket."""
    from src.orchestrator.capture import open_thread

    t = await open_thread(actions, "a thread whose repo link gets refiled",
                          repo="wallproj2", source="agent:me")
    proj = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical=$1", "repo:wallproj2")
    await actions.invalidate_link(t, proj, "in_repo", "agent:me", NOW)
    await actions.create_link(t, proj, "in_repo", "agent:me", NOW, 0.9)

    out = await _fn_wall(actions.pool, None, {})
    assert out["totals"]["open"] == 1                       # not 2
    project_row = next(p for p in out["projects"] if p["project"] == "repo:wallproj2")
    assert project_row["open"] == 1                         # not 2
    assert len(out["top_of_wall"]) == 1  # not duplicated on the top-of-wall list too


# ═══ THE CENSUS DOOR: the smallest read-only fix for three
# obligations that were stuck on a direct-DB-script workaround, a real house-law
# violation, since raw SQL against the kernel is a defect report, never a shortcut. ═══

async def test_census_seat_property_contradictions_reports_a_contradicting_pair(
    actions: Actions,
) -> None:
    """A previously uncounted population: a SEAT
    property with two currently-live, disagreeing values, the same shape as a
    contradicting `governs` EDGE, but on a plain property, never invalidated, only
    outvoted. Two sources, same timestamp, same object, same property name: both stay
    current (mirrors test_triage_buckets_flags_contradicted_when_two_sources_disagree's
    own proven construction)."""
    seat = await actions.create_or_find_object("Seat", "seat:censustest", "test")
    await actions.assert_property(seat, "house", "warden", "agent:alice", NOW, 0.9)
    await actions.assert_property(seat, "house", "bytebye", "agent:bob", NOW, 0.9)

    out = await _fn_census(actions.pool, None, {"kind": "seat_property_contradictions"})
    assert out["kind"] == "seat_property_contradictions"
    row = next(r for r in out["rows"] if r["seat"] == "seat:censustest")
    assert row["property"] == "house"
    assert row["distinct_values"] == 2
    assert set(row["values"]) == {"warden", "bytebye"}


async def test_census_seat_property_contradictions_ignores_agreeing_sources(
    actions: Actions,
) -> None:
    """SAME tag, SAME data from two sources is corroboration, never a contradiction: the
    same categorical distinction triage's own contradicted bucket already draws."""
    seat = await actions.create_or_find_object("Seat", "seat:censusagree", "test")
    await actions.assert_property(seat, "house", "warden", "agent:alice", NOW, 0.9)
    await actions.assert_property(seat, "house", "warden", "agent:bob", NOW, 0.9)

    out = await _fn_census(actions.pool, None, {"kind": "seat_property_contradictions"})
    assert not any(r["seat"] == "seat:censusagree" for r in out["rows"])


async def test_census_cohort_delegates_to_adoption_meter(actions: Actions) -> None:
    """This door must not re-derive adoption_meter's own cohort SQL a
    second time: it just exposes the same figures a session without direct DB access
    could not otherwise read."""
    out = await _fn_census(actions.pool, None, {"kind": "cohort"})
    assert out["kind"] == "cohort"
    assert "cohorts" in out

    from src.orchestrator.adoption_meter import adoption_meter
    direct = await adoption_meter(actions.pool)
    assert out["cohorts"] == direct["cohorts"]


async def test_census_refuses_an_unknown_kind_rather_than_guessing(actions: Actions) -> None:
    out = await _fn_census(actions.pool, None, {"kind": "not-a-real-kind"})
    assert "error" in out
    assert "seat_property_contradictions" in out["error"]
    assert "cohort" in out["error"]


async def test_census_seat_property_contradictions_composition_is_registered_and_runs(
    actions: Actions,
) -> None:
    """A fold correction: census is reached through the
    generic composition door, not a bespoke named tool. One fixed-args saved composition
    per kind, same shape mail_overview/fleet_live already prove out end to end."""
    seat = await actions.create_or_find_object("Seat", "seat:censuscomptest", "test")
    await actions.assert_property(seat, "house", "warden", "agent:alice", NOW, 0.9)
    await actions.assert_property(seat, "house", "bytebye", "agent:bob", NOW, 0.9)

    await save_composition(actions.pool, "census-seat-property-contradictions",
                           DEFAULT_COMPOSITIONS["census-seat-property-contradictions"])
    res = await run_composition(actions.pool, "census-seat-property-contradictions")
    assert res["kind"] == "data"
    row = next(r for r in res["items"]["rows"] if r["seat"] == "seat:censuscomptest")
    assert row["property"] == "house"


async def test_census_cohort_composition_is_registered_and_runs(actions: Actions) -> None:
    await save_composition(actions.pool, "census-cohort", DEFAULT_COMPOSITIONS["census-cohort"])
    res = await run_composition(actions.pool, "census-cohort")
    assert res["kind"] == "data"
    assert "cohorts" in res["items"]


async def test_backlog_composition_is_registered_and_runs(actions: Actions) -> None:
    """THE BACKLOG VIEW: a parity census gap closed with zero
    bespoke rendering, same shape as fleet-strip/fleet-live/mail/overhead/desk above --
    `obligation_backlog` wrapped as its own saved composition, osiris.js's generic
    `renderData` does the rest (its own test lives in tests/test_render_hygiene.py and
    the JS-side static-source-guard convention, not here)."""
    await save_composition(actions.pool, "backlog", DEFAULT_COMPOSITIONS["backlog"])
    res = await run_composition(actions.pool, "backlog")
    assert res["kind"] == "data"           # a dict-shaped Function output stays kind="data"
    for key in ("by_project", "by_seat", "unowned", "operator_owned", "literal_owner",
                "fleet_total"):
        assert key in res["items"]


# ── UNVERIFIED-CITATION (CITATION SHAPE) ──


async def test_lint_unverified_citation_clean_on_a_genuinely_verified_citation(
    actions: Actions,
) -> None:
    from src.orchestrator.capture import mint_transcript_citation, record_decision

    run = await actions.create_or_find_object("Agent", "agent:lint-cite-clean", "test")
    await actions.assert_property(run, "session", "anchor-lint-clean", "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    from src.ingest.soul_store import _chain_hash

    h = _chain_hash(None, b'{"line":0}')
    await actions.pool.execute(
        "INSERT INTO soul_lines (harness, anchor_sid, line_idx, raw_line, line_hash, "
        "prev_hash) VALUES ('claude-code', 'anchor-lint-clean', 0, $1, $2, NULL)",
        b'{"line":0}', h)
    d = await record_decision(actions, "a ruling citing a real transcript line")
    await mint_transcript_citation(actions, d, str(run), 0, "grounding the ruling")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["unverified-citation"] == 0


async def test_lint_unverified_citation_flags_a_tampered_citation(
    actions: Actions,
) -> None:
    from src.orchestrator.capture import mint_transcript_citation, record_decision

    run = await actions.create_or_find_object("Agent", "agent:lint-cite-tampered", "test")
    await actions.assert_property(run, "session", "anchor-lint-tampered", "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    from src.ingest.soul_store import _chain_hash

    h = _chain_hash(None, b'{"line":0}')
    await actions.pool.execute(
        "INSERT INTO soul_lines (harness, anchor_sid, line_idx, raw_line, line_hash, "
        "prev_hash) VALUES ('claude-code', 'anchor-lint-tampered', 0, $1, $2, NULL)",
        b'{"line":0}', h)
    d = await record_decision(actions, "a ruling citing a transcript line, later tampered")
    await mint_transcript_citation(actions, d, str(run), 0, "grounding the ruling")

    await actions.pool.execute(
        "UPDATE soul_lines SET line_hash='corrupted' WHERE harness='claude-code' "
        "AND anchor_sid='anchor-lint-tampered' AND line_idx=0")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["unverified-citation"] == 1
    finding = next(f for f in result["findings"] if f["check"] == "unverified-citation")
    assert finding["subject"] == "agent:lint-cite-tampered"


# --- _fn_lint: project-identity (PROJECT IDENTITY DRIFT) -------------------------------


async def test_lint_project_identity_clean_on_a_fresh_tree(actions: Actions) -> None:
    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["project-identity"] == 0
    assert "project-identity" in result["clean"]


async def test_lint_project_identity_flags_an_empty_stub_colliding_by_name(
    actions: Actions,
) -> None:
    """The live specimen: repo:xxit renamed to 'handlingtheloop' (a real, referenced
    project); a stub repo:handlingtheloop with no inbound link sits beside it under a
    canonical that happens to spell the SAME string the real project's name now
    reads: exactly the duplicate pair a rename-blind mint would have produced."""
    now = datetime.now(UTC)
    real = await actions.create_or_find_object("SoftwareProject", "repo:xxit", "test")
    await actions.assert_property(real, "name", "handlingtheloop", "test", now, 0.95,
                                  evidence_class="self_declared")
    referrer = await actions.create_or_find_object("Thread", "thread:lint-pi-referrer",
                                                    "test")
    await actions.create_link(referrer, real, "in_repo", "test", now, 0.9,
                              evidence_class="direct_observation")
    stub = await actions.create_or_find_object(
        "SoftwareProject", "repo:handlingtheloop", "test")
    await actions.assert_property(stub, "name", "handlingtheloop", "test", now, 0.6,
                                  evidence_class="direct_observation")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["project-identity"] == 1
    finding = next(f for f in result["findings"] if f["check"] == "project-identity")
    assert finding["subject"] == "repo:handlingtheloop"
    assert "repo:xxit" in finding["detail"]


async def test_lint_project_identity_never_flags_a_stub_with_no_collision(
    actions: Actions,
) -> None:
    """An empty stub whose name/canonical matches nothing else is a genuinely new,
    not-yet-referenced project: never this check's business (orphan's own, if
    anyone's)."""
    await actions.create_or_find_object("SoftwareProject", "repo:lint-pi-lonely", "test")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["project-identity"] == 0


async def test_lint_project_identity_flags_a_project_with_more_than_one_current_name(
    actions: Actions,
) -> None:
    """The other live specimen: repo:bytebye's 27 competing current names, collapsed
    here to two sources disagreeing: genuinely DISTINCT values, never merely
    redundant agreement across sources (count(DISTINCT ...), not a raw row count)."""
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:bytebye", "test")
    await actions.assert_property(proj, "name", "bytebye", "src-a", now, 0.6,
                                  evidence_class="direct_observation")
    await actions.assert_property(proj, "name", "ByeByte", "src-b", now, 0.6,
                                  evidence_class="direct_observation")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["project-identity"] == 1
    finding = next(f for f in result["findings"] if f["check"] == "project-identity")
    assert finding["subject"] == "repo:bytebye"
    assert "bytebye" in finding["detail"] and "ByeByte" in finding["detail"]


async def test_lint_project_identity_never_flags_redundant_agreement(
    actions: Actions,
) -> None:
    """Two sources asserting the IDENTICAL name value are agreement, not
    contradiction: count(DISTINCT value), never a raw >1-row count."""
    now = datetime.now(UTC)
    proj = await actions.create_or_find_object("SoftwareProject", "repo:lint-pi-agree",
                                                "test")
    await actions.assert_property(proj, "name", "agreeable", "src-a", now, 0.6,
                                  evidence_class="direct_observation")
    await actions.assert_property(proj, "name", "agreeable", "src-b", now, 0.6,
                                  evidence_class="direct_observation")

    result = await _fn_lint(actions.pool, None, {})
    assert result["counts"]["project-identity"] == 0


async def test_first_run_seed_does_not_warn_about_the_retired_room(
    actions: Actions, caplog: pytest.LogCaptureFixture,
) -> None:
    """A fresh install has no 'engineer' room (rooms are retired). Saving a composition
    without a room is then the normal state, so it must not print a warning per
    composition on every first run."""
    import logging

    with caplog.at_level(logging.WARNING, logger="src.orchestrator.compositions"):
        await save_composition(actions.pool, "fresh-lens", {"op": "select", "type": "Decision"})
    assert not [r for r in caplog.records if "room" in r.getMessage()]


async def test_select_scope_sorts_by_made_and_by_name_with_a_keyset(actions: Actions) -> None:
    from src.orchestrator.compositions import list_objects_scoped

    for n in ("pear", "apple", "mango"):
        await actions.create_or_find_object("Thread", f"sortcheck:{n}", "test")
    want = {"object_type": "Thread", "q": "sortcheck", "limit": 10}
    first = await list_objects_scoped(actions.pool, **want, sort="name", descending=False)
    assert [r["canonical"][10:] for r in first] == ["apple", "mango", "pear"]
    page2 = await list_objects_scoped(
        actions.pool, **want, sort="name", descending=False,
        before_name=first[0]["canonical"], before_id=first[0]["id"])
    # a keyset: the next page starts after the last name seen
    assert [r["canonical"][10:] for r in page2] == ["mango", "pear"]
    newest = await list_objects_scoped(actions.pool, **want, sort="made")
    assert [r["canonical"][10:] for r in newest] == ["mango", "apple", "pear"]
    oldest = await list_objects_scoped(actions.pool, **want, sort="made", descending=False)
    assert [r["canonical"][10:] for r in oldest] == ["pear", "apple", "mango"]


async def test_select_scope_sorts_by_when_it_last_moved_and_pages_without_repeats(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import list_objects_scoped

    ids = {}
    for n in ("one", "two", "three", "four", "five"):
        ids[n] = await actions.create_or_find_object("Thread", f"movedcheck:{n}", "test")
    src = "test"
    # moved last to first: three (a fact), one (a fact), five (a link from it), two (a link to it)
    await actions.assert_property(ids["four"], "note", "a", src, NOW, 0.9)
    await actions.assert_property(ids["three"], "note", "a", src, NOW, 0.9)
    await actions.assert_property(ids["one"], "note", "b", src, NOW, 0.9)
    await actions.create_link(ids["five"], ids["two"], "cites", src, NOW, 0.9)
    await actions.assert_property(ids["four"], "note", "c", src, NOW, 0.9)
    await actions.assert_property(ids["three"], "note", "d", src, NOW, 0.9)
    want = {"object_type": "Thread", "q": "movedcheck", "limit": 10, "sort": "moved"}
    rows = await list_objects_scoped(actions.pool, **want)
    names = [r["canonical"][11:] for r in rows]
    # the newest event of each object decides: three, four, then the link's two ends
    assert names[:2] == ["three", "four"] and set(names[2:4]) == {"five", "two"}
    assert names[4] == "one" and len(names) == 5
    stamps = [r["last_moved"] for r in rows]
    assert stamps == sorted(stamps, reverse=True)
    # pages of two continue from the last key and never repeat an object
    seen: list[str] = []
    cursor: dict[str, Any] = {}
    for _ in range(5):
        page = await list_objects_scoped(
            actions.pool, **{**want, "limit": 2}, before_moved=cursor.get("t"),
            before_id=cursor.get("id"))
        if not page:
            break
        seen += [r["canonical"][11:] for r in page]
        cursor = {"t": page[-1]["last_moved"], "id": page[-1]["id"]}
    assert seen == names
    # least recently moved is not offered: the order stays newest first
    again = await list_objects_scoped(actions.pool, **want, descending=False)
    assert [r["canonical"][11:] for r in again] == names


async def test_table_rows_say_who_and_which_project_and_sort_by_kind_with_a_keyset(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import list_objects_scoped, object_items

    proj = await actions.create_or_find_object("SoftwareProject", "repo:tbltest", "test")
    seat = await actions.create_or_find_object("Seat", "seat:tbl00001", "test")
    await actions.assert_property(seat, "name", "tblseat", "test", NOW, 0.9)
    agent = await actions.create_or_find_object("Agent", "agent:tbl00001-g1", "test")
    await actions.create_link(agent, seat, "holds", "test", NOW, 0.9)
    made = []
    for kind, canon in (("Thread", "thread:tbl1"), ("Decision", "decision:tbl1"),
                        ("Thread", "thread:tbl2")):
        o = await actions.create_or_find_object(kind, canon, "test")
        await actions.assert_property(o, "summary", f"Table row {canon}", "agent:tbl00001-g1",
                                      NOW, 0.9)
        await actions.create_link(o, proj, "in_repo", "test", NOW, 0.9)
        made.append(o)
    rows = await list_objects_scoped(actions.pool, limit=20, project=["tbltest"], sort="kind",
                                     descending=False, exclude_types=["Type"])
    own = ("thread:tbl", "decision:tbl")
    kinds = [r["type"] for r in rows if r["canonical"].startswith(own)]
    assert kinds == ["Decision", "Thread", "Thread"], kinds
    items = await object_items(actions.pool, [r["id"] for r in rows], with_object_cols=True,
                               with_context=True)
    mine = [i for i in items if i["canonical"].startswith("thread:tbl")]
    assert mine and all(i["project"] == "tbltest" and i["who"] == "seat:tbl00001"
                        and i["who_name"] == "tblseat" and i["title"].startswith("Table row")
                        for i in mine), mine
    # pages of two continue from (kind, made, id) and never repeat
    seen: list[Any] = []
    cur: dict[str, Any] = {}
    for _ in range(6):
        page = await list_objects_scoped(
            actions.pool, limit=2, project=["tbltest"], sort="kind", descending=False,
            exclude_types=["Type"], before_name=cur.get("t"), before_created_at=cur.get("c"),
            before_id=cur.get("i"))
        if not page:
            break
        seen += [r["id"] for r in page]
        cur = {"t": page[-1]["type"], "c": page[-1]["created_at"], "i": page[-1]["id"]}
    assert len(seen) == len(set(seen)) == len(rows)
    # a kind with no name rule is called by the first line it was written with
    commit = await actions.create_or_find_object("Commit", "commit:tblc1", "test")
    await actions.assert_property(commit, "subject", "Mend the table row so it reads", "git",
                                  NOW, 0.9)
    one = await object_items(actions.pool, [commit], with_object_cols=True, with_context=True)
    assert one[0]["title"] == "Mend the table row so it reads", one


async def test_a_quiet_table_leaves_out_notices_and_agents_that_hold_no_seat(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import list_objects_scoped

    pool = actions.pool
    seat = await actions.create_or_find_object("Seat", "seat:qt000001", "test")
    living = await actions.create_or_find_object("Agent", "agent:qt000001-g2", "test")
    await actions.create_link(living, seat, "holds", "test", NOW, 0.9)
    await actions.create_or_find_object("Agent", "agent:qt000001-g1", "test")
    await actions.create_or_find_object("Message", "message:9990001", "test")
    await actions.create_or_find_object("Message", "message:9990002", "test")
    await pool.execute(
        "INSERT INTO fleet_messages (id, from_agent, from_project, to_project, body, event) "
        "VALUES (9990002, 'a', 'p', 'p', 'a notice', true) ON CONFLICT DO NOTHING")
    loud = await list_objects_scoped(pool, limit=500, sort="made", exclude_types=["Type"])
    quiet = await list_objects_scoped(pool, limit=500, sort="made", exclude_types=["Type"],
                                      quiet=True)
    names = {r["canonical"] for r in quiet}
    assert {"agent:qt000001-g1", "message:9990002"} <= {r["canonical"] for r in loud}
    assert "agent:qt000001-g2" in names and "message:9990001" in names
    assert "agent:qt000001-g1" not in names and "message:9990002" not in names


async def test_a_commit_row_is_dated_by_its_own_date_and_says_who_wrote_it_where_that_is_proved(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest.commit_writers import Written
    from src.orchestrator import compositions
    from src.orchestrator.compositions import object_items

    seat = await actions.create_or_find_object("Seat", "seat:cw000001", "test")
    await actions.assert_property(seat, "name", "cwseat", "test", NOW, 0.9)
    writer = await actions.create_or_find_object("Agent", "agent:cw000001-g1", "test")
    await actions.create_link(writer, seat, "holds", "test", NOW, 0.9)
    commit = await actions.create_or_find_object("Commit", "commit:cw1234567890", "git")
    await actions.assert_property(commit, "subject", "Dated by itself", "git", NOW, 0.9)
    await actions.assert_property(commit, "authored_date", "2026-11-18T10:00:00+00:00", "git",
                                  NOW, 0.9)

    class Proved:
        of = {"commit:cw1234567890": Written(agent="agent:cw000001-g1", joined=True)}

        def warm(self, pool: Any, since: Any) -> None:
            return None

    monkeypatch.setattr(compositions, "COMMIT_WRITERS", Proved())
    one = (await object_items(actions.pool, [commit], with_object_cols=True, with_context=True))[0]
    assert one["made_at"].startswith("2026-11-18T10:00:00") and one["who_name"] == "cwseat", one


async def test_a_table_can_ask_for_what_is_new_since_a_time_and_counts_it(actions: Actions) -> None:
    from src.orchestrator.compositions import list_objects_scoped
    from src.orchestrator.object_kinds import count_new

    before = datetime.now(UTC) - timedelta(seconds=5)
    one = await actions.create_or_find_object("Thread", "thread:newsince1", "test")
    await actions.assert_property(one, "summary", "Something new since", "agent:ns000001-g1",
                                  NOW, 0.9)
    rows = await list_objects_scoped(actions.pool, limit=50, sort="made", exclude_types=["Type"],
                                     since=before, q="new since")
    assert [r["canonical"] for r in rows] == ["thread:newsince1"]
    later = datetime.now(UTC) + timedelta(minutes=5)
    assert not await list_objects_scoped(actions.pool, limit=50, sort="made", since=later)
    assert await count_new(actions.pool, since=before) >= 1
    assert await count_new(actions.pool, since=later) == 0


async def test_an_agents_row_says_what_it_last_did_and_its_name_stands_under_who(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import object_items

    seat = await actions.create_or_find_object("Seat", "seat:ld000001", "test")
    await actions.assert_property(seat, "name", "ldseat", "test", NOW, 0.9)
    agent = await actions.create_or_find_object("Agent", "agent:ld000001-g1", "test")
    await actions.create_link(agent, seat, "holds", "test", NOW, 0.9)
    thread = await actions.create_or_find_object("Thread", "thread:ld1", "test")
    await actions.assert_property(thread, "summary", "Mend the last replacements of the map",
                                  "agent:ld000001-g1", NOW, 0.9)
    got = await object_items(actions.pool, [agent], with_object_cols=True, with_context=True)
    assert got[0]["title"] == "Mend the last replacements of the map", got
    assert got[0]["who_name"] == "ldseat", got


async def test_a_mails_row_names_the_seats_it_was_written_to(actions: Actions) -> None:
    from src.orchestrator.compositions import object_items

    sender = await actions.create_or_find_object("Seat", "seat:mt000001", "test")
    mail = await actions.create_or_find_object("Message", "message:mt1", "test")
    for n, name in enumerate(["mtone", "mttwo"], 2):
        seat = await actions.create_or_find_object("Seat", f"seat:mt00000{n}", "test")
        await actions.assert_property(seat, "name", name, "test", NOW, 0.9)
        await actions.create_link(mail, seat, "addressed_to", "test", NOW, 0.9)
    lone = await actions.create_or_find_object("Message", "message:mt2", "test")
    got = await object_items(actions.pool, [mail, lone], with_object_cols=True, with_context=True)
    assert sender and got[0]["to"] == ["mtone", "mttwo"] and "to" not in got[1], got
