"""Conversations: where a message goes, who is owed it, and that old mail keeps working."""
# ruff: noqa: E501
from __future__ import annotations

from typing import Any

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
    # in a project's conversation only a reply settles: a plain word does not answer the one left
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="and this is the second")
    assert (await cr.waiting_for(p, names, [cid]))[cid][0]["message"] == two["id"]
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="the second one: yes", reply_to=two["id"])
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
    assert item["kind"] == "project" and {"Alpha", "Beta"} <= set(item["people"])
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
    ok, _, more = await cw.write_into(p, cid, "yes, go on", [])   # no name: it answers the ask
    assert ok and more["told"] == ["an agent without a name"]
    assert (await cr.list_conversations(p, names))["items"][0]["unread_for_you"] == 0
    one = await cr.read_conversation(p, names, cid)
    assert one["items"][-1]["you"] if "you" in one["items"][-1] else True
    assert one["items"][-1]["from"] == "You" and one["items"][-1]["to"] == ["An agent without a name"]
    ok, why, _ = await cw.write_into(p, 999, "nobody home", [])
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
    ok, why, _ = await cw.write_into(p, old, "a word", [])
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
        assert w.status_code == 200 and w.json()["ok"] is True and w.json()["told"] == ["Alpha"]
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
    await _name(p, "agent:seed-wide", "Ada")
    ok, _, cid, more = await cw.start(p, "", [], "read this when you can", "wide", everyone=True)
    assert ok and cid is not None and more["told"] == ["Ada"]   # at work there without a seat
    assert "read this when you can" in await _inbox_of(p, "agent:seed-wide")
    ok, _, again, _ = await cw.start(p, "", ["Ada"], "and you, please answer", "wide", everyone=True)
    assert ok and again == cid                                # one conversation, not a second
    row = await p.fetchrow("SELECT kind, project FROM conversations WHERE id=$1", cid)
    assert (row["kind"], row["project"]) == ("project", "wide")
    waits = (await cr.waiting_for(p, Names(), [cid]))[cid]
    assert len(waits) == 1 and waits[0]["asks"] == 1          # the first calls nobody, the second only the one named
    ok, why, none, _ = await cw.start(p, "", [], "hello", "no-such-project", everyone=True)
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
    assert (got["messages"], got["projects"], got["notices"]) == (6, 1, 2)
    assert [tuple(r) for r in before] == [tuple(r) for r in await p.fetch(
        "SELECT id, from_agent, to_agent, to_project, body, grade, thread_id, read_at, created_at "
        "FROM fleet_messages ORDER BY id")]
    where = {r["id"]: (r["conversation_id"], r["event"]) for r in await p.fetch(
        "SELECT id, conversation_id, event FROM fleet_messages")}
    assert where[stop][0] == where[cron][0]                     # notices: one quiet list
    assert where[first][0] == where[wide][0] == where[mine][0]    # all one conversation (the project's)
    assert where[first][0] != where[stop][0]
    assert [where[i][1] for i in (first, stop, wide, cron, mine)] == [False, True, False, True, False]
    assert (await file_old_mail(p))["messages"] == 0            # once
    # the ask of yesterday waits; the one of a month ago is history
    waits = await cr.waiting_for(p, await Names().load(p), [where[first][0]])
    assert "Ada" in [w["person"] for w in waits[where[first][0]]]
    new = await send_message(p, from_agent="agent:aaa", from_project="osiris", to_agent="agent:bbb",
                             body="new mail goes on in the same one")
    assert new["conversation"] == where[first][0]

    page = {c["id"]: c for c in (await cr.list_conversations(p, Names()))["items"]}
    pair = page[where[first][0]]
    assert pair["title"] == "" and sorted(pair["people"]) == ["Ada", "Bo", "You"]   # the project's conversation
    assert pair["last"]["text"].startswith("new mail") and pair["events"] == 0   # the stop notice is in the quiet list
    assert {w["person"] for w in pair["waiting"]} == {"Ada", "You"}   # asks wait until replied to


async def test_a_notice_is_not_what_was_said_last(actions: Actions) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb", body="the word")
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="stopping; nothing left", event=True)
    page = {c["id"]: c for c in (await cr.list_conversations(p, Names()))["items"]}
    assert page[a["conversation"]]["last"]["text"] == "the word"
    assert page[a["conversation"]]["last"]["event"] is False




async def test_a_merged_agent_keeps_its_place_in_a_conversation(actions: Actions) -> None:
    """After agent:old is folded into agent:new, what was asked of the old one is the new one's,
    and the conversation lists under either name."""
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:old",
                           body="can you?", grade="ask")
    old = await actions.create_or_find_object("Agent", "agent:old", actor="test")
    new = await actions.create_or_find_object("Agent", "agent:new", actor="test")
    await p.execute("UPDATE objects SET merged_into=$2, status='merged' WHERE id=$1", old, new)
    names = Names()
    waits = (await cr.waiting_for(p, names, [a["conversation"]]))[a["conversation"]]
    assert waits[0]["person"]
    await send_message(p, from_agent="agent:new", from_project="x", to_agent="agent:aaa",
                       body="yes", reply_to=a["id"])
    assert await cr.waiting_for(p, names, [a["conversation"]]) == {}
    mine = await cr.list_conversations(p, names, level="agent", agent="agent:new")
    assert any(i["id"] == a["conversation"] for i in mine["items"])


async def test_a_retired_seat_keeps_its_place_and_its_name(actions: Actions) -> None:
    from src.orchestrator.seats import bind_holder, ensure_seat
    p = actions.pool
    made = await ensure_seat(actions, house="test", handle="keeper", source="test")
    seat = made["seat_id"] if "seat_id" in made else made["canonical"]
    await actions.create_or_find_object("Agent", "agent:holder", actor="test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:holder", source="test")
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:holder",
                           body="please", grade="ask", title="About the keys")
    before = await cr.list_conversations(p, Names(), level="agent", agent="agent:aaa")
    assert "Keeper" in next(i for i in before["items"]
                            if i["id"] == a["conversation"])["people"]
    await p.execute("UPDATE objects SET status='retired' WHERE canonical=$1", seat)
    after = await cr.list_conversations(p, Names(), level="agent", agent="agent:aaa")
    got = next(i for i in after["items"] if i["id"] == a["conversation"])
    assert got["people"] and got["waiting"]       # nobody is lost from it, it still waits


async def test_the_second_person_named_settles_it_by_replying_too(actions: Actions) -> None:
    p = actions.pool
    res = await send_message(p, from_agent="agent:aaa", from_project="x",
                             people=["agent:bbb", "agent:ccc"], body="you two", grade="ask")
    assert (await deliverable_bands(p, "x", reader_agent="agent:ccc"))["n"] == 1
    await send_message(p, from_agent="agent:ccc", from_project="x", to_agent="agent:aaa",
                       body="done", reply_to=res["id"])
    assert (await deliverable_bands(p, "x", reader_agent="agent:ccc"))["n"] == 0
    assert (await deliverable_bands(p, "x", reader_agent="agent:bbb"))["n"] == 1


async def _walk(p, names, **kw) -> list[int]:
    got: list[int] = []
    before = None
    for _ in range(20):
        page = await cr.list_conversations(p, names, limit=3, before=before, **kw)
        got += [i["id"] for i in page["items"]]
        before = page["older"]
        if before is None:
            return got
    raise AssertionError("the pages did not end")


async def test_a_filter_meets_a_conversation_by_its_real_last_message_on_every_page(
    actions: Actions,
) -> None:
    """Eight conversations match; one matches only in its first message but was written in last.
    It stands first on the first page, and walking every page gives each match exactly once, the
    same as a plain full query, for a search, an agent and a project."""
    p = actions.pool
    names = Names()
    made = []
    for project in [f"p{i}" for i in range(8)] + [f"y{i}" for i in range(5)]:
        await p.execute("INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
                        "VALUES ($1,$2,$3,'/tmp')", f"/j/{project}", f"agent:m-{project}", project)
    for i in range(8):
        a = await send_message(p, from_agent="agent:aaa", from_project="proj-a",
                               to_project=f"p{i}", body=f"needle {i}" if i else "needle first")
        made.append(a["conversation"])
        await send_message(p, from_agent="agent:aaa", from_project="proj-a", to_project=f"p{i}",
                           body="more", conversation=a["conversation"])
    # other conversations that do not match, written in between and after
    for i in range(5):
        await send_message(p, from_agent="agent:zzz", from_project="proj-z", to_project=f"y{i}",
                           body="other")
    # now the first conversation is written in again, last of all, without the word
    await send_message(p, from_agent="agent:aaa", from_project="proj-a", to_project="p0",
                       body="and again, no word", conversation=made[0])
    expect = [made[0], *reversed(made[1:])]
    got_q = await _walk(p, names, level="all", q="needle")
    assert got_q == expect and got_q[0] == made[0]
    got_agent = await _walk(p, names, level="agent", agent="agent:aaa")
    assert got_agent == expect
    got_project = await _walk(p, names, level="project", project="proj-a")
    assert got_project == expect
    # the same as the plain full query (one page as large as the rule allows)
    full = await cr.list_conversations(p, names, level="all", q="needle", limit=100)
    assert [i["id"] for i in full["items"]] == got_q
    assert len(set(got_q)) == len(got_q) == 8


# ---- words of the operator always reach somebody ---------------------------------------------


async def _inbox_of(p, agent: str) -> list[str]:
    return [m["body"] for m in await read_inbox(p, "x", reader_agent=agent, lease_secs=0)]


async def test_words_without_a_name_answer_the_open_ask_of_each_asker_and_settle_it(
    actions: Actions,
) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="first?", grade="ask", headline="May I go on")
    cid = one["conversation"]
    two = await send_message(p, from_agent="agent:bbb", from_project="x", to_project="operator",
                             body="and me?", grade="ask", conversation=cid)
    assert two["conversation"] == cid
    ok, why, more = await cw.write_into(p, cid, "yes to both", [], names=Names())
    assert ok, why
    assert sorted(more["told"]) == ["Alpha", "Beta"]
    assert "yes to both" in await _inbox_of(p, "agent:aaa")      # a real addressee reads it
    assert "yes to both" in await _inbox_of(p, "agent:bbb")
    assert (await cr.list_conversations(p, Names()))["items"][0]["unread_for_you"] == 0
    assert await cr.waiting_for(p, Names(), [cid]) == {}


async def test_a_question_stays_open_when_the_words_went_to_somebody_else(actions: Actions) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="may I?", grade="ask", headline="May I go on")
    cid = one["conversation"]
    ok, why, more = await cw.write_into(p, cid, "what do you think?", ["Beta"], names=Names())
    assert ok and more["told"] == ["Beta"], why
    unread = (await cr.list_conversations(p, Names()))["items"][0]["unread_for_you"]
    assert unread == 1                                        # alpha still waits for the operator
    ok, _, more = await cw.write_into(p, cid, "yes, go on", [], names=Names())
    assert ok and more["told"] == ["Alpha"]
    assert (await cr.list_conversations(p, Names()))["items"][0]["unread_for_you"] == 0


async def test_words_without_a_name_and_nobody_waiting_are_read_by_everyone_in_it_and_wake_nobody(
    actions: Actions,
) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                           body="between us", title="The two of us")
    ok, why, more = await cw.write_into(p, a["conversation"], "a word for both", [])
    assert ok, why
    assert more["told"] == ["2 agents without a name"]
    box = await read_inbox(p, "x", reader_agent="agent:bbb", lease_secs=0)
    assert [m["body"] for m in box if m["body"] == "a word for both"] and \
        [m["grade"] for m in box if m["body"] == "a word for both"] == ["fyi"]
    assert "a word for both" in await _inbox_of(p, "agent:aaa")


async def test_a_project_conversation_reaches_every_seat_of_the_project_that_has_a_holder(
    actions: Actions,
) -> None:
    from src.orchestrator.seats import bind_holder, ensure_seat
    p = actions.pool
    await _seed(p, "wide")
    from datetime import UTC, datetime
    project = await actions.create_or_find_object("SoftwareProject", "repo:wide", actor="test")

    async def govern(seat: str) -> None:
        oid = await actions.create_or_find_object("Seat", seat, actor="test")
        await actions.create_link(oid, project, "governs", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared", actor="test")

    for handle, agent in (("one", "agent:h1"), ("two", "agent:h2")):
        made = await ensure_seat(actions, house="wide", handle=handle, source="test")
        seat = made.get("seat_id") or made["canonical"]
        await actions.create_or_find_object("Agent", agent, actor="test")
        await bind_holder(actions, seat_id=seat, agent_id=agent, source="test")
        await govern(seat)
    empty = await ensure_seat(actions, house="wide", handle="vacant", source="test")
    await govern(empty.get("seat_id") or empty["canonical"])      # governs, but has no holder
    standing = await send_message(p, from_agent="agent:h1", from_project="wide", to_project="wide",
                                  body="hello all")
    ok, why, more = await cw.write_into(p, standing["conversation"], "to the whole project", [])
    assert ok, why
    assert sorted(more["told"]) == ["One", "Two", "an agent without a name"]  # the one at work without a seat too, not the seat nobody holds
    assert "to the whole project" in await _inbox_of(p, "agent:h2")
    ok, why, started, more = await cw.start(p, "All hands", [], "a new start for all", "wide",
                                            everyone=True, names=Names())
    assert ok, why
    assert started and sorted(more["told"]) == ["One", "Two", "an agent without a name"]
    assert "a new start for all" in await _inbox_of(p, "agent:h1")


async def test_nothing_is_stored_when_nobody_would_read_it(actions: Actions) -> None:
    p = actions.pool
    note = await p.fetchval(
        "INSERT INTO fleet_messages (from_agent, body) VALUES ('operator','alone') RETURNING id")
    cid = await conv.of_message(p, note, "operator")
    before = await p.fetchval("SELECT count(*) FROM fleet_messages")
    ok, why, more = await cw.write_into(p, cid, "is anyone there", [])
    assert not ok and "Nobody" in why and more == {}
    assert await p.fetchval("SELECT count(*) FROM fleet_messages") == before


async def test_a_name_that_is_nobody_is_refused_in_a_sentence_and_a_new_person_is_added(
    actions: Actions,
) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    a = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:ccc",
                           body="hello", title="Three")
    ok, why, _ = await cw.write_into(p, a["conversation"], "hi", ["Ghost"])
    assert not ok and why == "There is nobody called Ghost."
    ok, why, more = await cw.write_into(p, a["conversation"], "come and see", ["agent:bbb"],
                                        names=Names())
    assert ok, why
    assert more["told"] == ["Beta"] and more["added"] == ["Beta"]
    assert "come and see" in await _inbox_of(p, "agent:bbb")
    ok, _, again = await cw.write_into(p, a["conversation"], "once more", ["Beta"], names=Names())
    assert ok and "added" not in again          # already in it
    # start and write take the same forms of a name
    ok, why, cid, _ = await cw.start(p, "Two of us", ["Ghost"], "hi", None)
    assert not ok and why == "There is nobody called Ghost." and cid is None
    ok, why, cid, more = await cw.start(p, "Two of us", ["Beta"], "hello beta", None,
                                        names=Names())
    assert ok and cid and more["told"] == ["Beta"]




async def test_start_for_everyone_in_a_project_and_a_number_past_the_range(actions: Actions) -> None:
    import httpx
    from src.api.app import create_app, get_pool
    p = actions.pool
    ok, why, cid, _ = await cw.start(p, "To the whole project", [], "all hands", "nowhere",
                                     everyone=True)
    assert not ok and "no such project" in why and cid is None
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: p
    await actions.create_or_find_object("SoftwareProject", "repo:Quiet", actor="test")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        # a recorded project where nobody has mounted opens too; one nobody knows does not
        got = await c.get("/projects/quiet/conversation")
        assert got.status_code == 200 and got.json()["project"] == "quiet"
        assert (await c.get("/projects/nowhere/conversation")).status_code == 404
        big = 10**30
        assert (await c.get(f"/conversations/{big}")).status_code == 404
        assert (await c.post(f"/conversations/{big}/write", json={"text": "x"})).status_code == 404
        assert (await c.post(f"/conversations/{big}/state", json={"state": "open"})).status_code == 404
        assert (await c.post(f"/conversations/{big}/done", json={})).status_code == 404


async def test_each_ask_says_who_still_owes_an_answer_to_that_message(actions: Actions) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="first?", grade="ask", title="Two asks")
    two = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="second?", grade="ask", conversation=one["conversation"])
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="about the first", reply_to=one["id"])
    got = await cr.read_conversation(p, Names(), one["conversation"])
    by = {i["id"]: i for i in got["items"]}
    assert by[one["id"]]["open_for"] == [] and by[two["id"]]["open_for"] == ["Beta"]
    assert "open_for" not in got["items"][-1]       # not an ask


async def test_an_agent_without_a_seat_goes_by_the_name_the_list_shows_else_it_has_none(
    actions: Actions, tmp_path,
) -> None:
    import json

    from src.orchestrator import mounts
    p = actions.pool
    for key, said in (("a", "[x] fixing the lists"), ("b", None), ("c", None)):
        job = tmp_path / ".claude" / "jobs" / f"job{key}"
        job.mkdir(parents=True)
        if said:
            (job / "state.json").write_text(json.dumps({"name": said}))
        await mounts.save_mount(p, job_dir=str(job), agent_id=f"agent:seed-{key}", project="bread",
                                cwd="/test", model=None, session_key=None)
    ok, _, _, more = await cw.start(p, "", [], "the shop opens at nine", "bread", everyone=True)
    assert ok and more["told"] == ["Fixing the lists in bread", "2 agents without a name"]
    one = await cw.start(p, "", [], "again", "bread", everyone=True)
    assert one[0] and "2 agents without a name" in one[3]["told"]


def test_agents_with_no_name_at_all_are_counted_not_repeated() -> None:
    from src.orchestrator.messages import UNNAMED, together
    assert together(["Ada", UNNAMED]) == ["Ada", "an agent without a name"]
    assert together([UNNAMED, "Ada", UNNAMED, UNNAMED]) == ["Ada", "3 agents without a name"]
    assert together([UNNAMED], mid=False) == ["An agent without a name"] and together(["Ada", "Ada"]) == ["Ada"]


async def test_a_second_answer_from_a_page_that_did_not_know_is_refused_not_sent_as_a_note(
    actions: Actions,
) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="may I?", grade="ask", headline="May I go on")
    cid = one["conversation"]
    ok, why, _ = await cw.write_into(p, cid, "yes, go on", [], names=Names(), answers=[one["id"]])
    assert ok, why
    # another window had answered; this page still said "Answers Alpha"
    ok, why, more = await cw.write_into(p, cid, "no, wait", [], names=Names(), answers=[one["id"]])
    assert not ok and why.startswith("It was already answered: yes, go on") and more == {}
    assert "no, wait" not in await _inbox_of(p, "agent:aaa") + await _inbox_of(p, "agent:bbb")
    # a page that saw no question sends a note, even if one came meanwhile: that stays open
    two = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="and now?", grade="ask", conversation=cid)
    ok, _, more = await cw.write_into(p, cid, "just so you know", [], names=Names(), answers=[])
    assert ok and more["told"] == ["Alpha"]   # read by the one in it
    assert [r["id"] for r in await cw._open_asks(p, cid)] == [two["id"]]   # the question stays open
    # one that is still open is answered, and only that one
    ok, _, more = await cw.write_into(p, cid, "this one", [], names=Names(), answers=[two["id"]])
    assert ok and more["told"] == ["Alpha"]


# ---- one person, one key; notices are one quiet list per project ------------------------------


async def test_every_generation_and_a_later_seat_are_one_person_with_one_pair_key(
    actions: Actions,
) -> None:
    from src.orchestrator.seats import bind_holder, ensure_seat
    p = actions.pool
    first = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="one")
    later = await send_message(p, from_agent="agent:aaa-ii", from_project="x",
                               to_agent="agent:bbb-iii", body="two, a later generation")
    assert later["conversation"] == first["conversation"]
    # the same two, found by the filing of old mail, are the same pair
    key = await conv.keys_of(p, {"agent:aaa", "agent:aaa-ii", "agent:bbb"})
    assert key["agent:aaa"] == key["agent:aaa-ii"] == "agent:aaa" and key["agent:bbb"] == "agent:bbb"
    # when agent bbb gets a seat, every generation of it is that seat
    made = await ensure_seat(actions, house="x", handle="bee", source="test")
    seat = made.get("seat_id") or made["canonical"]
    await actions.create_or_find_object("Agent", "agent:bbb-iii", actor="test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:bbb-iii", source="test")
    after = await conv.keys_of(p, {"agent:bbb", "agent:bbb-iii", "agent:bbb-ii"})
    assert set(after.values()) == {seat}


async def test_notices_of_programs_make_one_quiet_list_for_the_project_not_a_conversation_each(
    actions: Actions,
) -> None:
    p = actions.pool
    a = await send_message(p, from_agent="cron:retention", from_project="shed",
                           to_project="operator", body="retention: nothing to remove", grade="fyi")
    b = await send_message(p, from_agent="system:deploy", from_project="shed",
                           to_agent="agent:ccc", body="deploy finished", grade="fyi")
    c = await send_message(p, from_agent="agent:ddd", from_project="shed", to_agent="agent:ccc",
                           body="stopping; assignment done", grade="fyi", event=True)
    other = await send_message(p, from_agent="cron:retention", from_project="barn",
                               to_project="operator", body="retention: nothing", grade="fyi")
    assert a["conversation"] == b["conversation"] == c["conversation"] != other["conversation"]
    items = (await cr.read_conversation(p, Names(), a["conversation"]))["items"]
    assert [i.get("program") for i in items if "deploy finished" in i["text"]] == [True]      # a program says so with its message
    assert [i.get("program") for i in items if "assignment done" in i["text"]] == [None]      # an agent's notice does not
    kinds = {r["project"]: r["kind"] for r in await p.fetch(
        "SELECT project, kind FROM conversations WHERE id = ANY($1)",
        [a["conversation"], other["conversation"]])}
    assert kinds == {"shed": "notices", "barn": "notices"}
    # a real message between the two people is not in it
    talk = await send_message(p, from_agent="agent:ddd", from_project="shed", to_agent="agent:ccc",
                              body="a question")
    assert talk["conversation"] != a["conversation"]


# ---- joining doubles ---------------------------------------------------------------------------




async def test_the_exchanges_in_a_conversation_are_threads_that_fold_when_answered(
    actions: Actions,
) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    first = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="Can you read the shed plan?", grade="ask")
    cid = first["conversation"]
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="Yes, it is fine.", reply_to=first["id"])
    second = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                                body="And the paint list?", grade="ask")     # no reply_to: a new thread
    plain = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="The shed is red now")                   # another, not an ask
    assert second["conversation"] == plain["conversation"] == cid        # never a new conversation
    got = await cr.read_conversation(p, Names(), cid)
    by = {t["id"]: t for t in got["threads"]}
    assert set(by) == {first["id"], second["id"], plain["id"]}
    assert by[first["id"]]["state"] == "answered" and by[first["id"]]["count"] == 2
    assert by[first["id"]]["first"] == "Can you read the shed plan?" and by[first["id"]]["waiting"] == []
    assert by[second["id"]]["state"] == "open" and by[second["id"]]["waiting"] == ["Beta"]
    assert by[second["id"]]["ask"] is True and by[plain["id"]]["ask"] is False
    assert [t["id"] for t in got["threads"]] == [plain["id"], second["id"], first["id"]]  # newest first
    # every message says which thread it is under
    assert {i["reply_to"]: i["thread"] for i in got["items"]}[first["id"]] == first["id"]
    # a notice is in no thread
    await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                       body="stopping; x", event=True, conversation=cid)
    assert len((await cr.read_conversation(p, Names(), cid))["threads"]) == 3


async def test_words_typed_under_a_thread_go_into_that_thread_and_one_thread_reads_alone(
    actions: Actions,
) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="May the shed be red?", grade="ask")
    two = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="May the door be blue?", grade="ask")
    cid = one["conversation"]
    assert two["conversation"] == cid and two["id"] != one["id"]
    # under the second thread: only that ask is answered, the first still waits
    ok, _, more = await cw.write_into(p, cid, "blue is fine", [], thread=two["id"])
    assert ok and more["told"] == ["Alpha"]
    got = await cr.read_conversation(p, Names(), cid)
    by = {t["id"]: t for t in got["threads"]}
    assert by[two["id"]]["state"] == "answered" and by[one["id"]]["state"] == "open"
    answer = [i for i in got["items"] if i["text"] == "blue is fine"][0]
    assert answer["reply_to"] == two["id"] and answer["thread"] == two["id"]
    # under an answered thread: a further word, a reply to its last message, to the other one
    ok, _, more = await cw.write_into(p, cid, "and a white frame", [], thread=two["id"])
    assert ok and more["told"] == ["Alpha"]
    later = [i for i in (await cr.read_conversation(p, Names(), cid))["items"]
             if i["text"] == "and a white frame"][0]
    assert later["thread"] == two["id"] and later["reply_to"] == answer["id"]
    assert (await cr.read_conversation(p, Names(), cid))["threads"][0]["id"] == two["id"]
    ok, why, _ = await cw.write_into(p, cid, "somewhere else", [], thread=999999999)
    assert not ok and "no such thread" in why
    # one thread alone: its messages and nothing of the others
    alone = await cr.read_conversation(p, Names(), cid, thread=two["id"])
    assert [i["text"] for i in alone["items"]] == [
        "May the door be blue?", "blue is fine", "and a white frame"]




async def test_a_new_message_about_the_same_matter_as_an_open_thread_is_told_so_and_still_sent(
    actions: Actions,
) -> None:
    p = actions.pool
    first = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="Please check the shed plan for the roof and the door sizes",
                               grade="ask")
    assert "same_matter" not in first                              # nothing open before it
    again = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="The shed plan, roof and door sizes: did you look at it yet?",
                               grade="ask")
    assert again["same_matter"]["thread"] == first["id"]
    assert f"reply_to={first['id']}" in again["same_matter"]["note"]
    assert again["conversation"] == first["conversation"]         # sent and filed as it was
    assert await p.fetchval("SELECT reply_to FROM fleet_messages WHERE id=$1", again["id"]) is None
    other = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="Lunch on Friday? The new place opens at noon", grade="ask")
    assert "same_matter" not in other                              # a different matter
    cited = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body=f"About mail {first['id']}: nothing else", grade="ask")
    if first["id"] >= 10000:                                       # a cited five-digit mail number
        assert cited["same_matter"]["thread"] == first["id"]
    reply = await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                               body="The shed plan roof and door sizes are fine",
                               reply_to=first["id"])
    assert "same_matter" not in reply                              # a reply adds to its thread
    # once answered the thread is no longer open: the same words later are a new matter
    later = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="Shed plan, roof and door sizes: one more thing", grade="ask")
    assert later["same_matter"]["thread"] != first["id"]


async def test_the_list_says_how_many_questions_wait_for_the_operator_in_each_conversation(
    actions: Actions,
) -> None:
    p = actions.pool
    await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                       body="May the shed be red?", grade="ask")
    got = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="May the door be blue?", grade="ask")
    item = [i for i in (await cr.list_conversations(p, Names()))["items"]
            if i["id"] == got["conversation"]][0]
    assert item["waits_for_you"] == 2


async def test_talk_inside_a_project_is_in_its_room_and_between_projects_in_their_pair(
    actions: Actions,
) -> None:
    p = actions.pool
    for agent, project in (("agent:aaa", "x"), ("agent:bbb", "x"), ("agent:ccc", "y")):
        await p.execute("INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
                        "VALUES ($1,$2,$3,'/tmp')", f"/j/{agent}", agent, project)
    one = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                             body="inside the project")
    two = await send_message(p, from_agent="agent:bbb", from_project="x", to_agent="agent:aaa",
                             body="and back")
    assert one["conversation"] == two["conversation"]
    assert await p.fetchval("SELECT kind FROM conversations WHERE id=$1", one["conversation"]) == "project"
    across = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:ccc",
                                body="to the other project")
    back = await send_message(p, from_agent="agent:ccc", from_project="y", to_agent="agent:bbb",
                              body="from the other project")
    assert across["conversation"] == back["conversation"] != one["conversation"]
    row = await p.fetchrow("SELECT kind, pair FROM conversations WHERE id=$1", across["conversation"])
    assert (row["kind"], row["pair"]) == ("pair", "x|y")          # the names in one order, for good
    # a topic is words on the first message, never a conversation of its own
    topic = await send_message(p, from_agent="agent:aaa", from_project="x", to_agent="agent:bbb",
                               body="the plan", title="The plan for the move")
    assert topic["conversation"] == one["conversation"]
    assert await p.fetchval("SELECT headline FROM fleet_messages WHERE id=$1", topic["id"]) == \
        "The plan for the move"
    # the operator and an agent talk in that agent's project conversation
    ask = await send_message(p, from_agent="agent:aaa", from_project="x", to_project="operator",
                             body="may I?", grade="ask")
    assert ask["conversation"] == one["conversation"]


async def test_old_pair_conversations_are_regrouped_into_rooms_and_it_can_be_run_twice_and_undone(
    actions: Actions,
) -> None:
    from src.orchestrator import project_regroup as rr
    p = actions.pool
    for agent, project in (("agent:aaa", "x"), ("agent:bbb", "x"), ("agent:ccc", "y")):
        await p.execute("INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
                        "VALUES ($1,$2,$3,'/tmp')", f"/j/{agent}", agent, project)
    old = {}
    for pair in ("agent:aaa|agent:bbb", "agent:aaa|agent:ccc", "agent:aaa|operator"):
        old[pair] = int(await p.fetchval(
            "INSERT INTO conversations (pair, kind) VALUES ($1,'private') RETURNING id", pair))

    async def say(frm: str, to: str | None, to_project: str | None, cid: int, body: str,
                  reply_to: int | None = None, thread: int | None = None) -> int:
        return int(await p.fetchval(
            "INSERT INTO fleet_messages (from_agent, to_agent, to_project, from_project, body, "
            "conversation_id, reply_to, thread_id, grade) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'fyi') "
            "RETURNING id", frm, to, to_project, None, body, cid, reply_to, thread))

    earlier = old["agent:aaa|operator"]
    await p.execute("UPDATE conversations SET merged_into=$2 WHERE id=$1",
                    old["agent:aaa|agent:bbb"], earlier)      # joined by an earlier merge
    inside = await say("agent:aaa", "agent:bbb", None, old["agent:aaa|agent:bbb"], "inside")
    across = await say("agent:aaa", "agent:ccc", None, old["agent:aaa|agent:ccc"], "across")
    ask = await say("agent:aaa", None, "operator", old["agent:aaa|operator"], "may I?")
    answer = await say("operator", "agent:aaa", None, old["agent:aaa|operator"], "yes",
                       reply_to=ask, thread=ask)
    before = await p.fetch("SELECT id, body FROM fleet_messages ORDER BY id")
    dry = await rr.regroup(p, dry_run=True)
    assert dry["messages"] == 4
    assert await p.fetchval("SELECT conversation_id FROM fleet_messages WHERE id=$1", inside) == \
        old["agent:aaa|agent:bbb"]                                        # a dry run moves nothing
    done = await rr.regroup(p, dry_run=False)
    assert done["messages"] == 4
    where = {r["id"]: r["conversation_id"] for r in await p.fetch(
        "SELECT id, conversation_id FROM fleet_messages")}
    kinds = {r["id"]: r["kind"] for r in await p.fetch("SELECT id, kind FROM conversations")}
    assert kinds[where[inside]] == "project" and kinds[where[across]] == "pair"
    assert where[ask] == where[answer] == where[inside]  # the reply from the console goes there too
    assert [tuple(r) for r in before] == [tuple(r) for r in await p.fetch(
        "SELECT id, body FROM fleet_messages ORDER BY id")]           # no word changed or lost
    assert (await rr.regroup(p, dry_run=False))["messages"] == 0      # twice finds nothing
    # an old link still opens something
    old_row = await p.fetchrow("SELECT merged_into FROM conversations WHERE id=$1",
                               old["agent:aaa|agent:bbb"])
    assert old_row["merged_into"] == where[inside]
    assert await rr.undo(p) == 4
    # every old conversation points where it did before: here the one that already pointed somewhere
    assert await p.fetchval("SELECT merged_into FROM conversations WHERE id=$1",
                            old["agent:aaa|agent:bbb"]) == earlier
    assert await p.fetchval("SELECT merged_into FROM conversations WHERE id=$1",
                            old["agent:aaa|agent:ccc"]) is None
    assert await p.fetchval("SELECT conversation_id FROM fleet_messages WHERE id=$1", across) == \
        old["agent:aaa|agent:ccc"]


async def test_a_read_says_how_many_messages_there_are_in_all_and_older_ones_load_on_a_cursor(
    actions: Actions,
) -> None:
    p = actions.pool
    ids = []
    for i in range(5):
        got = await send_message(p, from_agent="agent:aaa", from_project="x",
                                 to_agent="agent:bbb", body=f"word {i}")
        ids.append(got["id"])
    cid = got["conversation"]
    await send_message(p, from_agent="cron:job", from_project="x", to_agent="agent:bbb",
                       body="a notice", event=True)
    first = await cr.read_conversation(p, Names(), cid, limit=2)
    assert [i["text"] for i in first["items"]] == ["word 3", "word 4"]
    older = await cr.read_conversation(p, Names(), cid, limit=2, before=first["older"])
    assert [i["text"] for i in older["items"]] == ["word 1", "word 2"]


async def test_former_pointers_are_not_taken_after_the_first_run_and_can_be_filled_from_a_copy(
    actions: Actions, tmp_path: Any,
) -> None:
    from src.orchestrator import project_regroup as rr
    p = actions.pool
    old = int(await p.fetchval("INSERT INTO conversations (pair, kind) VALUES "
                               "('agent:aaa|agent:bbb','private') RETURNING id"))
    gone = int(await p.fetchval("INSERT INTO conversations (pair, kind) VALUES "
                                "('agent:aaa|agent:ccc','private') RETURNING id"))
    await p.execute("INSERT INTO message_moves (message_id, from_conversation, to_conversation) "
                    "VALUES (1, $1, $1)", old)             # a first run happened before the pointers were kept
    await p.execute("INSERT INTO fleet_messages (from_agent, to_agent, body, conversation_id) "
                    "VALUES ('agent:aaa','agent:bbb','late',$1)", old)
    await rr.regroup(p, dry_run=False)
    assert await p.fetchval("SELECT count(*) FROM conversation_pointers") == 0   # nothing taken late
    # an undo then leaves the pointers as they are
    await p.execute("UPDATE conversations SET merged_into=$2 WHERE id=$1", gone, old)
    await rr.undo(p)
    assert await p.fetchval("SELECT merged_into FROM conversations WHERE id=$1", gone) == old
    # the true ones, filled from a copy of before the first run (id, merged_into)
    csv = tmp_path / "before.csv"
    csv.write_text(f"id,merged_into\n{gone},\n{old},{gone}\n")
    assert await rr.pointers_from(p, str(csv)) == 2
    await rr.undo(p)
    assert await p.fetchval("SELECT merged_into FROM conversations WHERE id=$1", gone) is None
    assert await p.fetchval("SELECT merged_into FROM conversations WHERE id=$1", old) == gone


async def test_a_bare_read_has_the_same_messages_and_the_same_open_questions(actions: Actions) -> None:
    from src.orchestrator import conversation_reads as cr
    from src.orchestrator.messages import Names
    p = actions.pool
    await _seed(p, "bare")

    async def say(who: str, body: str, **kw: Any) -> int:
        return int((await send_message(p, from_agent=who, from_project="bare", to_project="bare", body=body, **kw))["id"])
    first = await say("agent:aaa", "who paints?", people=["agent:bbb", "agent:ccc"], grade="ask")
    await say("agent:bbb", "I do", reply_to=first)
    await say("agent:bbb", "and who oils?", people=["agent:aaa"], grade="ask")
    done = await say("agent:ccc", "is it dry?", people=["agent:aaa"], grade="ask")
    await say("agent:aaa", "yes, or is it?", reply_to=done, grade="ask", people=["agent:ccc"])   # an answer is not itself a wait
    for n in range(6):
        await say("agent:ddd", f"note {n}")
    cid = await conv.standing_of(p, "bare")
    assert cid
    for limit, before in ((40, None), (3, None), (4, first + 5), (2, first + 1)):
        whole = await cr.read_conversation(p, Names(), cid, limit=limit, before=before)
        bare = await cr.read_conversation(p, Names(), cid, limit=limit, before=before, bare=True)
        assert whole and bare and whole["items"] == bare["items"] and whole["older"] == bare["older"]
        assert whole["threads"] and "threads" not in bare and "waiting" not in bare
    owed = {m["id"]: m["open_for"] for m in (await cr.read_conversation(p, Names(), cid, bare=True) or {})["items"] if m["ask"]}
    assert len(owed[first]) == 1 and owed[done] == []


async def test_a_project_in_which_nothing_was_said_opens_empty_and_an_unknown_number_does_not(actions: Actions) -> None:
    from src.orchestrator import conversation_reads as cr
    from src.orchestrator.messages import Names
    p = actions.pool
    cid = await conv.standing(p, "silent", "console")
    for bare in (True, False):
        got = await cr.read_conversation(p, Names(), cid, bare=bare)
        assert got and got["items"] == [] and got["older"] is None and got["project"] == "silent"
    assert await cr.read_conversation(p, Names(), cid + 999) is None
    assert await cr.read_conversation(p, Names(), 1) is None


async def test_a_conversation_between_two_projects_is_named_by_its_two_people_and_says_what_the_message_says(
        actions: Actions) -> None:
    p = actions.pool
    await _name(p, "agent:aaa", "alpha")
    await _name(p, "agent:bbb", "beta")
    sent = await send_message(p, from_agent="agent:aaa", from_project="harbor", to_agent="agent:bbb",
                              to_project="quay", body="alpha -> beta. The lamp is bright again.", grade="fyi")
    listed = await cr.list_conversations(Actions(p).pool, Names(), level="all")
    item = next(i for i in listed["items"] if i["id"] == sent["conversation"])
    assert item["kind"] == "pair" and item["pair"] == "harbor|quay"
    assert sorted(item["people"]) == ["Alpha", "Beta"]                    # its two people, not "harbor and quay"
    assert item["last"]["line"] == "The lamp is bright again"            # the line says what the message says, not who to whom
