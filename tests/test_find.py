"""The search over threads and mail: open and closed threads, plain states, bounded, private."""
from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app
from src.orchestrator.capture import open_thread, resolve_thread


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1") as c:
        yield c


async def test_find_lists_open_and_closed_threads_by_their_words(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    a = await open_thread(actions, "Repaint the zebra fence before spring", repo="p1", kind="task")
    b = await open_thread(actions, "Zebra crossing lights flicker", repo="p1", kind="task")
    await resolve_thread(actions, str(b), because="fixed", source="analyst:operator")
    got = (await client.get("/find", params={"q": "zebra"})).json()
    states = {t["id"]: t["state"] for t in got["threads"]}
    assert states == {str(a): "open", str(b): "closed"}
    assert got["threads"][0]["project"] == "p1" and got["messages"] == [] and got["decisions"] == []


async def test_find_is_short_bounded_and_only_for_this_consoles_own_pages(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    nothing = {"threads": [], "decisions": [], "messages": []}
    assert (await client.get("/find", params={"q": "z"})).json() == nothing
    for i in range(9):
        await open_thread(actions, f"Quokka task number {i}", repo="p1", kind="task")
    many = (await client.get("/find", params={"q": "quokka"})).json()
    assert len(many["threads"]) == 6
    # a % or _ in the query is text, not a wildcard
    assert (await client.get("/find", params={"q": "%%"})).json()["threads"] == []
    foreign = await client.get("/find", params={"q": "quokka"},
                               headers={"origin": "http://evil.example",
                                        "sec-fetch-site": "cross-site", "sec-fetch-mode": "cors"})
    assert foreign.status_code == 403


async def test_find_lists_decisions_by_their_words(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    from src.orchestrator.capture import record_decision

    await record_decision(actions, "We keep quokka records for a year", kind="ruling", repo="p1")
    got = (await client.get("/find", params={"q": "quokka records"})).json()
    assert [d["title"] for d in got["decisions"]] == ["We keep quokka records for a year"]
    assert got["decisions"][0]["project"] == "p1" and got["threads"] == []
