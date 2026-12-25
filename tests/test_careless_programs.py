"""A careless program, not an attacker: it sends a call twice, at one moment with another, while
the server dies, or with a text the size of a book. Nothing may be kept twice, lost in silence,
or half written. On a real throwaway server, over the wire."""
from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from src.actions.core import Actions
from src.orchestrator import capture
from src.orchestrator.budget import BUDGET_CHARS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from handoff_stack import Stack, throwaway_stack  # noqa: E402

_LIMIT = 60


@pytest.fixture(scope="module")
def server(pg_dsn: str) -> Iterator[Stack]:
    with throwaway_stack(dsn=pg_dsn) as stack:
        yield stack


class Program:
    def __init__(self, session: ClientSession) -> None:
        self.session, self.name = session, ""

    async def raw(self, tool: str, **args: Any) -> str:
        out = await self.session.call_tool(tool, args)
        text = str(out.content[0].text)  # type: ignore[union-attr]
        assert not out.isError, text
        return text

    async def __call__(self, tool: str, **args: Any) -> dict[str, Any]:
        got = dict(json.loads(await self.raw(tool, **args)))
        assert "error" not in got, got
        return got


@contextlib.asynccontextmanager
async def _program(server: Stack, job: str) -> AsyncIterator[Program]:
    folder, anchor = server.work / "widget", server.work / "jobs" / job
    folder.mkdir(exist_ok=True)
    anchor.mkdir(parents=True, exist_ok=True)
    async with (asyncio.timeout(_LIMIT), streamablehttp_client(server.url) as (read, write, _),
                ClientSession(read, write) as session):
        await session.initialize()
        me = Program(session)
        me.name = (await me("mount", cwd=str(folder), job_dir=str(anchor)))["agent"]
        yield me


async def _count(server: Stack, sql: str, *args: Any) -> int:
    db = await asyncpg.connect(server.dsn)
    try:
        return int(await db.fetchval(sql, *args))
    finally:
        await db.close()


_WITH = ("SELECT count(DISTINCT o.id) FROM objects o JOIN assertions a ON a.object_id=o.id "
         "WHERE o.type=$1 AND a.name='summary' AND a.value #>> '{}' = $2")


async def test_a_call_sent_again_is_kept_once(server: Stack) -> None:
    async with _program(server, "aaaaaaa1") as one:
        for moment in ("later", "at once"):
            async def again(tool: str, moment: str = moment, **args: Any) -> None:
                if moment == "later":
                    for _ in range(2):
                        await one(tool, **args)
                else:
                    await asyncio.gather(*(one(tool, **args) for _ in range(6)))

            said = [f"{what}, sent again {moment}" for what in "ABCDE"]
            await again("record_decision", summary=said[0], rationale="why", repo="widget")
            await again("open_thread", summary=said[1], kind="obligation")
            await again("settle", decisions=[{"summary": said[2]}],
                        threads_open=[{"summary": said[3], "kind": "obligation"}])
            await again("send", to="widget", body=said[4])
            for kind, text in (("Decision", 0), ("Thread", 1), ("Decision", 2), ("Thread", 3)):
                assert await _count(server, _WITH, kind, said[text]) == 1, said[text]
            assert await _count(
                server, "SELECT count(*) FROM fleet_messages WHERE body=$1", said[4]) == 1


async def test_two_close_one_promise_at_one_moment(server: Stack) -> None:
    async with _program(server, "aaaaaaa1") as one, _program(server, "bbbbbbb2") as two:
        for n in range(6):
            ref = (await one("open_thread", summary=f"Closed by two, round {n}",
                             kind="task"))["id"]
            await asyncio.gather(*(p("thread", action="resolve", ref=ref, because=p.name)
                                   for p in (one, two)))
            got = await one("recall", ref=ref)
            assert got["status"] == "resolved"
            # the reason and the name beside it are one program's, never a mix of both
            assert await _count(
                server, "SELECT count(DISTINCT a.value) FROM current_assertions a WHERE "
                "a.object_id=$1::text::uuid AND a.name IN ('resolved_in', 'resolved_because')",
                ref) == 1


async def test_a_late_second_call_says_it_opened_a_closed_promise_again(server: Stack) -> None:
    async with _program(server, "aaaaaaa1") as one, _program(server, "bbbbbbb2") as two:
        ask: dict[str, Any] = {"summary": "Sweep the workshop", "kind": "task"}
        ref = (await one("open_thread", **ask))["id"]
        await two("thread", action="resolve", ref=ref, because="swept")
        late = await one("open_thread", **ask)
        assert late["id"] == ref
        assert (late["reopened"]["closed_by"], late["reopened"]["because"]) == (two.name, "swept")
        await two("thread", action="resolve", ref=ref, because="swept")
        batch = await one("settle", threads_open=[ask])
        assert batch["accepted"]["threads_opened"][0]["reopened"]["because"] == "swept"
        assert "reopened" not in await one("open_thread", summary="Sweep the roof", kind="task")


async def test_a_promise_much_like_another_is_not_taken_for_it(server: Stack) -> None:
    async with _program(server, "aaaaaaa1") as one:
        for first, second in (("Pay invoice 1041", "Pay invoice 1042"),
                              ("Send the parcel to Berlin", "Send the parcel to Bremen")):
            old = await one("open_thread", summary=first, kind="obligation")
            new = await one("open_thread", summary=second, kind="obligation")
            assert new["id"] != old["id"] and new["deduped"] == "false"
            assert new["prior_art"][0] == {
                "id": old["id"][:8], "type": "Thread", "summary": first, "project": "widget"}
            assert old["id"][:8] in new["prior_art_flag"]
            same = await one("open_thread", summary=second.upper() + ".", kind="obligation")
            assert same["id"] == new["id"]


async def test_a_text_the_size_of_a_book_is_kept_whole_and_shown_in_part(server: Stack) -> None:
    book = " ".join(f"word{n}" for n in range(30_000))[:200_000]
    async with _program(server, "aaaaaaa1") as one, _program(server, "bbbbbbb2") as two:
        ref = (await one("record_decision", summary="A book of reasons", rationale=book,
                         repo="widget"))["id"]
        await one("send", to_agent=two.name, body=book)
        assert await _count(server, "SELECT length(a.value #>> '{}') FROM current_assertions a "
                            "WHERE a.object_id=$1::text::uuid AND a.name='rationale'",
                            ref) == len(book)
        for ask in (("recall", {"ref": ref}), ("search", {"query": "word77"}), ("orient", {})):
            assert len(await two.raw(ask[0], **ask[1])) <= BUDGET_CHARS * 1.1, ask
        told = await two("recall", ref=ref)
        assert len(told["rationale"]) > BUDGET_CHARS * 0.8     # as much as fits, and says so
        assert told["_bounded"]["dropped"]["rationale"]["of"] == len(book)
        mail = await two("inbox")
        assert len(json.dumps(mail)) <= BUDGET_CHARS * 1.1 and any(
            cut["of"] == len(book) for cut in mail["_bounded"]["dropped"].values())


async def test_a_server_killed_while_it_writes_leaves_nothing_half_done(server: Stack) -> None:
    """Killed hard at several moments; what got no answer is sent again."""
    async def close(ref: str) -> bool:
        with contextlib.suppress(BaseException):
            async with asyncio.timeout(10), _program(server, "ccccccc3") as one:
                await one("thread", action="resolve", ref=ref, because="done", artifact="a.py:1")
                return True
        return False

    half = ("SELECT count(DISTINCT s.object_id) FROM current_assertions s WHERE s.name='status' "
            "AND s.object_id::text = ANY($1::text[]) "
            "AND s.value #>> '{}'='resolved' AND (NOT EXISTS (SELECT 1 FROM current_assertions b "
            " WHERE b.object_id=s.object_id AND b.name='resolved_because') OR NOT EXISTS (SELECT 1 "
            " FROM links l WHERE l.from_id=s.object_id AND l.type IN ('closed_by','resolved_by', "
            " 'answers')) AND NOT EXISTS (SELECT 1 FROM links l WHERE l.to_id=s.object_id "
            " AND l.type='answers'))")
    async with _program(server, "ccccccc3") as one:
        refs = [(await one("open_thread", summary=f"{word} before the server dies",
                           kind="task"))["id"]
                for word in ("Bake", "Climb", "Paint", "Write")]
    for wait, ref in zip((0.15, 0.25, 0.35, 0.5), refs, strict=True):
        job = asyncio.create_task(close(ref))
        await asyncio.sleep(wait)
        dead = server.procs.pop()
        dead.kill()
        await asyncio.to_thread(dead.wait)
        await job
        assert await _count(server, half, refs) == 0
        await asyncio.to_thread(server.start_server)
        assert await close(ref)
    assert await _count(server, half, refs) == 0


async def test_a_closing_that_fails_in_the_middle_leaves_the_promise_open(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = await capture.open_thread(actions, "Paint the door", repo="widget")

    async def dies(*_: Any) -> None:
        raise ConnectionError("the server is gone")

    monkeypatch.setattr(capture, "_mint_closed_by", dies)
    with pytest.raises(ConnectionError):
        await capture.resolve_thread(actions, str(ref), because="painted")
    left = {r["name"]: r["v"] for r in await actions.pool.fetch(
        "SELECT name, value #>> '{}' AS v FROM current_assertions WHERE object_id=$1", ref)}
    assert left["status"] == "open" and "resolved_because" not in left
