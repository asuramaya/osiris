"""Live changes on the canvas: from the outbox, over the real wire shape, into the drawing.

The canvas once read each message as one object while the server sent a list, so nothing ever
updated live and no test noticed, because none fed the client what the server actually sends.
The end-to-end test here does exactly that.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app
from src.orchestrator.graph_layout import layout_batch
from src.orchestrator.graph_stream import (
    decode_snapshot,
    deltas_since,
    fetch_objects,
    fetch_snapshot,
    outbox_watermark,
)
from src.orchestrator.manifests import load_manifests

_ROOT = Path(__file__).parent.parent
_STATIC = _ROOT / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")

_APPLY = """
import { changedIdsOf, mergeLiveObjects } from './space.js';
import { readFileSync } from 'node:fs';
const { held, heldEdges, message, answer } = JSON.parse(readFileSync(0, 'utf8'));
const byId = new Map(held.map((n) => [n.id, n]));
const change = changedIdsOf(message);
const out = mergeLiveObjects(byId, heldEdges, {
  ids: change.changed.filter((i) => byId.has(i)),
  newIds: change.changed.filter((i) => !byId.has(i)), retired: change.retired,
}, answer);
process.stdout.write(JSON.stringify({
  nodes: [...byId.values()], edges: out.edges, added: out.added.map((n) => n.id),
  removed: [...out.removed], moved: out.moved, edgesChanged: out.edgesChanged,
  restyled: out.restyled }));
"""


def _node(script: str, stdin: Any = None) -> Any:
    assert _NODE is not None
    done = subprocess.run([_NODE, "--input-type=module", "-e", script], cwd=_STATIC,
                          input=json.dumps(stdin), capture_output=True, text=True,
                          timeout=30, check=True)
    return json.loads(done.stdout)


def _n(i: str, **kw: Any) -> dict[str, Any]:
    return {"id": i, "type": "Thread", "project": "p", "x": 0, "y": 0, "degree": 1,
            "statusFlag": 0, "label": i, **kw}


def _e(a: str, b: str, t: str = "cites") -> dict[str, str]:
    return {"source": a, "target": b, "type": t, "edgeClass": "semantic"}


def _apply(held: list[Any], edges: list[Any], ops: list[Any], nodes: list[Any],
           answer_edges: list[Any]) -> Any:
    return _node(_APPLY, {"held": held, "heldEdges": edges, "message": json.dumps(ops),
                          "answer": {"nodes": nodes, "edges": answer_edges}})


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    app.state.manifests = load_manifests(_ROOT / "helpers")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as c:
        yield c


async def _thread(actions: Actions, name: str) -> uuid.UUID:
    return await actions.create_or_find_object("Thread", f"thread:{name}", "test")


async def _link(actions: Actions, a: uuid.UUID, b: uuid.UUID, kind: str = "cites") -> None:
    await actions.create_link(a, b, kind, "test", datetime.now(UTC), 1.0)


# --- end to end: server output, unaltered, into the client's own functions -----------------


@needs_node
async def test_a_new_object_and_its_link_reach_an_open_canvas(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    old = await _thread(actions, "live-old")
    await layout_batch(actions, limit=1000)
    cursor = await outbox_watermark(actions.pool)
    held = (await fetch_objects(actions.pool, [], [old]))["nodes"]

    new = await _thread(actions, "live-new")
    await _link(actions, new, old)
    await _link(actions, old, new, "derived_from")
    await layout_batch(actions, limit=1000)

    deltas, _ = await deltas_since(actions.pool, cursor)
    res = await client.post("/graph/stream/objects", json={
        "ids": [str(old)], "new_ids": [str(new)]})
    assert res.status_code == 200
    got = _node(_APPLY, {"held": held, "heldEdges": [],
                         "message": json.dumps(deltas), "answer": res.json()})
    assert got["added"] == [str(new)]
    assert {(e["source"], e["target"], e["type"]) for e in got["edges"]} == {
        (str(new), str(old), "cites"), (str(old), str(new), "derived_from")}


# --- the client merge, case by case --------------------------------------------------------


@needs_node
def test_a_property_write_that_draws_nothing_new_reports_no_change() -> None:
    got = _apply([_n("a"), _n("b")], [_e("a", "b")], [{"op": "moved", "id": "a"}],
                 [_n("a", x=0.001)], [_e("a", "b")])
    assert not (got["added"] or got["removed"] or got["moved"] or got["edgesChanged"]
                or got["restyled"])


@needs_node
def test_a_move_is_reported_not_applied_so_a_focus_can_keep_its_own_arrangement() -> None:
    got = _apply([_n("a")], [], [{"op": "moved", "id": "a"}], [_n("a", x=9)], [])
    assert got["moved"] == [{"id": "a", "x": 9, "y": 0}]
    assert got["nodes"][0]["x"] == 0


@needs_node
def test_a_removed_link_goes_and_other_objects_links_stay() -> None:
    got = _apply([_n("a"), _n("b"), _n("c")], [_e("a", "b"), _e("c", "a")],
                 [{"op": "moved", "id": "a"}], [_n("a")], [])
    assert got["edges"] == [_e("c", "a")]


@needs_node
def test_a_retired_or_no_longer_drawable_object_leaves_with_its_links() -> None:
    got = _apply([_n("a"), _n("b"), _n("c")], [_e("a", "b"), _e("b", "c")],
                 [{"op": "retired", "id": "a"}, {"op": "moved", "id": "c"}], [], [])
    assert sorted(got["removed"]) == ["a", "c"]
    assert [n["id"] for n in got["nodes"]] == ["b"] and got["edges"] == []


@needs_node
def test_a_link_to_something_not_on_the_canvas_is_not_drawn() -> None:
    got = _apply([_n("a")], [], [{"op": "moved", "id": "a"}], [_n("a")], [_e("a", "zz")])
    assert got["edges"] == [] and not got["edgesChanged"]


@needs_node
def test_a_malformed_message_is_ignored() -> None:
    assert _node("import { changedIdsOf as c } from './space.js';"
                 "process.stdout.write(JSON.stringify([c('nope'), c('{\"op\":\"moved\"}')]))"
                 ) == [None, None]


# --- the server side -----------------------------------------------------------------------


async def test_a_merge_retires_the_folded_object_never_the_survivor(actions: Actions) -> None:
    keep, fold = await _thread(actions, "live-keep"), await _thread(actions, "live-fold")
    cursor = await outbox_watermark(actions.pool)
    await actions.merge_objects(keep, fold, "same thing", "test")
    ops = {d["id"]: d["op"] for d in (await deltas_since(actions.pool, cursor))[0]}
    assert ops == {str(fold): "retired", str(keep): "moved"}

    cursor = await outbox_watermark(actions.pool)
    await actions.unmerge_objects(fold, "it was not", "test")
    ops = {d["id"]: d["op"] for d in (await deltas_since(actions.pool, cursor))[0]}
    assert ops == {str(fold): "moved"}


async def test_adding_and_removing_a_link_is_announced(actions: Actions) -> None:
    a, b = await _thread(actions, "live-a"), await _thread(actions, "live-b")
    for add in (True, False):
        cursor = await outbox_watermark(actions.pool)
        if add:
            await _link(actions, a, b)
        else:
            assert await actions.invalidate_link(a, b, "cites", "test", datetime.now(UTC)) == 1
        deltas, _ = await deltas_since(actions.pool, cursor)
        assert [d["id"] for d in deltas] == [str(a)]


async def test_a_live_object_matches_the_snapshot_and_unplaced_ones_are_left_out(
    actions: Actions,
) -> None:
    a, b = await _thread(actions, "live-same-a"), await _thread(actions, "live-same-b")
    await _link(actions, a, b)
    await layout_batch(actions, limit=1000)
    unplaced = await _thread(actions, "live-unplaced")

    snap = decode_snapshot(await fetch_snapshot(actions.pool))
    live = await fetch_objects(actions.pool, [a, b, unplaced], [])
    assert {n["id"] for n in live["nodes"]} == {str(a), str(b)}
    for n in live["nodes"]:
        i = snap["object_ids"].index(n["id"])
        assert n["label"] == snap["labels"][i]
        assert n["type"] == snap["types"][snap["type_code"][i]]
        assert n["project"] == snap["projects"][snap["project_code"][i]]
        assert n["degree"] == snap["weight"][i]
        assert n["x"] == pytest.approx(snap["x"][i], abs=0.01)


async def test_a_replacement_recorded_as_a_property_is_drawn_until_undone(
    actions: Actions,
) -> None:
    old = await actions.create_or_find_object("Decision", "decision:live-old", "test")
    new = await actions.create_or_find_object("Decision", "decision:live-new", "test")
    await actions.assert_property(new, "supersedes", str(old), "test", datetime.now(UTC), 0.9)
    await layout_batch(actions, limit=1000)
    drawn = {"source": str(new), "target": str(old), "type": "supersedes",
             "edgeClass": "semantic"}
    assert drawn in (await fetch_objects(actions.pool, [new], []))["edges"]
    assert "supersedes" in decode_snapshot(await fetch_snapshot(actions.pool))["edge_types"]

    # never twice, when the relationship also exists as a link
    await _link(actions, new, old, "supersedes")
    edges = (await fetch_objects(actions.pool, [new], []))["edges"]
    assert edges.count(drawn) == 1
    await actions.invalidate_link(new, old, "supersedes", "test", datetime.now(UTC))

    await actions.assert_property(new, "supersedes", "", "test", datetime.now(UTC), 0.9)
    assert drawn not in (await fetch_objects(actions.pool, [new], []))["edges"]


async def test_the_table_batch_matches_the_list_rows_and_is_capped(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    a = await _thread(actions, "live-row")
    listed = (await client.get("/objects", params={"type": "Thread"})).json()
    batch = await client.post("/objects/batch", json={"ids": [str(a), str(uuid.uuid4())]})
    assert batch.json() == [r for r in listed if r["id"] == str(a)]
    many = [str(uuid.uuid4()) for _ in range(501)]
    assert (await client.post("/objects/batch", json={"ids": many})).status_code == 422
    over = {"ids": many[:300], "new_ids": many[:201]}
    assert (await client.post("/graph/stream/objects", json=over)).status_code == 422


# --- focus: declared relationships first ---------------------------------------------------


@needs_node
def test_focus_walks_declared_links_and_never_a_guessed_one() -> None:
    got = _node("""
import { buildPathAdjacency, walkPath, groupLabel } from './space.js';
const { outAdj, inAdj } = buildPathAdjacency([
  { source: 'd', target: 'old', type: 'supersedes' },
  { source: 'd', target: 'msg', type: 'possible_upstream' }]);
process.stdout.write(JSON.stringify([[...walkPath(outAdj, inAdj, 'd', 9)],
  groupLabel('possible_upstream', 'out', 24), groupLabel('cites', 'in', 2)]));""")
    assert got == [["d", "old"], "read before writing this: 24", "cites (in) 2"]


# source checks for what only a browser can show; seen there on 2026-12-22

_SPACE_JS = (_STATIC / "space.js").read_text()


def test_folded_counts_are_framed_and_cleared_with_their_focus() -> None:
    body = _SPACE_JS.split("function renderFocusEgoGroups(", 1)[1].split("\n  }\n", 1)[0]
    framed = body.index("for (const g of [...egoGroupEntries, ...egoContainerAnchorEntries])")
    # the counts widen the box before it is framed (frameBox now owns the camera maths)
    assert framed < body.index("frameBox(minX, maxX, minY, maxY")
    drill = _SPACE_JS.split("async function renderContainerDrill(", 1)[1][:700]
    assert "clearEgoGroupState();" in drill


def test_whole_graph_names_and_totals_stay_out_of_a_focus() -> None:
    assert "const projectPool = pathFocusId ? [] : " in _SPACE_JS
    assert "e.div.hidden = !nodeVisible(nd);" in _SPACE_JS


# --- the opening view: what is new since the reader last looked -----------------------------


@needs_node
def test_a_look_survives_a_reload_and_ends_after_half_an_hour_away() -> None:
    got = _node("""
import { continueLook as c, periodStart as p } from './space.js';
const now = 1_800_000_000;
process.stdout.write(JSON.stringify([
  c(null, now).since,                                  // first visit
  c({ since: now - 9000, at: now - 60 }, now).since,   // reloaded a minute later
  c({ since: now - 9000, at: now - 3600 }, now).since, // came back after an hour
  p('all', {}, now), p('week', {}, now), p('last', { since: 5 }, now),
  p('last', { since: null }, now) === p('today', {}, now)]));""")
    now = 1_800_000_000
    assert got == [None, now - 9000, now - 3600, None, now - 7 * 86400, 5, True]


def test_a_period_dims_the_rest_of_the_map_and_never_hides_it() -> None:
    dim = _SPACE_JS.split("function applyDim()", 1)[1].split("\n  }\n", 1)[0]
    assert "else if (outsidePeriod(nd)) color.multiplyScalar(PERIOD_DIM);" in dim
    visible = _SPACE_JS.split("function nodeVisible(nd)", 1)[1].split("\n  }\n", 1)[0]
    assert "outsidePeriod" not in visible


async def test_an_object_filed_under_two_projects_is_drawn_once(actions: Actions) -> None:
    a = await _thread(actions, "live-two-homes")
    for name in ("one", "two"):
        await actions.create_or_find_object("SoftwareProject", f"repo:live-{name}", "test")
        await actions.assert_property(
            a, "project", f"live-{name}", f"test-{name}", datetime.now(UTC), 0.9)
    await layout_batch(actions, limit=1000)
    snap = decode_snapshot(await fetch_snapshot(actions.pool))
    assert snap["object_ids"].count(str(a)) == 1
    assert len(snap["object_ids"]) == len(snap["x"]) == len(snap["type_code"])
