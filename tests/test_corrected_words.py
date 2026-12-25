"""When somebody corrected what a piece of work says, every place a person reads shows the
corrected words. The first ones stay on the record, because it is found again by them."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.ontology.labels import resolve_label
from src.orchestrator import first_day, needs, time_machine_browse
from src.orchestrator.capture import correct_thread_summary, open_thread
from src.orchestrator.digest import _activity
from src.orchestrator.dossier import entity_dossier
from src.orchestrator.graph_stream import fetch_objects

ME = "agent:abcd1234"
FIRST, RIGHT = "The pump in the yard is broken", "The valve in the yard is broken"


@pytest.fixture
async def tid(actions: Actions) -> Any:
    got = await open_thread(actions, FIRST, repo="yard", kind="task", source=ME)
    await correct_thread_summary(actions, str(got), RIGHT, because="looked again", source=ME)
    return got


def test_a_name_is_made_from_the_corrected_words() -> None:
    both = {"summary": FIRST, "corrected_summary": RIGHT}
    assert resolve_label("Thread", both, "thread:x").label == RIGHT
    assert resolve_label("Thread", {"summary": FIRST}, "thread:x").label == FIRST
    assert resolve_label("Thread", {**both, "corrected_summary": " "}, "thread:x").label == FIRST
    assert both["summary"] == FIRST                    # the caller's own facts are not changed


async def test_the_whole_text_of_an_entry(actions: Actions, tid: Any) -> None:
    assert (await needs.item_text(actions.pool, "thread", str(tid)))["text"] == RIGHT
    plain = await open_thread(actions, "Paint the shed", repo="yard", kind="task", source=ME)
    assert (await needs.item_text(actions.pool, "thread", str(plain)))["text"] == "Paint the shed"


async def test_the_map_and_the_details(actions: Actions, tid: Any) -> None:
    await actions.pool.execute(
        "INSERT INTO graph_layout (object_id, x, y, layout_v) VALUES ($1, 1, 2, 1) "
        "ON CONFLICT (object_id) DO UPDATE SET x=1, y=2", tid)
    node = (await fetch_objects(actions.pool, [tid], []))["nodes"][0]
    assert RIGHT in str(node) and FIRST not in str(node)
    assert (await entity_dossier(actions.pool, tid))["name"] == RIGHT


async def test_the_first_day_page_and_the_time_machine(actions: Actions, tid: Any) -> None:
    page = await first_day.read_first_day(actions.pool, mcp_url="http://127.0.0.1:1/mcp")
    assert [e["summary"] for e in page["promises"]] == [RIGHT]
    assert (await first_day.read_item(actions.pool, str(tid)))["summary"] == RIGHT
    assert [n["summary"] for n in await first_day._named(actions.pool, [tid])] == [RIGHT]
    async with actions.pool.acquire() as conn:
        listed = await time_machine_browse.list_objects(conn, type="Thread")
        found = await time_machine_browse.search_objects(conn, "valve")
    assert RIGHT in str(listed) and FIRST not in str(listed)
    assert str(tid) in str(found)


async def test_the_lists_and_the_digest(
    actions: Actions, tid: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(srv, "_pool", actions.pool)
    loose = await open_thread(actions, "Sweep the dock", kind="task", source=ME)
    await correct_thread_summary(actions, str(loose), "Sweep the slipway", source=ME)
    unfiled = await srv.list_unfiled_threads()
    assert [t["summary"] for t in unfiled["threads"]] == ["Sweep the slipway"]
    listed = await srv._get_thread_list_body("yard", None, None, 10, 0, None)
    assert [t["summary"] for t in listed["threads"]] == [RIGHT]
    said = await _activity(actions, datetime.now(UTC) - timedelta(hours=1))
    assert {a["summary"] for a in said} == {RIGHT, "Sweep the slipway"}
