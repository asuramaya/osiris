# ruff: noqa: E501
"""Settling and condensing as one act: the hand-over first unless the newest covers the last work,
then the condensing; a running turn is waited for, not refused; where no hand-over comes the person
is told and may condense anyway. Made-up program and rows; nothing real is asked."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import condense_act as act

from tests.node_page import NODE, js

SID = "dead0001"
FULL = "dead0001-0000-4000-8000-000000000001"


class _World:
    """The program's list as the act sees it, and what the made-up program was asked."""

    def __init__(self, *, busy: bool = False, covers: bool = False) -> None:
        self.busy, self.covers, self.alive = busy, covers, True
        self.said: list[str] = []
        self.compacted: list[tuple[str, str]] = []
        self.takes_say, self.takes_compact = True, True

    async def listing(self) -> list[dict[str, Any]]:
        return [{"id": SID, "sessionId": FULL, "name": "[osiris] Ada", "cwd": "/w", "state": "working",
                 "status": "busy" if self.busy else "idle", "pid": 7 if self.alive else None}]

    async def say(self, *, session_id: str, text: str) -> dict[str, Any]:
        self.said.append(text)
        return {"said": self.takes_say, "why": "" if self.takes_say else "The program did not take it."}

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        self.compacted.append((session_id, keep))
        return {"said": self.takes_compact, "why": "" if self.takes_compact else "It was not sent."}


@pytest.fixture(autouse=True)
def _quick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(act.FOLDER_ENV, str(tmp_path / "acts"))
    monkeypatch.setattr(act, "POLL", 0.01)
    monkeypatch.setattr(act, "_TASKS", {})


def _world(monkeypatch: pytest.MonkeyPatch, **kw: Any) -> _World:
    world = _World(**kw)
    monkeypatch.setattr(act, "covered", lambda transcript: world.covers)
    monkeypatch.setattr(act, "_transcript", lambda session: "/made/up.jsonl")
    return world


async def _until(check: Any, seconds: float = 3.0) -> None:
    for _ in range(int(seconds / 0.01)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not come to be")


async def _go(actions: Actions, world: _World, keep: str = "", **kw: Any) -> dict[str, Any]:
    return await act.start(actions.pool, SID, keep, list_sessions=world.listing, adapter=world, **kw)


async def test_a_hand_over_that_covers_the_work_goes_straight_to_the_condensing(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, covers=True)
    got = await _go(actions, world, "  the plan\nand the bugs ")
    assert got["ok"] is True and "is condensed now" in got["detail"]
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.CONDENSING)
    assert world.said == [] and world.compacted == [(FULL, "the plan and the bugs")]
    assert act.line(act.read(SID)) == "Condensing its memory."


async def test_without_a_covering_hand_over_it_is_asked_for_first_and_condensed_after_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, covers=False)
    await _go(actions, world)
    await _until(lambda: world.said)
    assert act.read(SID)["phase"] == act.SAVING and act.line(act.read(SID)) == "Saving what it knows."
    assert world.compacted == []                                 # not before the hand-over
    assert "settle()" in world.said[0] and "last thing you do" in world.said[0]
    world.covers = True                                          # the agent wrote it and its turn ended
    await _until(lambda: world.compacted)
    await _until(lambda: act.read(SID)["phase"] == act.CONDENSING)
    assert len(world.said) == 1                                  # asked once


async def test_a_running_turn_is_waited_for_not_refused(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, busy=True, covers=True)
    got = await _go(actions, world)
    assert got["ok"] is True and "in a turn" in got["detail"] and "when the turn ends" in got["detail"]
    assert "if it needs one" in got["detail"]
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.WAITING)
    assert act.line(act.read(SID)) == "Condensing waits for this turn to end." and world.compacted == []
    world.busy = False                                           # the turn ended
    await _until(lambda: world.compacted)


async def test_where_no_hand_over_comes_it_says_so_and_the_person_may_condense_anyway_or_leave_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, covers=False)
    await _go(actions, world, "keep this", save_wait=0.1)
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.UNSAVED)
    assert "did not write its hand-over" in act.line(act.read(SID)) and world.compacted == []
    done = await act.go_on(actions.pool, SID, list_sessions=world.listing, adapter=world)
    assert done["ok"] is True and world.compacted == [(FULL, "keep this")]
    assert act.read(SID)["phase"] == act.CONDENSING
    # leaving it instead
    act._write(SID, {"phase": act.UNSAVED, "since": "2026-12-30T00:00:00+00:00", "by": "you", "keep": ""})
    assert act.leave(SID)["ok"] is True and act.read(SID) is None
    assert (await act.go_on(actions.pool, SID, list_sessions=world.listing, adapter=world))["ok"] is False


async def test_a_program_that_cannot_be_asked_leaves_the_act_at_unsaved_with_its_reason(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, covers=False)
    world.takes_say = False
    await _go(actions, world)
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.UNSAVED)
    assert "The program did not take it." in act.line(act.read(SID)) and world.compacted == []
    # and the condensing itself not being taken is said too
    world2 = _world(monkeypatch, covers=True)
    world2.takes_compact = False
    act.leave(SID)
    await _go(actions, world2)
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.UNSAVED)
    assert "It was not sent." in act.line(act.read(SID))


async def test_one_act_at_a_time_and_not_for_an_agent_that_is_not_running(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, busy=True, covers=True)
    assert (await _go(actions, world))["ok"] is True
    again = await _go(actions, world)
    assert again["ok"] is False and "is being condensed already" in again["detail"]
    act.leave(SID)
    world.alive = False
    off = await _go(actions, world)
    assert off["ok"] is False and "not running" in off["detail"]


def test_the_line_goes_when_the_programs_own_condensing_is_over(monkeypatch: pytest.MonkeyPatch) -> None:
    act._write(SID, {"phase": act.CONDENSING, "since": "2020-01-01T00:00:00+00:00", "by": "you", "keep": ""})
    act.end_if_over(SID, True)
    assert act.read(SID) is not None                              # the program still condenses
    act.end_if_over(SID, False)
    assert act.read(SID) is None


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_chat_shows_one_line_where_the_act_is_and_the_choice_where_no_hand_over_came() -> None:
    saving = "{id:'j1',name:'Ada',condense_act:{phase:'saving',line:'Saving what it knows.'}}"
    assert "Saving what it knows." in js("condensing.js", f"h.condensingLineHtml({saving})")
    unsaved = "{id:'j1',name:'Ada',condense_act:{phase:'unsaved',line:'It did not write its hand-over.'}}"
    html = js("condensing.js", f"h.condensingLineHtml({unsaved})")
    assert 'data-condense="anyway"' in html and 'data-condense="leave"' in html and "Condense anyway" in html
    own = "{id:'j1',name:'Ada',state:'condensing',condensing:{since:'2026-12-30T01:00:00Z',by:'you'},condense_act:{phase:'condensing',line:'Condensing its memory.'}}"
    both = js("condensing.js", f"h.condensingLineHtml({own})")
    assert "Condensing its memory." not in both and "is being condensed" in both     # one line, the program's own
    assert js("condensing.js", "h.condensingLineHtml({id:'j1',name:'Ada'})") == ""


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_words_to_an_agent_wait_only_while_it_saves_and_condenses() -> None:
    def waits(phase: str) -> Any:
        sessions = f"[{{id:'j1',state:'idle',condense_act:{{phase:'{phase}'}}}}]"
        return js("outbox.js", f"(globalThis.talkSessions=()=>{sessions}, h.outboxCondensing('j1'))")

    assert [waits(p) for p in ("waiting", "saving", "condensing", "unsaved")] == [False, True, True, False]
    assert js("outbox.js", "(globalThis.talkSessions=()=>[{id:'j1',state:'idle'}], h.outboxCondensing('j1'))") is False


# --- mended after review: a restart, an early end, the stamp, the same line for Osiris ----------

async def test_an_act_that_was_going_on_when_the_console_restarted_is_taken_up_from_its_file(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(monkeypatch, covers=True)
    now = act.datetime.now(act.UTC).isoformat()
    act._write(SID, {"phase": act.WAITING, "since": now, "by": "you", "keep": "the plan"})
    assert act._TASKS == {}                                      # the old process's task is gone
    taken = await act.resume_all(actions.pool, list_sessions=world.listing, adapter=world)
    assert taken == 1
    await _until(lambda: world.compacted)
    assert world.compacted == [(FULL, "the plan")] and act.read(SID)["phase"] == act.CONDENSING
    # a saving act was asked already: it is not asked a second time
    world2 = _world(monkeypatch, covers=False)
    act.leave(SID)
    act._write(SID, {"phase": act.SAVING, "since": now, "by": "you", "keep": ""})
    await act.resume_all(actions.pool, list_sessions=world2.listing, adapter=world2)
    await asyncio.sleep(0.1)
    world2.covers = True
    await _until(lambda: world2.compacted)
    assert world2.said == []
    # one older than its waits is said to be unsaved, and start() is not refused by a file alone
    act.leave(SID)
    act._write(SID, {"phase": act.SAVING, "since": "2020-01-01T00:00:00+00:00", "by": "you", "keep": ""})
    assert await act.resume_all(actions.pool, list_sessions=world.listing, adapter=world) == 0
    assert act.read(SID)["phase"] == act.UNSAVED and "restarted" in act.line(act.read(SID))
    act._write(SID, {"phase": act.WAITING, "since": now, "by": "you", "keep": ""})   # no task behind it
    world3 = _world(monkeypatch, covers=True)
    assert (await _go(actions, world3))["ok"] is True


async def test_once_a_turn_after_the_asking_is_over_and_still_uncovered_it_says_so_after_twenty_seconds(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(act, "GRACE", 0.05)
    world = _world(monkeypatch, covers=False)
    await _go(actions, world, save_wait=60.0)                    # the wait would be a minute
    await _until(lambda: world.said)
    world.busy = True                                            # the turn after the asking
    await asyncio.sleep(0.05)
    world.busy = False                                           # and it is over, uncovered
    await _until(lambda: (act.read(SID) or {}).get("phase") == act.UNSAVED, seconds=2.0)
    assert "does not cover its last work" in act.line(act.read(SID)) and world.compacted == []


def test_the_line_stays_until_a_boundary_newer_than_the_asking_is_in_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    chat = tmp_path / "chat.jsonl"
    monkeypatch.setattr(act, "_transcript", lambda session: str(chat))
    asked = act.datetime.now(act.UTC)
    older = {"type": "system", "subtype": "compact_boundary", "timestamp": (asked - timedelta(hours=2)).isoformat()}
    chat.write_text(json.dumps(older) + "\n")
    act._write(SID, {"phase": act.CONDENSING, "since": asked.isoformat(), "condensing_at": asked.isoformat(), "by": "you", "keep": ""})
    act.end_if_over(SID, True)
    assert act.read(SID) is not None                    # the program's own line is there: not our business
    act.end_if_over(SID, False)
    assert act.read(SID) is not None                    # no boundary since the asking: it is still going on
    newer = {**older, "timestamp": (asked + timedelta(seconds=30)).isoformat()}
    with chat.open("a") as fh:
        fh.write(json.dumps(newer) + "\n")
    act.end_if_over(SID, False)
    assert act.read(SID) is None                        # the condensing is in the file: the line goes
    long_ago = "2020-01-01T00:00:00+00:00"              # no boundary ever, but the program's own limit passed
    chat.write_text("")
    act._write(SID, {"phase": act.CONDENSING, "since": long_ago, "condensing_at": long_ago, "by": "you", "keep": ""})
    act.end_if_over(SID, False)
    assert act.read(SID) is None


async def test_osiris_own_condensing_at_its_point_shows_the_same_line_by_osiris(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator import stophook_logic as hook_logic

    async def job_for(ids: Any) -> dict[str, Any]:
        return {"short": SID}

    async def reply(job: Any, text: str) -> bool:
        return True

    from src.orchestrator import mounts

    async def row_of(db: Any, session_id: str) -> dict[str, Any]:
        return {"agent_id": "agent:aaaa1111"}

    monkeypatch.setattr(mounts, "find_session_row", row_of)
    got = await hook_logic.compute_self_compaction(
        actions.pool, session_id=FULL, pct=75, threshold=70, job_for=job_for, reply=reply)
    assert got["compacted"] is True
    mine = act.read(FULL)
    assert mine is not None and mine["phase"] == act.CONDENSING and mine["by"] == "osiris"


def test_a_refused_typed_compact_leaves_what_was_typed_in_the_box() -> None:
    """Only the words of the code are looked at here (the page's send path needs a whole page): the
    draft is deleted inside the branch where the act was taken, never before it is known."""
    from tests.node_page import STATIC

    source = (STATIC / "conversation.js").read_text()
    start = source.index("var typed = text && !pics")
    block = source[start:source.index("ownHand(text ||", start)]
    assert "if (said.ok) { delete TALK.drafts[a.id]; talkDraftsSave(); }" in block
    assert block.count("delete TALK.drafts") == 1
