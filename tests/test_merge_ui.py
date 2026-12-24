# ruff: noqa: E501
"""The merge button's routes: a plan that only reads, one click for one pair, Undo; on the test
database only. Nothing here touches the real graph."""
from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app
from src.orchestrator.capture import open_thread

SAME = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin", "sec-fetch-mode": "cors"}


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1", headers=SAME) as c:
        yield c


async def _status(actions: Actions, oid: object) -> str:
    return str(await actions.pool.fetchval("SELECT status FROM objects WHERE id=$1", oid))


async def test_the_plan_reads_only_and_says_what_each_is_and_how_to_undo(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    a = await open_thread(actions, "Fix the loose gate hinge on the north fence", repo="p1")
    b = await open_thread(actions, "Gate hinge on north fence is loose, fix it", repo="p1")
    before = await actions.pool.fetchval("SELECT count(*) FROM object_events")
    got = (await client.get("/merge/plan", params={"winner": str(a), "loser": str(b)})).json()
    assert got["refused"] is None and got["winner"]["kind"] == "thread"
    assert got["winner"]["text"].startswith("Fix the loose gate") and got["winner"]["state"] == "open"
    assert "stays" in got["result"][0] and "Nothing is deleted" in got["result"][1]
    assert "Undo" in got["undo"] and "unmerge" in got["undo"]
    assert await actions.pool.fetchval("SELECT count(*) FROM object_events") == before
    assert await _status(actions, b) == "active"


async def test_one_click_merges_one_pair_and_undo_puts_it_back(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    a = await open_thread(actions, "Replace the cracked window in the shed", repo="p1")
    b = await open_thread(actions, "Shed window is cracked and needs replacing", repo="p1")
    done = await client.post("/merge/do", json={"winner": str(a), "loser": str(b),
                                                "because": "same job, written twice"})
    assert done.status_code == 200 and "part of" in done.json()["detail"]
    assert await _status(actions, b) == "merged" and await _status(actions, a) == "active"
    again = await client.post("/merge/do", json={"winner": str(a), "loser": str(b)})
    assert again.status_code == 400  # already merged: refused, nothing written twice
    back = await client.post("/merge/undo", json={"loser": str(b)})
    assert back.status_code == 200 and await _status(actions, b) == "active"
    assert (await client.post("/merge/undo", json={"loser": str(b)})).status_code == 400


async def test_the_refusals_two_kinds_the_same_record_and_a_foreign_page(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    t = await open_thread(actions, "A thread about mowing", repo="p1")
    person = await actions.create_or_find_object("Person", "person:ada-test", "t")
    plan = (await client.get("/merge/plan", params={"winner": str(t), "loser": str(person)})).json()
    assert "Only two of the same kind" in plan["refused"]
    assert (await client.post("/merge/do", json={"winner": str(t), "loser": str(person)})
            ).status_code == 400
    assert (await client.post("/merge/do", json={"winner": str(t), "loser": str(t)})
            ).status_code == 400
    foreign = await client.post("/merge/do", json={"winner": str(t), "loser": str(t)},
                                headers={"origin": "http://evil.example",
                                         "sec-fetch-site": "cross-site"})
    assert foreign.status_code == 403
    assert (await client.get("/merge/plan", params={"winner": "x", "loser": "y"})).status_code == 400


async def test_people_are_never_merged_from_the_console(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    """The standing ruling: the console may only say two people are not the same. To allow a person
    merge again, see NOT_FROM_HERE in src/api/merge_ui.py."""
    a = await actions.create_or_find_object("Person", "person:ada-test", "t")
    b = await actions.create_or_find_object("Person", "person:ada-test-2", "t")
    plan = (await client.get("/merge/plan", params={"winner": str(a), "loser": str(b)})).json()
    assert "never merged from here" in plan["refused"]
    done = await client.post("/merge/do", json={"winner": str(a), "loser": str(b), "because": "same"})
    assert done.status_code == 400 and await _status(actions, b) == "active"
    assert await _status(actions, a) == "active"


async def test_a_confirmed_duplicate_pair_is_marked_resolved(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    a = await open_thread(actions, "Order new brake pads for the van", repo="p1")
    b = await open_thread(actions, "Van needs new brake pads, order them", repo="p1")
    lo, hi = sorted((a, b), key=str)
    cid = await actions.pool.fetchval(
        "INSERT INTO merge_candidates (a_id, b_id, score, reasons) VALUES ($1,$2,0.9,'{}'::jsonb) "
        "RETURNING id", lo, hi)
    done = await client.post("/merge/do", json={"winner": str(lo), "loser": str(hi),
                                                "candidate": cid})
    assert done.status_code == 200
    assert await actions.pool.fetchval("SELECT resolved FROM merge_candidates WHERE id=$1", cid) == "merged"
