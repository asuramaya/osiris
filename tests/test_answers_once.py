# ruff: noqa: E501
"""An answer is written once, however many windows send it; an answered piece of work an agent owns waits for
that agent instead of staying among the operator's questions; Done says who closed it."""
from __future__ import annotations

import asyncio
import uuid

from src.actions.core import Actions
from src.orchestrator import needs
from src.orchestrator import work as work_mod
from src.orchestrator.capture import annotate_thread, open_thread
from src.orchestrator.home_actions import answer as home_answer
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message


async def _request(actions: Actions, body: str = "May I order the jars today?") -> int:
    sent = await send_message(actions.pool, from_agent="agent:12345678", from_project="here",
                              to_project=OPERATOR_ADDR, body=body, desk_kind="decision")
    return int(sent["id"])


async def _replies(actions: Actions, request: int) -> list[str]:
    return [str(r["body"]) for r in await actions.pool.fetch(
        "SELECT body FROM fleet_messages WHERE reply_to=$1 AND from_agent=$2 ORDER BY id",
        request, OPERATOR_ADDR)]


async def test_two_answers_at_the_same_moment_write_one_and_the_second_gets_the_first_back(
        actions: Actions) -> None:
    rid = await _request(actions)
    (ok1, say1), (ok2, say2) = await asyncio.gather(
        home_answer(actions.pool, rid, "Yes, today."), home_answer(actions.pool, rid, "No, wait."))
    assert sorted([ok1, ok2]) == [False, True]
    won = "Yes, today." if ok1 else "No, wait."
    said = say2 if ok1 else say1
    assert said == f"It was already answered: {won}"
    assert await _replies(actions, rid) == [won]
    ok, again = await home_answer(actions.pool, rid, "Maybe.")           # and one that comes later
    assert not ok and again == f"It was already answered: {won}" and await _replies(actions, rid) == [won]


async def test_a_long_first_answer_is_given_back_cut_and_the_next_request_is_still_open(
        actions: Actions) -> None:
    one, two = await _request(actions, "First?"), await _request(actions, "Second?")
    assert (await home_answer(actions.pool, one, "word " * 80))[0]
    ok, say = await home_answer(actions.pool, one, "again")
    assert not ok and say.startswith("It was already answered: word word") and say.endswith("\u2026")
    assert (await home_answer(actions.pool, two, "Fine"))[0]            # another request is its own


async def test_you_decide_is_no_answer_yet_and_a_further_word_in_the_exchange_is_not_refused(
        actions: Actions) -> None:
    from src.orchestrator import messages
    from src.orchestrator.decide import DECIDE_TEXT, TAKE_BACK_TEXT
    rid = await _request(actions)
    assert (await home_answer(actions.pool, rid, DECIDE_TEXT))[0]
    assert await home_answer(actions.pool, rid, DECIDE_TEXT) == (False, "It was already answered: You decide.")
    assert (await home_answer(actions.pool, rid, TAKE_BACK_TEXT, more=True))[0]
    assert (await home_answer(actions.pool, rid, "Yes, today."))[0]          # the real answer follows
    assert not (await home_answer(actions.pool, rid, "No."))[0]
    exchange = await actions.pool.fetchval("SELECT coalesce(thread_id, id) FROM fleet_messages WHERE id=$1", rid)
    assert await messages.write(actions.pool, "And the lids too.", exchange=exchange) == (True, "Sent.")
    assert (await _replies(actions, rid))[-2:] == ["Yes, today.", "And the lids too."]


async def _thread(actions: Actions, text: str, owner: str = "trial-baker") -> str:
    return str(await open_thread(actions, text, repo="p1", kind="task", owner=owner,
                                 source="agent:trial-baker"))


async def _questions(actions: Actions) -> set[str]:
    out = await needs.read_needs(actions.pool)
    return {i["id"] for i in out["items"] if not i.get("default_owner")}


async def test_an_answered_piece_of_work_leaves_the_questions_until_its_owner_reacts(
        actions: Actions) -> None:
    tid = await _thread(actions, "Operator: which colour for the van?")
    other = await _thread(actions, "Operator: which flour do we keep?")
    assert {tid, other} <= await _questions(actions)
    assert (await work_mod.act(actions.pool, [tid], "answer", text="Blue."))["done"] == [tid]
    now = await _questions(actions)
    assert tid not in now and other in now
    waiting = await work_mod.read_work(actions.pool, pile="waiting")
    row = next(i for i in waiting["items"] if i["id"] == tid)
    assert row["why"] == "You answered it. It comes back when its owner reacts."
    # the operator's own later words (keep it open) do not bring it back
    assert (await work_mod.act(actions.pool, [tid], "keep", text="Still on my mind."))["done"] == [tid]
    assert tid not in await _questions(actions)
    # its owner says something: it is a question again
    assert await annotate_thread(actions, tid, "Thanks, I will paint it blue.",
                                 source="agent:trial-baker")
    assert tid in await _questions(actions)


async def test_a_change_of_state_by_someone_else_also_brings_it_back_and_an_automatic_writer_does_not(
        actions: Actions) -> None:
    tid = await _thread(actions, "Operator: pick the opening hours")
    assert (await work_mod.act(actions.pool, [tid], "answer", text="Nine to five."))["done"] == [tid]
    assert tid not in await _questions(actions)
    assert await annotate_thread(actions, tid, "checked again", source="landing-auditor")
    assert tid not in await _questions(actions)                          # a program's pass is no reaction
    assert await annotate_thread(actions, tid, "Hours updated.", source="agent:someone-else")
    assert tid in await _questions(actions)


async def test_done_says_the_operator_closed_it_and_adds_their_words(actions: Actions) -> None:
    one = await _thread(actions, "Operator: close this when checked")
    two = await _thread(actions, "Operator: and this one too")
    assert (await work_mod.act(actions.pool, [one], "close"))["done"] == [one]
    assert (await work_mod.act(actions.pool, [two], "close", text="All done, thanks."))["done"] == [two]
    got = {str(r["object_id"]): str(r["v"]) for r in await actions.pool.fetch(
        "SELECT object_id, a.value #>> '{}' AS v FROM current_assertions a "
        "WHERE a.name='resolved_because' AND a.object_id = ANY($1::uuid[])", [uuid.UUID(one), uuid.UUID(two)])}
    assert got == {one: "Closed by the operator.", two: "Closed by the operator. All done, thanks."}


async def test_a_seat_owner_is_told_by_letter_and_its_reply_to_that_letter_brings_the_work_back(
        actions: Actions) -> None:
    from datetime import UTC, datetime

    seat = await actions.create_or_find_object("Seat", "seat:oven-baker", "test")
    await actions.assert_property(seat, "handle", "oven", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    tid = await _thread(actions, "Operator: should the racks be washed on Sunday?", owner="seat:oven-baker")
    out = await work_mod.act(actions.pool, [tid], "answer", text="Sunday.")
    assert out["done"] == [tid] and "notes" not in out                    # the owner was told: nothing to say
    letter = await actions.pool.fetchrow(
        "SELECT id, to_agent FROM fleet_messages WHERE body LIKE '%thread of yours%' ORDER BY id DESC LIMIT 1")
    assert letter is not None and letter["to_agent"] == "seat:oven-baker"
    assert tid not in await _questions(actions)
    # the seat answers by mail, not by a note on the thread: that is a reaction too
    await send_message(actions.pool, from_agent="agent:12345678", from_project="here",
                       to_project=OPERATOR_ADDR, body="Sunday it is.", reply_to=int(letter["id"]))
    assert tid in await _questions(actions)


async def test_an_owner_nobody_can_write_to_is_said_and_only_a_note_brings_the_work_back(
        actions: Actions) -> None:
    tid = await _thread(actions, "Operator: which colour for the van?", owner="no-such-agent")
    out = await work_mod.act(actions.pool, [tid], "answer", text="Blue.")
    assert out["done"] == [tid] and out["notes"] == {tid: "Noted, but nobody could be told."}
    assert tid not in await _questions(actions)
    assert await annotate_thread(actions, tid, "Seen.", source="agent:someone")
    assert tid in await _questions(actions)
