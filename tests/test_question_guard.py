"""While a question of the program waits for a person, only the person types into that session:
words typed in are taken for the answer (tried on a real session). Letters and words of Osiris's
own wait."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.ingest.harness import claude_daemon
from src.orchestrator import harness_process, home_actions, trigger
from src.orchestrator.mailbox import send_message

from tests.test_trigger import FULL_SID, _no_windows, _settings, _stale_resumable_owner

_JOB = {"short": "abcd1234", "sessionId": FULL_SID, "_sock": "/nowhere"}


def _state(root: Path, *, waits: bool, state: str = "blocked") -> None:
    folder = root / "abcd1234"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps({
        "state": state, "needs": "answer: Which one?",
        **({"block": {"questions": [{"question": "Which one?"}]}} if waits else {})}))


@pytest.fixture
def typed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    out: list[str] = []

    async def reply(_job: dict[str, Any], text: str, **_: Any) -> bool:
        out.append(text)
        return True

    monkeypatch.setattr(claude_daemon, "reply", reply)
    monkeypatch.setattr(harness_process, "jobs_root", lambda: tmp_path / "jobs")
    return out


# the program's own `state` may still say "working" while the question stands (seen)
@pytest.mark.parametrize("state", ["blocked", "working"])
async def test_only_the_person_types_into_a_session_that_waits_for_an_answer(
    tmp_path: Path, typed: list[str], state: str,
) -> None:
    async def job(_ids: set[str]) -> dict[str, Any]:
        return _JOB

    _state(tmp_path / "jobs", waits=True, state=state)
    assert await harness_process.speak(_JOB, "settle now") is False
    got = await home_actions.send("abcd1234", "a word", find_job=job, sender="Ada",
                                  person=False)
    assert got == (False, home_actions.WAITS_FOR_ANSWER) and typed == []
    assert (await home_actions.send("abcd1234", "the blue one", find_job=job, person=True))[0]
    assert typed == ["the blue one"]
    _state(tmp_path / "jobs", waits=False)          # it stopped on something else, or nothing
    assert await harness_process.speak(_JOB, "settle now") is True


async def test_a_letter_waits_for_the_answer_and_goes_out_after_it(
    actions: Actions, tmp_path: Path, typed: list[str],
) -> None:
    sense = await _stale_resumable_owner(actions, tmp_path)
    sent = await send_message(actions.pool, from_agent="agent:sender", from_project="other",
                              to_agent="agent:abcd1234", body="please look at this", grade="ask")

    async def jobs(_ids: set[str]) -> dict[str, Any]:
        return _JOB

    async def listed(**_kw: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(), "id": "abcd1234", "sessionId": FULL_SID, "cwd": "/wherever",
                 "state": "blocked", "status": "waiting", "waitingFor": "input needed"}]

    async def spawn(*_a: Any, **_kw: Any) -> None:
        raise AssertionError("a session that waits for an answer is never started a second time")

    async def dispatch() -> dict[str, str]:
        return await trigger.dispatch_dm(
            actions.pool, addressee="agent:abcd1234", msg_id=int(sent["id"]),
            sender="agent:sender", settings=_settings(enabled=True, sense=str(sense)),
            spawn=spawn, windows=_no_windows, jobs=jobs, agents_json=listed)

    _state(tmp_path / "jobs", waits=True)
    for _ in range(2):
        assert (await dispatch())["mode"] == "queued-needs-input" and typed == []
    assert await actions.pool.fetchval("SELECT count(*) FROM agent_wakes") == 0
    _state(tmp_path / "jobs", waits=False, state="working")
    assert (await dispatch())["mode"] == "nudged"
    assert len(typed) == 1 and "please look at this" in typed[0]


async def test_the_second_road_of_a_letter_waits_too(
    actions: Actions, tmp_path: Path, typed: list[str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Where the first look finds no job of its own, the letter meets the session once more just
    before it would be continued: there it must not be taken for asleep."""
    sense = await _stale_resumable_owner(actions, tmp_path)
    sent = await send_message(actions.pool, from_agent="agent:sender", from_project="other",
                              to_agent="agent:abcd1234", body="please look at this", grade="ask")
    _state(tmp_path / "jobs", waits=True)
    looks: list[int] = []

    async def jobs(_ids: set[str]) -> dict[str, Any] | None:
        looks.append(1)
        return None if len(looks) == 1 else _JOB

    async def listed(**_kw: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(), "id": "abcd1234", "sessionId": FULL_SID, "state": "blocked"}]

    async def spawn(*_a: Any, **_kw: Any) -> None:
        raise AssertionError("no second body")

    async def quiet(*_a: Any, **_kw: Any) -> str:
        return "listed blocked with no turn for 60 min"

    monkeypatch.setattr(trigger, "_holder_stale_idle", quiet)
    got = await trigger.dispatch_dm(
        actions.pool, addressee="agent:abcd1234", msg_id=int(sent["id"]), sender="agent:sender",
        settings=_settings(enabled=True, sense=str(sense)), spawn=spawn, windows=_no_windows,
        jobs=jobs, agents_json=listed)
    assert got["mode"] == "queued-needs-input" and typed == []


async def test_an_agent_without_a_process_waits_for_no_answer_and_is_woken_as_usual(
    actions: Actions, tmp_path: Path, typed: list[str],
) -> None:
    """The computer went off in the middle of the question: its file still says so."""
    sense = await _stale_resumable_owner(actions, tmp_path)
    sent = await send_message(actions.pool, from_agent="agent:sender", from_project="other",
                              to_agent="agent:abcd1234", body="please look at this", grade="ask")
    _state(tmp_path / "jobs", waits=True)
    started: list[str] = []

    async def jobs(_ids: set[str]) -> None:
        return None

    async def listed(**_kw: Any) -> list[dict[str, Any]]:
        return [{"id": "abcd1234", "sessionId": FULL_SID, "state": "blocked"}]

    async def spawn(repo: str, *_a: Any, **_kw: Any) -> None:
        started.append(repo)

    got = await trigger.dispatch_dm(
        actions.pool, addressee="agent:abcd1234", msg_id=int(sent["id"]), sender="agent:sender",
        settings=_settings(enabled=True, sense=str(sense)), spawn=spawn, windows=_no_windows,
        jobs=jobs, agents_json=listed)
    assert got["mode"] == "resumed" and len(started) == 1 and typed == []
