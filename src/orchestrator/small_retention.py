"""Retention for a small install, which has no worker to do it.

The worker prunes two append-only tables on its daily heartbeat (outbox 30 days, audit_log 90,
see retention.py and arq_worker.retention_heartbeat). A small install runs without the worker,
so nothing pruned them: they only grew. This runs the same retention, with the same ages and
the same brake, from the program that is up (the console, the memory server): some minutes
after it starts, then once a day. Under a database lock, so two programs never do it together;
and never when a worker is there (a queue address is set), because the worker does it.
ONE DIFFERENCE, and why: the worker only removes outbox rows it has published or claimed. With
no worker nothing ever does either, so the outbox rows of a small install are removed by age
alone (the same 30 days). When it removed something it leaves a line on the person's desk."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import asyncpg

from src.orchestrator.retention import (
    OUTBOX_RETENTION_DAYS,
    audit_log_retention,
    outbox_retention_by_age,
    receipt_line,
)

_log = logging.getLogger("osiris.small_retention")

FIRST_AFTER_SECS = 600.0       # some minutes after a start: a restart must not delay it a day
EVERY_SECS = 86400.0
TICK_SECS = 120.0              # the most one run spends deleting (the worker's own bound)
LOCK_KEY = "osiris-small-retention"


async def run_once(pool: asyncpg.Pool, *, redis_url: str) -> dict[str, Any] | None:
    """Prune once. None when it did not run: a worker is there, the setting is off, the disk
    brake says wait, or another program holds the lock. Otherwise what was deleted."""
    from src.orchestrator.disk_brake import pause_reason
    from src.orchestrator.settings_service import settings_with_overlay
    from src.work_queue import queue_wanted

    if queue_wanted(redis_url):
        return None                                   # a worker is there: it prunes
    if not (await settings_with_overlay(pool)).osiris_retention_heartbeat_enabled:
        return None
    if await pause_reason(pool, "retention"):
        return None
    async with pool.acquire() as conn, conn.transaction():
        # held for the whole run on this one connection, released by the end of the transaction
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock(hashtext($1))", LOCK_KEY):
            return None
        out: dict[str, Any] = {}
        out["outbox"] = await outbox_retention_by_age(
            pool, days=OUTBOX_RETENTION_DAYS, max_seconds=TICK_SECS)
        out["audit_log"] = await audit_log_retention(
            pool, days=90, execute=True, max_seconds=TICK_SECS)
    _log.info("retention (small install): outbox %s rows, audit_log %s rows deleted",
              out["outbox"]["deleted"], out["audit_log"]["deleted"])
    await _receipt(pool, out)
    return out


async def _receipt(pool: asyncpg.Pool, out: dict[str, Any]) -> None:
    """A line on the person's desk, in the worker's words, only when something was removed: this
    runs after every start of two programs, and "nothing was due" each time is noise (the log
    has it). The desk being unreachable never sinks the run."""
    from src.orchestrator.mailbox import send_message

    if not any(r["deleted"] for r in out.values()):
        return
    lines = [receipt_line(t, r["deleted"], r["cutoff"], days=r["days"], finished=r["finished"])
             for t, r in out.items()]
    with contextlib.suppress(Exception):
        await send_message(
            pool, from_agent="cron:retention_heartbeat", from_project="osiris",
            to_project="operator", body="retention: " + "; ".join(lines),
            desk_kind="fyi", dedup_window_secs=3600)


async def loop(pool: asyncpg.Pool, *, redis_url: str, first_after: float = FIRST_AFTER_SECS,
               every: float = EVERY_SECS) -> None:
    """Forever: wait, prune, wait a day. A failed round is logged and tried again tomorrow."""
    await asyncio.sleep(first_after)
    while True:
        try:
            await run_once(pool, redis_url=redis_url)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - housekeeping never takes a server down
            _log.warning("retention (small install) failed; tried again tomorrow", exc_info=True)
        await asyncio.sleep(every)


def start(pool: asyncpg.Pool, redis_url: str) -> asyncio.Task[None] | None:
    """The task, or None when a worker is there (nothing to start)."""
    from src.work_queue import queue_wanted

    if queue_wanted(redis_url):
        return None
    return asyncio.create_task(loop(pool, redis_url=redis_url))


async def stop(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
