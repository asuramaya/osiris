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
# ---- reading, waiting, private, writing ---------------------------------------------------

from src.orchestrator import conversation_reads as cr  # noqa: E402
from src.orchestrator import conversation_writes as cw  # noqa: E402
from src.orchestrator.mailbox import ack_messages  # noqa: E402
from src.orchestrator.messages import Names  # noqa: E402


async def _name(p, agent: str, handle: str) -> None:
    from datetime import UTC, datetime

    from src.parsers.base import EvidenceClass
    from src.parsers.evidence import confidence_for
    oid = await Actions(p).create_or_find_object("Agent", agent, "test")
    await Actions(p).assert_property(oid, "handle", handle, "test", datetime.now(UTC),
                                     confidence_for(EvidenceClass.SELF_DECLARED),
                                     evidence_class=EvidenceClass.SELF_DECLARED.value)


async def test_waiting_ends_with_an_answer_not_with_an_ack(actions: Actions) -> None:
    p = actions.pool
    names = Names()
    ask = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="can you?", grade="ask")
    cid = ask["conversation"]
    got = (await cr.waiting_for(p, names, [cid]))[cid]
    assert len(got) == 1 and got[0]["message"] == ask["id"] and "seen" not in got[0]
    await ack_messages(p, "agent:bbb", [ask["id"]], reader_agent="agent:bbb")
    got = (await cr.waiting_for(p, names, [cid]))[cid]
    assert got[0]["seen"]          # seen, not answered
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="yes", reply_to=ask["id"])
    assert await cr.waiting_for(p, names, [cid]) == {}


async def test_with_several_asks_only_the_one_replied_to_is_answered(actions: Actions) -> None:
    p = actions.pool
    names = Names()
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="first?", grade="ask")
    two = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="second?", grade="ask")
    cid = one["conversation"]
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="about the first", reply_to=one["id"])
    got = (await cr.waiting_for(p, names, [cid]))[cid]
    assert got[0]["message"] == two["id"] and got[0]["asks"] == 1
    # their next message, naming none, answers the single one left
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="and this is the second")
    assert await cr.waiting_for(p, names, [cid]) == {}


async def test_a_finished_conversation_waits_for_no_one(actions: Actions) -> None:
    p = actions.pool
    ask = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="can you?", grade="ask")
    ok, _ = await cw.set_state(p, ask["conversation"], "finished")
    assert ok and await cr.waiting_for(p, Names(), [ask["conversation"]]) == {}


async def test_the_list_and_one_conversation_read_with_names_and_events(actions: Actions) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    names = Names()
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="please look at this", grade="ask", title="The look")
    await send_message(p, from_agent="system:deploy", from_project=None, to_agent="agent:bbb",
                       body="deploy done", grade="fyi")
    listed = await cr.list_conversations(p, names, level="all")
    item = next(i for i in listed["items"] if i["id"] == a["conversation"])
    assert item["title"] == "The look" and item["people"][:2] == ["Alpha", "Beta"]
    assert item["waiting"][0]["person"] == "Beta" and item["count"] == 1
    one = await cr.read_conversation(p, names, a["conversation"])
    assert one is not None and one["items"][0]["to"] == ["Beta"] and one["items"][0]["ask"]
    ev = [i for i in (await cr.read_conversation(p, names, one["id"]))["items"] if i["event"]]
    assert ev == []   # the deploy notice is in the pair of those two senders, not this one
    # the same message appears under the agent's level, and not under a stranger's
    mine = await cr.list_conversations(p, names, level="agent", agent="agent:bbb")
    assert any(i["id"] == a["conversation"] for i in mine["items"])
    other = await cr.list_conversations(p, names, level="agent", agent="agent:zzz")
    assert other["items"] == []


async def test_private_is_refused_to_others_in_words_and_read_by_the_operator(
    actions: Actions,
) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="between us")
    cid = a["conversation"]
    assert await cr.read_conversation(p, Names(), cid, reader_agent="agent:bbb") is not None
    import pytest
    with pytest.raises(PermissionError, match="private"):
        await cr.read_conversation(p, Names(), cid, reader_agent="agent:ccc")
    assert await cr.read_conversation(p, Names(), cid) is not None   # the operator


async def test_a_new_generation_and_a_retired_seat_keep_their_place_in_a_conversation(
    actions: Actions,
) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="hello", grade="ask")
    # a later generation of the asked agent answers: still the same person
    await send_message(p, from_agent="agent:bbb-ii", from_project="x", to_agent="agent:aaa",
                       body="here", reply_to=a["id"])
    assert await cr.waiting_for(p, Names(), [a["conversation"]]) == {}
    mine = await cr.list_conversations(p, Names(), level="agent", agent="agent:bbb-iii")
    assert any(i["id"] == a["conversation"] for i in mine["items"])


async def test_the_operator_writes_asks_notes_and_ends_a_conversation(actions: Actions) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                           body="may I?", grade="ask", headline="May the work go on")
    cid = a["conversation"]
    names = Names()
    assert (await cr.list_conversations(p, names))["items"][0]["unread_for_you"] == 1
    ok, _ = await cw.write_into(p, cid, "yes, go on", [])   # a note: calls nobody
    assert ok
    assert (await cr.list_conversations(p, names))["items"][0]["unread_for_you"] == 0
    one = await cr.read_conversation(p, names, cid)
    assert one["items"][-1]["you"] if "you" in one["items"][-1] else True
    assert one["items"][-1]["from"] == "You" and one["items"][-1]["to"] == ["Everyone"]
    ok, why = await cw.write_into(p, 999, "nobody home", [])
    assert not ok and "no such conversation" in why


async def test_an_old_exchange_reads_and_takes_a_reply_from_the_operator(actions: Actions) -> None:
    p = actions.pool
    old = await p.fetchval(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body) "
        "VALUES ('agent:aaa','x','agent:bbb','old mail') RETURNING id")
    names = Names()
    assert old < conv.FIRST_CONVERSATION
    read = await cr.read_conversation(p, names, old)
    assert read is not None and read["old"] and read["items"][0]["text"] == "old mail"
    ok, why = await cw.write_into(p, old, "a word", [])
    assert ok, why
    again = await cr.read_conversation(p, names, old)
    assert [i["text"] for i in again["items"]] == ["old mail", "a word"]


async def test_two_pages_of_a_hundred_read_fast_at_the_live_size(actions: Actions) -> None:
    """25,700 messages: about 6,000 old exchanges, 400 conversations, a few asks open."""
    import time
    p = actions.pool
    await p.execute(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, grade, created_at) "
        "SELECT 'agent:p' || (g % 40), 'x', 'agent:q' || (g % 37), 'old mail number ' || g, "
        "CASE WHEN g % 9 = 0 THEN 'ask' END, now() - make_interval(secs => 30000 - g) "
        "FROM generate_series(1, 22000) g")
    await p.execute(
        "UPDATE fleet_messages SET thread_id = id - (id % 4) WHERE id % 4 <> 0 "
        "AND id - (id % 4) IN (SELECT id FROM fleet_messages)")
    for i in range(300):
        await send_message(p, from_agent=f"agent:r{i % 20}", from_project="x",
                           to_agent=f"agent:s{i % 15}", body=f"new mail {i}", grade="ask",
                           title=f"A conversation about thing {i}")
    names = Names()
    await names.load(p)
    t = time.monotonic()
    first = await cr.list_conversations(p, names, level="all", limit=100)
    second = await cr.list_conversations(p, names, level="all", limit=100, before=first["older"])
    took = time.monotonic() - t
    print(f"\ntwo pages of 100 over {await p.fetchval('SELECT count(*) FROM fleet_messages')} "
          f"messages: {took * 1000:.0f} ms")
    assert len(first["items"]) == 100 and len(second["items"]) == 100
    assert took < 0.6   # measured about 0.15 s here; the live size is the same


async def test_the_console_routes_list_read_start_write_and_end(actions: Actions) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    await _name(actions.pool, "agent:aaa", "alpha")
    a = await send_message(actions.pool, from_agent="agent:aaa", from_project="x",
                           to_project="operator", body="may I?", grade="ask")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        got = (await c.get("/conversations")).json()
        assert got["items"][0]["unread_for_you"] == 1 and got["items"][0]["people"]
        one = (await c.get(f"/conversations/{a['conversation']}")).json()
        assert one["items"][0]["text"] == "may I?" and one["items"][0]["to"] == ["You"]
        assert (await c.get("/conversations/999")).status_code == 404
        assert (await c.get("/conversations?level=agent")).status_code == 400
        w = await c.post(f"/conversations/{a['conversation']}/write", json={"text": "yes"})
        assert w.status_code == 200 and w.json() == {"ok": True}
        none = await c.post("/conversations", json={"title": "", "people": ["x"], "text": "hi"})
        assert none.status_code == 400 and none.json()["ok"] is False
        s = await c.post(f"/conversations/{a['conversation']}/state", json={"state": "finished"})
        assert s.status_code == 200
        assert (await c.post("/conversations/999/state", json={"state": "open"})).status_code == 400
        assert (await c.post(f"/conversations/{a['conversation']}/done", json={})).json()["ok"] is True
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("10.0.0.9", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        assert (await c.get("/conversations")).status_code == 403
        assert (await c.post("/conversations/1/done", json={})).status_code == 403


async def test_the_operator_writes_to_everyone_in_a_project(actions: Actions) -> None:
    p = actions.pool
    await _seed(p, "wide")
    await _name(p, "agent:wide-a", "Ada")
    ok, _, cid = await cw.start(p, "", [], "read this when you can", "wide", everyone=True)
    assert ok and cid is not None
    ok, _, again = await cw.start(p, "", ["Ada"], "and you, please answer", "wide", everyone=True)
    assert ok and again == cid                                # one conversation, not a second
    row = await p.fetchrow("SELECT kind, project FROM conversations WHERE id=$1", cid)
    assert (row["kind"], row["project"]) == ("project", "wide")
    waits = (await cr.waiting_for(p, Names(), [cid]))[cid]
    assert len(waits) == 1 and waits[0]["asks"] == 1          # the first calls nobody, the second only the one named
    ok, why, none = await cw.start(p, "", [], "hello", "no-such-project", everyone=True)
    assert not ok and none is None and "no such project" in why.lower()


async def test_old_mail_is_filed_by_who_wrote_to_whom_and_nothing_in_it_changes(
    actions: Actions,
) -> None:
    from src.orchestrator.conversation_filing import file_old_mail
    p = actions.pool
    await _name(p, "agent:aaa", "Ada")
    await _name(p, "agent:bbb", "Bo")

    async def old(frm: str, to: str | None, project: str | None, body: str, grade: str = "fyi",
                  days: int = 0, thread: int | None = None) -> int:
        return int(await p.fetchval(
            "INSERT INTO fleet_messages (from_agent, to_agent, to_project, body, grade, thread_id, "
            "created_at) VALUES ($1,$2,$3,$4,$5,$6, now() - make_interval(days => $7)) RETURNING id",
            frm, to, project, body, grade, thread, days))

    first = await old("agent:aaa", "agent:bbb", None, "an old question", "ask", 30)
    await old("agent:bbb-ii", "agent:aaa-iii", None, "a later generation writes", "ask", 1)
    stop = await old("agent:bbb", "agent:aaa", None, "stopping; assignment x: in progress")
    wide = await old("agent:aaa", None, "osiris", "to everyone")
    cron = await old("cron:hygiene", None, "osiris", "a report")
    mine = await old("agent:aaa", None, "operator", "for you", "ask")
    before = await p.fetch("SELECT id, from_agent, to_agent, to_project, body, grade, thread_id, "
                           "read_at, created_at FROM fleet_messages ORDER BY id")
    got = await file_old_mail(p, batch=2)
    assert (got["messages"], got["people"], got["projects"], got["notices"]) == (6, 2, 1, 2)
    assert [tuple(r) for r in before] == [tuple(r) for r in await p.fetch(
        "SELECT id, from_agent, to_agent, to_project, body, grade, thread_id, read_at, created_at "
        "FROM fleet_messages ORDER BY id")]
    where = {r["id"]: (r["conversation_id"], r["event"]) for r in await p.fetch(
        "SELECT id, conversation_id, event FROM fleet_messages")}
    assert where[first][0] == where[stop][0] != where[wide][0] == where[cron][0]
    assert where[mine][0] not in (where[first][0], where[wide][0])
    assert [where[i][1] for i in (first, stop, wide, cron, mine)] == [False, True, False, True, False]
    assert (await file_old_mail(p))["messages"] == 0            # once
    # the ask of yesterday waits; the one of a month ago is history
    waits = await cr.waiting_for(p, await Names().load(p), [where[first][0]])
    assert [w["person"] for w in waits[where[first][0]]] == ["Ada"]
    new = await send_message(p, from_agent="agent:aaa", from_project="osiris", to_agent="agent:bbb",
                             body="new mail goes on in the same one")
    assert new["conversation"] == where[first][0]

    page = {c["id"]: c for c in (await cr.list_conversations(p, Names()))["items"]}
    pair = page[where[first][0]]
    assert pair["title"] == "" and sorted(pair["people"]) == ["Ada", "Bo"]
    assert pair["last"]["text"].startswith("new mail") and pair["events"] == 1
    assert pair["waiting"] == []                                # that answered the one ask still open


async def test_a_notice_is_not_what_was_said_last(actions: Actions) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb", body="the word")
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="stopping; nothing left", event=True)
    page = {c["id"]: c for c in (await cr.list_conversations(p, Names()))["items"]}
    assert page[a["conversation"]]["last"]["text"] == "the word"
    assert page[a["conversation"]]["last"]["event"] is False


async def test_a_project_shows_its_own_conversation_not_those_of_others(actions: Actions) -> None:
    p = actions.pool
    await _seed(p, "one")
    await _seed(p, "two")
    mine = await send_message(p, from_agent="agent:aaa", from_project="one", to_project="one", body="ours")
    other = await send_message(p, from_agent="agent:aaa", from_project="one", to_project="two", body="theirs")
    got = [c["id"] for c in (await cr.list_conversations(p, Names(), level="project", project="one"))["items"]]
    assert mine["conversation"] in got and other["conversation"] not in got
