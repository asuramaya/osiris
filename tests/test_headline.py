"""The plain sentence beside a piece of work, a question and a closing note: what it may hold,
where it can be given, where it is read; and which open notes a program wrote."""
from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.orchestrator import headline, needs, work
from src.orchestrator.agents import AgentIdentity
from src.orchestrator.capture import assign_thread, correct_thread_summary, open_thread
from src.orchestrator.mailbox import send_message

GOOD = "The nightly backup has not run since Tuesday"
ME = "agent:abcd1234"


@pytest.mark.parametrize("text", [
    GOOD, "  May the old   photos go to the second drive?  ", "Sales fell 12.5% on 12/25/2026.",
    "Dr. Ada asks for 24/7 access and/or a key", "The page moves to Node.js 22 next week",
    "Die Ärztin wartet auf eine Antwort", "x" * headline.LIMIT])
def test_a_plain_sentence_is_kept(text: str) -> None:
    assert headline.checked(text) == " ".join(text.split())


@pytest.mark.parametrize("text,why", [
    ("x" * (headline.LIMIT + 1), "111 letters"), ("One line\nand another", "more than one line"),
    ("The bar is done. The list is next", "more than one sentence"),
    ("Answer 2e9c615e first", "an id"), ("Look at #25754 again", "an id"),
    ("Ask agent:d7bf59aa-xxxiv about it", "an id"),
    ("See 7c7ef541-0000-4000-8000-000000000000", "an id"),
    ("The commit ccd10346 is in", "a commit hash"), ("app.py has a bug", "a file name"),
    ("Look into ~/code/osiris today", "a file name"), ("src/api/app is slow", "a file name"),
    ("Two threads are left", "only agents use"), ("An OBLIGATION is open", "only agents use"),
    ("State of the board for Monday", "only agents use"), ("a\x07b", "cannot be shown")])
def test_what_breaks_the_rules_is_refused_and_says_how_to_write_it(text: str, why: str) -> None:
    with pytest.raises(ValueError, match=why) as told:
        headline.checked(text)
    assert headline.HOW in str(told.value)


def test_none_and_blank_are_simply_missing() -> None:
    assert headline.checked(None) is None and headline.checked("  \n ") is None
    with pytest.raises(ValueError, match="must be text"):
        headline.checked(5)


class _Ctx:
    class request_context:  # noqa: N801
        request = None
        session = object()


@pytest.fixture
async def ctx(actions: Actions) -> AsyncIterator[Any]:
    c, saved = _Ctx(), srv._pool
    srv._pool = actions.pool
    srv._agents[srv._conn_key(c)] = AgentIdentity(  # type: ignore[arg-type]
        agent_id=ME, session="abcd1234", project="yard", model=None, cwd=None)
    try:
        yield c
    finally:
        srv._pool = saved
        srv._agents.pop(srv._conn_key(c), None)  # type: ignore[arg-type]


async def _row(actions: Actions, tid: str) -> dict[str, Any]:
    got = await work.read_work(actions.pool, limit=200)
    return next(i for i in got["items"] if i["id"] == tid)


async def test_open_work_takes_one_reminds_without_and_refuses_a_bad_one(
    actions: Actions, ctx: Any,
) -> None:
    with_it = await srv.open_thread("Mend the pump in the yard", kind="task", repo="yard",
                                    headline=GOOD, ctx=ctx)
    assert "headline_note" not in with_it
    assert (await _row(actions, with_it["id"]))["headline"] == GOOD
    without = await srv.open_thread("Paint the shed before the rain comes", kind="task",
                                    repo="yard", ctx=ctx)
    assert without["headline_note"] == headline.MISSING and "\n" not in headline.MISSING
    assert (await _row(actions, without["id"]))["headline"] is None
    before = await actions.pool.fetchval("SELECT count(*) FROM objects WHERE type='Thread'")
    bad = await srv.open_thread("Sweep the dock", kind="task", repo="yard",
                                headline="Close thread 2e9c615e", ctx=ctx)
    assert headline.HOW in bad["error"]
    assert before == await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Thread'")


async def test_an_existing_piece_of_work_gets_one_later_and_a_correction_retires_it(
    actions: Actions, ctx: Any,
) -> None:
    tid = str(await open_thread(actions, "Mend the pump", repo="yard", kind="task", source=ME))
    bad = await srv.thread(tid, "correct_summary", headline="see app.py", ctx=ctx)
    assert headline.HOW in bad["error"]
    none = await srv.thread(tid, "correct_summary", ctx=ctx)
    assert "missing required" in none["error"]
    wrong = await srv.thread(tid, "annotate", note="x", headline=GOOD, ctx=ctx)
    assert "nothing was written" in wrong["error"]
    done = await srv.thread(tid, "correct_summary", headline=GOOD, ctx=ctx)
    assert done["headline"] == GOOD and "corrected_summary" not in done
    row = await _row(actions, tid)
    assert row["headline"] == GOOD and row["title"] == "Mend the pump"
    # the words were wrong: a headline from before says what was wrong, so it is not shown
    told = await srv.thread(tid, "correct_summary", corrected_summary="It is the valve", ctx=ctx)
    assert told["headline_note"] == headline.MISSING
    assert (await _row(actions, tid))["headline"] is None
    await srv.thread(tid, "correct_summary", corrected_summary="It is the big valve",
                     headline="The big valve leaks", ctx=ctx)
    assert (await _row(actions, tid))["headline"] == "The big valve leaks"


async def test_a_question_to_the_operator_carries_its_headline_to_the_list(
    actions: Actions, ctx: Any,
) -> None:
    async def no_sessions() -> list[dict[str, Any]]:
        return []

    async def no_failures() -> list[dict[str, str]]:
        return []

    from src.orchestrator.home import read_home

    async def home(pool: Any) -> dict[str, Any]:
        return await read_home(pool, list_sessions=no_sessions, failures=no_failures)

    asked = await srv.send("Decide: which drive?", to="operator", grade="ask", ctx=ctx)
    assert asked["headline_note"] == headline.MISSING
    # the same words again, now with a headline: it is added, no second question
    again = await srv.send("Decide: which drive?", to="operator", grade="ask",
                           headline="Which drive should the photos go to?", ctx=ctx)
    assert again["sent"] == asked["sent"] and "headline_note" not in again
    told = await srv.send("All done here", to="operator", grade="fyi", ctx=ctx)
    assert "headline_note" not in told
    bad = await srv.send("Decide: x", to="operator", grade="ask", headline="see #12", ctx=ctx)
    assert headline.HOW in bad["error"]
    items = (await needs.read_needs(actions.pool, home=home))["items"]
    row = next(i for i in items if i["source"] == "request")
    assert row["headline"] == "Which drive should the photos go to?" and not row["automatic"]


async def test_a_headline_is_only_for_mail_to_the_operator(actions: Actions) -> None:
    await actions.create_or_find_object("Agent", "agent:beef0001", "t")
    with pytest.raises(ValueError, match="only for mail to the operator"):
        await send_message(actions.pool, from_agent=ME, from_project="yard",
                           to_agent="agent:beef0001", body="hello", headline=GOOD)
    assert await actions.pool.fetchval("SELECT count(*) FROM fleet_messages") == 0


async def test_a_closing_note_carries_its_headline_to_the_lineage(
    actions: Actions, ctx: Any,
) -> None:
    from src.orchestrator.generations import lineage

    now = datetime.now(UTC)
    me = await actions.create_or_find_object("Agent", ME, "t")
    seat = await actions.create_or_find_object("Seat", "seat:yard1", "t")
    await actions.create_link(me, seat, "holds", "t", now, 0.9, evidence_class="self_declared")
    out = await srv.settle(decisions=[
        {"summary": "Pump: valve replaced, test left", "kind": "choice", "is_handoff": True}],
        ctx=ctx)
    assert out["headline_note"] == headline.MISSING
    out = await srv.settle(decisions=[
        {"summary": "Pump: valve replaced, test left", "kind": "choice", "is_handoff": True,
         "headline": "The pump is mended and needs one test"}], ctx=ctx)
    assert "headline_note" not in out and out["rejected"] == []
    got = await lineage(actions.pool, ME)
    assert got is not None
    assert got["rows"][0]["headline"] == "The pump is mended and needs one test"
    assert got["rows"][0]["handoff"] == "Pump: valve replaced, test left"
    bad = await srv.settle(threads_open=[
        {"summary": "Test the pump", "kind": "task", "headline": "Run pump.py"}], ctx=ctx)
    assert headline.HOW in bad["rejected"][0]["error"] and bad["complete"] is False
    plain = await srv.settle(decisions=[{"summary": "Use brass", "kind": "choice"}], ctx=ctx)
    assert "headline_note" not in plain  # only a closing note is asked for one


async def test_a_note_a_program_wrote_is_marked_until_somebody_takes_it(actions: Actions) -> None:
    ids = {who: str(await open_thread(
        actions, f"{who} says the operator must look at lane {n}", kind="obligation",
        owner="operator", repo="yard", source=who))
        for n, who in enumerate(("landing-auditor", "cron:tree_ingest_alarm", "boot:worker",
                                 "session-miner", ME, "analyst:operator", "session",
                                 "a-stranger"))}
    rows = {i["id"]: i for i in (await work.read_work(actions.pool, limit=200))["items"]}
    assert [w for w, i in ids.items() if rows[i]["automatic"]] == [
        "landing-auditor", "cron:tree_ingest_alarm", "boot:worker", "session-miner"]
    # a program's rows come last in their pile
    order = [i["automatic"] for i in (await work.read_work(actions.pool, limit=200))["items"]]
    assert order == sorted(order)
    await assign_thread(actions, ids["landing-auditor"], owner="ada", because=None,
                        source="analyst:operator")
    await correct_thread_summary(actions, ids["boot:worker"], "The worker is old", source=ME)
    rows = {i["id"]: i for i in (await work.read_work(actions.pool, limit=200))["items"]}
    assert not rows[ids["landing-auditor"]]["automatic"]
    assert not rows[ids["boot:worker"]]["automatic"]


async def test_one_number_without_what_is_automatic_or_only_yours_by_default(
    actions: Actions,
) -> None:
    from src.orchestrator.global_bar import needs_you_part

    for source, owner, text in (
            (ME, "ada", "OPERATOR DECISION: which drive for the photos"),
            (ME, "operator", "Sort the old photos some day"),
            ("landing-auditor", "ada", "OPERATOR DECISION: a lane was never joined"),
            ("cron:x", "operator", "A disk is nearly full")):
        await open_thread(actions, text, kind="obligation", owner=owner, repo="yard",
                          source=source)

    async def home(_pool: Any) -> dict[str, Any]:
        base = {"text": "", "project": None, "at": None, "can": []}
        return {"needs_you": [
            {**base, "kind": "request", "id": 1, "from": ME, "title": "May I?"},
            {**base, "kind": "request", "id": 2, "from": "cron:at_home", "title": "Plug it in"},
            {**base, "kind": "failure", "title": "Backup: last run failed"}]}

    async def read() -> dict[str, Any]:
        return await needs.read_needs(actions.pool, home=home)

    out = await read()
    # the question, the mail and the failed job; not the default one, not the three of programs
    assert out["needs_you"] == 3 == await needs_you_part(read)
    assert out["count"] == 7 and out["made_of"]["written by programs"] == 3
    assert out["made_of"]["open threads yours by default"] == 1
    assert {i["title"] for i in out["items"] if i["automatic"]} == {
        "A lane was never joined", "A disk is nearly full", "Plug it in"}
    yours = next(p for p in (await work.read_work(actions.pool))["piles"] if p["key"] == "yours")
    assert (yours["count"], yours["automatic"], yours["by_default"]) == (4, 2, 1)


async def test_the_same_thing_said_by_a_program_and_an_agent_is_the_agents() -> None:
    both = [{"source": "thread", "id": "1", "title": "Look here", "acts": [], "automatic": True},
            {"source": "request", "id": "2", "title": "Look here", "acts": [],
             "automatic": False, "headline": GOOD}]
    joined = needs.join(both)
    assert len(joined) == 1 and not joined[0]["automatic"] and joined[0]["headline"] == GOOD


async def test_headlines_are_read_for_many_at_once_and_unknown_ids_are_fine(
    actions: Actions,
) -> None:
    assert await headline.of(actions.pool, []) == {}
    assert await headline.of(actions.pool, [uuid.uuid4()]) == {}


async def test_giving_one_does_not_count_as_working_on_it(actions: Actions, ctx: Any) -> None:
    """Old work given a sentence stays old: it keeps its place, its reason and its date in every
    list that asks when somebody last touched it."""
    from src.orchestrator import no_regrow, obligation_hygiene

    tid = str(await open_thread(actions, "Mend the pump", repo="yard", kind="obligation",
                                owner=ME, source=ME))
    await actions.pool.execute(
        "UPDATE assertions SET observed_at = observed_at - interval '40 days' "
        "WHERE object_id=$1::uuid", tid)

    async def clocks() -> list[Any]:
        row = await _row(actions, tid)
        seen: list[Any] = [row["touched"], row["pile"], row["why"]]
        for read in (no_regrow._candidate_rows, obligation_hygiene._open_obligation_rows):
            seen += [r["last_touched"] for r in await read(actions.pool) if str(r["id"]) == tid]
        return seen

    before = await clocks()
    assert len(before) == 5
    await srv.thread(tid, "correct_summary", headline=GOOD, ctx=ctx)
    assert (await _row(actions, tid))["headline"] == GOOD
    assert await clocks() == before
    await srv.thread(tid, "annotate", note="The seal is in the post", ctx=ctx)
    assert (await clocks())[0] > before[0]          # a note is work


def test_a_question_without_a_recommendation_or_what_changes_is_pointed_out_in_one_line() -> None:
    both = headline.advice_missing("Which drive should the photos go to?")
    assert both and both.startswith("This question has no recommendation and no word on what")
    assert "\n" not in both and "sent as it is" in both
    only_changes = headline.advice_missing("Which drive? I recommend the big one.")
    assert only_changes and "no recommendation" not in only_changes
    assert "no word on what changes for the person" in only_changes
    assert headline.advice_missing(
        "Which drive? Recommended: the big one. What changes: the photos move tonight.") is None
    assert headline.advice_missing("Which drive? I suggest the big one; if yes it moves.") is None


async def test_the_send_says_it_and_still_sends_where_the_question_has_no_advice(
    actions: Actions, ctx: Any,
) -> None:
    bare = await srv.send("Decide: which drive?", to="operator", grade="ask", ctx=ctx)
    assert bare["sent"] and bare["advice_note"] == headline.advice_missing("Decide: which drive?")
    words = "Decide: which drive? Recommended: the big one. What changes: the photos move tonight."
    full = await srv.send(words, to="operator", grade="ask", ctx=ctx)
    assert full["sent"] and "advice_note" not in full
    told = await srv.send("All done here", to="operator", grade="fyi", ctx=ctx)
    assert "advice_note" not in told
