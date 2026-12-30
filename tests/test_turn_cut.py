# ruff: noqa: E501
"""Condensing an agent in the middle of a very long turn: the turn is stopped only at a free moment,
the same session is woken with the same settings, the hand-over comes first, and where it does not
come the agent is told to go on and is not condensed. Made-up program, rows and chat files."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import condense_act as act
from src.orchestrator import transcript_cut, turn_cut

from tests.node_page import NODE, js
from tests.test_navigation_ui import chromium_available  # noqa: F401

SID = "dead0002"
FULL = "dead0002-0000-4000-8000-000000000002"
SETTINGS = {"model": "made-up-model", "mode": "acceptEdits", "explicit": True, "folder": "/w", "name": "Ada"}


class _Body:
    """The made-up program: one session that is busy, can be stopped and woken, and says what it
    was asked."""

    def __init__(self) -> None:
        self.busy, self.alive = True, True
        self.free: tuple[bool, str] = (True, "")
        self.open_after_stop: list[dict[str, str]] = []
        self.calls: list[tuple[str, Any]] = []
        self.stop_ok = True
        self.back_with = dict(SETTINGS)
        self.covers = False
        self.boundary = False
        self.chat_mode = "acceptEdits"      # what the chat itself says it is in
        self.chat_mode_back: str | None = None
        self.last_model: str | None = None
        self.watches: list[str] = []
        self.resume_raises = False

    async def listing(self) -> list[dict[str, Any]]:
        return [{"id": SID, "sessionId": FULL, "name": "[osiris] Ada", "cwd": "/w", "state": "working",
                 "status": "busy" if self.busy else "idle", "pid": 7 if self.alive else None}]

    async def stop(self, *, session_id: str | None = None, pid: int | None = None) -> dict[str, Any]:
        self.calls.append(("stop", session_id))
        if self.stop_ok:
            self.alive, self.busy = False, False
        return {"stopped": self.stop_ok}

    async def resume(self, *, repo: str, session_id: str, prompt: str | None = None, **kw: Any) -> dict[str, Any]:
        self.calls.append(("resume", (repo, session_id, prompt)))
        assert not self.alive, "a second body on one chat"
        if self.resume_raises:
            raise OSError("the program said no")
        self.alive, self.busy = True, False
        self.boundary = self.boundary or str(prompt).startswith("/compact")
        return {"resumed": True}

    async def say(self, *, session_id: str, text: str) -> dict[str, Any]:
        self.calls.append(("say", text))
        return {"said": True, "why": ""}

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        self.calls.append(("compact", keep))
        self.boundary = True
        return {"said": True, "why": ""}

    def effort_levels(self) -> list[str]:
        return ["low", "high"]

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]:
        self.calls.append(("effort", level))
        return {"said": True, "why": ""}

    def named(self, what: str) -> list[Any]:
        return [c[1] for c in self.calls if c[0] == what]


@pytest.fixture(autouse=True)
def _quick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(act.FOLDER_ENV, str(tmp_path / "acts"))
    monkeypatch.setattr(act, "POLL", 0.01)
    monkeypatch.setattr(act, "BACK_WAIT", 0.5)
    monkeypatch.setattr(act, "MODE_SETTLE", 0.0)
    monkeypatch.setattr(act, "_TASKS", {})


def _body(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Body:
    body = _Body()
    chat = tmp_path / "chat.jsonl"
    chat.write_text("")
    monkeypatch.setattr(act, "covered", lambda transcript: body.covers)
    monkeypatch.setattr(act, "_transcript", lambda session: str(chat))
    monkeypatch.setattr(act, "_size", lambda session: 0)
    monkeypatch.setattr(act, "_effort_of", lambda session, row: "high")
    monkeypatch.setattr(act, "_boundary_after", lambda session, asked: body.boundary)
    monkeypatch.setattr(turn_cut, "state_of", lambda session: {"made": "up"})
    monkeypatch.setattr(turn_cut, "chat_mode", lambda state, row: (body.chat_mode_back or body.chat_mode) if body.named("resume") else body.chat_mode)
    monkeypatch.setattr(turn_cut, "last_model", lambda path: body.last_model)
    monkeypatch.setattr(turn_cut, "watches_of", lambda state: list(body.watches))
    monkeypatch.setattr(turn_cut, "options_of", lambda state: dict(body.back_with if body.named("resume") else SETTINGS))
    monkeypatch.setattr(turn_cut, "free_moment", lambda session: body.free)
    monkeypatch.setattr(turn_cut, "keep_mark", lambda session, at: {"at": f"{at}.r"})
    monkeypatch.setattr(transcript_cut, "scan_end", lambda path, upto=None: {"open": body.open_after_stop, "last_free": 123})
    monkeypatch.setenv("OSIRIS_CONDENSE_ACTS_DIR", str(tmp_path / "acts"))
    return body


async def _until(check: Any, seconds: float = 3.0) -> None:
    for _ in range(int(seconds / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not come to be")


async def _go(actions: Actions, body: _Body, **kw: Any) -> dict[str, Any]:
    return await act.start(actions.pool, SID, "", list_sessions=body.listing, adapter=body, cut=True, **kw)


def _phase() -> str | None:
    return (act.read(SID) or {}).get("phase")


async def test_a_turn_is_stopped_at_a_free_moment_woken_with_its_own_settings_condensed_and_told_to_go_on(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    got = await _go(actions, body, save_wait=2.0)
    assert got["ok"] is True and "stopped at the next free moment" in got["detail"] and "goes on" in got["detail"]
    await _until(lambda: body.named("resume"))
    assert body.named("stop") == [FULL]                                  # by its own id
    repo, sid, words = body.named("resume")[0]
    assert (repo, sid) == ("/w", FULL) and "settle()" in words           # the hand-over first
    assert body.named("compact") == []                                   # not before it
    body.covers = True                                                   # it wrote its hand-over
    await _until(lambda: body.named("compact"))
    assert [c[0] for c in body.calls].index("stop") < [c[0] for c in body.calls].index("resume") < [c[0] for c in body.calls].index("compact")
    await _until(lambda: any("Go on where you left off" in t for t in body.named("say")))
    await _until(lambda: act.read(SID) is None)                          # the line went when it was told
    assert len(body.named("resume")) == 1                                # one body on the chat, once


async def test_a_hand_over_that_covers_its_work_goes_to_the_condensing_with_the_waking(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.covers = True
    await _go(actions, body)
    await _until(lambda: body.named("resume"))
    assert body.named("resume")[0][2].startswith("/compact")
    await _until(lambda: any("Go on" in t for t in body.named("say")))


async def test_where_no_free_moment_comes_nothing_is_stopped_and_it_says_why(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.free = (False, "A call is still running (Bash).")
    await _go(actions, body, free_wait=0.2)
    await _until(lambda: _phase() == act.MISSED)
    assert "still running" in (act.read(SID) or {})["why"] and "minutes" in (act.read(SID) or {})["why"]
    assert body.named("stop") == [] and body.named("resume") == []
    assert act.line(act.read(SID)).startswith("No free moment came")


async def test_where_the_turn_ends_by_itself_while_waiting_it_is_not_stopped(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.free = (False, "A call is still running (Bash).")
    body.covers = True
    await _go(actions, body, free_wait=5.0)
    await _until(lambda: _phase() == act.FREEING)
    assert act.line(act.read(SID)).startswith("Waiting for a moment")
    body.busy = False                                                    # the turn ended
    await _until(lambda: body.named("compact"))
    assert body.named("stop") == [] and body.named("resume") == []


async def test_a_call_that_slipped_in_is_named_to_the_agent_and_never_repeated_for_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.open_after_stop = [{"name": "Bash", "what": "Run the long test"}]
    body.covers = True                                                   # even so it must check first
    await _go(actions, body)
    await _until(lambda: body.named("resume"))
    words = body.named("resume")[0][2]
    assert not words.startswith("/compact") and "Bash (Run the long test)" in words and "result is not known" in words
    assert "do not repeat it blindly" in words


async def test_where_no_hand_over_comes_it_is_told_to_go_on_and_is_not_condensed(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    monkeypatch.setattr(act, "GRACE", 0.05)
    await _go(actions, body, save_wait=0.2)
    await _until(lambda: _phase() == act.UNSAVED)
    assert body.named("compact") == []
    assert any("did not happen" in t for t in body.named("say"))
    assert "told to go on" in (act.read(SID) or {})["why"] and "not condensed" in (act.read(SID) or {})["why"]


async def test_it_comes_back_on_what_it_had_or_it_is_stopped_again(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.back_with = {**SETTINGS, "mode": "bypassPermissions"}          # looser than before
    body.covers = True
    await _go(actions, body)
    await _until(lambda: _phase() == act.UNSAVED)
    assert "looser permission mode" in (act.read(SID) or {})["why"]
    assert body.named("stop") == [FULL, FULL] and body.named("compact") == []


async def test_a_session_that_runs_again_already_is_not_started_a_second_time(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)

    def somebody_started_it(path: Any, upto: Any = None) -> dict[str, Any]:
        body.alive, body.busy = True, False                              # between the stop and our waking it
        return {"open": [], "last_free": 1}

    monkeypatch.setattr(transcript_cut, "scan_end", somebody_started_it)
    await _go(actions, body)
    await _until(lambda: _phase() == act.UNSAVED)
    assert body.named("resume") == [] and "not started a second time" in (act.read(SID) or {})["why"]


async def test_a_stop_that_does_not_take_leaves_it_as_it_was(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.stop_ok = False
    await _go(actions, body)
    await _until(lambda: _phase() == act.MISSED)
    assert body.named("resume") == [] and "left as it was" in (act.read(SID) or {})["why"]


async def test_nothing_is_stopped_where_its_settings_cannot_be_read(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    monkeypatch.setattr(turn_cut, "options_of", lambda state: None)
    got = await _go(actions, body)
    assert got["ok"] is False and "cannot be read, so nothing was started" in got["detail"]
    assert act.read(SID) is None and body.calls == []


async def test_how_hard_it_thinks_is_given_back_when_the_restart_lost_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    seen = iter(["high", "low", "low", "low", "low"])
    monkeypatch.setattr(act, "_effort_of", lambda session, row: next(seen, "low"))
    body.covers = True
    await _go(actions, body)
    await _until(lambda: body.named("effort"))
    assert body.named("effort") == ["high"]


async def test_after_a_restart_of_the_console_each_step_is_taken_up_where_it_was(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.covers = True
    base = {"since": "2099-01-01T00:00:00+00:00", "by": "you", "keep": "", "cut": True}
    # stopped by the act and the console went before the start: it is started in its own session
    body.alive, body.busy = False, False
    act._write(SID, {**base, "phase": act.STOPPING})
    assert await act.resume_all(actions.pool, list_sessions=body.listing, adapter=body) == 1
    await _until(lambda: body.named("resume"))
    await _until(lambda: act.read(SID) is None)
    # an agent that somebody else stopped is not started: a freeing act with no body goes away
    body2 = _body(monkeypatch, tmp_path)
    body2.alive, body2.busy = False, False
    act._write(SID, {**base, "phase": act.FREEING})
    await act.resume_all(actions.pool, list_sessions=body2.listing, adapter=body2)
    await _until(lambda: act.read(SID) is None)
    assert body2.named("resume") == [] and body2.named("stop") == []


async def test_the_line_of_a_cut_act_is_not_ended_by_the_list_while_its_task_goes_on(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    _body(monkeypatch, tmp_path)
    act._write(SID, {"phase": act.CONDENSING, "since": "2099-01-01T00:00:00+00:00", "condensing_at": "2099-01-01T00:00:00+00:00",
                     "by": "you", "keep": "", "cut": True})
    task = asyncio.get_running_loop().create_future()
    monkeypatch.setattr(act, "_TASKS", {SID: task})
    monkeypatch.setattr(act, "_boundary_after", lambda session, asked: True)
    act.end_if_over(SID, False)
    assert act.read(SID) is not None


async def test_a_standing_watch_does_not_block_and_its_end_is_named_when_it_goes_on(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.watches = ["mail from the osiris team"]
    body.covers = True
    await _go(actions, body)
    await _until(lambda: any("Go on where you left off" in t for t in body.named("say")))
    goes = [t for t in body.named("say") if "Go on where you left off" in t][0]
    assert "standing watches" in goes and "\u201cmail from the osiris team\u201d" in goes and "Start each of them again" in goes
    assert body.named("stop") == [FULL]


async def test_a_hand_over_that_does_not_come_still_names_the_watches_that_ended(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.watches = ["mail"]
    monkeypatch.setattr(act, "GRACE", 0.05)
    await _go(actions, body, save_wait=0.2)
    await _until(lambda: _phase() == act.UNSAVED)
    assert any("did not happen" in t and "\u201cmail\u201d" in t for t in body.named("say"))


async def test_where_the_chat_says_another_model_than_the_program_would_bring_back_nothing_is_started(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.last_model = "other-model-5"
    got = await _go(actions, body)
    assert got["ok"] is False and "runs on other-model-5 now" in got["detail"] and "made-up-model" in got["detail"] and "Nothing was started" in got["detail"]
    assert body.calls == [] and act.read(SID) is None


async def test_a_family_word_for_the_model_is_the_same_model_as_the_full_name_the_chat_shows() -> None:
    assert turn_cut.same_model("opus", "claude-opus-5-6") and turn_cut.same_model("opus[1m]", "claude-opus-5-6")
    assert turn_cut.same_model("claude-haiku-5-5", "claude-haiku-5-5")
    assert not turn_cut.same_model("opus", "claude-sonnet-5-5") and not turn_cut.same_model("claude-haiku-5-5", "claude-sonnet-5-5")


async def test_where_the_chat_is_in_another_mode_than_the_program_would_bring_back_nothing_is_started(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.chat_mode = "plan"                                              # the program says acceptEdits
    got = await _go(actions, body)
    assert got["ok"] is False and "in the mode \u201cplan\u201d now" in got["detail"] and "acceptEdits" in got["detail"]
    assert body.calls == []


async def test_where_the_program_records_no_mode_the_chat_decides_and_a_looser_one_after_the_wake_stops_it_again(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    no_flag = {**SETTINGS, "explicit": False, "mode": "default"}
    monkeypatch.setattr(turn_cut, "options_of", lambda state: dict(no_flag))
    body.chat_mode, body.chat_mode_back = "plan", "auto"                  # it comes back looser than it was
    body.covers = True
    got = await _go(actions, body)
    assert got["ok"] is True                                             # no flag: nothing to compare before
    await _until(lambda: _phase() == act.UNSAVED)
    assert "looser permission mode" in (act.read(SID) or {})["why"] and body.named("stop") == [FULL, FULL]
    assert (act.read(SID) or {})["why"].endswith("It is stopped: start it from Home.") and body.named("compact") == []


async def test_a_mode_that_cannot_be_read_from_the_chat_is_not_guessed(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    monkeypatch.setattr(turn_cut, "chat_mode", lambda state, row: None)
    got = await _go(actions, body)
    assert got["ok"] is False and "permission mode cannot be read" in got["detail"] and body.calls == []


async def test_a_change_of_model_while_a_free_moment_is_waited_for_leaves_it_running(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.free = (False, "A call is still running (Bash).")
    await _go(actions, body, free_wait=5.0)
    await _until(lambda: _phase() == act.FREEING)
    body.last_model, body.free = "other-model-5", (True, "")             # somebody switched it meanwhile
    await _until(lambda: _phase() == act.MISSED)
    assert "runs on other-model-5" in (act.read(SID) or {})["why"] and "Nothing was stopped" in (act.read(SID) or {})["why"]
    assert body.named("stop") == []


async def test_a_wake_that_the_program_refuses_says_it_is_stopped_and_how_to_start_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    body.resume_raises = True
    await _go(actions, body)
    await _until(lambda: _phase() == act.UNSAVED)
    why = (act.read(SID) or {})["why"]
    assert "did not start it again" in why and why.endswith("It is stopped: start it from Home.")


async def test_a_wake_that_never_shows_in_the_list_says_it_is_stopped(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)

    async def resume_that_does_nothing(**kw: Any) -> dict[str, Any]:
        body.calls.append(("resume", (kw["repo"], kw["session_id"], kw["prompt"])))
        return {"resumed": True}

    body.resume = resume_that_does_nothing                               # type: ignore[assignment]
    await _go(actions, body)
    await _until(lambda: _phase() == act.UNSAVED)
    assert (act.read(SID) or {})["why"].endswith("It is stopped: start it from Home.")


async def test_a_break_after_the_stop_says_it_is_stopped_where_it_is(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)

    def broken(path: Any, upto: Any = None) -> dict[str, Any]:
        raise RuntimeError("the file went")

    monkeypatch.setattr(transcript_cut, "scan_end", broken)
    await _go(actions, body)
    await _until(lambda: _phase() == act.UNSAVED)
    assert (act.read(SID) or {})["why"] == "Something went wrong on the way. It is stopped: start it from Home."


async def test_a_console_that_went_after_the_wake_goes_on_with_the_saving_and_does_not_stop_it_again(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    body = _body(monkeypatch, tmp_path)
    base = {"since": "2099-01-01T00:00:00+00:00", "by": "you", "keep": "", "cut": True, "watches": ["mail"], "mode_was": "acceptEdits"}
    # alive and its turn is running: the wake took; it is waited for, never stopped a second time
    act._write(SID, {**base, "phase": act.WAKING})
    body.alive, body.busy, body.covers = True, True, False
    assert await act.resume_all(actions.pool, list_sessions=body.listing, adapter=body, save_wait=2.0) == 1
    await _until(lambda: _phase() == act.SAVING)
    body.busy, body.covers = False, True                                 # it wrote its hand-over
    await _until(lambda: body.named("compact"))
    assert body.named("stop") == [] and body.named("resume") == []
    for task in list(act._TASKS.values()):
        task.cancel()
    act._TASKS.clear()
    # alive, its turn over, nothing written: it is asked again, so its work does not stand still
    act._write(SID, {**base, "phase": act.WAKING})
    body.alive, body.busy, body.covers, body.boundary = True, False, False, False
    assert await act.resume_all(actions.pool, list_sessions=body.listing, adapter=body, save_wait=0.2) == 1
    await _until(lambda: any("settle()" in t for t in body.named("say")))
    for task in list(act._TASKS.values()):
        task.cancel()
    act._TASKS.clear()
    # not alive: the wake did not happen; it is woken now
    act._write(SID, {**base, "phase": act.WAKING})
    body.alive, body.busy, body.covers, body.calls = False, False, True, []
    await act.resume_all(actions.pool, list_sessions=body.listing, adapter=body)
    await _until(lambda: body.named("resume"))
    assert body.named("stop") == []


def test_an_agent_that_holds_a_watch_is_between_turns_when_its_own_record_says_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    row = {"id": SID, "sessionId": FULL, "status": "busy", "state": "done", "pid": 7}   # the list says busy for a watch
    monkeypatch.setattr(turn_cut, "state_of", lambda session: {"tempo": "idle", "fan": [{"kind": "monitor", "label": "mail"}]})
    assert act._turn_over(row) is True
    monkeypatch.setattr(turn_cut, "state_of", lambda session: {"tempo": "active", "fan": [{"kind": "monitor", "label": "mail"}]})
    assert act._turn_over(row) is False                                  # mid-turn
    monkeypatch.setattr(turn_cut, "state_of", lambda session: {"tempo": "idle", "fan": [{"kind": "shell", "label": "make"}]})
    assert act._turn_over(row) is False                                  # a command is still running
    monkeypatch.setattr(turn_cut, "state_of", lambda session: None)
    assert act._turn_over(row) is False and act._turn_over({**row, "status": "idle"}) is True
    assert act._turn_over({**row, "status": "idle", "pid": None}) is False


def _chat(path: Path, lines: list[dict[str, Any]]) -> list[int]:
    where, at = [], 0
    with path.open("wb") as fh:
        for obj in lines:
            raw = (json.dumps(obj) + "\n").encode()
            where.append(at)
            at += len(raw)
            fh.write(raw)
    return where


def _use(call: str) -> dict[str, Any]:
    return {"type": "assistant", "timestamp": "2026-12-30T01:00:00Z",
            "message": {"content": [{"type": "tool_use", "id": call, "name": "Bash", "input": {"description": "Run it"}}]}}


def _result(call: str) -> dict[str, Any]:
    return {"type": "user", "timestamp": "2026-12-30T01:00:05Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": call, "content": "ok"}]}}


def test_a_cut_may_end_after_a_result_but_never_with_a_call_open(tmp_path: Path) -> None:
    path = tmp_path / "chat.jsonl"
    where = _chat(path, [
        {"type": "user", "message": {"content": "do it"}}, _use("a"), _result("a"), _use("b"),
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "waiting"}]}}, _result("b"),
    ])
    cut = transcript_cut.cut_at_free_line(path, where[2])               # after the result of the first call
    assert cut.inside_turn is True and cut.lines == 3 and cut.end == where[3]
    with pytest.raises(transcript_cut.CannotCut, match="call was still open"):
        transcript_cut.cut_at_free_line(path, where[3])                 # the second call, no result yet
    with pytest.raises(transcript_cut.CannotCut, match="call was still open"):
        transcript_cut.cut_at_free_line(path, where[4])                 # words while the second call is open
    assert transcript_cut.cut_at_free_line(path, where[5]).lines == 6   # its result closes it
    with pytest.raises(transcript_cut.CannotCut, match="not a message"):
        transcript_cut.cut_at_free_line(path, where[2] + 3)             # not the start of a line


def test_the_end_of_a_chat_names_the_calls_that_have_no_result_and_the_last_free_line(tmp_path: Path) -> None:
    path = tmp_path / "chat.jsonl"
    where = _chat(path, [{"type": "user", "message": {"content": "x"}}, _use("a"), _result("a"), _use("b")])
    seen = transcript_cut.scan_end(path)
    assert seen is not None and seen["last_free"] == where[2] and seen["open"] == [{"name": "Bash", "what": "Run it"}]
    assert transcript_cut.scan_end(tmp_path / "gone.jsonl") is None


def test_a_free_moment_needs_no_call_and_nothing_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "chat.jsonl"
    _chat(path, [_use("a"), _result("a")])
    state: dict[str, Any] = {"fan": [{"kind": "todo", "label": "a plan"}]}
    monkeypatch.setattr(turn_cut, "state_of", lambda session: state)
    monkeypatch.setattr(turn_cut.conversation, "find_transcript", lambda s: path)
    assert turn_cut.free_moment(SID) == (True, "")                       # a to-do item is not a program
    state["fan"] = [{"kind": "shell", "label": "sleep 100"}]
    free, why = turn_cut.free_moment(SID)
    assert not free and "background command" in why
    state["fan"] = [{"kind": "agent", "label": "a helper"}]
    assert "helper" in turn_cut.free_moment(SID)[1]
    state["fan"] = [{"kind": "monitor", "label": "mail from the team"}]
    assert turn_cut.free_moment(SID) == (True, "")                       # a standing watch holds nothing
    assert turn_cut.watches_of(state) == ["mail from the team"] and turn_cut.running_now(state) == []
    state["fan"] = [{"kind": "monitor", "label": "mail"}, {"kind": "agent", "label": "a helper"}]
    assert "helper" in turn_cut.free_moment(SID)[1]                      # but a helper beside it does
    state["fan"] = [{"kind": "shell", "label": "done", "doneAt": "1"}]
    assert turn_cut.free_moment(SID)[0] is True
    _chat(path, [_use("a")])
    state["fan"] = []
    assert "call is still running" in turn_cut.free_moment(SID)[1]
    monkeypatch.setattr(turn_cut, "state_of", lambda session: None)
    assert turn_cut.free_moment(SID)[0] is False


def test_the_settings_it_must_come_back_with_are_read_from_the_programs_record() -> None:
    got = turn_cut.options_of({"cwd": "/w", "respawnFlags": ["--permission-mode", "plan", "-n", "Ada", "--model", "m1"]})
    assert got == {"model": "m1", "mode": "plan", "explicit": True, "folder": "/w", "name": "Ada"}
    assert turn_cut.options_of({"cwd": "/w", "respawnFlags": ["--model", "m1"]})["mode"] == "default"
    assert turn_cut.options_of({"cwd": "/w", "respawnFlags": ["--model", "m1"]})["explicit"] is False
    assert turn_cut.options_of({"cwd": "/w", "respawnFlags": ["-n", "Ada"]}) is None      # no model
    assert turn_cut.options_of({"respawnFlags": ["--model", "m1"]}) is None                # no folder
    assert turn_cut.options_of({"cwd": "/w"}) is None and turn_cut.options_of(None) is None
    before = {"model": "m1", "mode": "acceptEdits", "folder": "/w", "name": ""}
    assert turn_cut.kept(before, dict(before)) is None
    assert "another model" in str(turn_cut.kept(before, {**before, "model": "m2"}))
    assert "looser" in str(turn_cut.kept(before, {**before, "mode": "auto"}))
    assert "another permission mode" in str(turn_cut.kept(before, {**before, "mode": "plan"}))
    assert "another folder" in str(turn_cut.kept(before, {**before, "folder": "/x"}))
    assert "cannot be read" in str(turn_cut.kept(before, None))
    assert turn_cut.looser("plan", "mystery") is True


def test_the_mark_of_a_cut_is_kept_for_the_way_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(turn_cut._MARKS_ENV, str(tmp_path / "acts"))
    assert turn_cut.mark_of(SID) is None and turn_cut.keep_mark(SID, None) is None
    kept = turn_cut.keep_mark(SID, 4711)
    assert kept is not None and kept["at"] == "4711.r"
    assert (turn_cut.mark_of(SID) or {})["at"] == "4711.r"


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_page_says_before_the_click_what_will_happen_and_offers_the_way_back() -> None:
    busy = "{id:'j1',name:'Ada',state:'working'}"
    html = js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,mark:null}}}}, h.cutNoteHtml({busy}))")
    assert "Ada is in a turn" in html and "once nothing is running" in html and "in 10 minutes" in html
    assert "writes its hand-over, is condensed and goes on" in html
    assert "its watch" not in html
    watched = js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,watches:['mail from the team']}}}}, h.cutNoteHtml({busy}))")
    assert "It then starts its watch again." in watched
    two = js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,watches:['a','b']}}}}, h.cutNoteHtml({busy}))")
    assert "It then starts its watches again." in two
    assert js("harness.js", "h.cutNoteHtml({id:'j1',name:'Ada',state:'idle'})") == ""
    assert js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,mark:null}}}}, h.cutUndoHtml({busy}, []))") == ""
    undo = js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,mark:{{at:'77.r'}}}}}}, h.cutUndoHtml({busy}, []))")
    assert 'data-fork="open"' in undo and 'data-at="77.r"' in undo and "Go back to before the last cut" in undo
    opened = js("harness.js", f"(h.HARN.by.j1={{cut:{{wait_minutes:10,mark:{{at:'77.r'}}}}}}, h.FORK.at='77.r', h.FORK.plan={{ok:true,ended_at:null,running:false}}, h.cutUndoHtml({busy}, []))")
    assert "not the files changed since" in opened


# ── the page, in a browser, wide and narrow ──

BROWSE = """async (phone) => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms)), posts = [], real = window.fetch;
  const until = async (f) => { for (let i = 0; i < 400; i++) { try { const v = f(); if (v) return v; } catch (e) { /* not there yet */ } await wait(50); } return null; };
  let told = {harness: 'X', effort_levels: [], cut: {wait_minutes: 10, mark: null}};
  window.fetch = async (u, o) => { const p = String(u);
    if (p.endsWith('/harness')) return new Response(JSON.stringify(told), {status: 200, headers: {'content-type': 'application/json'}});
    if (p.startsWith('/agents/compact')) { posts.push([p, JSON.parse(o.body)]); return new Response(JSON.stringify({ok: true, detail: 'Ada is in a turn. It is stopped at the next free moment.'}), {status: 200}); }
    if (p.startsWith('/agents/continue/plan')) { posts.push([p, null]); return new Response(JSON.stringify({ok: true, who: 'Ada', running: false, ended_at: '2030-01-01T10:00:00Z', inside_turn: true}), {status: 200}); }
    return real(u, o); };
  const see = (s) => [...document.querySelectorAll(s)].find(e => e.offsetParent), out = {posts};
  HARN.key = null; await harnessRead(TALK.job);
  if (phone) document.querySelector('.det-more').open = true;
  (await until(() => see('.chat-btn'))).click(); await until(() => see('.chat-menu'));
  out.busyNote = (see('[data-cut=note]') || {}).innerText || '';
  const r = see('.chat-menu').getBoundingClientRect(); out.inside = r.left >= 0 && r.right <= innerWidth;
  out.noUndoYet = !see('[data-fork=open][data-at$=".r"]');
  told = {...told, cut: {wait_minutes: 10, mark: {at: '4711.r', when: '2030-01-01T10:00:00Z'}}}; await harnessRead(TALK.job);
  if (phone) document.querySelector('.det-more').open = true;
  if (!see('.chat-menu')) (await until(() => see('.chat-btn'))).click();
  const undo = await until(() => see('[data-fork=open][data-at="4711.r"]')); out.undo = undo ? undo.innerText : '';
  undo.click(); await until(() => see('.talk-fork')); await until(() => (see('.talk-fork') || {innerText: ''}).innerText.includes('just before the cut'));
  out.question = (see('.talk-fork') || {}).innerText || '';
  const box = see('.talk-fork').getBoundingClientRect(); out.boxInside = box.left >= 0 && box.right <= innerWidth;
  window.__cut = {posts, until, see};
  return out;
}"""

CLICK = """async () => {
  const {posts, until, see} = window.__cut;
  (await until(() => see('[data-chat=compact]'))).click(); await until(() => posts.some(p => p[0].startsWith('/agents/compact')));
  return posts;
}"""


def test_the_menu_says_what_condensing_in_a_turn_will_do_and_offers_the_way_back(chromium_available: bool) -> None:  # noqa: F811
    from tests.test_navigation_ui import _ada, _console, _run

    async def look(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await _ada(page)
            await page.evaluate("() => { const a = talkSessions().find(x => String(x.name).includes('Ada')); if (a) a.state = 'working'; }")
            out: dict[str, Any] = await page.evaluate(BROWSE, width < 500)
            out["posts"] = await page.evaluate(CLICK)
            await browser.close()
            return out | {"errors": errors}

    for width in (1280, 390):
        got = _run(look(width))
        assert not got["errors"], got["errors"]
        assert "Ada is in a turn" in got["busyNote"] and "in 10 minutes" in got["busyNote"] and got["inside"] and got["noUndoYet"], (width, got)
        assert got["undo"] == "Go back to before the last cut" and "Go back to before the last cut of Ada" in got["question"] and "just before the cut" in got["question"] and "not the files changed since" in got["question"] and got["boxInside"], (width, got)
        assert [(p.split("?")[0], b and b.get("in_turn")) for p, b in got["posts"]] == [("/agents/continue/plan", None), ("/agents/compact", True)], got["posts"]
