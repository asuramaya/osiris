"""The bar at the bottom of every page: each part is read on its own, says so in plain words when it
cannot be read, and never hides the others."""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import global_bar as gb

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def test_the_newest_dump_and_whether_it_is_late(tmp_path: Path) -> None:
    assert gb.backup_part(tmp_path / "nowhere", NOW)["error"].startswith("The backup folder")
    assert gb.backup_part(tmp_path, NOW)["state"] == "none"
    old, new = tmp_path / "osiris-20261201-040000.dump", tmp_path / "osiris-20261223-040000.dump"
    (tmp_path / "osiris-20261224-040000.dump.part").write_text("x")
    old.write_text("x")
    new.write_text("x")
    os.utime(old, (NOW.timestamp() - 86400 * 20,) * 2)
    os.utime(new, (NOW.timestamp() - 3600 * 8,) * 2)
    got = gb.backup_part(tmp_path, NOW)
    assert got["state"] == "ok" and got["age_seconds"] == 8 * 3600
    os.utime(new, (NOW.timestamp() - 3600 * 40,) * 2)
    assert gb.backup_part(tmp_path, NOW)["state"] == "late"


def _line(folder: Path, sid: str, five: int | None, seven: int | None, at: float,
          limits: dict[str, Any] | None = None) -> None:
    sig = json.dumps(["/x", "model", 10, 200000, [five, seven], ""])
    (folder / f"{sid}.json").write_text(json.dumps(
        {"ts": at, "sig": sig, "out": "ctx 10%", **({"limits": limits} if limits else {})}))


def test_the_plans_use_comes_from_the_newest_line_with_its_reset_times(tmp_path: Path) -> None:
    a, b = "0a1b2c3d-0000-4000-8000-000000000001", "0a1b2c3d-0000-4000-8000-000000000002"
    now = time.time()
    _line(tmp_path, a, 10, 20, now - 600)
    _line(tmp_path, b, 41, 63, now - 30, {"five_hour": {"resets_at": now + 3600},
                                           "seven_day": {"resets_at": now + 86400}})
    got = gb.plan_part(tmp_path, now)
    assert got["five_hour"]["used_percent"] == 41 and got["seven_day"]["used_percent"] == 63
    assert got["five_hour"]["resets_at"] is not None and got["seven_day"]["resets_at"] is not None
    # a line that did not carry the time says nothing rather than guessing one
    _line(tmp_path, b, 41, 63, now - 30)
    assert gb.plan_part(tmp_path, now)["five_hour"]["resets_at"] is None
    # a reading from hours ago is not shown as now
    old = time.time() - 5 * 3600
    for f in tmp_path.glob("*.json"):
        f.unlink()
    _line(tmp_path, a, 10, 20, old)
    assert "hours ago" in gb.plan_part(tmp_path, now)["error"]


def test_no_readings_at_all_is_said_plainly(tmp_path: Path) -> None:
    assert "No session" in gb.plan_part(tmp_path, time.time())["error"]
    assert "No session" in gb.plan_part(tmp_path / "missing", time.time())["error"]


async def test_the_needs_you_count_is_homes_own_list() -> None:
    assert await gb.needs_you_part({"needs_you": [{}, {}, {}], "older_requests": 2}) == {
        "count": 3, "older_requests": 2}
    assert "error" in await gb.needs_you_part({})


async def test_one_part_failing_never_hides_the_others(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken() -> dict[str, Any]:
        raise RuntimeError("no")

    async def slow() -> dict[str, Any]:
        await asyncio.sleep(5)
        return {}

    async def agents() -> dict[str, Any]:
        return {"working": 2, "idle": 1, "total": 3}

    monkeypatch.setattr(gb, "agents_part", broken)
    monkeypatch.setattr(gb, "services_part", slow)
    monkeypatch.setattr(gb, "PART_LIMIT", 0.3)

    async def home() -> dict[str, Any]:
        return {"needs_you": [{}], "older_requests": 0}

    got = await gb.read_global(actions.pool, home=home, now=NOW)
    assert set(got) == {"agents", "needs_you", "unread", "plan", "backup", "offload", "services",
                        "now"}
    assert got["agents"] == {"error": "This could not be read."}
    assert "too slow" in got["services"]["error"]
    assert got["needs_you"]["count"] == 1 and got["unread"]["count"] == 0
    monkeypatch.setattr(gb, "agents_part", agents)
    assert (await gb.read_global(actions.pool, home=home, now=NOW))["agents"]["working"] == 2


async def test_unread_counts_what_the_desk_counts(actions: Actions) -> None:
    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    await send_message(actions.pool, from_agent="agent:aaaa1111", from_project="osiris",
                       to_project=OPERATOR_ADDR, body="A letter", grade="fyi")
    assert (await gb.unread_part(actions.pool))["count"] == 1


async def test_the_route_is_private_and_kept_ready(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def get(host: str = "127.0.0.1", **h: str) -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011", timeout=20) as c:
            return await c.get("/global", headers=h)

    ok = await get()
    assert ok.status_code == 200 and "services" in ok.json() and "needs_you" in ok.json()
    assert (await get(host="10.0.0.9")).status_code == 403
    assert (await get(origin="https://evil.example")).status_code == 403
    t = time.time()
    await get()
    assert time.time() - t < 1.0      # the second read is the kept one
    await app.state.warm.close()
