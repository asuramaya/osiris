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
import os
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import resume_account
from src.orchestrator import trigger as trigger_module
from src.orchestrator.home_start import start
from src.orchestrator.mailbox import send_message

from tests.test_trigger import (
    _OLD_ACCT,
    FULL_SID,
    _lineage_holder_with_truncated_session,
    _managed_pair,
    _office,
    _owned_turns,
    _settings,
)


@pytest.mark.parametrize("left", [[], [{"state": "blocked"}], [{"state": "working", "pid": None}]])
async def test_a_start_from_the_console_and_one_from_a_terminal_make_one_session(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    left: list[dict[str, Any]],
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

    # the made-up Claude Code: nobody runs (the restart), though the old session may still stand in
    # the roster without a process; a body is started slowly and then stands in the roster under
    # the session it continued
    roster: list[dict[str, Any]] = [
        {"sessionId": FULL_SID, "id": FULL_SID[:8], "cwd": office, **row} for row in left]
    started: list[dict[str, Any]] = []

    async def agents_json(*, cwd: str | None = None,
                          include_completed: bool = False) -> list[dict[str, Any]]:
        return [r for r in roster if cwd is None or r["cwd"] == cwd]

    async def resume_spawn(repo: str, prompt: str = "", **kw: Any) -> str:
        started.append({"repo": repo, "prompt": prompt, **kw})
        await asyncio.sleep(0.4)             # the answer of Claude Code after a restart
        roster.clear()
        roster.append({"pid": os.getpid(),
                       "sessionId": kw.get("resume_session") or FULL_SID, "cwd": repo,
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


@pytest.mark.parametrize("gone", [{}, {"pid": None}])
async def test_a_listed_session_without_a_process_is_woken_by_mail_once(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gone: dict[str, Any],
) -> None:
    """After a restart the harness goes on listing the session as blocked, with no process. Two
    letters at the same moment start one body; the second finds it and starts none."""
    monkeypatch.setattr(resume_account, "current_account_uuid", lambda home=None: _OLD_ACCT)
    sense, _ = await _lineage_holder_with_truncated_session(
        actions, tmp_path, agent_id="agent:gonebody")
    kept = sense / "-repo-demo" / f"{FULL_SID}.jsonl"
    kept.write_bytes(_owned_turns(5).replace(b"AGENT", b"agent:gonebody"))
    os.utime(kept, (1_760_000_000, 1_760_000_000))
    seat, _m = await _managed_pair(
        actions, worker_agent="agent:gonebody", manager_agent="agent:hm-gonebody",
        worker_handle="Gonebody", house="osiris")
    await _office(actions, seat, "/tmp/gonebody-office")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, last_seen) VALUES "
        "($1, 'agent:gonebody', 'osiris', '/repo/demo', now() - interval '5 days')",
        f"/x/.claude/jobs/{FULL_SID[:8]}")
    roster: list[dict[str, Any]] = [{
        "sessionId": FULL_SID, "id": FULL_SID[:8], "cwd": "/tmp/gonebody-office",
        "name": "[OS] Gonebody", "state": "blocked", **gone}]
    started: list[str] = []

    async def agents_json(**_kw: Any) -> list[dict[str, Any]]:
        return list(roster)

    async def spawn(repo: str, prompt: str = "", **kw: Any) -> str:
        started.append(repo)
        await asyncio.sleep(0.3)
        roster[0] = {**roster[0], "pid": os.getpid(), "state": "working", "status": "busy"}
        return FULL_SID

    async def nobody(*_a: Any, **_kw: Any) -> Any:
        return None

    async def windows() -> list[dict[str, Any]]:
        return []

    sent = [await send_message(actions.pool, from_agent="agent:hm-gonebody", from_project="osiris",
                               to_agent=seat, body=words, grade="ask")
            for words in ("the first letter", "the second letter")]
    settings = _settings(enabled=True, sense=str(sense))
    got = await asyncio.gather(*(trigger_module.dispatch_dm(
        actions.pool, addressee=seat, msg_id=s["id"], sender="agent:hm-gonebody",
        settings=settings, spawn=spawn, windows=windows, jobs=nobody, nudge=nobody,
        agents_json=agents_json) for s in sent))
    assert len(started) == 1, (started, got)
    assert sum(g["mode"] == "resumed" for g in got) == 1, got
