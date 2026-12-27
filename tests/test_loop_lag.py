"""The loop-lag sampler names the code that blocks the event loop."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import pytest
from src.orchestrator import loop_lag, work
from src.orchestrator.loop_lag import LoopLag


def _blocking_wait(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pass


async def test_a_blocked_loop_is_reported_with_the_blocking_function() -> None:
    lag = LoopLag(threshold_ms=100, interval_ms=20, sample_ms=10)
    lag.start()
    try:
        await asyncio.sleep(0.1)  # heartbeat established
        _blocking_wait(0.5)       # the loop cannot tick for half a second
        await asyncio.sleep(0.2)  # let the watcher see it recover
    finally:
        lag.stop()
    snap = lag.snapshot()
    assert snap["stalls"] == 1
    assert 300 <= snap["worst_ms"] <= 900
    assert "_blocking_wait" in snap["top_sites"][0]["site"]
    assert snap["top_sites"][0]["blocked_ms"] >= 200


async def test_an_idle_loop_reports_nothing() -> None:
    lag = LoopLag(threshold_ms=100, interval_ms=20, sample_ms=10)
    lag.start()
    try:
        for _ in range(10):
            await asyncio.sleep(0.03)
    finally:
        lag.stop()
    assert lag.snapshot()["stalls"] == 0


async def _said(caplog: pytest.LogCaptureFixture, say: bool, stands: int = 1) -> list[str]:
    caplog.set_level(logging.WARNING, logger="osiris.stall")
    lag = LoopLag(threshold_ms=100, interval_ms=20, sample_ms=10, say=say)
    lag.start()
    try:
        for _ in range(stands):
            await asyncio.sleep(0.1)
            work._title({"summary": f"a secret of the shed {time.monotonic()}"})
        await asyncio.sleep(0.2)
    finally:
        lag.stop()
    return [r.getMessage() for r in caplog.records if r.name == "osiris.stall"]


async def test_a_stall_is_one_line_in_the_log_that_names_our_own_function(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the names of a library's files, as a sampler sees them: nothing of ours among the innermost
    scope: dict[str, Any] = {"wait": _blocking_wait}
    exec(compile("def deep(n):\n    return deep(n - 1) if n else wait(0.4)\n",  # noqa: S102
                 "/x/site-packages/lib/inner.py", "exec"), scope)
    monkeypatch.setattr(work, "line_title", lambda *_a, **_k: scope["deep"](6) or "x")
    said = await _said(caplog, say=True)
    assert len(said) == 1 and "orchestrator/work.py:_title_of" in said[0], said
    assert "lib/inner.py:deep" in said[0] and "secret" not in said[0]


async def test_the_log_is_left_alone_unless_asked_and_is_not_filled(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(work, "line_title", lambda *_a, **_k: _blocking_wait(0.3) or "x")
    assert await _said(caplog, say=False) == []
    monkeypatch.setattr(loop_lag, "_SAID_MOST", 1)
    assert len(await _said(caplog, say=True, stands=2)) == 1
