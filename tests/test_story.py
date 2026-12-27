"""The story of one thing: what was asked, what was answered or decided, what changed, how long
it took and what the same agent did next to it, in one read-only answer, for every project."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator.mailbox import send_message
from src.orchestrator.story import read_story

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


async def _obj(actions: Actions, type_: str, canonical: str, at: datetime) -> Any:
    oid = await actions.create_or_find_object(type_, canonical, "test")
    await actions.pool.execute("UPDATE objects SET created_at=$2 WHERE id=$1", oid, at)
    return oid


async def _say(actions: Actions, obj: Any, name: str, value: str, who: str,
               at: datetime = T0) -> None:
    await actions.assert_property(obj, name, value, who, at, 0.9)


async def _link(actions: Actions, a: Any, b: Any, kind: str, at: datetime = T0) -> None:
    await actions.create_link(a, b, kind, "test", at, 0.9)
    await actions.pool.execute(
        "UPDATE links SET created_at=$4 WHERE from_id=$1 AND to_id=$2 AND type=$3", a, b, kind, at)


async def _commit(actions: Actions, short: str, title: str, at: datetime, repo: str,
                  by: str | None = None) -> Any:
    c = await _obj(actions, "Commit", f"commit:{short}0000", at)
    await _say(actions, c, "subject", title, "git", at)
    await _say(actions, c, "authored_date", at.isoformat(), "git", at)
    await _link(actions, c, await _obj(actions, "SoftwareProject", f"repo:{repo}", T0),
                "in_repo", at)
    if by:
        await _link(actions, c, await _obj(actions, "Agent", by, T0), "committed_by", at)
    return c


async def _files(path: str | None, short: str) -> list[dict[str, str]] | None:
    return [{"status": "M", "path": "src/a.py"}, {"status": "A", "path": "tests/test_a.py"}]


async def _mail(actions: Actions, frm: str, to: str, body: str, at: datetime,
                reply_to: int | None = None, grade: str = "ask") -> int:
    sent = await send_message(actions.pool, from_agent=frm, from_project="shipyard",
                              to_agent=to, body=body, reply_to=reply_to, grade=grade)
    mid = int(sent["id"])
    await actions.pool.execute("UPDATE fleet_messages SET created_at=$2 WHERE id=$1", mid, at)
    return mid


async def test_a_mail_story_names_the_ask_the_answer_the_commit_and_the_time_between(
        actions: Actions) -> None:
    ask = await _mail(actions, "agent:boss1", "agent:worker1",
                      "Please make the lamp bright again.", T0)
    # the commit that came after the question, and an older one the answer only names as a base
    await _commit(actions, "aaaaaaaa", "Make the lamp bright", T0 + timedelta(minutes=30),
                  "shipyard", by="agent:worker1")
    await _commit(actions, "bbbbbbbb", "An older base commit", T0 - timedelta(hours=2), "shipyard")
    answer = await _mail(actions, "agent:worker1", "agent:boss1",
                         "Done in aaaaaaaa, on top of bbbbbbbb.", T0 + timedelta(minutes=40),
                         reply_to=ask)
    # what the answering agent did just before and just after
    before = await _mail(actions, "agent:worker1", "agent:boss2", "Starting on the lamp.",
                         T0 + timedelta(minutes=5), grade="fyi")
    after = await _mail(actions, "agent:worker1", "agent:boss2", "Next, the fan.",
                        T0 + timedelta(minutes=50), grade="fyi")

    story = await read_story(actions.pool, f"message:{answer}", files=_files)
    assert story is not None and story["kind"] == "mail" and story["project"] == "shipyard"
    assert story["asked"]["ref"] == f"message:{ask}" and story["asked"]["who"] == "agent:boss1"
    assert story["asked"]["to"] == "agent:worker1" and story["asked"]["text"].startswith("Please")
    assert story["answered"]["ref"] == f"message:{answer}"
    assert story["answered"]["who"] == "agent:worker1"
    # only the commit made after the question is what changed; the base it names is not
    assert [c["hash"] for c in story["changed"]] == ["aaaaaaaa"]
    assert story["changed"][0]["title"] == "Make the lamp bright"
    assert [f["path"] for f in story["changed"][0]["files"]] == ["src/a.py", "tests/test_a.py"]
    # the change was made ten minutes before the answer was written: a minus says so
    assert story["took"] == {"ask_to_answer_s": 2400, "answer_to_change_s": -600,
                             "ask_to_last_change_s": 1800}
    around = story["around"]
    assert around["agent"] == "agent:worker1"
    assert [e["ref"] for e in around["before"]] == [f"message:{before}"]
    assert [e["ref"] for e in around["after"]] == [f"message:{after}"]
    assert story["guesses_included"] is False and "guesses" not in story
    # the same story from the other end of the exchange
    again = await read_story(actions.pool, f"message:{ask}", files=_files)
    assert again is not None and again["answered"]["ref"] == f"message:{answer}"
    assert [e["ref"] for e in again["exchange"]] == [f"message:{ask}", f"message:{answer}"]


async def test_a_decision_story_goes_from_the_thread_it_answers_to_the_commit_it_was_made_in(
        actions: Actions) -> None:
    thread = await _obj(actions, "Thread", "thread:q1q1q1q1q1q1", T0)
    await _say(actions, thread, "summary", "Which lamp do we ship?", "agent:asker1", T0)
    await _link(actions, thread, await _obj(actions, "SoftwareProject", "repo:harbor", T0),
                "in_repo", T0)
    dec = await _obj(actions, "Decision", "decision:d1d1d1d1d1d1", T0 + timedelta(hours=1))
    await _say(actions, dec, "summary", "Ship the brass lamp.", "agent:decider1")
    await _say(actions, dec, "rationale", "It is the one that does not flicker.", "agent:decider1")
    await _link(actions, dec, thread, "answers", T0 + timedelta(hours=1))
    await _link(actions, dec, await _obj(actions, "Agent", "agent:decider1", T0), "recorded_by")
    await _link(actions, dec, await _obj(actions, "SoftwareProject", "repo:harbor", T0), "in_repo")
    commit = await _commit(actions, "cccccccc", "Ship the brass lamp", T0 + timedelta(hours=3),
                           "harbor")
    await _link(actions, dec, commit, "decided_in")

    story = await read_story(actions.pool, "decision:d1d1d1d1d1d1", files=_files)
    assert story is not None and story["kind"] == "decision" and story["project"] == "harbor"
    assert story["asked"]["text"] == "Which lamp do we ship?"
    assert story["asked"]["kind"] == "work item"
    assert story["asked"]["who"] == "agent:asker1"
    assert story["answered"]["text"] == "Ship the brass lamp."
    assert story["answered"]["why"] == "It is the one that does not flicker."
    assert story["answered"]["who"] == "agent:decider1"
    assert [c["hash"] for c in story["changed"]] == ["cccccccc"]
    assert story["took"]["ask_to_answer_s"] == 3600
    assert story["took"]["answer_to_change_s"] == 7200
    assert story["took"]["ask_to_last_change_s"] == 10800
    # the same thing found from its work item and from its commit
    from_thread = await read_story(actions.pool, "thread:q1q1q1q1q1q1", files=_files)
    assert from_thread["answered"]["text"] == "Ship the brass lamp."
    from_commit = await read_story(actions.pool, "cccccccc", files=_files)
    assert from_commit["kind"] == "commit"
    assert from_commit["asked"]["text"] == "Which lamp do we ship?"
    assert from_commit["answered"]["text"] == "Ship the brass lamp."


async def test_a_work_item_closed_by_an_agent_with_no_decision_still_tells_who_and_why(
        actions: Actions) -> None:
    thread = await _obj(actions, "Thread", "thread:w2w2w2w2w2w2", T0)
    await _say(actions, thread, "summary", "Sweep the deck.", "agent:asker2")
    await _say(actions, thread, "resolved_because", "Swept; nothing left.", "agent:closer2")
    await _link(actions, thread, await _obj(actions, "Agent", "agent:closer2", T0), "closed_by",
                T0 + timedelta(minutes=9))
    story = await read_story(actions.pool, "thread:w2w2w2w2w2w2", files=_files)
    assert story["answered"]["kind"] == "closed" and story["answered"]["who"] == "agent:closer2"
    assert story["answered"]["text"] == "Swept; nothing left."
    assert story["took"]["ask_to_answer_s"] == 540 and story["changed"] == []


async def test_the_graphs_guesses_are_never_read_unless_asked_for(actions: Actions) -> None:
    dec = await _obj(actions, "Decision", "decision:g3g3g3g3g3g3", T0)
    await _say(actions, dec, "summary", "A plain decision.", "agent:decider3")
    guess = await _obj(actions, "File", "file:notes.txt", T0)
    await _link(actions, dec, guess, "possible_upstream")
    plain = await read_story(actions.pool, "decision:g3g3g3g3g3g3", files=_files)
    assert "guesses" not in plain and "file:notes.txt" not in str(plain)
    asked_for = await read_story(actions.pool, "decision:g3g3g3g3g3g3", guesses=True,
                                 files=_files)
    assert asked_for["guesses"] == [{"ref": "file:notes.txt", "type": "File", "guess": True}]
    assert asked_for["guesses_included"] is True


async def test_nothing_called_that_is_none_and_a_short_name_finds_a_decision(
        actions: Actions) -> None:
    assert await read_story(actions.pool, "decision:nothere000000") is None
    assert await read_story(actions.pool, "") is None
    assert await read_story(actions.pool, "message:99999999") is None
    dec = await _obj(actions, "Decision", "decision:e4e4e4e4e4e4", T0)
    await _say(actions, dec, "summary", "Found by its first letters.", "agent:decider4")
    found = await read_story(actions.pool, "e4e4e4", files=_files)
    assert found["ref"] == "decision:e4e4e4e4e4e4"


async def test_the_story_route_is_private_and_says_what_is_missing(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    dec = await _obj(actions, "Decision", "decision:f5f5f5f5f5f5", T0)
    await _say(actions, dec, "summary", "Served over the page.", "agent:decider5")
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = httpx.ASGITransport(app=app, client=("127.0.0.1", 5))
    async with httpx.AsyncClient(transport=here, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        got = await c.get("/story", params={"ref": "decision:f5f5f5f5f5f5"})
        assert got.status_code == 200 and got.json()["answered"]["text"] == "Served over the page."
        assert (await c.get("/story")).status_code == 400
        assert (await c.get("/story", params={"ref": "decision:nothere000000"})).status_code == 404
    elsewhere = httpx.ASGITransport(app=app, client=("203.0.113.9", 5))
    async with httpx.AsyncClient(transport=elsewhere, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        assert (await c.get("/story", params={"ref": "decision:f5f5f5f5f5f5"})).status_code == 403
    await app.state.warm.close()
