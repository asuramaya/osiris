"""Harris County foreclosure vertical: watcher, object-level beat matching, and the
leads feed read-model. The broker beat (old-venture, done right): a notice → a graded
Property node → a sourced lead, with a beat that fires only on what it cares about.
"""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app
from src.ingest.harris_foreclosure import (
    SAMPLE_NOTICES,
    demo_fetch,
    make_harris_foreclosure_watcher,
)
from src.orchestrator.monitor import GraphEvent, get_cursor, matches, tick


def _ev(**kw: object) -> GraphEvent:
    base: dict[str, object] = dict(
        outbox_id=1, event_type="object_created", object_id=uuid.uuid4(), case_id=None,
        object_type="Property", canonical="harris-notice:DEMO-0001", payload={},
        value=None, props={},
    )
    base.update(kw)
    return GraphEvent(**base)  # type: ignore[arg-type]


# --- object-level beat matching (the where-clause) --------------------------

def test_beat_where_clause_conjunction() -> None:
    ev = _ev(props={"zip": "77084", "opening_bid": "248000",
                    "address": "18330 Olive Leaf Dr"})
    # zip AND under-300k -> a match
    assert matches({"object_type": "Property", "where": [
        {"property": "zip", "op": "eq", "value": "77084"},
        {"property": "opening_bid", "op": "lt", "value": 300000}]}, ev) is not None
    # the price ceiling excludes it
    too_pricey = {"where": [{"property": "opening_bid", "op": "lt", "value": 200000}]}
    assert matches(too_pricey, ev) is None
    # case-insensitive substring on the address
    assert matches({"where": [{"property": "address", "op": "contains",
                               "value": "olive leaf"}]}, ev) is not None
    # a missing property fails closed
    assert matches({"where": [{"property": "ghost", "op": "eq", "value": "x"}]}, ev) is None


# --- the watcher ------------------------------------------------------------

async def test_watcher_ingests_notices_as_graded_property_objects(actions: Actions) -> None:
    watcher = make_harris_foreclosure_watcher(fetch=demo_fetch)
    n = await tick(actions, "harris", watcher)
    assert n == len(SAMPLE_NOTICES)
    row = await actions.pool.fetchrow(
        "SELECT a.value #>> '{}' AS v, a.evidence_class AS ec FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical='harris-notice:DEMO-0001' AND a.name='owner'"
    )
    assert "Rivera" in row["v"]
    assert row["ec"] == "authoritative_api"  # a county record is authoritative
    assert await get_cursor(actions.pool, "source:harris") == "2026-06-26"


async def test_watcher_only_emits_newer_and_is_quiet_with_no_news(actions: Actions) -> None:
    watcher = make_harris_foreclosure_watcher(fetch=demo_fetch)
    assert await tick(actions, "h", watcher) == len(SAMPLE_NOTICES)
    assert await tick(actions, "h", watcher) == 0  # same feed, nothing newer filed


# --- the leads feed + demo seed (through the API) ---------------------------

@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _seed(actions: Actions) -> dict[str, object]:
    """What the demo loader (a route, removed) did: the notices ingested, one demo watch saved,
    the watches evaluated."""
    from src.orchestrator.compositions import save_watch
    from src.orchestrator.monitor import evaluate_watches

    watch_id = await save_watch(
        actions.pool, "Harris County foreclosures (demo)", "Property",
        [{"property": "county", "op": "eq", "value": "Harris"}])
    watcher = make_harris_foreclosure_watcher(fetch=demo_fetch)
    ingested = await tick(actions, "harris_county_clerk", watcher)
    fired = await evaluate_watches(actions.pool)
    return {"ingested": ingested, "alerts_fired": fired, "watch_id": str(watch_id)}


async def _properties(actions: Actions) -> list[dict[str, object]]:
    """Every Property in the graph with its current facts (the read the feed route made before it
    was removed, straight from the store)."""
    rows = await actions.pool.fetch(
        "SELECT o.id, o.canonical FROM objects o WHERE o.type='Property' ORDER BY o.canonical")
    out: list[dict[str, object]] = []
    for r in rows:
        facts = {x["name"]: x["v"] for x in await actions.pool.fetch(
            "SELECT a.name, a.value #>> '{}' AS v FROM current_assertions a "
            "WHERE a.object_id=$1", r["id"])}
        out.append({"id": r["id"], "canonical": r["canonical"], **facts})
    return out


async def test_demo_loads_the_notices_as_graded_property_objects(
        actions: Actions, client: httpx.AsyncClient) -> None:
    """The demo loader ingests notices and ensures one watch: each notice is a Property with
    its facts; the surface names no vertical."""
    seed = await _seed(actions)
    assert seed["ingested"] == 8 and seed["watch_id"]
    props = await _properties(actions)
    assert len(props) == 8
    assert any("Olive Leaf" in str(p.get("name") or p["canonical"]) for p in props)


async def test_a_narrower_watch_matches_fewer(
        actions: Actions, client: httpx.AsyncClient) -> None:
    from src.orchestrator.monitor import match_condition

    await _seed(actions)  # 8 Property objects in the graph
    cheap = [p for p in await _properties(actions)
             if match_condition(p.get("opening_bid"), "lt", 200000)]
    assert len(cheap) == 3  # the three sub-$200k notices


async def test_object_view_carries_per_property_provenance(
        actions: Actions, client: httpx.AsyncClient) -> None:
    """The shared Object view (object.html) renders /objects/{id}; each fact must carry
    how it was obtained + a source label, the unifying atom both surfaces open into."""
    await _seed(actions)
    oid = (await _properties(actions))[0]["id"]
    obj = (await client.get(f"/objects/{oid}")).json()
    assert obj["type"] == "Property"
    bid = next(p for p in obj["properties"] if p["name"] == "opening_bid")
    assert bid["how"] == "authoritative record"
    assert bid["source_label"] == "Harris County Clerk"
    assert bid["evidence_class"] == "authoritative_api"


async def test_a_saved_beat_fires_a_scoped_alert(
        actions: Actions, client: httpx.AsyncClient) -> None:
    sub = (await client.post("/subscriptions", json={"name": "cheap", "criteria": {
        "event_types": ["object_created"], "object_type": "Property",
        "where": [{"property": "opening_bid", "op": "lt", "value": 200000}]}})).json()
    await _seed(actions)  # tick + evaluate (prospective)
    fired = await actions.pool.fetchval(
        "SELECT count(*) FROM alerts WHERE composition_id=$1::uuid", sub["id"])
    assert fired == 3  # exactly the sub-$200k notices fired for THIS beat
