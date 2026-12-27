"""The Map's picture is built in a process of its own, so the console answers meanwhile."""
from __future__ import annotations

import asyncio
import sys
from typing import Any

import pytest
from src.actions.core import Actions
from src.missing import MissingPackage
from src.orchestrator import graph_build, programs
from src.orchestrator.graph_stream import SnapshotCache, decode_snapshot, fetch_snapshot


async def _some_graph(actions: Actions) -> None:
    a = await actions.create_or_find_object("Decision", "decision:shed", actor="test")
    b = await actions.create_or_find_object("Thread", "thread:garden", actor="test")
    for n, oid in enumerate((a, b)):
        await actions.pool.execute(
            "INSERT INTO graph_layout (object_id, x, y, layout_v) VALUES ($1,$2,$3,1) "
            "ON CONFLICT (object_id) DO UPDATE SET x=$2, y=$3", oid, 10.0 * n, 5.0)
    await actions.pool.execute(
        "INSERT INTO links (from_id, to_id, type, source_id, confidence) "
        "VALUES ($1,$2,'answers','test',0.9)", a, b)


async def test_its_own_process_gives_the_same_picture(actions: Actions) -> None:
    await _some_graph(actions)
    seen: list[tuple[str, ...]] = []
    real = programs.start

    async def start(*argv: str, **kw: Any) -> Any:
        seen.append(argv)
        return await real(*argv, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(programs, "start", start)
        got = await graph_build.build_apart(actions.pool)
    assert got == await fetch_snapshot(actions.pool)
    assert decode_snapshot(got)["count"] >= 2 and decode_snapshot(got)["edge_count"] == 1
    assert len(seen) == 1 and not any("postgres" in a for a in seen[0])   # no address to be seen


@pytest.mark.parametrize("code,said,error", [
    (3, "The Map needs a package.", MissingPackage), (1, "", RuntimeError), (0, "", RuntimeError)])
async def test_a_build_that_fails_keeps_the_picture_there_is(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, code: int, said: str, error: type,
) -> None:
    real = programs.start

    async def start(*_argv: str, **_kw: Any) -> Any:
        return await real(sys.executable, "-c", f"import sys; print({said!r}, end=''); "
                                                f"sys.exit({code})")

    monkeypatch.setattr(programs, "start", start)
    with pytest.raises(error, match=said or "code"):
        await graph_build.build_apart(actions.pool)
    cache = SnapshotCache(build=graph_build.build_apart, max_stale_secs=60)
    cache._data, cache._built_at = b"the last good one", cache._clock()
    with pytest.raises(error):
        await cache.get(actions.pool, fresh=True)
    assert (await cache.get(actions.pool))[0] == b"the last good one"


async def test_a_build_nobody_waits_for_any_more_is_ended(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[Any] = []
    running = asyncio.Event()
    real = programs.start

    async def start(*_argv: str, **_kw: Any) -> Any:
        started.append(await real("sleep", "30"))
        running.set()
        return started[-1]

    monkeypatch.setattr(programs, "start", start)
    task = asyncio.create_task(graph_build.build_apart(actions.pool))
    await asyncio.wait_for(running.wait(), timeout=10)
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await started[0].wait() == -9
