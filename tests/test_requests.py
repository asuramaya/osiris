"""An agent's request to the operator comes back when its session, or its manager's, is opened."""
from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from scripts import osiris_hook
from src.actions.core import Actions
from src.orchestrator.mailbox import (
    OPERATOR_ADDR,
    ack_messages,
    classify_brief,
    dim_brief,
    read_desk,
    send_message,
)
from src.orchestrator.requests import for_the_agent, for_the_operator, headline, waiting_requests

ME, WORKER, OTHER = "agent:aaaa1111", "agent:bbbb2222", "agent:cccc3333"


async def _ask(actions: Actions, sender: str, body: str, days: int = 0, **kw: Any) -> int:
    kw.setdefault("desk_kind", "decision")
    sent = await send_message(actions.pool, from_agent=sender, from_project="p",
                              to_project=OPERATOR_ADDR, body=body, **kw)
    await actions.pool.execute("UPDATE fleet_messages SET created_at=$2 WHERE id=$1",
                               sent["id"], datetime.now(UTC) - timedelta(days=days, minutes=1))
    return int(sent["id"])


async def _manages(actions: Actions) -> None:
    now = datetime.now(UTC)
    seats = {}
    for agent, handle in ((ME, "boss"), (WORKER, "worker")):
        a = await actions.create_or_find_object("Agent", agent, "test")
        s = seats[handle] = await actions.create_or_find_object("Seat", f"seat:{handle}", "test")
        await actions.assert_property(s, "handle", handle, "test", now, 0.9)
        await actions.create_link(a, s, "holds", "test", now, 0.9)
    await actions.create_link(seats["worker"], seats["boss"], "managed_by", "test", now, 0.9)


async def test_a_request_comes_back_to_who_asked_and_to_their_manager(actions: Actions) -> None:
    await _manages(actions)
    mine = await _ask(actions, ME, "may I spend 5 dollars?")
    theirs = await _ask(actions, f"{WORKER}-ii", "plug the drive in", days=4, desk_kind="hands")
    await _ask(actions, OTHER, "unrelated question")
    await _ask(actions, ME, "all green", desk_kind="fyi")

    got = await waiting_requests(actions.pool, f"{ME}-ii")  # a later generation of the asker
    assert [(r["id"], r["own"], r["from"], r["old"]) for r in got] == [
        (mine, True, None, False), (theirs, False, "worker", True)]
    assert [r["id"] for r in await waiting_requests(actions.pool, WORKER)] == [theirs]
    assert await waiting_requests(actions.pool, None) == []


async def test_answered_withdrawn_and_renewed_requests(actions: Actions) -> None:
    answered = await _ask(actions, ME, "one")
    withdrawn = await _ask(actions, ME, "two")
    stale = await _ask(actions, ME, "three", days=5)
    await ack_messages(actions.pool, OPERATOR_ADDR, [answered], reader_agent=OPERATOR_ADDR)
    await dim_brief(actions.pool, withdrawn, because="no longer needed", by=ME)
    before = await waiting_requests(actions.pool, ME)
    assert [(r["id"], r["old"]) for r in before] == [(stale, True)]

    renewed = await _ask(actions, ME, "three, still needed", reply_to=stale)
    after = await waiting_requests(actions.pool, ME)
    assert [(r["id"], r["old"]) for r in after] == [(renewed, False)]


async def test_a_jobs_routine_report_is_not_a_decision(actions: Actions) -> None:
    await _ask(actions, "system:preflight", "3 checks to decide on", desk_kind=None)
    await _ask(actions, "system:guard", "🚨 the database is down", desk_kind=None)
    await _ask(actions, OTHER, "a prod migration", desk_kind=None, grade="ask")
    desk = await read_desk(actions.pool)
    assert {c["body"] for c in desk["needs_decision"]} == {
        "🚨 the database is down", "a prod migration"}
    assert [c["body"] for c in desk["fyi"]] == ["3 checks to decide on"]


@pytest.mark.parametrize(("body", "kind", "grade", "sender", "band"), [
    ("you decide", None, None, "agent:x", "decision"),
    ("you decide", None, "fyi", "agent:x", "fyi"),
    ("needs your hands", None, "ask", "agent:x", "hands"),
    ("you decide", None, None, "cron:x", "fyi"),
    ("plug it in", "hands", None, "cron:x", "hands"),
])
def test_bands(body: str, kind: str | None, grade: str | None, sender: str, band: str) -> None:
    assert classify_brief(body, kind, grade, sender) == band


def _row(n: int, *, own: bool = True, days: int = 0) -> dict[str, Any]:
    return {"id": n, "own": own, "from": None if own else "worker", "title": f"ask {n}",
            "days": days, "old": days >= 3}


def test_a_title_keeps_names_and_drops_markup() -> None:
    assert headline("## **run** `0015_clip_undo`\n\nplease, for #42") == (
        "run 0015_clip_undo please, for #42")


def test_only_the_asker_is_told_to_renew_and_a_long_list_is_cut() -> None:
    assert for_the_agent([]) == for_the_operator([]) == ""
    text = for_the_agent([_row(1), _row(2, own=False, days=9)])
    assert "ack=[<id>]" in text and "renew" not in text
    assert "yours: #3." in for_the_agent([_row(3, days=3)])
    said = for_the_operator([_row(i, days=i) for i in range(5)])
    assert said.splitlines() == [
        "5 requests are waiting for you", "  ask 0 (today)", "  ask 1 (1 d)", "  ask 2 (2 d)",
        "  and 2 more"]


def test_opening_a_session_shows_the_person_and_the_agent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    out: dict[str, Any] = {"agent": ME, "project": "p",
                           "requests": {"agent": "WAITING ON", "operator": "1 request"}}
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: out)
    monkeypatch.setattr(osiris_hook, "_log_post", lambda *a: None)
    monkeypatch.setattr(osiris_hook, "_is_bg_spare_process", lambda: False)
    monkeypatch.setattr("sys.stdin", io.StringIO())
    assert osiris_hook._cmd_whisper({"session_id": "s", "cwd": "/x"}) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["systemMessage"] == "1 request"
    assert shown["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "WAITING ON" in shown["hookSpecificOutput"]["additionalContext"]

    del out["requests"]
    osiris_hook._cmd_whisper({"session_id": "s", "cwd": "/x"})
    assert capsys.readouterr().out.startswith("◈ OSIRIS")


async def test_an_agent_reads_that_its_request_was_put_off_and_is_told_not_to_ask_again(
        actions: Actions) -> None:
    from src.orchestrator import later

    a = await _ask(actions, ME, "Pick the colour for the bar")
    b = await _ask(actions, ME, "Rename the page")
    await later.put_off(actions.pool, [{"source": "request", "id": str(a), "title": "x",
                                        "label": "Decide"}], kind="tomorrow",
                        tz_name="Europe/Berlin")
    got = {r["id"]: r for r in await waiting_requests(actions.pool, ME)}
    assert got[a]["put_off"].startswith("until tomorrow 9:00 (")
    assert "the operator's time)" in got[a]["put_off"] and got[b]["put_off"] is None
    text = for_the_agent(list(got.values()))
    assert f"#{a} from you" in text and ", put off until tomorrow 9:00" in text
    assert "do not ask it again" in text and "no wake" in text
    await later.put_off(actions.pool, [{"source": "request", "id": str(b), "title": "y",
                                        "label": "Decide"}], kind="change", tz_name="UTC")
    again = {r["id"]: r for r in await waiting_requests(actions.pool, ME)}
    assert again[b]["put_off"] == "until it changes"
    await later.bring_back(actions.pool, [f"request:{a}"])
    assert {r["id"]: r for r in await waiting_requests(actions.pool, ME)}[a]["put_off"] is None
