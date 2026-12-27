"""The job queue carries plain JSON. A pickle left in it, by an older version or by somebody
else on this machine, is dropped with one line and never run."""
from __future__ import annotations

import ast
import inspect
import logging
import pickle
import re
import time
import types
import typing
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from arq.connections import ArqRedis, RedisSettings
from arq.jobs import SerializationError
from arq.worker import Worker, func, get_kwargs
from src.work_queue import DROPPED, pack, queue_pool, unpack
from src.workers.arq_worker import WorkerSettings

from tests.host_containers import start_redis

SRC = Path(__file__).resolve().parent.parent / "src"


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    box = start_redis(1)
    yield f"redis://127.0.0.1:{box.get_exposed_port(6379)}/0"
    box.stop()


@pytest.fixture
async def queue(redis_url: str) -> AsyncIterator[ArqRedis]:
    pool = await queue_pool(redis_url)
    await pool.flushdb()
    yield pool
    await pool.aclose()


async def _work(redis_url: str, *functions: Any) -> Worker:
    """The library's worker, with the two functions the real one is configured with."""
    real = get_kwargs(WorkerSettings)  # type: ignore[arg-type]
    worker = Worker([func(f, name=f.__name__) for f in functions],
                    redis_settings=RedisSettings.from_dsn(redis_url), burst=True,
                    handle_signals=False, job_serializer=real["job_serializer"],
                    job_deserializer=real["job_deserializer"])
    await worker.async_run()
    await worker.close()
    return worker


class _Evil:
    def __init__(self, mark: Path) -> None:
        self.mark = mark

    def __reduce__(self) -> tuple[Any, ...]:
        return (Path.touch, (self.mark,))


async def test_a_pickle_is_dropped_with_one_line_and_the_next_job_runs(
    queue: ArqRedis, redis_url: str, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    seen = []

    async def note(ctx: Any, *args: Any, **kwargs: Any) -> None:
        seen.append((args, kwargs))

    mark = tmp_path / "ran"
    old = {"t": None, "f": "note", "a": ("old",), "k": {}, "et": 1}
    for name, raw in (("evil", pickle.dumps(_Evil(mark))), ("old", pickle.dumps(old)),
                      ("junk", b"\xff\x00"), ("shape", b'{"f": "note"}'),
                      ("deep", b"[" * 100_000)):
        await queue.set(f"arq:job:{name}", raw)
        await queue.zadd("arq:queue", {name: int(time.time() * 1000) - 1000})
    await queue.enqueue_job("note", "new", limit=3, because=None)
    with caplog.at_level(logging.WARNING, logger="arq"):
        worker = await _work(redis_url, note)
    assert not mark.exists()
    assert seen == [(("new",), {"limit": 3, "because": None})]
    assert (worker.jobs_complete, worker.jobs_failed) == (1, 5)
    said = [r.getMessage() for r in caplog.records if r.name.startswith("arq")]
    assert len(said) == 5 and all(DROPPED in line for line in said)
    assert all(r.exc_info is None for r in caplog.records if r.name.startswith("arq"))
    assert await queue.zcard("arq:queue") == 0  # how a person sees that it is empty
    assert not await queue.keys("arq:job:*")
    assert (await _work(redis_url, note)).jobs_failed == 0  # gone, not tried again


@pytest.mark.parametrize("bad", [
    Path("/x"), b"raw", {1: "a"}, (1, 2), {"a", "b"}, float("nan"), [{"deep": object()}]])
async def test_anything_else_fails_when_it_is_queued(queue: ArqRedis, bad: Any) -> None:
    with pytest.raises(SerializationError) as why:
        await queue.enqueue_job("note", bad)
    assert "plain JSON" in str(why.value.__cause__)
    with pytest.raises(SerializationError):
        await queue.enqueue_job("note", named=bad)
    assert await queue.zcard("arq:queue") == 0


def _plain(hint: Any) -> bool:
    if isinstance(hint, types.UnionType) or typing.get_origin(hint) is typing.Union:
        return all(_plain(h) for h in typing.get_args(hint))
    return hint in (str, int, float, bool, type(None))


def test_every_job_takes_plain_values_only() -> None:
    assert WorkerSettings.functions
    for job in WorkerSettings.functions:
        hints = typing.get_type_hints(job)
        for name in list(inspect.signature(job).parameters)[1:]:
            assert _plain(hints[name]), f"{job.__name__}({name})"


@pytest.mark.scans_whole_source
def test_every_job_queued_exists_and_goes_through_this_queue() -> None:
    known = {job.__name__ for job in WorkerSettings.functions}
    queued = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        if path.name != "work_queue.py":
            assert not re.search(r"from arq import .*create_pool|arq\.create_pool\(", text), path
        if "enqueue_job(" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "enqueue_job"):
                assert isinstance(node.args[0], ast.Constant), path
                queued.add(node.args[0].value)
    assert queued == known


def test_the_worker_reads_and_writes_the_same_way() -> None:
    real = get_kwargs(WorkerSettings)  # type: ignore[arg-type]
    assert (real["job_serializer"], real["job_deserializer"]) == (pack, unpack)
    done = pack({"s": False, "r": ValueError("odd"), "a": [], "k": {}})
    assert b"odd" in done
