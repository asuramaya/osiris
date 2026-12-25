"""A small install prunes outbox and audit_log itself, as the worker would, and only then."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from src.actions.core import Actions
from src.orchestrator import small_retention as sr


async def _put(actions: Actions, table: str, age_days: int, **cols: str) -> None:
    if table == "outbox":
        await actions.pool.execute(
            "INSERT INTO outbox (event_type, payload, created_at, published_at) "
            "VALUES ('t', '{}'::jsonb, now() - make_interval(days => $1), $2)",
            age_days, None if cols.get("unpublished") else datetime.now(UTC))
    else:
        await actions.pool.execute(
            "INSERT INTO audit_log (action, actor, payload, created_at) "
            "VALUES ('x', 'a', '{}'::jsonb, now() - make_interval(days => $1))", age_days)


async def _count(actions: Actions, table: str) -> int:
    return int(await actions.pool.fetchval(f"SELECT count(*) FROM {table}"))


async def test_old_rows_go_young_stay_and_unpublished_stay(actions: Actions) -> None:
    await actions.pool.execute("DELETE FROM outbox")
    await actions.pool.execute("DELETE FROM audit_log")
    await _put(actions, "outbox", 45)                       # old and published: goes
    await _put(actions, "outbox", 2)                        # young: stays
    await _put(actions, "outbox", 90, unpublished="1")      # old but nobody delivered it: stays
    await _put(actions, "audit_log", 120)                   # older than 90 days: goes
    await _put(actions, "audit_log", 10)                    # stays
    out = await sr.run_once(actions.pool, redis_url="")
    assert out is not None and out["outbox"]["deleted"] == 1 and out["audit_log"]["deleted"] == 1
    assert await _count(actions, "outbox") == 2 and await _count(actions, "audit_log") == 1


async def test_a_full_install_does_not_run_it(actions: Actions) -> None:
    await actions.pool.execute("DELETE FROM outbox")
    await _put(actions, "outbox", 45)
    assert await sr.run_once(actions.pool, redis_url="redis://127.0.0.1:6379/0") is None
    assert await _count(actions, "outbox") == 1             # the worker's job, not ours
    assert sr.start(actions.pool, "redis://127.0.0.1:6379/0") is None


async def test_two_programs_never_prune_together(actions: Actions) -> None:
    await actions.pool.execute("DELETE FROM outbox")
    await _put(actions, "outbox", 45)
    async with actions.pool.acquire() as other, other.transaction():
        assert await other.fetchval("SELECT pg_try_advisory_xact_lock(hashtext($1))", sr.LOCK_KEY)
        assert await sr.run_once(actions.pool, redis_url="") is None   # the other one is at it
        assert await _count(actions, "outbox") == 1
    assert await sr.run_once(actions.pool, redis_url="") is not None   # lock free: it runs


async def test_the_loop_runs_after_the_first_wait_and_stops_when_cancelled(
        actions: Actions) -> None:
    await actions.pool.execute("DELETE FROM outbox")
    await _put(actions, "outbox", 45)
    task = asyncio.create_task(sr.loop(actions.pool, redis_url="", first_after=0.05, every=3600))
    for _ in range(100):
        await asyncio.sleep(0.05)
        if await _count(actions, "outbox") == 0:
            break
    assert await _count(actions, "outbox") == 0
    await sr.stop(task)
    assert task.cancelled() or task.done()
