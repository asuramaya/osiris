# ruff: noqa: E501, F811
"""Reading further up on a project's page: what comes in leaves the lines being read where they are, and the older messages
come although the page is so short that its top is reached at once."""
from __future__ import annotations

import json
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401


def test_the_lines_being_read_stay_and_a_short_page_still_reads_the_older_ones(chromium_available: bool) -> None:
    if not chromium_available:
        pytest.skip("no browser")

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [], "?open=global&v=chat")
            page.set_default_timeout(8000)
            state: dict[str, Any] = {"n": 40, "answer": None}

            def one(cid: int, n: int, words: str, thread: int | None = None) -> dict[str, Any]:
                return {"id": cid * 1000 + n, "from": f"Ada{n % 2}", "to": ["You"], "text": words, "at": f"2026-12-25T10:{n % 60:02d}:00Z", "ask": False, "event": False, "thread": thread or cid * 1000 + n, "reply_to": thread}

            async def number(r: Any) -> None:
                name = r.request.url.split("/projects/")[1].split("/")[0]
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"id": {"alpha": 1, "short": 2}[name]}))

            async def talk(r: Any) -> None:
                cid, older = int(r.request.url.split("/conversations/")[1].split("?")[0]), "before=" in r.request.url
                if cid == 2:
                    items = [one(2, n, f"{'Older' if older else 'Newer'} words {n}.") for n in (range(10, 18) if older else range(20, 32))]
                else:
                    items = [one(1, n, f"Words {n}. " + "More of it. " * 20) for n in range(100, 100 + state["n"])]
                    if state["answer"]:     # an answer to an old message: its thread goes to the foot
                        items.append(one(1, 199, "An answer", state["answer"]))
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"id": cid, "items": items, "older": 2020 if cid == 2 and not older else None}))
            await page.route("**/projects/*/conversation*", number)
            await page.route("**/conversations/*?limit=40*", talk)
            has = "t => document.getElementById('talk-body').textContent.includes(t)"
            out: dict[str, Any] = {"moved": []}
            await page.evaluate("talkOpenProject('alpha', false)")
            await page.wait_for_function(has, arg="Words 139.")
            await page.wait_for_timeout(1700)
            await page.hover("#talk-body")
            await page.mouse.wheel(0, -900)
            await page.wait_for_timeout(300)
            first, second = await page.evaluate("(() => { const b = document.getElementById('talk-body').getBoundingClientRect(); return [...document.querySelectorAll('.pp > .pp-msg')].filter(l => l.getBoundingClientRect().bottom > b.top + 1).slice(0, 2).map(l => l.id); })()")
            top = "id => Math.round(document.getElementById(id).getBoundingClientRect().top)"
            stood = await page.evaluate(top, second)
            for change, words in (({"n": 43}, "Words 142."), ({"answer": int(first.split("-")[1])}, "An answer")):
                state.update(change)
                await page.evaluate("ppRead('alpha')")
                await page.wait_for_function(has, arg=words)
                out["moved"].append(await page.evaluate(top, second) - stood)
            out["foot"] = await page.evaluate("id => [...document.querySelectorAll('.pp > .pp-msg')].pop().id === id", first)
            await page.evaluate("talkOpenProject('short', false)")
            await page.wait_for_function(has, arg="Newer words 31.")
            await page.wait_for_timeout(1700)
            for _ in range(2):
                await page.mouse.wheel(0, -900)
                await page.wait_for_timeout(200)
            out["older"] = await page.evaluate(has, "Older words 10.")
            out["errors"] = errors
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert all(abs(m) <= 1 for m in got["moved"]) and got["foot"] is True, got
    assert got["older"] is True, got
