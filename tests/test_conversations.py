"""Conversations: where a message goes, who is owed it, and that old mail keeps working."""
# ruff: noqa: E501
from __future__ import annotations

import pytest
from src.actions.core import Actions
from src.orchestrator import conversations as conv
from src.orchestrator.mailbox import (
    deliverable_bands,
    read_inbox,
    send_message,
    unread_count,
)


async def _seed(pool, project: str) -> None:
    from src.orchestrator import mounts
    await mounts.save_mount(pool, job_dir=f"/test/seed/{project}", agent_id=f"agent:seed-{project}",
                            project=project, cwd="/test", model=None, session_key=None)


async def test_mail_numbers_and_conversation_numbers_cannot_meet(actions: Actions) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb", body="one")
    assert a["conversation"] >= conv.FIRST_CONVERSATION > a["id"]


async def test_a_message_that_names_nothing_joins_the_standing_conversation_of_the_two(
    actions: Actions,
) -> None:
    p = actions.pool
    first = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="first thing")
    second = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                                body="a different thing")
    back = await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                              body="from the other side")
    assert first["conversation"] == second["conversation"] == back["conversation"]
    other = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:ccc",
                               body="someone else")
    assert other["conversation"] != first["conversation"]


async def test_a_title_starts_one_and_a_reply_or_a_cited_mail_follows_it(actions: Actions) -> None:
    p = actions.pool
    pair = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                              body="plain")
    own = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="the plan", title="The plan for the move")
    assert own["conversation"] != pair["conversation"]
    reply = await send_message(p, from_agent="agent:bbb", from_project="x", body="yes",
                               reply_to=own["id"])
    assert reply["conversation"] == own["conversation"]
    cites = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body=f"about mail {own['id']}: one more thing")
    assert cites["conversation"] == own["conversation"]
    # a number between other people is not followed
    stranger = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:ddd",
                                  body=f"see #{own['id']}")
    assert stranger["conversation"] != own["conversation"]


async def test_an_old_exchange_is_continued_without_rewriting_it(actions: Actions) -> None:
    p = actions.pool
    # an old row has no conversation
    old = await p.fetchval(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body) "
        "VALUES ('agent:aaa','x','agent:bbb','old mail') RETURNING id")
    new = await send_message(p, from_agent="agent:bbb", from_project="x", body="answer",
                             reply_to=old)
    assert await p.fetchval("SELECT conversation_id FROM fleet_messages WHERE id=$1", old) is None
    assert new["conversation"] >= conv.FIRST_CONVERSATION


async def test_a_project_message_goes_to_its_standing_conversation(actions: Actions) -> None:
    p = actions.pool
    await _seed(p, "standing")
    a = await send_message(p, from_agent="agent:aaa", from_project="standing", to_project="standing",
                           body="to all")
    b = await send_message(p, from_agent="agent:bbb", from_project="standing", to_project="standing",
                           body="also to all")
    assert a["conversation"] == b["conversation"]
    kind = await p.fetchval("SELECT kind FROM conversations WHERE id=$1", a["conversation"])
    assert kind == "project"


async def test_only_the_people_named_are_owed_a_message_to_several(actions: Actions) -> None:
    p = actions.pool
    await _seed(p, "named")
    res = await send_message(p, from_agent="agent:aaa", from_project="named", to_project="named",
                             people=["agent:bbb", "agent:ccc"], body="you two, please", grade="ask")
    assert res["people_named"] == ["agent:bbb", "agent:ccc"]
    assert await p.fetchval("SELECT count(*) FROM fleet_messages WHERE body='you two, please'") == 1
    for who in ("agent:bbb", "agent:ccc"):
        assert await unread_count(p, "named", reader_agent=who) == 1
        assert (await deliverable_bands(p, "named", reader_agent=who))["ask"] == 1
    # a third in the project reads it but is not owed it
    assert await unread_count(p, "named", reader_agent="agent:ddd") == 0
    assert await read_inbox(p, "named", reader_agent="agent:ddd") == []
    assert await unread_count(p, "named", reader_agent="agent:aaa") == 0


async def test_an_automatic_notice_is_an_event_by_its_sender(actions: Actions) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="system:deploy", from_project=None, to_agent="agent:bbb",
                           body="deploy done", grade="fyi")
    b = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="stopping", grade="fyi", event=True)
    c = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="a person's words")
    flags = {r["id"]: r["event"] for r in await p.fetch("SELECT id, event FROM fleet_messages")}
    assert flags[a["id"]] and flags[b["id"]] and not flags[c["id"]]


async def test_a_message_that_cannot_be_filed_is_still_sent(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Filing is an addition: when it fails, plain mail is delivered and not reported as failed;
    a message that starts a conversation needs it, so its sender is told."""
    async def broken(*_a: object, **_k: object) -> int:
        raise RuntimeError("no place")

    monkeypatch.setattr(conv, "place", broken)
    p = actions.pool
    res = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb", body="kept")
    assert "conversation" not in res
    assert await p.fetchval("SELECT body FROM fleet_messages WHERE id=$1", res["id"]) == "kept"
    with pytest.raises(RuntimeError):
        await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb", body="titled", title="A plain title")
