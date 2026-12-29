"""A question that has waited two hours (of the time the services ran) gets one reminder."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.actions.core import Actions
from src.orchestrator import ask_reminder as ar
from src.orchestrator.mailbox import send_message
from src.orchestrator.mounts import save_mount

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


async def _ask(actions: Actions, to: str = "agent:ada11111",
               text: str = "Please look at the gutter.", sender: str = "agent:bo222222",
               grade: str = "ask") -> int:
    out = await send_message(actions.pool, from_agent=sender, from_project=None, to_agent=to,
                             body=text, grade=grade)
    await actions.pool.execute("UPDATE fleet_messages SET created_at = $2 WHERE id = $1",
                               out["id"], T0 - timedelta(minutes=5))
    return int(out["id"])


async def _waited(actions: Actions, msg: int, secs: int) -> None:
    await actions.pool.execute(
        "UPDATE fleet_messages SET awake_waited_secs = $2 WHERE id = $1", msg, secs)


async def _reminders(actions: Actions) -> list[Any]:
    return await actions.pool.fetch(
        "SELECT to_agent, body, grade FROM fleet_messages WHERE from_agent = $1 ORDER BY id",
        ar.SENDER)


async def _start_clock(actions: Actions, at: datetime) -> None:
    await ar.tick(actions.pool, now=at)


async def test_a_question_that_waited_two_hours_gets_one_reminder_and_never_a_second(
        actions: Actions) -> None:
    msg = await _ask(actions)
    await _start_clock(actions, T0)
    await _waited(actions, msg, ar.WAIT_SECS - 60)
    assert (await ar.tick(actions.pool, now=T0 + timedelta(seconds=30)))["reminded"] == 0
    assert (await ar.tick(actions.pool, now=T0 + timedelta(seconds=90)))["reminded"] == 1
    got = await _reminders(actions)
    assert len(got) == 1 and got[0]["to_agent"] == "agent:ada11111" and got[0]["grade"] == "ask"
    assert "Please look at the gutter." in got[0]["body"] and "one reminder" in got[0]["body"]
    for minute in range(1, 40):         # hours more of waiting: never a second
        await ar.tick(actions.pool, now=T0 + timedelta(minutes=minute * 10))
    assert len(await _reminders(actions)) == 1


async def test_the_hours_the_computer_was_off_do_not_count(actions: Actions) -> None:
    msg = await _ask(actions)
    await _start_clock(actions, T0)
    await ar.tick(actions.pool, now=T0 + timedelta(hours=10))     # off for ten hours
    waited = await actions.pool.fetchval(
        "SELECT awake_waited_secs FROM fleet_messages WHERE id = $1", msg)
    assert waited == ar.MAX_STEP_SECS and not await _reminders(actions)


async def test_the_wait_is_kept_over_a_restart(actions: Actions) -> None:
    msg = await _ask(actions)
    await _start_clock(actions, T0)
    await _waited(actions, msg, ar.WAIT_SECS - 10)
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=60))   # one service
    assert len(await _reminders(actions)) == 1
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=120))  # the next one: nothing new
    assert len(await _reminders(actions)) == 1


async def test_several_waiting_questions_make_one_reminder(actions: Actions) -> None:
    first = await _ask(actions, text="Check the roof.")
    second = await _ask(actions, text="Check the door.", sender="agent:cy333333")
    await _start_clock(actions, T0)
    for m in (first, second):
        await _waited(actions, m, ar.WAIT_SECS)
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=30))
    got = await _reminders(actions)
    assert len(got) == 1
    assert "Check the roof." in got[0]["body"] and "Check the door." in got[0]["body"]
    assert got[0]["body"].startswith("2 questions")


async def test_none_when_answered_withdrawn_replaced_or_a_word_came_back(actions: Actions) -> None:
    read = await _ask(actions, to="agent:ada11111", text="Read already.")
    withdrawn = await _ask(actions, to="agent:dee44444", text="Withdrawn.")
    talked = await _ask(actions, to="agent:fay55555", text="Said it is on it.")
    await _start_clock(actions, T0)
    for m in (read, withdrawn, talked):
        await _waited(actions, m, ar.WAIT_SECS)
    await actions.pool.execute("UPDATE fleet_messages SET read_at = now() WHERE id = $1", read)
    await actions.pool.execute(
        "UPDATE fleet_messages SET moot_at = now(), read_at = now() WHERE id = $1", withdrawn)
    await send_message(actions.pool, from_agent="agent:fay55555", from_project=None,
                       to_agent="agent:bo222222", body="On it.", grade="fyi")
    await actions.pool.execute(
        "UPDATE fleet_messages SET created_at = $1 WHERE from_agent = 'agent:fay55555'",
        T0 + timedelta(seconds=1))
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=30))
    assert await _reminders(actions) == []


async def test_none_while_it_is_at_work_and_then_one_when_it_stopped(actions: Actions) -> None:
    msg = await _ask(actions)
    await _start_clock(actions, T0)
    await _waited(actions, msg, ar.WAIT_SECS)
    await save_mount(actions.pool, job_dir="/tmp/jobs/ada", agent_id="agent:ada11111",
                     project="osiris", cwd="/tmp/ada", model=None, session_key=None)
    await actions.pool.execute(
        "UPDATE agent_mounts SET last_seen = $1 WHERE agent_id = 'agent:ada11111'",
        T0 + timedelta(seconds=20))
    assert (await ar.tick(actions.pool, now=T0 + timedelta(seconds=40)))["reminded"] == 0
    assert (await ar.tick(actions.pool, now=T0 + timedelta(minutes=5)))["reminded"] == 1


async def test_a_reminder_is_not_itself_reminded(actions: Actions) -> None:
    msg = await _ask(actions, sender=ar.SENDER)
    await _start_clock(actions, T0)
    await _waited(actions, msg, ar.WAIT_SECS)
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=30))
    assert await _reminders(actions) == [] or all(
        r["body"] == "Please look at the gutter." for r in await _reminders(actions))


async def test_the_page_of_the_conversation_says_which_asks_were_reminded(
        actions: Actions) -> None:
    from src.orchestrator import conversation_reads as cr
    from src.orchestrator.messages import Names
    first = await _ask(actions)
    second = await _ask(actions, text="And the margin?")
    await _start_clock(actions, T0)
    await _waited(actions, first, ar.WAIT_SECS - 60)
    await ar.tick(actions.pool, now=T0 + timedelta(seconds=90))
    cid = await actions.pool.fetchval(
        "SELECT conversation_id FROM fleet_messages WHERE id = $1", first)
    page = await cr.read_conversation(actions.pool, Names(), cid)
    assert page is not None
    by_id = {i["id"]: i for i in page["items"]}
    assert "reminded" in by_id[first] and "reminded" not in by_id[second]
