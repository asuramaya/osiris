# ruff: noqa: E501
"""Mail that was handed over and did not arrive (undelivered.py): an ask unread for five minutes is said so to
its sender, once, with the plain reason; the operator's line shows until it is read; a nudge that brought nobody in
is sent again; an fyi, which never wakes anyone, is never reported."""
from __future__ import annotations

from typing import Any

from src.actions.core import Actions
from src.orchestrator import trigger, undelivered


async def _msg(actions: Actions, *, grade: str = "ask", to: str = "agent:late-g1", frm: str = "agent:sender-g1",
               mode: str | None = "queued-human", detail: str | None = None, mins: float = 10) -> int:
    return int(await actions.pool.fetchval(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, grade, dispatch_mode, dispatch_detail, "
        "created_at) VALUES ($1, 'yard', $2, 'please look', $3, $4, $5, now() - make_interval(secs => $6)) RETURNING id",
        frm, to, grade, mode, detail, mins * 60))


async def test_only_an_ask_that_nobody_opened_for_five_minutes_is_not_delivered_yet(actions: Actions) -> None:
    ask = await _msg(actions)
    await _msg(actions, grade="fyi", mode="handed-to-service")             # the case of 26882: an fyi never wakes anyone
    await _msg(actions, mins=2)                                            # not five minutes yet
    read = await _msg(actions)
    await actions.pool.execute("UPDATE fleet_messages SET read_at=now() WHERE id=$1", read)
    seen = await _msg(actions)
    await actions.pool.execute(
        "INSERT INTO message_recipients (message_id, agent_id, delivered_at) VALUES ($1, 'agent:late-g1', now())", seen)
    await _msg(actions, to="operator")
    assert [r["id"] for r in await undelivered.waiting(actions.pool)] == [ask]


async def test_the_sender_is_told_once_in_the_thread_with_the_plain_reason_and_the_operator_line_goes_when_it_is_read(
        actions: Actions) -> None:
    ask = await _msg(actions, mode="queued-human")
    program = await _msg(actions, frm="cron:somejob", mode="trigger-dark")
    assert (await undelivered.sweep(actions.pool))["told"] == 2
    assert (await undelivered.sweep(actions.pool))["told"] == 0            # said once, never again
    note = await actions.pool.fetchrow(
        "SELECT from_agent, to_agent, grade, reply_to, body FROM fleet_messages WHERE reply_to=$1", ask)
    assert note is not None and note["to_agent"] == "agent:sender-g1" and note["grade"] == "fyi" and note["from_agent"] == "cron:undelivered"
    assert f"your message {ask}" in note["body"] and "person works with this agent" in note["body"] and note["body"].startswith("Not delivered yet:")
    assert await actions.pool.fetchval("SELECT count(*) FROM fleet_messages WHERE reply_to=$1", program) == 0   # a program has nobody to tell
    lines = await undelivered.lines(actions.pool, [ask, program])
    assert "a person works with this agent" in lines[ask] and "switched off" in lines[program]                                    # the operator's line, both
    await actions.pool.execute("INSERT INTO message_recipients (message_id, agent_id, delivered_at) VALUES ($1, 'agent:late-g1', now())", ask)
    assert list(await undelivered.lines(actions.pool, [ask, program])) == [program]                               # read: the line goes


def test_a_start_that_failed_keeps_its_own_words_and_a_known_verdict_has_plain_ones() -> None:
    assert undelivered.reason_of("deferred-start", "claude would not start: the model is over its limit") == "claude would not start: the model is over its limit"
    assert "switched off" in undelivered.reason_of("trigger-dark", "the trigger is dark (osiris_trigger_enabled=0)")
    assert undelivered.reason_of(None, None) == "no wake has been tried for it yet"


async def test_a_nudge_the_harness_took_and_nobody_opened_is_sent_again_at_most_twice_more(actions: Actions) -> None:
    async def wake(mid: int, secs: float, n: int = 1) -> None:
        for i in range(n):
            await actions.pool.execute(
                "INSERT INTO agent_wakes (to_project, from_agent, message_id, woke_at, mode, woken) VALUES ('yard', 'x', $1, "
                "now() - make_interval(secs => $2), 'dm-reply', 'agent:late-g1')", mid, secs + i)
    due = await _msg(actions, mode="nudged", mins=5)
    await wake(due, 300)
    fresh = await _msg(actions, mode="nudged", mins=5)
    await wake(fresh, 30)                                                  # tried half a minute ago: wait
    spent = await _msg(actions, mode="nudged-live-holder", mins=9)
    await wake(spent, 300, n=4)                                            # nudged enough
    opened = await _msg(actions, mode="nudged", mins=5)
    await wake(opened, 300)
    await actions.pool.execute("UPDATE fleet_messages SET delivered_at=now() WHERE id=$1", opened)
    await _msg(actions, grade="fyi", mode="nudged", mins=5)
    assert [m for _a, m, _s in await undelivered.renudge_candidates(actions.pool)] == [due]


async def test_the_sweep_sends_the_unarrived_nudge_again_past_the_once_per_message_brake_and_tells_the_sender(
        actions: Actions, monkeypatch: Any) -> None:
    due = await _msg(actions, mode="nudged", mins=6)
    await actions.pool.execute(
        "INSERT INTO agent_wakes (to_project, from_agent, message_id, woke_at, mode, woken) VALUES ('yard', 'x', $1, "
        "now() - interval '5 minutes', 'dm-reply', 'agent:late-g1')", due)
    seen: list[dict[str, Any]] = []

    async def fake(pool: Any, **kw: Any) -> dict[str, str]:
        seen.append(kw)
        return {"mode": "nudged", "detail": "again"}

    monkeypatch.setattr(trigger, "dispatch_dm", fake)
    from src.config.settings import Settings
    rep = await trigger.trigger_mail_tick(actions, settings=Settings(osiris_trigger_enabled=True), spawn=None)
    again = [k for k in seen if k.get("msg_id") == due]
    assert again and again[0]["renudge"] is True and again[0]["addressee"] == "agent:late-g1"
    assert rep["renudged"] == 1 and rep["told"] == 1


async def test_a_message_an_agent_sent_carries_its_id_and_the_page_gets_the_line_under_it(actions: Actions) -> None:
    from src.api.app import _mark_not_delivered
    from src.orchestrator import said_between

    assert said_between.answered(None, '{"sent": 4711, "to_agent": "agent:late-g1"}')["sent_id"] == 4711
    ask = await _msg(actions, mode="queued-human")
    items: list[dict[str, Any]] = [
        {"id": "a", "tool": {"view": {"sent_id": ask}}}, {"id": "b", "tool": {"view": {"sent_id": ask + 1000}}},
        {"id": "c", "tool": None}, {"id": "d", "tool": {"view": {}}}]
    await _mark_not_delivered(actions.pool, items)
    assert "a person works with this agent" in items[0]["not_delivered"] and all("not_delivered" not in i for i in items[1:])


async def test_words_that_stand_in_the_conversation_have_arrived_even_if_the_box_was_never_opened(
        actions: Actions, tmp_path: Any) -> None:
    """The false alarm of 27071: a nudge put the whole message into the agent's conversation, the agent worked
    on it and never opened its box, and five minutes later its sender was told it had not been opened."""
    import json as _json
    folder = tmp_path / "yard"
    folder.mkdir()
    put_in = await _msg(actions, mode="nudged", mins=6)
    never = await _msg(actions, mode="nudged", mins=6)
    only_said = await _msg(actions, mode="nudged", mins=6)
    queued = await _msg(actions, mode="queued-human", mins=6)
    line = lambda who, mid: _json.dumps({"type": who, "message": {"content": f"osiris mail \u00b7 DM #{mid} please look"}}) + "\n"  # noqa: E731
    (folder / "now.jsonl").write_text(line("user", put_in) + line("assistant", only_said) + line("user", queued))
    old = folder / "old.jsonl"
    old.write_text(line("user", never))
    import os
    os.utime(old, (1, 1))                                                  # written before the message was sent
    ids = {r["id"] for r in await undelivered.waiting(actions.pool, root=tmp_path)}
    assert put_in not in ids                                               # in a user turn after it was sent: arrived
    assert {never, only_said} <= ids                                       # an old copy, or the agent merely saying the number
    assert queued in ids                                                   # only a mode that puts words in is looked up
    assert put_in not in {m for _a, m, _s in await undelivered.renudge_candidates(actions.pool, tmp_path)}   # and never nudged again
    assert (await undelivered.sweep(actions.pool))["told"] >= 1
    assert await actions.pool.fetchval("SELECT count(*) FROM fleet_messages WHERE reply_to=$1", put_in) == 0
