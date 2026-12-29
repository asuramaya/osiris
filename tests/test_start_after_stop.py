# ruff: noqa: E501
"""Start right after Stop: a body is running when the program's own list says so, or a launch of it
is under way; a chat file written a moment ago (a Stop writes to it) is not a running body."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import census, launch_tickets, trigger
from src.orchestrator.mounts import save_mount
from src.orchestrator.seats import ensure_seat


async def _seat(actions: Actions, tmp_path: Path, handle: str) -> tuple[str, Path]:
    office = tmp_path / handle
    office.mkdir()
    seat = str((await ensure_seat(actions, house="osiris", handle=handle, anchor_cwd=str(office), source="test"))["seat_id"])
    return seat, office


async def _empty(**kw: Any) -> list[dict[str, Any]]:
    return []


@pytest.fixture(autouse=True)
def _no_process_in_any_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(census, "live_bodies_by_cwd", lambda: {})


async def test_a_start_right_after_a_stop_goes_through(actions: Actions, tmp_path: Path) -> None:
    seat, office = await _seat(actions, tmp_path, "stopped")
    # the stop wrote to its chat: the mount reads as seen a second ago
    await save_mount(actions.pool, job_dir="/tmp/jobs/stopped-job", agent_id="agent:stopped-body", project="p", cwd=str(office), model=None, session_key=None)
    twin = await trigger._launch_twin_check(actions.pool, _empty, str(office), seat_id=seat, handle="stopped")
    assert twin["roster_ok"] and twin["harness"] is None and twin["mounts"] is None and twin["ghost_mount"] is not None
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "stopped") is True


async def test_a_body_in_the_list_is_one_body_and_an_unreadable_list_keeps_the_old_wait(actions: Actions, tmp_path: Path) -> None:
    import os

    seat, office = await _seat(actions, tmp_path, "listed")
    await save_mount(actions.pool, job_dir="/tmp/jobs/listed-job", agent_id="agent:listed-body", project="p", cwd=str(office), model=None, session_key=None)

    async def listed(**kw: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(), "name": "[OS] listed", "cwd": str(office), "id": "a1b2c3d4", "sessionId": "a1b2c3d4-0000", "state": "working", "status": "idle"}]

    twin = await trigger._launch_twin_check(actions.pool, listed, str(office), seat_id=seat, handle="listed")
    assert twin["harness"] is not None
    assert await trigger._list_says_gone(actions.pool, listed, str(office), seat, "listed") is False

    async def unreadable(**kw: Any) -> list[dict[str, Any]]:
        raise OSError("the list could not be read")

    twin = await trigger._launch_twin_check(actions.pool, unreadable, str(office), seat_id=seat, handle="listed")
    assert twin["roster_ok"] is False and twin["mounts"] is not None
    assert await trigger._list_says_gone(actions.pool, unreadable, str(office), seat, "listed") is False


async def test_a_launch_under_way_is_one_body_and_a_failed_or_checked_in_one_is_not(actions: Actions, tmp_path: Path) -> None:
    seat, office = await _seat(actions, tmp_path, "starting")
    await save_mount(actions.pool, job_dir="/tmp/jobs/starting-job", agent_id="agent:starting-body", project="p", cwd=str(office), model=None, session_key=None)
    ticket = await launch_tickets.open_ticket(actions.pool, seat_id=seat, agent_id="agent:starting-new", office=str(office), project="p")
    twin = await trigger._launch_twin_check(actions.pool, _empty, str(office), seat_id=seat, handle="starting")
    assert twin["mounts"] is not None and twin["ghost_mount"] is None
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "starting") is False
    await launch_tickets.fail_ticket(actions.pool, ticket)
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "starting") is True


async def test_two_starts_at_once_make_one_body(actions: Actions, tmp_path: Path) -> None:
    """The first start opens its ticket before anything else is looked at by the second."""
    seat, office = await _seat(actions, tmp_path, "twice")
    await save_mount(actions.pool, job_dir="/tmp/jobs/twice-job", agent_id="agent:twice-body", project="p", cwd=str(office), model=None, session_key=None)
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "twice") is True
    await launch_tickets.open_ticket(actions.pool, seat_id=seat, agent_id="agent:twice-new", office=str(office), project="p")
    results = await asyncio.gather(*[trigger._list_says_gone(actions.pool, _empty, str(office), seat, "twice") for _ in range(2)])
    assert results == [False, False]       # the second start meets the first one's ticket


async def test_two_real_launches_at_once_spawn_one_body(actions: Actions, tmp_path: Path) -> None:
    from tests.test_trigger import _fake_agents_json, _fake_spawn, _managed_pair, _office

    worker, _manager = await _managed_pair(actions, worker_agent="agent:two01", manager_agent="agent:twom01", worker_handle="Twice", house="harbor")
    office = tmp_path / "twice-office"
    office.mkdir()
    await _office(actions, worker, str(office))
    spawned: list[dict[str, Any]] = []
    spawn, roster = _fake_spawn(spawned), _fake_agents_json([[]])
    first, second = await asyncio.gather(*[
        trigger.launch_seat(actions, caller="agent:twom01", target=worker, spawn=spawn, agents_json=roster) for _ in range(2)])
    assert len(spawned) == 1
    assert sorted([first["status"], second["status"]]) == ["already-live", "launched"]


def _proc(root: Path, pid: int, argv: list[str], open_files: list[str] | None = None) -> None:
    folder = root / str(pid)
    (folder / "fd").mkdir(parents=True)
    (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    for n, target in enumerate(open_files or []):
        (folder / "fd" / str(n)).symlink_to(target)


def test_a_session_in_the_persons_own_terminal_counts_as_a_body(tmp_path: Path) -> None:
    sid = "9a8b7c6d-1111-4222-8333-444455556666"
    mine = {sid, sid[:8]}
    root = tmp_path / "proc"
    root.mkdir()
    assert trigger._terminal_body_runs(mine, root) is False
    assert trigger._terminal_body_runs(set(), root) is False
    _proc(root, 11, ["claude", "--resume", "ffff0000-0000-4000-8000-000000000000"])        # another seat's session
    _proc(root, 12, ["bash", "-c", f"echo {sid}"])                                          # not the program
    _proc(root, 13, ["claude", "agents", "--json"], ["/home/x/.claude/projects/p/other.jsonl"])
    assert trigger._terminal_body_runs(mine, root) is False
    _proc(root, 14, ["claude", "--resume", sid])                                             # named in its command line
    assert trigger._terminal_body_runs(mine, root) is True


def test_the_chat_file_held_open_counts_too(tmp_path: Path) -> None:
    sid = "9a8b7c6d-1111-4222-8333-444455556666"
    root = tmp_path / "proc"
    root.mkdir()
    _proc(root, 21, ["node", "/usr/lib/claude/cli.js"], [f"/home/x/.claude/projects/p/{sid}.jsonl"])
    assert trigger._terminal_body_runs({sid, sid[:8]}, root) is True


async def test_a_listed_nowhere_terminal_session_blocks_a_start(actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seat, office = await _seat(actions, tmp_path, "terminal")
    await save_mount(actions.pool, job_dir="/home/x/.claude/jobs/9a8b7c6d", agent_id="agent:terminal-body", project="p", cwd=str(office), model=None, session_key=None)
    monkeypatch.setattr(trigger, "_seat_sessions", lambda pool, seat_id: _async({"9a8b7c6d"}))
    monkeypatch.setattr(trigger, "_terminal_body_runs", lambda sessions, proc_root=None: True)
    twin = await trigger._launch_twin_check(actions.pool, _empty, str(office), seat_id=seat, handle="terminal")
    assert twin["mounts"] is not None and twin["ghost_mount"] is None
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "terminal") is False
    monkeypatch.setattr(trigger, "_terminal_body_runs", lambda sessions, proc_root=None: False)
    assert await trigger._list_says_gone(actions.pool, _empty, str(office), seat, "terminal") is True


async def _async(value: Any) -> Any:
    return value
