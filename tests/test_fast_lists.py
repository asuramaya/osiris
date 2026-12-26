"""The lists a page change asks for: few questions to the database however many people are in them,
one reading for every filter, and the same answers page after page."""
# ruff: noqa: E501
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import conversation_reads as cr
from src.orchestrator import conversations as conv
from src.orchestrator import permissions, work
from src.orchestrator.capture import open_thread
from src.orchestrator.conversations import keys_of
from src.orchestrator.folds import canonical_agent, canonical_agents
from src.orchestrator.mailbox import _name_to_address, send_message
from src.orchestrator.messages import Names


class Counted:
    """A pool that counts what it is asked."""

    def __init__(self, pool: Any) -> None:
        self.pool, self.n = pool, 0

    def __getattr__(self, name: str) -> Any:
        got = getattr(self.pool, name)
        if name in ("fetch", "fetchrow", "fetchval"):
            self.n += 1
        return got


async def _mail(p: Any, a: str, b: str, body: str = "words", conversation: int | None = None) -> int:
    return int(await p.fetchval(
        "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, conversation_id) "
        "VALUES ($1,'shed',$2,$3,$4) RETURNING id", a, b, body, conversation))


async def test_who_was_merged_into_whom_is_asked_once_and_answers_the_same(actions: Actions) -> None:
    p = actions.pool
    ids = {n: (await actions.create_or_find_object("Agent", f"agent:{n}", actor="test")) for n in ("one", "two", "three", "four")}
    for dupe, into in (("one", "two"), ("two", "three")):
        await p.execute("UPDATE objects SET status='merged', merged_into=(SELECT id FROM objects WHERE canonical=$2) WHERE canonical=$1", f"agent:{dupe}", f"agent:{into}")
    assert len(ids) == 4
    asked = [f"agent:{n}" for n in ("one", "two", "three", "four", "nobody")]
    got = await canonical_agents(p, asked)
    assert got == {a: await canonical_agent(p, a) for a in asked}
    assert got["agent:one"] == "agent:three"
    # two merged into each other end, as they do for one
    await p.execute("UPDATE objects SET status='merged', merged_into=(SELECT id FROM objects WHERE canonical='agent:one') WHERE canonical='agent:three'")
    assert await canonical_agents(p, ["agent:one"]) == {"agent:one": await canonical_agent(p, "agent:one")}


async def test_a_line_is_found_by_its_whole_name_and_not_by_its_first_letters(actions: Actions) -> None:
    from src.orchestrator.seats import bind_holder, ensure_seat
    p = actions.pool
    made = await ensure_seat(actions, house="shed", handle="ivy", source="test")
    seat = made.get("seat_id") or made["canonical"]
    await actions.create_or_find_object("Agent", "agent:abc-ii", actor="test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:abc-ii", source="test")
    got = await keys_of(p, {"agent:abc", "agent:abc-iii", "agent:abcd", "agent:ab", "operator"})
    assert got == {"agent:abc": seat, "agent:abc-iii": seat, "agent:abcd": "agent:abcd", "agent:ab": "agent:ab", "operator": "operator"}


async def test_a_list_asks_no_more_for_many_people_than_for_few(actions: Actions) -> None:
    p = actions.pool
    asked = []
    for size in (3, 40):
        for n in range(size):
            await _mail(p, f"agent:w{size}x{n}", f"agent:r{size}x{n}")
        for level in ({"level": "all"}, {"level": "project", "project": "shed"}):
            c = Counted(p)
            got = await cr.list_conversations(c, Names(), limit=100, **level)  # type: ignore[arg-type]
            assert len(got["items"]) >= size
            asked.append(c.n)
    assert abs(asked[2] - asked[0]) <= 1 and abs(asked[3] - asked[1]) <= 1, asked    # each kind of list against itself
    assert max(asked) <= 25, asked


@pytest.mark.parametrize("level", [{"level": "all"}, {"level": "project", "project": "shed"}, {"level": "agent", "agent": "agent:a"}])
async def test_page_after_page_every_conversation_comes_once_the_newest_first(actions: Actions, level: dict[str, str]) -> None:
    p = actions.pool
    cids = [int(await p.fetchval("INSERT INTO conversations (kind, state) VALUES ('private','open') RETURNING id")) for _ in range(7)]
    last: dict[int, int] = {}
    for n in range(40):     # the same few again and again, so an early one can have the last word
        cid = cids[(n * n) % 7]
        last[cid] = await _mail(p, "agent:a", f"agent:b{n % 3}", f"number {n}", cid)
    seen, before = [], None
    for _ in range(9):
        got = await cr.list_conversations(p, Names(), limit=2, before=before, **level)  # type: ignore[arg-type]
        seen += [i["id"] for i in got["items"]]
        before = got["older"]
        if before is None:
            break
    assert seen == sorted(last, key=lambda c: -last[c])


async def test_the_numbers_of_a_conversation_are_added_up_over_all_its_writers(actions: Actions) -> None:
    p = actions.pool
    cid = int(await p.fetchval("INSERT INTO conversations (kind, state, project) VALUES ('project','open','shed') RETURNING id"))
    for a, b in (("agent:a", "agent:b"), ("agent:b", "agent:a"), ("agent:c", "agent:a"), ("agent:a", "agent:b")):
        await _mail(p, a, b, "said", cid)
    last = await _mail(p, "agent:c", "agent:b", "the last word", cid)
    await p.execute("INSERT INTO fleet_messages (from_agent, from_project, to_project, body, conversation_id, event) VALUES ('system:deploy','shed','operator','a notice',$1,true)", cid)
    await p.execute("INSERT INTO fleet_messages (from_agent, from_project, to_project, body, conversation_id, grade) VALUES ('agent:a','shed','operator','yes or no?',$1,'ask')", cid)
    row = (await cr.list_conversations(p, Names(), level="project", project="shed"))["items"][0]
    assert (row["count"], row["events"], row["unread_for_you"], row["last"]["text"]) == (7, 1, 1, "yes or no?")
    await p.execute("DELETE FROM fleet_messages WHERE id > $1 AND NOT event", last)
    row = (await cr.list_conversations(p, Names(), level="project", project="shed"))["items"][0]
    assert row["last"]["text"] == "the last word" and row["last"]["event"] is False     # a notice after it is not what was said


async def test_a_word_is_looked_for_in_the_messages_of_the_agent_asked_for(actions: Actions) -> None:
    p = actions.pool
    cid = int(await p.fetchval("INSERT INTO conversations (kind, state) VALUES ('private','open') RETURNING id"))
    await _mail(p, "agent:a", "agent:b", "about the door", cid)
    await _mail(p, "agent:b", "agent:c", "the needle", cid)
    for agent, n in (("agent:a", 0), ("agent:b", 1), ("agent:c", 1)):
        got = await cr.list_conversations(p, Names(), level="agent", agent=agent, q="needle")
        assert len(got["items"]) == n, agent


async def test_a_row_reads_the_newest_messages_and_still_says_what_is_unread_and_was_said_last(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    p = actions.pool
    monkeypatch.setattr(cr, "ROW_READS", 5)
    cid = int(await p.fetchval("INSERT INTO conversations (kind, state, project) VALUES ('project','open','shed') RETURNING id"))
    await p.execute("INSERT INTO fleet_messages (from_agent, from_project, to_project, body, conversation_id, grade) VALUES ('agent:a','shed','operator','yes or no?',$1,'ask')", cid)
    await _mail(p, "agent:a", "agent:b", "the last word", cid)
    for n in range(9):
        await p.execute("INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, conversation_id, event) VALUES ('system:deploy','shed','agent:a',$2,$1,true)", cid, f"notice {n}")
    row = (await cr.list_conversations(p, Names(), level="project", project="shed"))["items"][0]
    assert row["last"]["text"] == "the last word" and row["unread_for_you"] == 1
    assert row["events"] == 5 and row["count"] == 6     # never "only notices" where somebody spoke


async def test_the_threads_of_a_long_conversation_are_its_newest_and_counted_whole(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    p = actions.pool
    monkeypatch.setattr(cr, "THREADS_SHOWN", 2)
    cid = int(await p.fetchval("INSERT INTO conversations (kind, state, project) VALUES ('project','open','shed') RETURNING id"))
    roots = [await _mail(p, "agent:a", "agent:b", f"root {n}", cid) for n in range(3)]
    # the oldest thread is answered last, far from its first message
    await p.execute("INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, conversation_id, thread_id) "
                    "SELECT 'agent:b','shed','agent:a','answer',$1,$2 FROM generate_series(1,1100)", cid, roots[0])
    got = await cr.read_conversation(p, Names(), cid, limit=5)
    assert got is not None
    assert [(t["id"], t["count"]) for t in got["threads"]] == [(roots[0], 1101), (roots[2], 1)]
    assert "total" not in got and len(got["items"]) == 5 and got["older"] == got["items"][0]["id"]


async def test_a_name_is_an_address_without_counting_the_live_sessions(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import agents
    from src.orchestrator.seats import bind_holder, ensure_seat

    async def census(*_a: Any, **_k: Any) -> bool:
        raise AssertionError("nobody asked who is at work")
    monkeypatch.setattr(agents, "is_occupied_by_a_live_body", census)
    made = await ensure_seat(actions, house="shed", handle="ivy", source="test")
    seat = made.get("seat_id") or made["canonical"]
    await actions.create_or_find_object("Agent", "agent:abc", actor="test")
    await bind_holder(actions, seat_id=seat, agent_id="agent:abc", source="test")
    await send_message(actions.pool, from_agent="agent:abc", from_project="shed", to_agent="agent:x", body="one")
    assert await _name_to_address(actions.pool, "Ivy") == seat
    with pytest.raises(ValueError, match="nobody"):
        await _name_to_address(actions.pool, "nobody")


def _client(actions: Actions) -> httpx.AsyncClient:
    from src.api.app import create_app
    app = create_app()
    app.state.pool = actions.pool
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_open_work_is_read_once_for_every_project_and_owner(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    p = actions.pool
    for repo in ("shed", "barn"):
        for n in range(2):
            await open_thread(actions, f"mend the door {n} of the {repo}", repo=repo, owner="agent:abc", source="test")
    whole = {q: await work.read_work(p, limit=50, **q_) for q, q_ in (("", {}), ("shed", {"project": "shed"}), ("barn", {"project": "barn"}))}  # type: ignore[arg-type]
    read, times = work.read_items, []

    async def once(*a: Any, **k: Any) -> Any:
        times.append(1)
        return await read(*a, **k)
    monkeypatch.setattr(work, "read_items", once)
    async with _client(actions) as c:
        for q in ("", "shed", "barn", "shed", ""):
            got = (await c.get("/work", params={"limit": 50, **({"project": q} if q else {})})).json()
            assert got["items"] == json.loads(json.dumps(whole[q]["items"])) and got["piles"] == whole[q]["piles"]
        assert (await c.get("/work", params={"who": "nobody at all"})).json()["items"] == []
        assert len(times) == 1
        # an act on the page is seen by the very next read
        tid = whole["shed"]["items"][0]["id"]
        done = await c.post("/work/act", json={"ids": [tid], "act": "close", "text": "mended"}, headers={"origin": "http://test"})
        assert done.status_code == 200
        assert tid not in [i["id"] for i in (await c.get("/work", params={"project": "shed"})).json()["items"]]


async def test_permission_questions_are_read_together_and_never_from_before(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = []

    async def read() -> dict[str, Any]:
        runs.append(1)
        await asyncio.sleep(0.05)
        return {"asking": [len(runs)], "elsewhere": []}
    monkeypatch.setattr(permissions, "read", read)
    async with _client(actions) as c:
        got = await asyncio.gather(*(c.get("/permissions") for _ in range(4)))
        assert len(runs) == 1 and {r.text for r in got} == {got[0].text}
        assert (await c.get("/permissions")).json()["asking"] == [2]


async def test_who_has_seen_it_is_read_for_the_open_questions_alone(actions: Actions) -> None:
    """A question to a whole project has hundreds of readers, and most questions were answered long
    ago: their readers were all read, and each of them looked up, to say who one still waits for."""
    p = actions.pool
    cid = await conv.standing(p, "wide", "console")

    async def say(who: str, to: str | None, reply: int | None = None, ask: bool = True) -> int:
        return int(await p.fetchval(
            "INSERT INTO fleet_messages (from_agent, to_agent, to_project, body, grade, reply_to, "
            "conversation_id) VALUES ($1,$2,$3,'x',$4,$5,$6) RETURNING id", who, to,
            None if to else "wide", "ask" if ask else "fyi", reply, cid))

    one, two = "agent:0000000a", "agent:0000000b"
    everyone, answered, still = await say(one, None), await say(one, two), await say(one, two)
    await say(two, one, reply=answered, ask=False)
    await p.execute(
        "INSERT INTO message_recipients (message_id, agent_id, read_at) SELECT m, a, now() "
        "FROM unnest($1::bigint[]) m, unnest($2::text[]) a", [everyone, answered, still],
        [two, *(f"agent:{i:08x}" for i in range(100, 140))])
    asked: list[list[int]] = []

    class Spy:
        async def fetch(self, sql: str, *args: Any) -> Any:
            if "message_recipients" in sql:
                asked.append(args[0])
            return await p.fetch(sql, *args)

        def __getattr__(self, name: str) -> Any:
            return getattr(p, name)

    waiting, open_for = await cr.waiting_detail(Spy(), await Names().load(p), [cid])  # type: ignore[arg-type]
    assert asked == [[still]] and list(open_for) == [still]
    (only,) = waiting[cid]
    assert only["message"] == still and only["asks"] == 1 and only["seen"]


async def test_asking_for_a_projects_number_writes_nothing_once_it_is_there(
        actions: Actions) -> None:
    p = actions.pool
    for ask in (lambda: conv.standing(p, "calm", "console"), lambda: conv.notices_of(p, "calm")):
        cid = await ask()
        before = await p.fetchval("SELECT xmin::text FROM conversations WHERE id=$1", cid)
        assert await ask() == cid
        assert await p.fetchval(
            "SELECT xmin::text FROM conversations WHERE id=$1", cid) == before
