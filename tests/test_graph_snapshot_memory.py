"""The map's snapshot is built from compact columns, not from every database row held at once.
These pin the parts that were rewritten for that: the same communities as the id-based code, the
same bytes as `struct.pack`, and links read through a cursor."""
from __future__ import annotations

import random
import struct
import uuid
from array import array
from typing import Any

import pytest
from src.orchestrator import graph_physics, graph_stream


def _graph(seed: int, n: int, m: int) -> tuple[list[uuid.UUID], list[uuid.UUID | None],
                                               list[tuple[int, int, str]]]:
    rng = random.Random(seed)
    ids = [uuid.UUID(int=rng.getrandbits(128)) for _ in range(n)]
    big, small = uuid.UUID(int=1), uuid.UUID(int=2)
    project: list[uuid.UUID | None] = [big if i % 7 else small for i in range(n)]
    project[5] = None
    kinds = ["cites", "answers", "contains", "supersedes"]
    edges = [(rng.randrange(n), rng.randrange(n), rng.choice(kinds)) for _ in range(m)]
    return ids, project, edges


def test_communities_by_place_match_the_id_based_detection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(graph_physics, "_COMMUNITY_MIN_MEMBERS", 20)
    ids, project, edges = _graph(7, 400, 1500)
    membership = {ids[i]: p for i, p in enumerate(project) if p is not None}
    rows: list[dict[str, Any]] = [
        {"from_id": ids[f], "to_id": ids[t], "type": k} for f, t, k in edges]
    want = graph_physics._detect_communities(rows, membership, set(ids))  # type: ignore[arg-type]
    got = graph_stream._communities_by_place(
        project, array("i", [e[0] for e in edges]), array("i", [e[1] for e in edges]),
        [e[2] for e in edges])
    assert got == {ids.index(oid): v for oid, v in want.items()} and got
    # a project at or under the threshold has none
    assert graph_stream._communities_by_place(
        project[:10], array("i"), array("i"), []) == {}


def test_links_are_handed_to_the_graph_library_in_pieces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(graph_physics, "_COMMUNITY_MIN_MEMBERS", 20)
    monkeypatch.setattr(graph_stream, "_EDGE_PIECE", 100)
    ids, project, edges = _graph(3, 300, 1200)
    whole = graph_stream._communities_by_place(
        project, array("i", [e[0] for e in edges]), array("i", [e[1] for e in edges]),
        [e[2] for e in edges])
    monkeypatch.setattr(graph_stream, "_EDGE_PIECE", 10**9)
    assert graph_stream._communities_by_place(
        project, array("i", [e[0] for e in edges]), array("i", [e[1] for e in edges]),
        [e[2] for e in edges]) == whole


@pytest.mark.parametrize("code,values", [
    ("f", [0.0, 1.5, -2.25, 1e6]), ("H", [0, 1, 65535]), ("B", [0, 2, 255]),
    ("I", [0, 7, 4_000_000_000]), ("f", []),
])
def test_a_packed_column_is_what_struct_packs(code: str, values: list[float]) -> None:
    assert graph_stream._pack_column(code, values) == struct.pack(f"<{len(values)}{code}",
                                                                   *values)
    assert graph_stream._pack_column(code, array("I" if code == "I" else code, values)) == (
        struct.pack(f"<{len(values)}{code}", *values))


def test_a_value_the_column_cannot_hold_is_the_same_error() -> None:
    with pytest.raises(struct.error):
        graph_stream._pack_column("B", [300])
    with pytest.raises(struct.error):
        graph_stream._pack_column("H", [70000])


def test_the_same_seed_gives_the_same_groups_in_every_thread() -> None:
    """igraph takes Python's random numbers only in the thread that imported it first."""
    import subprocess
    import sys

    code = (
        "import random, threading, uuid\n"
        "from src.orchestrator import graph_physics as g\n"
        "g._COMMUNITY_MIN_MEMBERS = 20\n"
        "r = random.Random(7); ids = [uuid.UUID(int=r.getrandbits(128)) for _ in range(300)]\n"
        "rows = [{'from_id': r.choice(ids), 'to_id': r.choice(ids), 'type': 'cites'}\n"
        "        for _ in range(1200)]\n"
        "p = {i: uuid.UUID(int=1) for i in ids}; got = []\n"
        "run = lambda: got.append(g._detect_communities(rows, p, set(ids)))\n"
        "t = threading.Thread(target=run); t.start(); t.join(); run(); run()\n"
        "print(got[0] == got[1] == got[2] and bool(got[0]))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "True", out.stderr[-600:]
