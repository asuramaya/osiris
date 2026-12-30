"""The buttons on Home: what each may do, what it refuses, and that it says so. Nothing here
starts a real session: Claude Code's own list, restart and message calls are stand-ins."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator.home import needs_you, read_home, sessions
from src.orchestrator.home_actions import answer, resume, send
from src.orchestrator.mailbox import read_desk, send_message
from src.orchestrator.seats import bind_holder, ensure_seat

A, B = "aaaa1111", "bbbb2222"


class Claude:
    """Claude Code as Home sees it: which sessions run, and what was done to them."""

    def __init__(self, running: list[str] | None = None, *, starts: bool = True) -> None:
        self.running: list[str] | None = running if running is not None else []
        self.starts, self.restarted, self.said = starts, [], []  # type: ignore[var-annotated]

    async def list(self) -> list[dict[str, Any]]:
        from src.orchestrator.trigger import HarnessListUnreadable
        if self.running is None:
            raise HarnessListUnreadable("no answer")
        return [{"id": i, "pid": 1, "sessionId": f"{i}-0000", "status": "idle"}
                for i in self.running]

    async def respawn(self, session: str) -> tuple[bool, str]:
        self.restarted.append(session)
        if self.starts and self.running is not None:
            self.running.append(session)
        return self.starts, "" if self.starts else "no such version"

    async def find(self, ids: set[str]) -> dict[str, Any] | None:
        return next(({"short": i} for i in ids if i in (self.running or [])), None)

    async def say(self, job: dict[str, Any], text: str) -> bool:
        self.said.append((job["short"], text))
        return True


@pytest.fixture
def jobs(tmp_path: Path) -> Path:
    for sid, state in ((A, "working"), (B, "done")):
        (tmp_path / sid).mkdir()
        (tmp_path / sid / "state.json").write_text(json.dumps({"state": state, "name": sid}))
    return tmp_path


async def _press(actions: Actions, ids: list[str], claude: Claude, jobs: Path) -> Any:
    return await resume(
        actions.pool, ids, list_sessions=claude.list, respawn=claude.respawn,
        find_job=claude.find, say=claude.say, jobs_root=jobs, wait=0)


async def _mounted(actions: Actions, session: str, agent: str, seat: str | None = None) -> None:
    await actions.create_or_find_object("Agent", agent, "test")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, project, agent_id, seat_id, last_seen) "
        "VALUES ($1, '/w', 'osiris', $2, $3, now())",
        f"/home/x/.claude/jobs/{session}", agent, seat)


async def test_a_session_cut_off_mid_work_carries_on_and_a_finished_one_waits(
    actions: Actions, jobs: Path,
) -> None:
    claude = Claude()
    got = await _press(actions, [A, B, A], claude, jobs)
    assert [(r["id"], r["ok"]) for r in got] == [(A, True), (B, True)]
    assert claude.restarted == [A, B]                       # each once, whatever was posted
    assert [s for s, _ in claude.said] == [A] and "carry on" in claude.said[0][1].lower()
    assert "waits for you" in got[1]["detail"]


async def test_a_running_session_is_never_restarted(actions: Actions, jobs: Path) -> None:
    claude = Claude([A])
    got = await _press(actions, [A], claude, jobs)
    assert claude.restarted == [] and "already running" in got[0]["detail"]
    claude.running = None                                   # the list cannot be read: not sure
    got = await _press(actions, [A], claude, jobs)
    assert claude.restarted == [] and not got[0]["ok"] and "may still be" in got[0]["detail"]


async def test_a_restart_that_did_not_happen_is_not_called_one(
    actions: Actions, jobs: Path,
) -> None:
    got = await _press(actions, [A, "cccc3333"], Claude(starts=False), jobs)
    assert [r["ok"] for r in got] == [False, False]
    assert "no such version" in got[0]["detail"] and "no longer knows" in got[1]["detail"]


async def test_one_agent_never_runs_twice_nor_takes_a_seat_back(
    actions: Actions, jobs: Path,
) -> None:
    await _mounted(actions, A, "agent:aaaa1111")
    await _mounted(actions, B, "agent:aaaa1111-ii")
    claude = Claude([B])
    got = await _press(actions, [A], claude, jobs)
    assert claude.restarted == [] and "already running in another session" in got[0]["detail"]

    seat = (await ensure_seat(actions, house="osiris", handle="Ada", source="test"))["seat_id"]
    await actions.create_or_find_object("Agent", "agent:dddd4444", "test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:dddd4444")
    await actions.pool.execute("UPDATE agent_mounts SET seat_id=$1", seat)
    got = await _press(actions, [A], Claude(), jobs)
    assert not got[0]["ok"] and "now runs this agent" in got[0]["detail"]


async def test_words_reach_a_running_session_or_the_operator_is_told(actions: Actions) -> None:
    claude = Claude([A])
    ok, _ = await send(A, "  look at the map  ", find_job=claude.find, say=claude.say, person=True)
    assert ok and claude.said == [(A, "look at the map")]
    for session, text in ((B, "hello"), (A, "   "), (A, "x" * 20_001)):
        ok, detail = await send(session, text, find_job=claude.find, say=claude.say, person=True)
        assert not ok and detail
    assert len(claude.said) == 1

    async def deaf(job: dict[str, Any], text: str) -> bool:
        return False

    ok, detail = await send(A, "hello", find_job=claude.find, say=deaf, person=True)
    assert not ok and "not sent" in detail


async def test_an_answer_reaches_the_agent_and_clears_the_desk(actions: Actions) -> None:
    await actions.create_or_find_object("Agent", "agent:eeee5555", "test")
    seat = (await ensure_seat(actions, house="osiris", handle="Eve", source="test"))["seat_id"]
    await bind_holder(actions, seat_id=seat, agent_id="agent:eeee5555")
    asked = await send_message(
        actions.pool, from_agent="agent:eeee5555", from_project="osiris", to_project="operator",
        body="DECISION: delete the old copy?", desk_kind="decision", grade="ask")
    assert (await read_desk(actions.pool))["needs_decision"]
    ok, detail = await answer(actions.pool, asked["id"], "Yes, delete it.")
    assert ok, detail
    assert not (await read_desk(actions.pool))["needs_decision"]
    row = await actions.pool.fetchrow(
        "SELECT * FROM fleet_messages WHERE reply_to=$1", asked["id"])
    assert row["from_agent"] == "operator" and row["grade"] == "ask"   # an ask is what wakes
    assert row["to_agent"] in (seat, "agent:eeee5555") and row["body"] == "Yes, delete it."

    ok, detail = await answer(actions.pool, row["id"], "to a letter that was never a request")
    assert not ok and "not there any more" in detail.lower()


def test_each_row_says_what_can_be_done_to_it() -> None:
    from datetime import UTC, datetime
    now = datetime(2026, 12, 23, tzinfo=UTC)
    job = {"state": "working", "name": "ada", "updatedAt": now.isoformat()}

    def can(listed: list[dict[str, Any]] | None) -> list[str]:
        return list(sessions(listed, {A: job}, {}, now)[0]["can"])

    assert can([{"id": A, "pid": 1, "status": "busy", "kind": "background"}]) == ["send"]
    assert can([{"id": A, "pid": 1, "status": "busy", "kind": "interactive"}]) == []
    assert can([]) == ["resume"]
    assert can(None) == []                                  # not sure it stopped
    card = {"id": 1, "body": "b", "when": now.isoformat(), "from_project": "p"}
    items, _ = needs_you([], {"needs_decision": [{**card, "from": "agent:x"}],
                              "needs_hands": [{**card, "from": "cron:at_home"}]}, [], now)
    assert [i["can"] for i in items] == [["answer"], []]


async def test_only_this_console_on_this_machine_may_press(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    pressed: list[str] = []

    async def fake(session: str, text: str, sender: str | None = None,
                   list_sessions: Any = None, person: bool = False,
                   typed: bool = False) -> tuple[bool, str]:
        pressed.append(text)
        return True, "Delivered."

    monkeypatch.setattr("src.orchestrator.home_actions.send", fake)
    body = json.dumps({"session": A, "text": "hi"})
    here, json_type = "http://127.0.0.1:8011", {"content-type": "application/json"}

    async def post(host: str = "127.0.0.1", base: str = here, **headers: str) -> int:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
            r = await c.post("/home/send", content=body, headers={**json_type, **headers})
        return r.status_code

    assert await post() == 200 and await post(origin=here) == 200
    refused = [await post(host="10.0.0.9"), await post(origin="https://evil.example"),
               await post(base="http://evil.example:8011"), await post(origin="null"),
               await post(**{"content-type": "text/plain"})]
    assert all(code in (403, 422) for code in refused), refused
    assert len(pressed) == 2


async def test_home_still_reads(actions: Actions, tmp_path: Path) -> None:
    async def none() -> list[dict[str, Any]]:
        return []

    out = await read_home(actions.pool, list_sessions=none, failures=none, jobs_root=tmp_path)
    assert out["needs_you"] == [] and out["sessions"] == []
