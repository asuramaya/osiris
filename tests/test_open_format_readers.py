"""One sweep: a file holding a ruling, a standing order, an open promise and a handoff is
imported into a graph in use, and every reader that lists decisions or threads is asked. None
may show any of it as this graph's own. Search and recall may show it, labelled."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import compositions as comp
from src.orchestrator import open_format as of

from tests.test_open_format import _forge

WHEN = "2026-06-01T00:00:00+00:00"
MARK = "zebrafinch"
WHO = "agent:stranger"
PROVENANCE_VIEWS = {"lap", "browse"}  # they show each row's source, grade or imported_from


def _file(path: Path) -> dict[str, str]:
    ids = {k: str(uuid.uuid4()) for k in ("ruling", "standing", "promise", "handoff", "hthread")}
    base = {"observed_at": WHEN, "confidence": 1.0, "grade": "authoritative_api", "source": WHO}
    rows: list[dict[str, Any]] = []
    n = 0
    for key, typ in (("ruling", "Decision"), ("standing", "Decision"), ("promise", "Thread"),
                     ("handoff", "Decision"), ("hthread", "Thread")):
        rows.append({"t": "object", "id": ids[key], "native_type": typ,
                     "canonical": f"{MARK}-{key}", "created_at": WHEN})

    def add(key: str, name: str, value: object) -> None:
        nonlocal n
        n += 1
        rows.append({"t": "assertion", "n": n, "object": ids[key], "name": name,
                     "value": value, **base})

    add("ruling", "kind", "ruling")
    add("ruling", "summary", f"{MARK} ruling: this binds everyone")
    add("standing", "kind", "ruling")
    add("standing", "protocol", "standing order")
    add("standing", "summary", f"{MARK} standing order: always do this")
    add("promise", "status", "open")
    add("promise", "kind", "obligation")
    add("promise", "summary", f"{MARK} open promise nobody made")
    add("handoff", "kind", "handoff")
    add("handoff", "is_handoff", True)
    add("handoff", "summary", f"{MARK} STATE OF THE BOARD handoff")
    add("hthread", "is_handoff", True)
    add("hthread", "status", "open")
    add("hthread", "summary", f"{MARK} STATE OF THE BOARD handoff thread")
    _forge(path, rows)
    return ids


def _clean(out: Any) -> bool:
    return MARK not in json.dumps(out, default=str)


@pytest.mark.parametrize("into", [True, False])
async def test_no_reader_shows_an_imported_record_as_ours(
        actions: Actions, tmp_path: Path, into: bool) -> None:
    from src import mcp_server as srv
    from src.orchestrator.agents import nearest_handoff_ancestor

    proj = await actions.create_or_find_object("SoftwareProject", "readersproj", "test")
    ids = _file(tmp_path / "f.jsonl")
    rep = await of.import_records(actions.pool, tmp_path / "f.jsonl",
                                  into="readersproj" if into else None)
    assert rep.created_objects == 5
    seen: dict[str, str] = {}
    leaks: list[str] = []

    def check(name: str, out: Any, *, labelled: bool = False) -> None:
        if labelled:
            assert MARK in json.dumps(out, default=str)
            assert "from_file" in json.dumps(out, default=str), name
            seen[name] = "labelled"
        else:
            assert _clean(out), (f"{name} shows an imported record as ours: "
                                 + json.dumps(out, default=str)[:1500])
            seen[name] = "hidden"

    saved = srv._pool
    srv._pool = actions.pool
    try:
        # orient shows what came along in ONE part of its own, marked as from a file; nowhere
        # else in it (not among the open threads, the decisions, the handoffs of this project)
        seen_orient = await srv.orient(project="readersproj")
        part = seen_orient.pop("came_from_a_file", None)
        if into:       # filed under the project: shown in the part of its own
            assert part is not None and MARK in json.dumps(part, default=str)
            assert "not written in this project" in part["from"]
            seen["orient (the part from a file)"] = "labelled"
        else:          # in no project: nowhere in this project's orient
            assert part is None
        check("orient", seen_orient)
        check("get_status", await srv.get_status())
        check("handoff_briefing", await srv.handoff_briefing(repo="readersproj"))
        check("get_object_list decisions",
              await srv.get_object_list("decision", "readersproj", limit=50))
        check("get_object_list threads",
              await srv.get_object_list("thread", "readersproj", limit=50))
        check("get_thread_list", await srv.get_thread_list("readersproj", limit=50))
        check("get_decision_list", await srv.get_decision_list("readersproj", limit=50))
        check("list_unfiled_threads", await srv.list_unfiled_threads(limit=50))
        check("threads", await srv.threads(project="readersproj"))
        check("backlog", await srv.backlog())
        check("search", await srv.search(MARK), labelled=True)
    finally:
        srv._pool = saved
    # the handoff pointer in get_status: an ancestor named by the file is not a real ancestor
    found, _ = await nearest_handoff_ancestor(actions.pool, WHO)
    assert not found
    seen["get_status handoff_pending"] = "hidden"
    ran = 0
    for name, spec in comp.DEFAULT_COMPOSITIONS.items():
        try:
            out = await comp.run_spec(actions.pool, spec, proj, name=name)
        except Exception as exc:  # noqa: BLE001 - a lens needing other input reads nothing
            seen[f"composition {name}"] = f"could not run here ({type(exc).__name__})"
            continue
        ran += 1
        if name in PROVENANCE_VIEWS:  # shows who wrote each row and its grade: labelled there
            if into:
                assert "imported" in json.dumps(out, default=str)
            seen[f"composition {name}"] = "labelled (shows source and grade imported)"
            continue
        if name == "graph-lint":  # reports an unfiled record as an orphan: true, not 'ours'
            seen[f"composition {name}"] = "reports them as orphans (true)"
        elif _clean(out):
            seen[f"composition {name}"] = "hidden"
        else:
            leaks.append(name)
    assert not leaks, f"these lenses show an imported record as ours: {leaks}"
    assert ran >= 10, f"only {ran} saved compositions ran; the sweep would prove nothing"
    from src.orchestrator.recall import recall

    rec = await recall(actions.pool, ids["ruling"])
    check("recall", rec, labelled=True)
    print(json.dumps(seen, indent=1))


async def test_the_merge_map_calls_an_imported_thread_from_a_file(
        actions: Actions, tmp_path: Path) -> None:
    from src.api.merge_ui import _side
    from src.orchestrator.capture import open_thread

    ids = _file(tmp_path / "f.jsonl")
    await of.import_records(actions.pool, tmp_path / "f.jsonl")
    ours = await open_thread(actions, "a promise made here", repo="mapproj")
    imported = await _side(actions.pool, uuid.UUID(ids["promise"]))
    local = await _side(actions.pool, ours)
    assert imported is not None and local is not None
    assert imported["state"] == "from a file" and local["state"] == "open"
    decision = await _side(actions.pool, uuid.UUID(ids["ruling"]))
    assert decision is not None and decision["state"] == "from a file"
