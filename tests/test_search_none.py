# ruff: noqa: E501, E702
"""A search that finds nothing says so once, for everything it looked in; and what waits for the operator is counted
from one reading, so the card in the middle and the Work tab beside it cannot disagree."""
from __future__ import annotations

import json
from typing import Any

import pytest
from src.missing import full_command, words_only

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401
from tests.test_one_search import _js, needs_node

NOTHING = {"threads": [], "decisions": [], "messages": []}


def test_only_an_install_without_search_by_meaning_says_so_and_names_the_command() -> None:
    assert words_only({"meaning_search": True}) is None and words_only({}) is None
    said = words_only({"meaning_search": False})
    assert said and "only the words" in said and f"`{full_command()}`" in said


@needs_node
def test_nothing_is_said_before_every_part_has_answered_and_a_part_that_failed_is_not_called_empty() -> None:
    def said(state: str, **more: Any) -> str:
        ask = json.dumps({"q": " zebra ", "hits": 0, "pending": False, "failed": False} | more)
        return str(_js(f"(Object.assign(s.TALKFIND, {{started: true, done: true, failed: false, ended: false}}, {state}), s.searchNone({ask}))"))

    whole = said("{}")
    assert whole == "Nothing recorded matches \u201czebra\u201d, in agents, work, decisions, messages or conversations."
    assert said("{}", hits=1) == said("{}", pending=True) == said("{done: false}") == said("{started: false}") == said("{}", q="z") == ""
    assert said("{}", failed=True) == "The records could not be searched just now."
    assert "conversations" not in said("{failed: true}") and "agents" in said("{failed: true}")


def _look(width: int, readiness: dict[str, Any], found: dict[str, Any], status: int = 200) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        def answer(body: Any, code: int = 200) -> Any:
            async def route(r: Any) -> None:
                await r.fulfill(status=code, content_type="application/json", body=json.dumps(body))
            return route
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await page.route("**/find?*", answer(found, status)); await page.route("**/search?*", answer([], status)); await page.route("**/readiness", answer(readiness))
            await page.evaluate("document.getElementById('omni-dropdown').style.display = 'flex'; runOmniSearch('zebra fence')")
            # the list itself is waited for: it is drawn a moment after the last answer, later on a busy machine
            await _until(page, """!OMNI_PENDING && TALKFIND.done && (t => !!document.querySelector('#omni-list .omni-none')
              || (t.includes('on the map') && t.includes('Nothing said in a conversation')))(document.getElementById('omni-list').textContent)""")
            # the second sentence comes from the readiness answer, which can be later than the list: it is waited for too
            if status == 200 and readiness.get("words_only") and not any(found.get(k) for k in ("threads", "decisions", "messages")):
                await _until(page, "document.querySelectorAll('#omni-list .omni-none p').length >= 2")
            out = await page.evaluate("""() => ({ none: [...document.querySelectorAll('#omni-list .omni-none p')].map(p => p.textContent), rows: [...document.querySelectorAll('#omni-list .omni-label')].map(p => p.textContent),
              code: [...document.querySelectorAll('.omni-none code')].map(c => c.textContent), wide: document.getElementById('omni-list').scrollWidth - document.getElementById('omni-list').clientWidth })""")
            out["errors"] = errors; await browser.close(); return out  # type: ignore[no-any-return]
    got = _run(go())
    assert not got["errors"], got["errors"]
    return got  # type: ignore[no-any-return]


@pytest.mark.parametrize("width", [1500, 390])
def test_a_search_without_a_hit_is_one_sentence_and_offers_no_map(chromium_available: bool, width: int) -> None:  # noqa: F811
    got = _look(width, {"steps": [], "words_only": "Search here finds only the words. Add it with `osiris setup --full`."}, NOTHING)
    assert got["none"] == ["Nothing recorded matches \u201czebra fence\u201d, in agents, work, decisions, messages or conversations.", "Search here finds only the words. Add it with osiris setup --full."]
    assert got["code"] == ["osiris setup --full"] and got["wide"] <= 0
    assert not [r for r in got["rows"] if "on the map" in r or "conversation matches" in r]


def test_a_full_install_says_only_the_sentence_and_a_hit_keeps_the_map(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1500, {"steps": [], "words_only": None}, NOTHING)
    assert len(got["none"]) == 1
    hit = _look(1500, {"steps": []}, NOTHING | {"threads": [{"id": "0a1b2c3d-0000-4000-8000-0000000000c1", "title": "Zebra fence", "state": "open", "project": "alpha"}]})
    assert hit["none"] == [] and "Zebra fence" in hit["rows"] and [r for r in hit["rows"] if "on the map" in r]
    # the conversations still say for themselves that they have nothing
    assert "Nothing said in a conversation matches." in hit["rows"]


def test_records_that_could_not_be_read_are_not_called_empty(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1500, {"steps": [], "words_only": "Only the words."}, {}, status=500)
    assert got["none"] == ["The records could not be searched just now."] and not [r for r in got["rows"] if "on the map" in r]


def test_after_an_answer_the_card_and_the_work_tab_count_the_same(chromium_available: bool) -> None:  # noqa: F811
    asks = [{"source": "thread", "id": "q1", "title": "Which colour?", "project": "alpha", "who": "Ada", "since": "2026-12-23T00:00:00Z", "acts": ["answer", "close"], "label": "Waiting on you"}]
    work = [{"id": "q1", "title": "Which colour?", "pile": "yours", "project": "alpha", "who": "Ada", "opened": "2026-12-23T00:00:00Z", "touched": "2026-12-23T00:00:00Z", "can": ["answer", "close"]}]
    slow = {"late": False}

    async def go() -> dict[str, Any]:
        import asyncio

        from playwright.async_api import async_playwright

        async def route(r: Any) -> None:
            url, method = r.request.url.replace("http://osiris.test", ""), r.request.method
            if method == "POST":
                asks.clear(); slow["late"] = True      # the work itself is read a while later, as on a busy console
                out: Any = {"ok": True, "done": ["q1"], "failed": []}
            elif url.startswith("/work?"):
                out = {"items": list(work)}
            elif url == "/needs":
                out = {"items": list(asks), "put_off": [], "needs_you": len(asks), "flags": {}}
                if slow["late"]:
                    await asyncio.sleep(0.3)
            elif url.startswith("/needs/item"):
                out = {"text": "The whole text."}
            else:
                await r.fallback(); return
            await r.fulfill(status=200, content_type="application/json", body=json.dumps(out))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [], "?open=global&v=details&f=work")
            await page.route("**/work**", route); await page.route("**/needs**", route)
            await page.evaluate("detLoad()"); await page.evaluate("ovLoad(true)")
            await page.wait_for_selector("#ov .ov-one"); await page.click("#ov .ov-one")      # what waits is one closed line; a press opens it
            await page.wait_for_selector("#ov .ov-msg"); await _until(page, "/^1 for you/.test((document.querySelector('[data-side-part=yours]') || {}).textContent)")
            both = "[document.getElementById('ov-flow').textContent.includes('Nothing waits for you'), (document.querySelector('[data-side-part=yours]') || {}).textContent || '', CREW.needs && CREW.needs.count]"
            res: dict[str, Any] = {"before": await page.evaluate(both)}
            await page.click("#ov .ov-msg .ov-t"); await page.wait_for_selector("#ov-pickline"); await page.fill("#ov-answer", "Green")
            # every moment from the answer on is looked at: never one saying nothing while the other counts one
            await page.evaluate("""() => { window.apart = []; window.seen = 0; const t = setInterval(() => { const none = document.getElementById('ov-flow').textContent.includes('Nothing waits for you'), one = /^[1-9]/.test((document.querySelector('[data-side-part=yours]') || {}).textContent || ''); window.seen++; if (none && one) window.apart.push(Date.now()); }, 10); setTimeout(() => clearInterval(t), 1500); }""")
            await page.press("#ov-answer", "Enter"); await _until(page, "document.getElementById('ov-flow').textContent.includes('Nothing waits for you')")
            await page.wait_for_timeout(900); res["after"] = await page.evaluate(both); res["apart"], res["seen"] = await page.evaluate("[window.apart.length, window.seen]")
            res["errors"] = errors; await browser.close(); return res
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["before"][0] is False and got["before"][1].startswith("1 for you") and got["before"][2] == 1
    assert got["after"][0] is True and not got["after"][1].startswith("1") and got["after"][2] == 0
    assert got["apart"] == 0 and got["seen"] > 20
