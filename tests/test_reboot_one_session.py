"""After a restart of the computer the console's start and a terminal's start of the same seat,
a moment apart, give ONE session: never a copy, and each of the two is told the truth.

The computer has just restarted: no process runs, the service's roster is empty, the seat's old
session lies on disk. The operator presses start in the console; a moment later, while that start
is still being made (Claude Code answers slowly after a restart), the same session is opened from a
terminal (`osiris resume`). A made-up Claude Code stands in for the real one: its roster fills when
a body is started and nothing else, and every start is counted. What is checked is what happens,
never how long it takes."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import resume_account
from src.orchestrator import trigger as trigger_module
from src.orchestrator.home_start import start

from tests.test_trigger import (
    _OLD_ACCT,
    FULL_SID,
    _lineage_holder_with_truncated_session,
    _managed_pair,
    _office,
    _owned_turns,
    _settings,
)


async def test_a_start_from_the_console_and_one_from_a_terminal_make_one_session(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(resume_account, "current_account_uuid", lambda home=None: _OLD_ACCT)
    sense, _ = await _lineage_holder_with_truncated_session(
        actions, tmp_path, agent_id="agent:rebootaa")
    (sense / "-repo-demo" / f"{FULL_SID}.jsonl").write_bytes(
        _owned_turns(5).replace(b"AGENT", b"agent:rebootaa"))
    seat, _m = await _managed_pair(
        actions, worker_agent="agent:rebootaa", manager_agent="agent:hm-rebootaa",
        worker_handle="Rebootaa", house="osiris")
    office = "/tmp/rebootaa-office"
    await _office(actions, seat, office)

    # the made-up Claude Code: the roster is empty (the restart), a body is started slowly and
    # then stands in the roster under the session it continued
    roster: list[dict[str, Any]] = []
    started: list[dict[str, Any]] = []

    async def agents_json(*, cwd: str | None = None,
                          include_completed: bool = False) -> list[dict[str, Any]]:
        return [r for r in roster if cwd is None or r["cwd"] == cwd]

    async def resume_spawn(repo: str, prompt: str = "", **kw: Any) -> str:
        started.append({"repo": repo, "prompt": prompt, **kw})
        await asyncio.sleep(0.4)             # the answer of Claude Code after a restart
        roster.append({"sessionId": kw.get("resume_session") or FULL_SID, "cwd": repo,
                       "state": "working", "id": FULL_SID[:8]})
        return str(kw.get("resume_session") or FULL_SID)

    async def clear_stale(job_dir_key: str) -> bool:
        return False

    settings = _settings(enabled=True, sense=str(sense))

    async def resume(acts: Actions, **kw: Any) -> dict[str, Any]:
        kw.pop("resume_spawn", None)
        return await trigger_module.resume_seat(
            acts, settings=settings, agents_json=agents_json, resume_spawn=resume_spawn,
            clear_stale_record=clear_stale, **kw)

    async def launch(acts: Actions, **kw: Any) -> dict[str, Any]:
        return await trigger_module.launch_seat(
            acts, settings=settings, agents_json=agents_json, spawn=resume_spawn, **kw)

    async def terminal() -> dict[str, Any]:
        await asyncio.sleep(0.1)             # a moment after the console's press
        return await resume(actions, caller="operator", target="Rebootaa",
                            message="from the terminal", operator_authorized=True)

    console, term = await asyncio.gather(
        start(actions.pool, seat, "from the console", launch=launch, resume=resume),
        terminal())

    # one body was started, one session stands in the roster, nothing is a copy
    assert len(started) == 1, started
    assert [r["sessionId"] for r in roster] == [FULL_SID], roster
    # the console is told that it continued the session; the terminal is not told that IT did
    assert console["ok"] is True and console["how"] == "resumed", console
    assert term.get("status") == "refused-occupied" and term.get("body_exists") is True, term
    assert "already running" in term["detail"] and "nothing was started" in term["detail"], term
    # no message is lost: the console's went with the start, the terminal's went to the body as mail
    said = [r["body"] for r in await actions.pool.fetch(
        "SELECT body FROM fleet_messages WHERE to_agent = $1 ORDER BY id", seat)]
    assert any("from the console" in b for b in said) and any(
        "from the terminal" in b for b in said), said
    assert term.get("message_id") is not None
