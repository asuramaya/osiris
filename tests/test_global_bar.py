"""The bar at the bottom of every page: one flat read, each part on its own. A part that cannot be
read is left out and named in `unreadable`, never shown as zero, and never hides the others."""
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
    with pytest.raises(gb.Unreadable, match="backup folder"):
        gb.backup_part(tmp_path / "nowhere", NOW)
    assert gb.backup_part(tmp_path, NOW) == {
        "last_ok": None, "late": True, "detail": "There is no backup yet."}
    old, new = tmp_path / "osiris-20261201-040000.dump", tmp_path / "osiris-20261223-040000.dump"
    (tmp_path / "osiris-20261224-040000.dump.part").write_text("x")
    old.write_text("x")
    new.write_text("x")
    os.utime(old, (NOW.timestamp() - 86400 * 20,) * 2)
    os.utime(new, (NOW.timestamp() - 3600 * 8,) * 2)
    got = gb.backup_part(tmp_path, NOW)
    assert got["late"] is False and got["detail"] == "" and got["last_ok"].startswith("2026-12-24")
    os.utime(new, (NOW.timestamp() - 3600 * 40,) * 2)
    late = gb.backup_part(tmp_path, NOW)
    assert late["late"] is True and late["detail"] == "The newest backup is 40 hours old."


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
    assert (got["five_hour"], got["seven_day"]) == (41, 63)
    assert got["five_hour_resets"] and got["seven_day_resets"]
    _line(tmp_path, b, 41, 63, now - 30)    # a line without the time says none rather than guess
    assert gb.plan_part(tmp_path, now)["five_hour_resets"] is None
    for f in tmp_path.glob("*.json"):
        f.unlink()
    _line(tmp_path, a, 10, 20, now - 5 * 3600)          # hours old: not shown as current
    with pytest.raises(gb.Unreadable, match="hours ago"):
        gb.plan_part(tmp_path, now)


def test_no_readings_at_all_is_unreadable(tmp_path: Path) -> None:
    with pytest.raises(gb.Unreadable, match="No session"):
        gb.plan_part(tmp_path, time.time())


async def test_the_needs_you_number_is_the_one_figure() -> None:
    async def needs() -> dict[str, Any]:
        return {"made_of": {"live prompts": 2, "failures and seats": 1,
                            "open threads waiting on you": 3,
                            "open threads yours by default": 40}}

    assert await gb.needs_you_part(needs) == 6      # needs.needs_count: defaults are not counted

    async def broken() -> dict[str, Any]:
        return {}

    with pytest.raises(gb.Unreadable):
        await gb.needs_you_part(broken)


async def test_an_unreadable_part_is_named_and_left_out_never_zero(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken() -> dict[str, Any]:
        raise RuntimeError("no")

    async def slow() -> list[dict[str, str]]:
        await asyncio.sleep(5)
        return []

    async def agents() -> dict[str, Any]:
        return {"working": 2, "idle": 1}

    async def needs() -> dict[str, Any]:
        return {"made_of": {"live prompts": 1, "failures and seats": 0,
                            "open threads waiting on you": 0,
                            "open threads yours by default": 0}}

    monkeypatch.setattr(gb, "agents_part", broken)
    monkeypatch.setattr(gb, "services_part", slow)
    monkeypatch.setattr(gb, "PART_LIMIT", 0.3)
    got = await gb.read_global(actions.pool, needs=needs, now=NOW)
    assert "working" not in got and "idle" not in got
    assert "agents" in got["unreadable"] and "services" in got["unreadable"]
    assert got["needs_you"] == 1 and got["unread"] == 0 and got["problems"] is not None
    monkeypatch.setattr(gb, "agents_part", agents)
    again = await gb.read_global(actions.pool, needs=needs, now=NOW)
    assert (again["working"], again["idle"]) == (2, 1) and "agents" not in again["unreadable"]


async def test_the_needs_part_has_more_time_than_the_others(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow_needs() -> dict[str, Any]:
        await asyncio.sleep(0.6)
        return {"made_of": {"live prompts": 3, "failures and seats": 0,
                            "open threads waiting on you": 0,
                            "open threads yours by default": 0}}

    async def quick() -> list[dict[str, str]]:
        return []

    monkeypatch.setattr(gb, "services_part", quick)
    monkeypatch.setattr(gb, "PART_LIMIT", 0.2)
    monkeypatch.setattr(gb, "NEEDS_LIMIT", 3.0)
    got = await gb.read_global(actions.pool, needs=slow_needs, now=NOW)
    # a cold start is not "could not be read"
    assert got["needs_you"] == 3 and "needs_you" not in got["unreadable"]
    monkeypatch.setattr(gb, "NEEDS_LIMIT", 0.2)
    late = await gb.read_global(actions.pool, needs=slow_needs, now=NOW)
    # still never a made-up zero
    assert "needs_you" in late["unreadable"] and "needs_you" not in late


def test_the_needs_part_limit_is_longer_than_the_rest() -> None:
    assert gb.NEEDS_LIMIT >= 12 > gb.PART_LIMIT


async def test_what_must_always_be_seen_is_in_problems(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    async def down() -> list[dict[str, str]]:
        return [{"key": "service:osiris-worker", "words": "The worker service is not running."}]

    monkeypatch.setattr(gb, "services_part", down)
    monkeypatch.setattr(gb, "backup_part", lambda **k: {
        "last_ok": None, "late": True, "detail": "There is no backup yet."})

    async def needs() -> dict[str, Any]:
        return {"made_of": {"live prompts": 0, "failures and seats": 0,
                            "open threads waiting on you": 0,
                            "open threads yours by default": 0}}

    got = await gb.read_global(actions.pool, needs=needs, now=NOW)
    keys = {p["key"] for p in got["problems"]}
    assert {"service:osiris-worker", "backup"} <= keys
    assert all(len(p["words"]) < 90 for p in got["problems"])


async def test_unread_is_one_number_for_the_bar_and_for_mail(actions: Actions) -> None:
    from src.orchestrator import messages
    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    await send_message(actions.pool, from_agent="agent:aaaa1111", from_project="osiris",
                       to_project=OPERATOR_ADDR, body="A letter", grade="fyi")
    await send_message(actions.pool, from_agent="cron:report", from_project=None,
                       to_project=OPERATOR_ADDR, body="A scheduled report", grade="fyi")
    bar = await gb.unread_part(actions.pool)
    listed = await messages.list_exchanges(actions.pool, messages.Names(), which="mine")
    # a letter to the operator counts; an automatic report does not
    assert bar == 1 and listed["waiting"] == 1 and await messages.unread_count(actions.pool) == 1


def test_the_bar_says_the_newest_copy_that_counts() -> None:
    dump = {"last_ok": "2026-12-23T20:00:00+00:00", "late": False, "detail": ""}
    sent = {"last_ok": "2026-12-24T11:48:00+00:00", "late": False, "detail": ""}
    got = gb.newest_copy(dump, sent, NOW)
    assert got["last_ok"] == "2026-12-24T11:48:00+00:00" and got["late"] is False
    old = {"last_ok": "2026-12-20T00:00:00+00:00", "late": True, "detail": "x"}
    still = gb.newest_copy(old, {"last_ok": None, "late": True, "detail": "n"}, NOW)
    assert still["last_ok"] == "2026-12-20T00:00:00+00:00" and still["late"] is True
    none = {"last_ok": None, "late": True, "detail": "d"}
    assert gb.newest_copy(none, none, NOW)["last_ok"] is None


async def test_the_route_is_private_and_kept_ready(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def get(host: str = "127.0.0.1", **h: str) -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011", timeout=30) as c:
            return await c.get("/global", headers=h)

    ok = await get()
    body = ok.json()
    assert ok.status_code == 200 and {"problems", "unreadable", "needs_you", "unread"} <= set(body)
    assert (await get(host="10.0.0.9")).status_code == 403
    assert (await get(origin="https://evil.example")).status_code == 403
    t = time.time()
    await get()
    assert time.time() - t < 1.0      # the second read is the kept one
    await app.state.warm.close()


async def test_a_read_asked_by_several_readers_is_done_once_and_forgotten_on_a_change() -> None:
    """WarmCache.cached: the list, the details and the bar ask for the same thing within seconds."""
    import asyncio

    from src.api.warm_cache import WarmCache

    cache = WarmCache()
    calls = 0

    async def slow() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return calls

    # readers who ask while it is being read share that one reading
    a, b, c = await asyncio.gather(*(cache.cached("k", slow, ttl=5) for _ in range(3)))
    assert (a, b, c, calls) == (1, 1, 1, 1)
    assert await cache.cached("k", slow, ttl=5) == 1 and calls == 1       # still young
    assert await cache.cached("k", slow, ttl=0) == 2 and calls == 2       # too old: read again
    cache.clear()                                                          # a button was pressed
    assert await cache.cached("k", slow, ttl=5) == 3 and calls == 3

    async def broken() -> int:
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):
        await cache.cached("bad", broken, ttl=5)
    assert await cache.cached("bad", slow, ttl=5) == 4                     # an error is never kept
    await cache.close()


async def test_the_polled_routes_read_once_for_readers_in_the_same_seconds(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.orchestrator.agent_roles as roles_mod
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    seen = 0
    real = roles_mod.read_roles

    async def counting(pool: object) -> dict[str, object]:
        nonlocal seen
        seen += 1
        return await real(pool)  # type: ignore[arg-type,no-any-return]

    monkeypatch.setattr(roles_mod, "read_roles", counting)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011", timeout=60) as c:
        first = (await c.get("/agents/roles")).json()
        again = (await c.get("/agents/roles")).json()
        work1 = (await c.get("/work?limit=1")).json()
        work2 = (await c.get("/work?limit=1")).json()
        other = await c.get("/work?limit=2")
        assert first == again == {"roles": {}} and work1 == work2 and other.status_code == 200
        assert seen == 1                      # two readers, one reading
        await c.post("/console/list", json={"list": {"sort": "name"}},
                     headers={"origin": "http://127.0.0.1:8011"})   # a write forgets everything
        await c.get("/agents/roles")
        assert seen == 2
    await app.state.warm.close()


async def test_the_kept_answers_do_not_pile_up_when_many_different_reads_are_asked() -> None:
    from src.api.warm_cache import WarmCache

    cache = WarmCache()

    async def one() -> int:
        return 1

    for i in range(200):
        await cache.cached(("work", i), one, ttl=5)
    assert len(cache._ttl) <= 200
    for key in list(cache._ttl):                       # all of them are old now
        cache._ttl[key] = (cache._ttl[key][0] - 120, 1)
    await cache.cached(("work", "new"), one, ttl=5)
    assert len(cache._ttl) == 1
    await cache.close()
