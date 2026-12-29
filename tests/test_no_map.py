# ruff: noqa: E501
"""An install that cannot draw the map says so calmly, and nothing but a snapshot is ever read as one."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from src.missing import capabilities, full_adds, no_map

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401

_SPACE = (Path(__file__).parent.parent / "src" / "ui" / "static" / "space.js").read_text()
WHY = "Drawing the map needs the package igraph, which only the full install has. Add it with `./osiris setup --with-worker`."


def _open(width: int, first_day: dict[str, Any], stream: dict[str, Any] | None) -> dict[str, Any]:
    """The Map opened with the real map script; `stream` is what /graph/stream answers."""
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            asked: list[str] = []
            said: list[str] = []
            page.on("console", lambda m: said.append(m.text) if m.type == "error" else None)

            async def script(r: Any) -> None:
                await r.fulfill(status=200, content_type="text/javascript", body=_SPACE)

            async def day(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps(first_day))

            async def graph(r: Any) -> None:
                asked.append(r.request.url)
                await r.fulfill(**(stream or {"status": 500, "body": ""}))

            await page.route("**/ui/space.js", script)
            await page.route("**/first-day*", day)
            await page.route("**/graph/stream*", graph)
            await page.evaluate("() => { FIRSTDAY.data = null; FIRSTDAY.stamp = null; window.__spaceReady = null; window.OsirisSpace = null; }")
            await page.evaluate("MP.dots = true, switchSurface('browse')")
            await _until(page, "!document.getElementById('map-none').hidden")
            q = page.evaluate
            out: dict[str, Any] = {"errors": errors, "text": await q("document.getElementById('map-none').innerText"),
                "seen": await q("[...document.getElementById('cy').children].filter(e => e.getBoundingClientRect().width > 0).map(e => e.id)"),
                "code": await q("(document.querySelector('#map-none code') || {}).textContent || ''"), "canvas": await q("document.querySelectorAll('#cy canvas').length"),
                "raw": await q("document.getElementById('cy').innerText"), "wide": await q("document.documentElement.scrollWidth > innerWidth"),
                "table": await q("document.getElementById('browse-drawer-handle').getBoundingClientRect().height > 0")}
            out["panel"] = await q("document.getElementById('insp').textContent")
            await q("() => { document.getElementById('search').value = 'logs'; runOmniSearch('logs'); }")
            await page.wait_for_function("!OMNI_PENDING && OMNI_ITEMS.some(i => /Live logs/.test(i.label))")   # the map is offered for what was found
            out["offered"] = await q("OMNI_ITEMS.some(i => /on the map/.test(i.label))")
            before = len(asked)
            await q("switchSurface('conversations')")
            await q("MP.dots = true, switchSurface('browse')")
            await page.wait_for_timeout(200)
            out.update(asked=before, later=len(asked), said=list(said))
            if await page.locator("#map-none button").count():
                n = len(asked)
                await page.click("#map-none button")
                await _until(page, "!document.getElementById('map-none').hidden")
                out["again"] = len(asked) - n
            await browser.close()
            return out
    return _run(go())  # type: ignore[no-any-return]


@pytest.mark.parametrize("width", [1500, 390])
def test_an_install_without_the_map_is_told_so_and_is_never_asked_for_one(chromium_available: bool, width: int) -> None:  # noqa: F811
    got = _open(width, {"small": False, "no_map": WHY}, None)
    assert "This install does not draw the map" in got["text"] and "which only the full install has" in got["text"]
    assert got["code"] == "./osiris setup --with-worker" and got["seen"] == ["map-none"] and got["table"] is True
    assert got["asked"] == got["later"] == 0 and not [s for s in got["said"] if "501" in s or "space" in s]      # the browser had nothing to write down
    # there is no map to click on
    assert got["panel"] == "Choose something in the table to see what it is."
    assert got["offered"] is False and got["canvas"] == 0 and got["wide"] is False and "again" not in got
    assert not got["errors"], got["errors"]


def test_a_refusal_the_page_did_not_expect_is_said_in_the_same_words_and_asked_once(chromium_available: bool) -> None:  # noqa: F811
    got = _open(1500, {"small": False}, {"status": 501, "content_type": "application/json", "body": json.dumps({"detail": WHY})})
    assert "which only the full install has" in got["text"] and got["asked"] == got["later"] == 1 and got["offered"] is False
    assert "again" not in got and not got["errors"]


@pytest.mark.parametrize("answer", [
    {"status": 500, "content_type": "application/json", "body": '{"detail": "Traceback <b>x</b>"}'},
    {"status": 200, "content_type": "text/html", "body": "<html>a page of a proxy, long enough to hold a length</html>"},
    {"status": 200, "content_type": "application/octet-stream", "body": "seven words that are no map at all"},
    {"status": 200, "content_type": "application/octet-stream", "body": ""}])
def test_no_other_answer_is_read_as_a_map_and_it_can_be_tried_again(chromium_available: bool, answer: dict[str, Any]) -> None:  # noqa: F811
    got = _open(1500, {"small": False}, answer)
    assert "The map could not be loaded" in got["text"] and "Try again" in got["text"]
    assert not [w for w in ("ERROR", "Invalid", "Traceback", "500", "array") if w in got["raw"]], got["raw"]
    assert got["offered"] is True and got["canvas"] == 0 and got["again"] == 1 and not got["errors"]


def test_the_server_says_why_and_what_the_full_install_adds(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    assert no_map() is None and full_adds(capabilities("redis://x")) is None      # everything is here
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "igraph" else real(name, *a))
    why = no_map()
    assert why is not None and "igraph" in why and "full install" in why
    line = full_adds({"map": False, "worker": False, "security_key": True, "meaning_search": True})
    assert line is not None and "the map and background work" in line and "security key" not in line


async def test_the_first_answer_of_a_page_carries_it_on_both_kinds_of_install(actions: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1:8011") as c:
        assert (await c.get("/first-day")).json()["small"] is True and "no_map" not in (await c.get("/first-day")).json()
        monkeypatch.setattr("src.missing.no_map", lambda: WHY)
        assert (await c.get("/first-day")).json()["no_map"] == WHY
        agent = await actions.create_or_find_object("Agent", "agent:a", "test")
        seat = await actions.create_or_find_object("Seat", "seat:a", "test")
        await actions.create_link(agent, seat, "holds", "test", datetime.now(UTC), 1.0)
        assert (await c.get("/first-day")).json() == {"small": False, "no_map": WHY}
