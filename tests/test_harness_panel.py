"""What a session's program tells about it (harness_panel.py) and the one click that changes its
mode (agent_mode.py): a part not known is missing, and no change is claimed that was not read
back."""
from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import agent_mode, harness_panel

SID = "0a1b2c3d-0000-4000-8000-00000000abcd"
JOB = "0a1b2c3d"
ROOT = Path(__file__).resolve().parents[1]
MANUAL = "\u23f8 manual mode on"
EDITS = "\u23f5\u23f5 accept edits on (shift+tab to cycle)"
PLAN = "\u23f8 plan mode on (shift+tab to cycle)"
AUTO = "\u23f5\u23f5 auto mode on (shift+tab to cycle)"


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    yield
    agent_mode._waiting.clear()
    agent_mode._last.clear()
    agent_mode._changing.clear()


class House:
    """One session's files in a temporary home, and the row Claude Code's list has for it."""

    def __init__(self, tmp: Path) -> None:
        self.projects, self.jobs = tmp / "projects", tmp / "jobs"
        self.notes, self.tasks = tmp / "notes", tmp / "tasks"
        self.log = self.projects / "yard" / f"{SID}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.write_text("")
        (self.jobs / JOB).mkdir(parents=True)
        self.row: dict[str, Any] = {"id": JOB, "sessionId": SID, "name": "[YD] Ada", "pid": 7,
                                    "status": "idle", "state": "done"}
        self.set_state()

    def set_state(self, **more: Any) -> None:
        self.state: dict[str, Any] = {"sessionId": SID, "state": "working", **more}
        (self.jobs / JOB / "state.json").write_text(json.dumps(self.state))

    def say(self, *entries: dict[str, Any]) -> None:
        with self.log.open("a") as fh:
            for e in entries:
                fh.write(json.dumps(e, separators=(",", ":")) + "\n")

    def read(self, **more: Any) -> dict[str, Any]:
        return harness_panel.read(self.state, self.row, projects=self.projects, tasks=self.tasks,
                                  notes=self.notes, **more)

    def how(self, screen: Any) -> dict[str, Any]:
        async def rows() -> list[dict[str, Any]]:
            return [self.row]

        async def nobody(row: dict[str, Any]) -> bool:
            return False

        return {"list_sessions": rows, "attached": nobody, "open_": lambda short: screen,
                "jobs": self.jobs, "projects": self.projects, "notes": self.notes}


@pytest.fixture
def house(tmp_path: Path) -> House:
    return House(tmp_path)


class Screen:
    """A session whose modes go round in `ring`; None is a screen that names no mode."""

    def __init__(self, *ring: str | None) -> None:
        self.ring, self.at, self.pressed, self.closed = ring, 0, 0, False

    def mode(self, wait: float, other_than: str | None = None) -> str | None:
        return self.ring[self.at]

    def press(self) -> None:
        self.pressed += 1
        self.at = (self.at + 1) % len(self.ring)

    def close(self) -> None:
        self.closed = True


def _mode(word: str) -> dict[str, Any]:
    return {"type": "permission-mode", "permissionMode": word, "sessionId": SID}


def _recap(text: str, at: str = "2026-12-25T10:00:00.000Z") -> dict[str, Any]:
    return {"type": "system", "subtype": "away_summary", "content": text, "timestamp": at}


# ---- reading -----------------------------------------------------------------------------------


def test_a_session_that_told_nothing_has_no_parts(house: House) -> None:
    assert house.read() == {"harness": "Claude Code"}


def test_the_newest_mode_recap_and_effort_are_read(house: House) -> None:
    house.say(_mode("plan"), _recap("Old."), {"type": "assistant", "effort": "low"},
              _mode("acceptEdits"), {"type": "assistant", "effort": "high"},
              _recap("Built the fence. Next: the gate. (turn off recaps in /config)"),
              {"type": "assistant", "effort": "max", "isSidechain": True},
              # words of a conversation are not the harness's own record
              {"type": "user", "message": {"content": '{"subtype":"away_summary"}'}})
    got = house.read()
    assert (got["mode"]["now"], got["mode"]["as_of"]) == ("edits", "last turn")
    assert got["mode"]["can_change"] and got["effort"] == "high"
    assert got["recap"] == {"text": "Built the fence. Next: the gate.",
                            "at": "2026-12-25T10:00:00.000Z"}
    assert "suggestion" not in got


def test_a_mode_this_does_not_know_is_left_out(house: House) -> None:
    house.say(_mode("somethingNew"))
    assert "mode" not in house.read()


def test_the_mode_that_skips_all_questions_is_said_but_never_offered(house: House) -> None:
    house.say(_mode("bypassPermissions"))
    got = house.read()["mode"]
    assert got["now"] == "unchecked" and "unchecked" not in {c["id"] for c in got["choices"]}
    assert "bypass" not in json.dumps(got["choices"])


def test_the_recap_stays_whatever_was_looked_at_since(house: House) -> None:
    """It is the lasting status under the agent's name, not a line that goes once it is read."""
    house.say(_recap("Built the fence."))
    assert house.read()["recap"]["text"] == "Built the fence."


def test_the_task_list_is_the_sessions_own(house: House) -> None:
    folder = house.tasks / SID
    folder.mkdir(parents=True)
    for n, status in ((1, "completed"), (2, "in_progress"), (10, "pending"), (11, "deleted")):
        (folder / f"{n}.json").write_text(json.dumps({"subject": f"Post {n}", "status": status}))
    (folder / "12.json").write_text("half a fi")
    assert house.read()["tasks"] == [
        {"id": "1", "name": "Post 1", "state": "done"},
        {"id": "2", "name": "Post 2", "state": "doing"},
        {"id": "10", "name": "Post 10", "state": "waiting"}]
    assert harness_panel.tasks_of("../../etc", house.tasks) == []


def test_a_change_made_here_holds_until_the_session_records_a_mode_again(house: House) -> None:
    house.say(_mode("default"))
    harness_panel.note_mode(house.state, "plan", notes=house.notes, projects=house.projects)
    got = house.read()["mode"]
    assert (got["now"], got["as_of"]) == ("plan", "changed here")
    house.say(_mode("auto"))
    got = house.read()["mode"]
    assert (got["now"], got["as_of"]) == ("auto", "last turn")


# ---- changing ----------------------------------------------------------------------------------


def test_the_status_line_is_read_and_talk_about_modes_is_not() -> None:
    drawn = f"\x1b[2m{MANUAL}\x1b[0m\r\n\x1b[1mI put plan mode on for you\x1b[0m"
    assert agent_mode.shown(drawn.encode()) == "manual"
    assert agent_mode.shown((drawn + EDITS).encode()) == "edits"
    assert agent_mode.shown("\u23f8 pla mode on".encode()) is None


async def test_a_change_is_read_back_noted_and_logged(actions: Actions, house: House) -> None:
    house.say(_mode("default"))
    screen = Screen("manual", "edits", "plan", "auto")
    got = await agent_mode.change(actions.pool, JOB, "plan", **house.how(screen))
    assert got["ok"] and got["mode"] == "plan" and screen.pressed == 2 and screen.closed
    assert house.read()["mode"]["now"] == "plan"
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='operator_mode_session'") == 1


async def test_a_mode_the_session_lacks_ends_after_one_round(
    actions: Actions, house: House,
) -> None:
    house.say(_mode("default"))
    screen = Screen("manual", "edits", "plan")
    got = await agent_mode.change(actions.pool, JOB, "auto", **house.how(screen))
    assert not got["ok"] and got["mode"] == "manual" and screen.pressed == 3
    assert "does not have" in got["detail"]


async def test_no_more_keys_once_the_screen_says_nothing_known(
    actions: Actions, house: House,
) -> None:
    house.say(_mode("default"))
    screen = Screen("manual", None, "plan", "auto")
    got = await agent_mode.change(actions.pool, JOB, "auto", **house.how(screen))
    assert not got["ok"] and "mode" not in got and screen.pressed == 1 and screen.closed
    assert house.read()["mode"]["as_of"] == "last turn"


@pytest.mark.parametrize(("row", "state", "said"), [
    ({"status": "busy"}, {}, "in the middle of a turn"),
    ({"status": "a new word"}, {}, "in the middle of a turn"),
    ({"status": "waiting"}, {}, "waiting for an answer"),
    ({"waitingFor": "permission prompt"}, {}, "waiting for an answer"),
    ({"state": "blocked"}, {}, "waiting for an answer"),
    ({"pid": None}, {}, "not running"),
    ({}, {"respawnFlags": ["--allow-dangerously-skip-permissions"]}, "in a terminal"),
    ({}, {"respawnFlags": ["--permission-mode", "bypassPermissions"]}, "in a terminal"),
])
async def test_it_is_refused_and_no_key_is_pressed(
    actions: Actions, house: House, row: dict[str, Any], state: dict[str, Any], said: str,
) -> None:
    house.say(_mode("default"))
    house.row |= row
    house.set_state(**state)
    screen = Screen("manual", "edits", "plan", "auto")
    got = await agent_mode.change(actions.pool, JOB, "plan", **house.how(screen))
    assert not got["ok"] and said in got["detail"] and screen.pressed == 0
    shown = house.read()["mode"]
    assert not shown["can_change"] and said in shown["why"]
    assert shown["can_wait"] is bool(got.get("can_wait"))


async def test_it_is_refused_with_an_open_terminal_and_for_a_mode_not_offered(
    actions: Actions, house: House,
) -> None:
    screen = Screen("manual", "edits", "plan", "auto")

    async def somebody(row: dict[str, Any]) -> bool:
        return True

    got = await agent_mode.change(
        actions.pool, JOB, "plan", **(house.how(screen) | {"attached": somebody}))
    assert not got["ok"] and "open in a terminal" in got["detail"]
    for word in ("unchecked", "bypassPermissions", "no-questions", ""):
        got = await agent_mode.change(actions.pool, JOB, word, **house.how(screen))
        assert not got["ok"]
    assert screen.pressed == 0


async def _until(done: Any) -> None:
    for _ in range(300):
        if done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen in 3 s")


async def test_a_change_can_wait_for_the_turn_and_is_made_once(
    actions: Actions, house: House,
) -> None:
    house.say(_mode("default"))
    house.row["status"] = "busy"
    screen = Screen("manual", "edits", "plan", "auto")
    how = house.how(screen) | {"look": 0.01}
    got = await agent_mode.change(actions.pool, JOB, "edits", later=True, **how)
    assert got["ok"] and agent_mode.waiting(JOB)["waiting"]["mode"] == "edits"
    await asyncio.sleep(0.1)
    assert screen.pressed == 0
    house.row["status"] = "idle"
    await _until(lambda: "last" in agent_mode.waiting(JOB))
    assert screen.pressed == 1 and agent_mode.waiting(JOB)["last"]["ok"]
    assert "waiting" not in agent_mode.waiting(JOB)
    await asyncio.sleep(0.05)
    assert screen.pressed == 1


async def test_a_waiting_change_can_be_taken_back_or_runs_out(
    actions: Actions, house: House,
) -> None:
    house.say(_mode("default"))
    house.row["status"] = "busy"
    screen = Screen("manual", "edits", "plan", "auto")
    how = house.how(screen) | {"look": 0.01}
    await agent_mode.change(actions.pool, JOB, "edits", later=True, **how)
    assert (await agent_mode.take_back(actions.pool, JOB))["ok"]
    assert agent_mode.waiting(JOB) == {}
    assert not (await agent_mode.take_back(actions.pool, JOB))["ok"]
    await agent_mode.change(actions.pool, JOB, "edits", later=True, wait=0.05, **how)
    await _until(lambda: "last" in agent_mode.waiting(JOB))
    assert "did not end in time" in agent_mode.waiting(JOB)["last"]["detail"]
    house.row["status"] = "idle"
    await asyncio.sleep(0.05)
    assert screen.pressed == 0


async def test_a_newer_click_replaces_the_one_that_waits(actions: Actions, house: House) -> None:
    house.say(_mode("default"))
    house.row["status"] = "busy"
    screen = Screen("manual", "edits", "plan", "auto")
    how = house.how(screen) | {"look": 0.01}
    await agent_mode.change(actions.pool, JOB, "auto", later=True, **how)
    await agent_mode.change(actions.pool, JOB, "edits", later=True, **how)
    house.row["status"] = "idle"
    await _until(lambda: "last" in agent_mode.waiting(JOB))
    await asyncio.sleep(0.05)
    assert screen.pressed == 1 and house.read()["mode"]["now"] == "edits"


FAKE = f'''#!/usr/bin/env python3
import os, sys, tty
tty.setraw(0)
ring, at = {[MANUAL, EDITS, PLAN, AUTO]!r}, 0
print(sys.argv[1:], ring[at], end="\\r\\n", flush=True)
while (key := os.read(0, 16)):
    if key == b"\\x1b[Z":
        at = (at + 1) % 4
        print("\\x1b[2K" + ring[at], end="\\r\\n", flush=True)
'''


def test_the_key_goes_through_a_real_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = tmp_path / "claude"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    screen = agent_mode.Attached(JOB)
    try:
        assert agent_mode.step_to(screen, "auto") == (True, "auto")
    finally:
        screen.close()
    assert screen._proc.poll() is not None


@pytest.mark.scans_whole_source
def test_only_the_consoles_route_can_change_a_mode() -> None:
    users = {p.relative_to(ROOT).as_posix() for d in ("src", "scripts")
             for p in (ROOT / d).rglob("*.py")
             if re.search(r"\bagent_mode\b", p.read_text())}
    # the adapter holds the one door to it; the route is the only one that goes through it
    assert users == {"src/api/app.py", "src/orchestrator/harness_process.py"}
    callers = {p.relative_to(ROOT).as_posix() for d in ("src", "scripts")
               for p in (ROOT / d).rglob("*.py")
               if re.search(r"\bchange_mode\(", p.read_text())}
    assert callers == {"src/api/app.py", "src/orchestrator/harness_process.py"}


async def test_the_routes_answer_this_console_only(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, house: House,
) -> None:
    from src.api.app import create_app, get_pool
    from src.orchestrator import conversation, trigger

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    seen: list[Any] = []

    async def change(pool: Any, session: str, mode: str, *, later: bool) -> dict[str, Any]:
        seen.append((session, mode, later))
        return {"ok": True, "detail": "done"}

    async def rows(**kw: Any) -> list[dict[str, Any]]:
        return [house.row]

    monkeypatch.setattr(agent_mode, "change", change)
    monkeypatch.setattr(trigger, "_claude_agents_json_strict", rows)
    monkeypatch.setattr(conversation, "find_job", lambda job: house.state if job == JOB else None)
    monkeypatch.setattr(conversation, "PROJECTS", house.projects)
    monkeypatch.setattr(harness_panel, "NOTES", house.notes)
    monkeypatch.setattr(harness_panel, "TASKS", house.tasks)
    house.say(_mode("plan"))

    async def call(path: str, body: Any = None, host: str = "127.0.0.1", **h: str) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await (c.get(path, headers=h) if body is None
                          else c.post(path, json=body, headers=h))

    ask = {"session": JOB, "mode": "plan", "later": True}
    assert (await call("/agents/mode", ask)).json()["ok"]
    assert (await call("/agents/mode", ask, host="10.0.0.9")).status_code == 403
    assert (await call("/agents/mode", ask, origin="https://evil.example")).status_code == 403
    assert seen == [(JOB, "plan", True)]
    back = {"session": JOB}
    assert (await call("/agents/mode/take-back", back, host="10.0.0.9")).status_code == 403
    assert (await call("/agents/mode/take-back", back)).json()["ok"] is False
    got = (await call(f"/sessions/{JOB}/harness")).json()
    assert got["harness"] == "Claude Code" and got["mode"]["now"] == "plan"
    assert (await call(f"/sessions/{JOB}/harness", host="10.0.0.9")).status_code == 403
    assert (await call("/sessions/nobody/harness")).status_code == 404
