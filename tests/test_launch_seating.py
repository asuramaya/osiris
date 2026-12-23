"""A launched or resumed session ends up in its seat, whichever way the pieces arrive."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from scripts import osiris_hook
from src import mcp_server as srv
from src.actions.core import Actions
from src.orchestrator import handshake, launch_tickets, trigger
from src.orchestrator.agents import fold_existing_zero_turn_phantoms, lineage_head
from src.orchestrator.folds import living_heads
from src.orchestrator.home import seatless
from src.orchestrator.mailbox import ack_messages, send_message
from src.orchestrator.mounts import find_mount, save_mount
from src.orchestrator.seats import bind_holder, ensure_seat, rehold_seat, seat_occupancy

OLD, HEIR, NOW = "agent:01dc0de1", "agent:01dc0de1-ii", datetime.now(UTC)
SID = "5e551011"


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, actions: Actions) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(srv, "_pool", actions.pool)

    async def nobody(*a: Any, **kw: Any) -> bool:
        return False  # no running session is tied to any generation: the cleanup's worst case

    monkeypatch.setattr("src.orchestrator.agents.is_occupied_by_a_live_body", nobody)


async def _seat(actions: Actions, handle: str = "Marquee", holder: str = OLD) -> tuple[str, str]:
    seat = (await ensure_seat(actions, house="movies", handle=handle, source=holder))["seat_id"]
    await bind_holder(actions, seat_id=seat, agent_id=holder, source=holder)
    office = Path.home() / "offices" / handle.lower()
    office.mkdir(parents=True)
    oid = await actions.create_or_find_object("Seat", seat, "test")
    await actions.assert_property(oid, "anchor_cwd", str(office), "test", NOW, 0.9)
    return seat, str(office)


def _folder(session: str = SID) -> str:
    job = Path.home() / ".claude" / "jobs" / session
    job.mkdir(parents=True, exist_ok=True)
    return str(job)


async def _greet(actions: Actions, office: str, session: str = SID) -> dict[str, Any]:
    _folder(session)
    return await handshake.automount(
        actions, session_id=f"{session}-0000-4000-8000-000000000000", cwd=office, actor="test",
        source="startup", root=Path.home() / "none", office_root=Path.home() / "none",
        transcript_path=str(Path.home() / "none" / f"{session}.jsonl"))


async def _launch(actions: Actions, seat: str, *, answers: str | None = SID,
                  during: Any = None, fails: bool = False) -> tuple[dict[str, Any], str]:
    """(what the launch reported, the folder its opening message names)."""
    named: list[str] = []

    async def spawn(repo: str, *, prompt: str, **kw: Any) -> str | None:
        named.append(prompt.split('job_dir="')[1].split('"')[0])
        if fails:
            raise OSError("workspace not trusted")
        if during:
            await during(named[0])
        return answers

    async def nobody_listed(**kw: Any) -> list[dict[str, Any]]:
        return []

    out = await trigger.launch_seat(
        actions, caller="operator", target=seat, operator_authorized=True, substrate="harness",
        spawn=spawn, agents_json=nobody_listed)
    return out, named[0]


async def _mount(office: str, job_dir: str, session: str = SID) -> dict[str, Any]:
    out = await srv.mount(cwd=office, job_dir=job_dir, session_anchor=_folder(session))
    assert isinstance(out, dict)
    return out


async def _holder(actions: Actions, seat: str) -> str:
    return str((await seat_occupancy(actions.pool, seat))["holder"])


async def test_the_launcher_seats_the_session_claude_code_names(actions: Actions) -> None:
    seat, office = await _seat(actions)
    out, told = await _launch(actions, seat)
    assert out["status"] == "launched" and out["seated"] and out["agent"] == HEIR
    row = await find_mount(actions.pool, job_dir=launch_tickets.job_dir_of(SID))
    assert row is not None and row.agent_id == HEIR

    await _greet(actions, office)
    mounted = await _mount(office, told)
    assert mounted["agent"] == HEIR and "anchor_warning" not in mounted
    assert await _holder(actions, seat) == HEIR


async def test_a_session_that_checks_in_before_the_launcher_hears_back(actions: Actions) -> None:
    """Its greeting files it as a visitor first, and `claude --bg` never gives its id."""
    seat, office = await _seat(actions)
    seen: list[str] = []

    async def checks_in(told: str) -> None:
        await _greet(actions, office)
        row = await find_mount(actions.pool, job_dir=launch_tickets.job_dir_of(SID))
        assert row is not None and row.agent_id == f"agent:{SID}"
        seen.append((await _mount(office, told))["agent"])

    out, _ = await _launch(actions, seat, answers=None, during=checks_in)
    assert seen == [HEIR] and not out["seated"] and "seat_note" in out
    assert await _holder(actions, seat) == HEIR


async def test_a_ticket_seats_one_session_and_never_turns_it_back(actions: Actions) -> None:
    seat, office = await _seat(actions)
    _, told = await _launch(actions, seat)
    await _mount(office, told)
    stranger = await _mount(office, told, session="0ddba110")
    assert stranger["agent"] == "agent:0ddba110"
    assert stranger["anchor_warning"]["launch_ticket"] == "not accepted"

    # the same session, a generation later, still has the opening message in its history
    later = await actions.create_or_find_object("Agent", "agent:01dc0de1-iii", "test")
    old = await actions.create_or_find_object("Agent", HEIR, "test")
    await actions.assert_property(old, "succeeded_by", "agent:01dc0de1-iii", "test", NOW, 0.9)
    await actions.assert_property(later, "succeeded_from", HEIR, "test", NOW, 0.9)
    await bind_holder(actions, seat_id=seat, agent_id="agent:01dc0de1-iii", source="test")
    await save_mount(actions.pool, job_dir=_folder(), agent_id="agent:01dc0de1-iii",
                     project=None, cwd=office, model=None, session_key=None)
    assert (await _mount(office, told))["agent"] == "agent:01dc0de1-iii"
    assert await _holder(actions, seat) == "agent:01dc0de1-iii"


async def test_cleanup_during_a_launch_leaves_it_alone(actions: Actions) -> None:
    seat, office = await _seat(actions)
    out, told = await _launch(actions, seat, answers=None)
    assert await fold_existing_zero_turn_phantoms(actions) == []
    assert await _holder(actions, seat) == HEIR
    assert (await _mount(office, told))["agent"] == HEIR


@pytest.mark.parametrize("fails", [True, False], ids=["never started", "never checked in"])
async def test_cleanup_returns_the_seat_when_a_launch_failed(
    actions: Actions, fails: bool,
) -> None:
    seat, _ = await _seat(actions)
    out, _ = await _launch(actions, seat, fails=fails, answers=None)
    assert out["status"] == ("refused-spawn" if fails else "launched")
    if not fails:
        await actions.pool.execute("UPDATE launch_tickets SET created_at=now()-interval '1 hour'")
    folded = await fold_existing_zero_turn_phantoms(actions)
    assert folded == [{"phantom": HEIR, "restored_to": OLD}]
    assert await _holder(actions, seat) == OLD


async def test_a_long_history_is_followed_to_its_end(actions: Actions) -> None:
    ids = [OLD] + [f"{OLD}-g{n}" for n in range(40, 170)]
    oids = [await actions.create_or_find_object("Agent", a, "test") for a in ids]
    for oid, nxt in zip(oids, ids[1:], strict=False):
        await actions.assert_property(oid, "succeeded_by", nxt, "test", NOW, 0.9)
    assert await lineage_head(actions.pool, OLD) == ids[-1]
    assert (await living_heads(actions.pool, [OLD]))[OLD] == ids[-1]
    # a loop still ends
    await actions.assert_property(oids[-1], "succeeded_by", OLD, "test", NOW, 0.9)
    assert await lineage_head(actions.pool, OLD) == ids[-1]


async def test_a_launch_follows_a_deliberate_seat_move(actions: Actions) -> None:
    seat, _ = await _seat(actions)
    await bind_holder(actions, seat_id=seat, agent_id=HEIR, source="test")
    await actions.create_or_find_object("Agent", "agent:ca11ab1e", "test")
    sent = [(await send_message(actions.pool, from_agent="agent:f00dface", from_project=None,
                                to_agent=seat, body=body, grade="ask"))["id"]
            for body in ("handled", "still open")]
    await ack_messages(actions.pool, "movies", [sent[0]], reader_agent=HEIR)
    moved = await rehold_seat(actions, seat_id=seat, agent_id="agent:ca11ab1e",
                              because="the operator said so", actor="test", dry_run=False)
    assert moved["new_holder"] == "agent:ca11ab1e"
    assert await trigger._seat_lineage_ancestor(actions.pool, seat) == "agent:ca11ab1e"
    # mail the old line had settled is not unread again; the rest is the new holder's
    settled = await actions.pool.fetch(
        "SELECT message_id FROM message_recipients WHERE agent_id='agent:ca11ab1e' "
        "AND read_at IS NOT NULL")
    assert [r["message_id"] for r in settled] == [sent[0]]


async def test_a_resumed_session_is_seated_from_any_folder(actions: Actions) -> None:
    seat, office = await _seat(actions)
    # it last ran elsewhere, and a stray greeting has filed it as a visitor since
    await save_mount(actions.pool, job_dir=_folder(), agent_id=f"agent:{SID}", project=None,
                     cwd="/somewhere/else", model=None, session_key=None)
    assert await trigger.seat_resumed(actions, f"{SID}-0000", holder=OLD, seat_id=seat,
                                      cwd=office, project="movies", actor="test")
    greeted = await _greet(actions, office)
    assert greeted["agent"] == OLD
    # Claude Code started a copy under a new id: the launcher seats that one too
    assert await trigger.seat_resumed(actions, "c0b1e500", holder=OLD, seat_id=seat,
                                      cwd=office, project="movies", actor="test")
    assert (await _greet(actions, office, "c0b1e500"))["agent"] == OLD
    # a seat that has gone to someone else is not taken back
    await actions.create_or_find_object("Agent", "agent:ca11ab1e", "test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:ca11ab1e", source="test")
    assert not await trigger.seat_resumed(actions, SID, holder=OLD, seat_id=seat,
                                          cwd=office, project="movies", actor="test")


async def test_greeting_a_new_session_searches_for_no_file(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def searched(*a: Any, **kw: Any) -> None:
        raise AssertionError("a session with nothing written was searched for")

    for name in ("fork_seat", "compact_seat", "identity_reading"):
        monkeypatch.setattr(handshake, name, searched)
    assert (await _greet(actions, str(Path.home())))["agent"] == f"agent:{SID}"


def test_the_greeting_waits_out_a_slow_server() -> None:
    # the slowest one measured took 3.7 s; Claude Code stops the whole hook at 10
    assert 5 <= osiris_hook._TIMEOUTS["whisper"] < 10


async def test_home_names_agents_working_without_their_seat(actions: Actions) -> None:
    seat, office = await _seat(actions)
    rows = [{"id": SID, "name": "Marquee", "state": "working", "project": "movies",
             "url": "u", "command": "c", "at": None}]
    await _launch(actions, seat)
    assert await seatless(actions.pool, rows, datetime.now(UTC)) == []  # still starting
    soon = datetime.now(UTC) + timedelta(minutes=5)
    [late] = await seatless(actions.pool, rows, soon)
    assert late["title"] == "Marquee was started but never checked in"
    assert late["kind"] == "seat" and late["url"] == "u"

    await actions.pool.execute("UPDATE launch_tickets SET checked_in_at=now()")
    assert await seatless(actions.pool, rows, soon) == []
    await save_mount(actions.pool, job_dir=_folder(), agent_id=f"agent:{SID}", project=None,
                     cwd=office, model=None, session_key=None)
    [visitor] = await seatless(actions.pool, rows, soon)
    assert visitor["title"] == "Marquee is running without its seat"
