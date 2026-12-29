# ruff: noqa: E501
"""After the computer restarted: who was at work before it, said once, started again only on a click, one after
another, each saying starting, running or why not. Everything on a throwaway database, with made-up sessions and
a made-up starter: nothing real is read or started."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.actions.core import Actions
from src.orchestrator import restart_notice as rn

BOOT = datetime(2026, 12, 28, 16, 55, tzinfo=UTC)


def _job(root: Path, sid: str, name: str, state: str, minutes_before_end: float, end: datetime) -> None:
    (root / sid).mkdir(parents=True)
    at = end - timedelta(minutes=minutes_before_end)
    (root / sid / "state.json").write_text(json.dumps(
        {"state": state, "name": f"[OS] {name}", "updatedAt": at.isoformat().replace("+00:00", "Z")}))


def _jobs(tmp: Path) -> Path:
    root = tmp / "jobs"
    end = BOOT - timedelta(minutes=2)                       # the last moment recorded before the computer went down
    _job(root, "aaaa0001", "ada", "working", 0, end)
    _job(root, "bbbb0002", "bo", "idle", 30, end)           # at work within the hour before the end
    _job(root, "cccc0003", "cy", "blocked", 59, end)
    _job(root, "dddd0004", "dee", "working", 61, end)       # before that hour: not at work before it
    _job(root, "eeee0005", "eli", "done", 5, end)           # finished its work
    _job(root, "ffff0006", "fay", "working", 10, end)       # the operator stopped it
    return root


async def _stopped(actions: Actions, sid: str, at: datetime) -> None:
    await actions.pool.execute(
        "INSERT INTO audit_log (action, actor, payload, created_at) VALUES ($1,$2,$3,$4)",
        rn.STOPPED, "operator", {"session": sid, "ok": True, "detail": "stopped"}, at)


def _nobody() -> Any:
    async def listing() -> list[dict[str, Any]]:
        return []
    return listing


async def test_the_agents_at_work_in_the_hour_before_the_end_are_named_and_the_stopped_ones_are_not(
        actions: Actions, tmp_path: Path) -> None:
    root = _jobs(tmp_path)
    await _stopped(actions, "ffff0006", BOOT - timedelta(minutes=10))
    got = await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=_nobody())
    assert got is not None
    assert [a["name"] for a in got["agents"]] == ["Ada", "Bo", "Cy"], got
    assert {a["state"] for a in got["agents"]} == {"down"} and got["restarted_at"] == BOOT.isoformat()
    # said once: the agents are remembered for this restart, so those started meanwhile do not drop out of the line
    again = await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=_nobody())
    assert again is not None and [a["id"] for a in again["agents"]] == [a["id"] for a in got["agents"]]


async def test_a_computer_that_did_not_restart_since_anybody_worked_says_nothing(
        actions: Actions, tmp_path: Path) -> None:
    root = _jobs(tmp_path)
    assert await rn.read_restart(actions.pool, boot=BOOT - timedelta(days=3), jobs_root=root, list_sessions=_nobody()) is None


async def test_the_starts_run_one_after_another_and_each_says_running_or_why_not(
        actions: Actions, tmp_path: Path) -> None:
    root = _jobs(tmp_path)
    await _stopped(actions, "ffff0006", BOOT - timedelta(minutes=10))
    up: set[str] = set()
    order: list[str] = []

    async def listing() -> list[dict[str, Any]]:
        return [{"id": s, "pid": 1} for s in up]

    async def starter(sid: str) -> tuple[bool, str]:          # a made-up starter: nothing real is started
        order.append(sid)
        await asyncio.sleep(0)
        if sid == "bbbb0002":
            return False, "no room on this computer"
        up.add(sid)
        return True, ""

    async def say(_job: dict[str, Any], _text: str) -> bool:
        return True

    first = await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=listing)
    assert first is not None
    ids = [a["id"] for a in first["agents"]]
    assert order == [] and not first["busy"]                  # nothing is started by itself
    task = rn.begin(actions.pool, BOOT.isoformat(), ids, respawn=starter, list_sessions=listing, jobs_root=root, say=say, wait=0)
    await asyncio.wait_for(task, timeout=30)
    assert order == ["aaaa0001", "bbbb0002", "cccc0003"]         # in turn, never together
    got = await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=listing)
    assert got is not None
    states = {a["name"]: (a["state"], a["detail"]) for a in got["agents"]}
    assert states["Ada"][0] == "running" and states["Cy"][0] == "running"
    assert states["Bo"][0] == "failed" and "no room on this computer" in states["Bo"][1]
    up.add("bbbb0002")                                         # the last one runs too: the line goes
    assert await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=listing) is None


async def test_putting_the_line_off_takes_it_away_for_this_restart_only(
        actions: Actions, tmp_path: Path) -> None:
    root = _jobs(tmp_path)
    assert await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=_nobody()) is not None
    assert (await rn.put_off(actions.pool, BOOT.isoformat()))["ok"]
    assert await rn.read_restart(actions.pool, boot=BOOT, jobs_root=root, list_sessions=_nobody()) is None
    other = BOOT + timedelta(days=2)                           # a later restart is said again, with who was at work then
    _job(root, "a0070007", "gus", "working", 0, other - timedelta(minutes=1))
    said = await rn.read_restart(actions.pool, boot=other, jobs_root=root, list_sessions=_nobody())
    assert said is not None and [a["name"] for a in said["agents"]] == ["Gus"]


async def test_the_routes_only_answer_this_console_and_start_nobody_by_themselves(
        actions: Actions, tmp_path: Path, monkeypatch: Any) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    root = _jobs(tmp_path)
    monkeypatch.setattr(rn, "JOBS", root, raising=False)
    monkeypatch.setattr(rn, "boot_time", lambda *_: BOOT)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = "http://127.0.0.1:8011"

    async def call(method: str, path: str, host: str = "127.0.0.1", **kw: Any) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=here) as c:
            return await c.request(method, path, **kw)

    other = await call("POST", "/home/restart/later", host="203.0.113.5", json={"boot": BOOT.isoformat()},
                       headers={"origin": "https://evil.example"})
    assert other.status_code in (401, 403)                      # not this console on this machine
    done = await call("POST", "/home/restart/later", json={"boot": BOOT.isoformat()})
    assert done.status_code == 200 and done.json() == {"ok": True}
