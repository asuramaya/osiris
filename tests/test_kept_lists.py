"""What a list of conversations keeps between two readings: nothing that somebody can have changed,
and no reader waits for the names of thirty thousand agents to be read again."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import conversation_reads as cr
from src.orchestrator import messages
from src.orchestrator.messages import Names

from tests.test_fast_lists import _mail


async def _settled(p: Any) -> None:
    await p.execute("UPDATE fleet_messages SET created_at = created_at - interval '1 hour'")


async def _row(p: Any, cid: int) -> dict[str, Any]:
    got = await cr.list_conversations(p, Names(), level="project", project="shed")
    return {i["id"]: i for i in got["items"]}[cid]


async def test_a_kept_row_still_shows_every_change(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    p = actions.pool
    cid = int(await p.fetchval(
        "INSERT INTO conversations (kind, state) VALUES ('private','open') RETURNING id"))
    await p.execute(
        "INSERT INTO fleet_messages (from_agent, from_project, to_project, body, conversation_id, "
        "grade) VALUES ('agent:a','shed','operator','May I paint it?',$1,'ask')", cid)
    await _settled(p)
    first = await _row(p, cid)
    assert (first["count"], first["unread_for_you"], first["waits_for_you"]) == (1, 1, 1)
    asked: list[str] = []
    real = p.fetch

    class Seen:
        def __getattr__(self, name: str) -> Any:
            return getattr(p, name)

        async def fetch(self, q: str, *a: Any, **k: Any) -> Any:
            asked.append(q)
            return await real(q, *a, **k)

    seen = Seen()
    # the second reading does not go through the messages again, and says the same
    for n in range(2):
        asked.clear()
        got = await cr.list_conversations(
            seen, Names(), level="project", project="shed")  # type: ignore[arg-type]
        assert got["items"] == [first]
        assert any("array_agg(DISTINCT from_agent)" in q for q in asked) is (n == 0)
        assert any("DISTINCT ON (cid)" in q for q in asked) is (n == 0)
    # what was read, a title, an end, a person who joined: each is there at the next reading
    await p.execute("UPDATE fleet_messages SET read_at = now() WHERE conversation_id = $1", cid)
    await p.execute("UPDATE conversations SET title='The fence', state='finished' WHERE id=$1", cid)
    await p.execute("INSERT INTO conversation_people (conversation_id, agent_id) "
                    "VALUES ($1, 'service:painter')", cid)
    now = await _row(p, cid)
    assert (now["title"], now["state"], now["unread_for_you"]) == ("The fence", "finished", 0)
    assert now["waiting"] == [] and now["count"] == 1
    # and so is a new message
    await _mail(p, "agent:b", "agent:a", "Paint it green", cid)
    now = await _row(p, cid)
    assert now["count"] == 2 and now["last"]["text"] == "Paint it green"


async def test_a_message_that_comes_late_with_a_lower_number_is_not_missed(
    actions: Actions,
) -> None:
    p = actions.pool
    cid = int(await p.fetchval(
        "INSERT INTO conversations (kind, state) VALUES ('private','open') RETURNING id"))
    last = await _mail(p, "agent:a", "agent:b", "the later one", cid)
    assert (await _row(p, cid))["count"] == 1
    await p.execute(
        "INSERT INTO fleet_messages (id, from_agent, from_project, to_agent, body, conversation_id)"
        " OVERRIDING SYSTEM VALUE VALUES ($1,'agent:b','shed','agent:a','on its way',$2)",
        last - 1000, cid)
    assert (await _row(p, cid))["count"] == 2


async def test_only_the_first_reader_waits_for_the_names(monkeypatch: pytest.MonkeyPatch) -> None:
    gate, reads = asyncio.Event(), []

    class Pool:
        async def fetch(self, q: str, *a: Any) -> list[dict[str, Any]]:
            if "name = 'handle' AND o.type" in " ".join(q.split()):
                reads.append(1)
                if len(reads) > 1:
                    await gate.wait()
                return [{"who": "agent:aa", "name": "ada" if len(reads) == 1 else "bo"}]
            return []

    pool: Any = Pool()
    names = Names()
    # two at once share one reading
    await asyncio.gather(names.load(pool), names.load(pool))
    assert names.of("agent:aa") == "Ada" and len(reads) == 1
    monkeypatch.setattr(messages, "_NAMES_FOR", -1.0)
    # a minute later the reader has the names there are, and one reading goes on beside it
    for _ in range(3):
        await asyncio.wait_for(names.load(pool), 1)
        await asyncio.sleep(0)
    assert names.of("agent:aa") == "Ada" and len(reads) == 2
    gate.set()
    for _ in range(200):
        if names.of("agent:aa") == "Bo":
            break
        await asyncio.sleep(0.01)
    assert names.of("agent:aa") == "Bo"
    # older than that they are not shown
    gate.clear()
    monkeypatch.setattr(messages, "_NAMES_AT_MOST", -1.0)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(names.load(pool), 0.05)
    gate.set()
    await names.load(pool)


async def test_a_failed_reading_of_the_names_is_told_to_who_waits_and_tried_again() -> None:
    class Pool:
        ok = False

        async def fetch(self, q: str, *a: Any) -> list[Any]:
            if not self.ok:
                raise OSError("the database is away")
            return []

    pool: Any = Pool()
    names = Names()
    with pytest.raises(OSError):
        await names.load(pool)
    pool.ok = True
    assert await names.load(pool) is names
