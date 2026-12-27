"""A long chat that was read far back is held from a few screens above the reader: coming back draws
only that, stands where it was left, and what is further up is read again with nothing missing."""
from __future__ import annotations

import json
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401
from tests.test_scroll_back import LINES, _item

_PLACE = """() => { const b = document.getElementById('talk-body');
  const t = b.getBoundingClientRect().top;
  return Array.from(b.querySelectorAll('[data-item]')).filter(e =>
    e.getBoundingClientRect().height && !e.parentElement.closest('details:not([open])'))
    .map(e => [e.dataset.item, Math.round(e.getBoundingClientRect().top - t)])
    .filter(x => x[1] >= 0 && x[1] < b.clientHeight); }"""
_STILL = "!TALK.holding && !TALK.reading"


@pytest.mark.parametrize("at_the_end", [True, False])
def test_coming_back_draws_what_is_near_the_reader_and_the_rest_is_read_again(
    chromium_available: bool, at_the_end: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    items = [_item(i) for i in range(LINES)]

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def talk(r: Any) -> None:
            url, end = r.request.url, LINES
            many = int(url.split("limit=")[1].split("&")[0])
            if "before=" in url:
                end = int(url.split("before=")[1].split("&")[0]) - 10000
            lo = max(0, end - many)
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "done", "can": [],
                "url": "", "items": items[lo:end], "older": str(10000 + lo) if lo else None,
                "latest": str(10000 + LINES)}))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.evaluate("talkOpen('aaaa1111')")
            await _until(page, f"TALK.items.length >= 60 && {_STILL}")
            # to the very beginning, then to the place that is left
            for _ in range(60):
                await page.evaluate("""() => { const b = document.getElementById('talk-body');
                  b.scrollTop = 0; b.dispatchEvent(new Event('scroll')); }""")
                await page.wait_for_timeout(60)
                if await page.evaluate(f"!TALK.older && {_STILL}"):
                    break
            await page.evaluate("""end => { const b = document.getElementById('talk-body');
              if (end) return talkToEnd();
              b.scrollTop = b.scrollHeight - 5 * b.clientHeight;
              b.dispatchEvent(new Event('scroll')); }""", at_the_end)
            await page.wait_for_timeout(600)
            out: dict[str, Any] = {"read": await page.evaluate("TALK.items.length"),
                                   "left": await page.evaluate(_PLACE)}
            out["bar"] = await page.evaluate(
                "document.getElementById('own-bar').hidden ? '' : "
                "document.getElementById('own-bar').dataset.own")
            await page.evaluate("talkOpenProject('alpha', false)")
            await page.wait_for_timeout(100)
            await page.evaluate("talkOpen('aaaa1111')")
            out["drawn"] = await page.evaluate("[TALK.items[0].id, TALK.older, TALK.items.length]")
            await page.wait_for_timeout(700)
            out["back"] = await page.evaluate(_PLACE)
            out["bar_back"] = await page.evaluate(
                "document.getElementById('own-bar').hidden ? '' : "
                "document.getElementById('own-bar').dataset.own")
            out["asked_more"] = await page.evaluate("TALK.items.length")
            for _ in range(60):
                await page.evaluate("""() => { const b = document.getElementById('talk-body');
                  b.scrollTop = 0; b.dispatchEvent(new Event('scroll')); }""")
                await page.wait_for_timeout(60)
                if await page.evaluate(f"!TALK.older && {_STILL}"):
                    break
            out["whole"] = await page.evaluate("TALK.items.map(i => i.id)")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["read"] == LINES and got["left"]
    first, older, many = got["drawn"]
    assert older == first and 60 <= many < LINES * 2 / 3, got["drawn"]
    assert got["asked_more"] == many                 # enough is held that nothing older is read
    assert got["bar"] and got["bar_back"] == got["bar"]      # the line that names your last message
    was, now = dict(got["left"]), dict(got["back"])
    assert was.keys() & now.keys(), (was, now)
    assert all(abs(was[k] - now[k]) <= 2 for k in was.keys() & now.keys()), (was, now)
    assert got["whole"] == [i["id"] for i in items]
