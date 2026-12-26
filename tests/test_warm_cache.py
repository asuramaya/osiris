"""Answers the console reads every few seconds are done once for all readers, kept fresh while
anyone keeps asking, forgotten after a change, and never wrong about an error."""
from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from src.api.warm_cache import WarmCache


class Counter:
    def __init__(self) -> None:
        self.n = 0

    async def __call__(self) -> int:
        self.n += 1
        await asyncio.sleep(0)
        return self.n


async def test_many_readers_share_one_computation() -> None:
    cache, work = WarmCache(fresh=30), Counter()
    answers = await asyncio.gather(*(cache.get("k", work) for _ in range(20)))
    assert set(answers) == {1} and work.n == 1
    assert await cache.get("k", work) == 1 and work.n == 1
    assert await cache.get("other", work) == 2
    await cache.close()


async def test_it_stays_fresh_while_asked_and_stops_when_not() -> None:
    cache, work = WarmCache(fresh=0.05, idle=0.3), Counter()
    assert await cache.get("k", work) == 1
    await asyncio.sleep(0.2)
    assert (await cache.get("k", work)) >= 3        # a keeper refreshed it between the reads
    await asyncio.sleep(0.8)
    assert not cache._entries                        # nobody asked for a while: it let go
    stopped_at = work.n
    await asyncio.sleep(0.2)
    assert work.n == stopped_at
    assert await cache.get("k", work) == stopped_at + 1
    await cache.close()


async def test_a_change_makes_the_next_read_fresh() -> None:
    cache, work = WarmCache(fresh=30), Counter()
    assert await cache.get("k", work) == 1
    cache.clear()
    assert await cache.get("k", work) == 2
    # a read that was already waiting when the change landed asks again
    slow_started = asyncio.Event()

    async def slow() -> str:
        slow_started.set()
        await asyncio.sleep(0.2)
        return "old"

    async def quick() -> str:
        return "new"

    waiting = asyncio.create_task(cache.get("s", slow))
    await slow_started.wait()
    cache.clear()
    assert await asyncio.wait_for(cache.get("s", quick), 2) == "new"
    assert await asyncio.wait_for(waiting, 2) == "new"
    await cache.close()


async def test_errors_are_raised_first_and_the_last_good_answer_kept_after() -> None:
    cache = WarmCache(fresh=0.05, idle=5)
    calls = {"n": 0}

    async def flaky() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("nothing yet")
        if calls["n"] == 2:
            return "good"
        raise ValueError("broken later")

    with pytest.raises(ValueError, match="nothing yet"):
        await cache.get("k", flaky)
    await asyncio.sleep(0.12)                          # the keeper tries again by itself
    assert await cache.get("k", flaky) == "good"
    await asyncio.sleep(0.2)
    assert await cache.get("k", flaky) == "good"      # later failures do not lose it
    await cache.close()


async def test_a_write_clears_what_the_pages_were_showing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from src.api.warm_cache import ClearOnWrite

    app = FastAPI()
    app.state.warm = WarmCache(fresh=30)
    app.add_middleware(ClearOnWrite)
    work = Counter()

    @app.get("/read")
    async def read() -> dict[str, Any]:
        return {"n": await app.state.warm.get("k", work)}

    @app.post("/write")
    @app.post("/sessions/{job}/looked")
    async def write() -> dict[str, bool]:
        return {"ok": True}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1:8011") as c:
        assert (await c.get("/read")).json() == {"n": 1}
        assert (await c.get("/read")).json() == {"n": 1}
        # an open conversation notes every few seconds how far it was read: that changes no page
        assert (await c.post("/sessions/one/looked")).status_code == 200
        assert (await c.get("/read")).json() == {"n": 1}
        assert (await c.post("/write")).status_code == 200
        assert (await c.get("/read")).json() == {"n": 2}
    await app.state.warm.close()
