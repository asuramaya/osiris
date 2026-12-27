# ruff: noqa: E501, E702
"""Words that are sent stand in the conversation from the press of Enter on, once, and come back into the box when they
could not be sent."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from tests.test_navigation_ui import _ada, _console, _run, _until, chromium_available  # noqa: F401

_SEEN = "[...document.querySelectorAll('#talk-body article')].filter(a => a.textContent.includes('do the thing')).map(a => a.querySelector('.talk-when').textContent)"
_ITEM = "TALK.items = talkMerge(TALK.items, [{ id: '99', kind: 'operator', who: 'you', from: 'You', text: 'do the thing', at: new Date().toISOString() }])"


def test_sent_words_stand_there_at_once_and_only_once(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        out: dict[str, Any] = {}
        async with async_playwright() as p:
            for case in ("taken", "refused", "early"):
                browser, page, errors = await _console(p, 1440, [])
                answer = asyncio.Event()

                async def send(route: Any, _req: Any = None, *, answer: asyncio.Event = answer, case: str = case) -> None:
                    await answer.wait()
                    await route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": case != "refused", "detail": "It was not taken."}))
                await page.route("**/home/send", send)
                await _ada(page)
                await page.locator("#talk-text").click(); await page.keyboard.type("do the thing"); await page.keyboard.press("Enter")
                await _until(page, _SEEN + ".length === 1")
                row = {"before": await page.evaluate(_SEEN), "box": await page.locator("#talk-text").input_value()}
                if case == "early":     # its line is in the record before the answer is here
                    await page.evaluate(_ITEM + "; TALK.pending = null; talkPaint()")
                answer.set()
                await _until(page, "!TALK.busy")
                row |= {"after": await page.evaluate(_SEEN), "box_after": await page.locator("#talk-text").input_value(), "errors": errors}
                out[case] = row
                await browser.close()
        return out
    got = _run(go())
    for row in got.values():
        assert row["before"] == ["sending…"] and row["box"] == "" and not row["errors"], got
    assert got["taken"]["after"] == ["handed over, not read yet"] and got["taken"]["box_after"] == "", got
    assert got["refused"]["after"] == [] and got["refused"]["box_after"] == "do the thing", got
    assert len(got["early"]["after"]) == 1 and got["early"]["after"] != ["handed over, not read yet"], got
