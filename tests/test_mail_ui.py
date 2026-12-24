# ruff: noqa: E501, E702
"""Mail inside Details (src/ui/static/mail.js): the three lists, find, reading an exchange, answering,
"Mark as done", a new message with its "To" picker, and the scope (everyone's mail, or one agent's).

Playwright with the real mail.js, home.js, conversation.js and osiris.css; every route the mail
reads or writes is answered by the test (page.route), so there is no backend and no database."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parent.parent / "src" / "ui" / "static"
_CSS = (_STATIC / "osiris.css").read_text()
_HARNESS = (
    "<!doctype html><html><head><base href=\"http://osiris.test/\"><style>" + _CSS +
    "</style></head><body><div id='host'></div></body></html>"
)

ROW_A = {"id": 1, "people": ["Alice"], "last_from": "Alice", "text": "Can I delete the old logs?",
         "project": "alpha", "at": "2026-12-23T12:00:00Z", "count": 2, "waiting": 1, "asks": True}
ROW_B = {"id": 2, "people": ["Bob"], "last_from": "Bob", "text": "Build finished", "project": "beta",
         "at": "2026-12-23T11:00:00Z", "count": 1, "waiting": 1, "asks": False}
PEOPLE = [{"id": "agent:alice", "name": "Alice", "project": "alpha"},
          {"id": "agent:bob", "name": "Bob", "project": "beta"}]


def _exchange(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "people": row["people"], "waiting": row["waiting"], "can": ["reply"],
            "older": None, "items": [{"id": 9, "from": row["people"][0], "to": "You", "you": False,
                                      "at": row["at"], "text": row["text"], "asks": row["asks"],
                                      "waiting": True}]}


async def _probe() -> bool:
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(headless=True)
        await b.close()
    return True


@pytest.fixture(scope="session")
def chromium_available() -> bool:
    try:
        return asyncio.run(_probe())
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"chromium is not available: {exc}")


async def _page(p: Any, calls: list[tuple[str, str, Any]]) -> Any:
    browser = await p.chromium.launch(headless=True)
    page = await browser.new_page()

    async def route(r: Any) -> None:
        req = r.request
        path = req.url.replace("http://osiris.test", "")
        body = json.loads(req.post_data) if req.post_data else None
        calls.append((req.method, path, body))
        if req.method == "POST":
            await r.fulfill(status=200, content_type="application/json",
                            body=json.dumps({"ok": True, "detail": "", "settled": 1}))
        elif path.startswith("/messages/people"):
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({"people": PEOPLE}))
        elif path.startswith("/messages/"):
            row = ROW_A if path.split("?")[0].endswith("/1") else ROW_B
            await r.fulfill(status=200, content_type="application/json", body=json.dumps(_exchange(row)))
        elif path.startswith("/messages"):
            items = [ROW_A, ROW_B] if "which=mine" in path else []
            if "q=logs" in path:
                items = [ROW_A]
            await r.fulfill(status=200, content_type="application/json",
                            body=json.dumps({"items": items, "older": None, "waiting": 2}))
        else:
            await r.fulfill(status=404, body="{}")

    await page.route("http://osiris.test/**", route)
    await page.set_content(_HARNESS)
    await page.add_script_tag(path=str(_STATIC / "vendor" / "marked.min.js"))
    await page.evaluate("window.ACTIVE_SURFACE = 'conversations'")
    for name in ("home.js", "conversation.js", "mail.js"):
        src = (_STATIC / name).read_text()
        # home.js opens the first page when it loads; the test has no console around it
        await page.add_script_tag(content=src.replace("if (firstSurface()", "if (false && firstSurface()"))
    return browser, page


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_three_lists_unread_badge_flags_and_reading(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}})")
            await page.wait_for_selector(".mail-row")
            out: dict[str, Any] = {
                "tabs": await page.eval_on_selector_all("[data-mail-list]", "els => els.map(e => e.textContent.trim())"),
                "badge": await page.inner_text("#mail-waiting"),
                "rows": await page.eval_on_selector_all(".mail-row", "els => els.map(e => e.innerText)"),
            }
            await page.click("[data-mail='1']")
            await page.wait_for_selector(".talk-turn")
            out["read"] = await page.inner_text("#mail-body")
            out["label"] = await page.inner_text("label[for=mail-text]")
            await browser.close()
            out["calls"] = calls
            return out

    got = _run(go())
    assert [t.split(" ")[0] for t in got["tabs"]][0:1] == ["For"]
    assert got["tabs"][0].startswith("For you") and got["tabs"][1] == "Between agents" and got["tabs"][2] == "Automatic"
    assert got["badge"] == "2"
    assert "Needs you" in got["rows"][0] and "New" in got["rows"][1]
    assert "Can I delete the old logs?" in got["read"]
    assert got["label"] == "Answer Alice"


def test_answer_done_and_the_other_lists(chromium_available: bool) -> None:
    async def go() -> list[tuple[str, str, Any]]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}})")
            await page.click("[data-mail='1']")
            await page.fill("#mail-text", "Yes, delete them.")
            await page.click(".mail-form button[type=submit]")
            await page.wait_for_selector("text=Sent.")
            await page.click("[data-mail-do=done]")
            await page.wait_for_selector("text=Marked as done.")
            await page.click("[data-mail-do=back]")
            await page.click("[data-mail-list=agents]")
            await page.wait_for_selector("text=Nothing here.")
            await browser.close()
        return calls

    calls = _run(go())
    posts = [(path, body) for method, path, body in calls if method == "POST"]
    assert ("/messages/send", {"exchange": 1, "text": "Yes, delete them."}) in posts
    assert ("/messages/done", {"exchanges": [1]}) in posts
    assert any("which=agents" in path for method, path, _ in calls if method == "GET")


def test_find_and_new_message_with_a_picker(chromium_available: bool) -> None:
    async def go() -> tuple[list[tuple[str, str, Any]], str, str]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}})")
            await page.fill("#mail-find", "logs")
            await page.wait_for_function("document.querySelectorAll('.mail-row').length === 1")
            await page.click("[data-mail-do=write]")
            await page.wait_for_selector("#mail-to option[value='agent:bob']", state="attached")
            empty_to = await page.eval_on_selector("#mail-to", "e => e.value")
            await page.fill("#mail-text", "Hello there")
            await page.click(".mail-form button[type=submit]")
            warned = await page.inner_text("#mail-box [role=alert]")
            await page.select_option("#mail-to", "agent:bob")
            await page.click(".mail-form button[type=submit]")
            await page.wait_for_selector("text=Sent.")
            await browser.close()
        return calls, empty_to, warned

    calls, empty_to, warned = _run(go())
    assert empty_to == "" and warned == "Pick who it is for."
    assert any("q=logs" in path for method, path, _ in calls if method == "GET")
    assert ("POST", "/messages/send", {"to": "agent:bob", "text": "Hello there"}) in calls


def test_under_one_agent_the_to_is_filled_in_and_only_its_mail_shows(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'agent', id: 'agent:bob', name: 'Bob'}})")
            await page.wait_for_selector(".mail-row")
            rows = await page.eval_on_selector_all(".mail-row", "els => els.map(e => e.innerText)")
            await page.click("[data-mail-do=write]")
            await page.wait_for_selector("#mail-to option[value='agent:bob']", state="attached")
            to = await page.eval_on_selector("#mail-to", "e => e.value")
            await browser.close()
            return {"rows": rows, "to": to}

    got = _run(go())
    assert len(got["rows"]) == 1 and "Build finished" in got["rows"][0]
    assert got["to"] == "agent:bob"


def test_a_half_written_message_survives_unmount_and_mount(chromium_available: bool) -> None:
    async def go() -> tuple[str, str, list[Any]]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        told: list[Any] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.expose_function("told", lambda v: told.append(v))
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}, onOpen: (id) => told(id)})")
            await page.click("[data-mail='2']")
            await page.fill("#mail-text", "half a thou")
            await page.evaluate("OsirisMail.unmount()")
            empty = await page.inner_html("#host")
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}, open: 2})")
            await page.wait_for_selector("#mail-text")
            kept = await page.eval_on_selector("#mail-text", "e => e.value")
            await browser.close()
        return empty, kept, told

    empty, kept, told = _run(go())
    assert empty == "" and kept == "half a thou" and told[0] == 2


def test_mount_is_safe_to_call_again_and_a_box_drawn_again_gets_its_place_back(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            mount = "OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}, open: %s})"
            await page.evaluate(mount % "'between'")
            await page.wait_for_selector(".mail-row, .home-quiet")
            which = await page.evaluate("OsirisMail.state.which")
            await page.evaluate(mount % "'for-you'")
            await page.wait_for_selector("[data-mail='1']")
            await page.click("[data-mail='1']"); await page.wait_for_selector("#mail-text")
            await page.fill("#mail-text", "not yet sent")
            node = await page.evaluate("document.querySelector('#mail-text').dataset.same = 'yes'; 1")
            reads = len([c for c in calls if c[1].startswith("/messages/1")])
            await page.evaluate(mount % "'for-you'")            # Details calls it again after a repaint: nothing is reset
            same_reads = len([c for c in calls if c[1].startswith("/messages/1")]) == reads
            kept = await page.eval_on_selector("#mail-text", "e => [e.value, e.dataset.same]")
            # Details draws its box again: a new node, the same words, the same exchange
            await page.evaluate("const h = document.getElementById('host'); h.id = 'old'; const n = document.createElement('div'); n.id = 'host'; document.body.appendChild(n); h.remove()")
            await page.evaluate(mount % "'for-you'")
            await page.wait_for_selector("#mail-text")
            again = await page.eval_on_selector("#mail-text", "e => e.value")
            title = await page.inner_text("#mail-head h2")
            rows = await page.evaluate("OsirisMail.groupRows([{key: 'm:1', at: '2026-12-23T12:00:00Z', raw: {waiting: 1}}, {key: 'm:2', at: '2026-12-23T13:00:00Z', raw: {waiting: 2}}, {key: 'm:3', at: '2026-12-23T14:00:00Z', raw: {waiting: 0}}])")
            await browser.close()
            return {"between": which, "node": node, "same_reads": same_reads, "kept": kept, "again": again, "title": title, "rows": rows}

    got = _run(go())
    assert got["between"] == "agents" and got["same_reads"] is True
    assert got["kept"] == ["not yet sent", "yes"]
    assert got["again"] == "not yet sent" and got["title"] == "Alice"
    assert [r["key"] for r in got["rows"]] == ["for-you", "between", "automatic"]
    # the word goes with the count, the other two rows carry no number at all
    assert got["rows"][0]["title"] == "For you, 2 new" and got["rows"][0]["at"] == "2026-12-23T14:00:00Z"
    assert [r["n"] for r in got["rows"]] == [None, None, None] and got["rows"][1]["title"] == "Between agents"


def test_a_read_that_gets_no_answer_keeps_the_last_good_list_and_says_nothing(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page = await _page(p, calls)
            await page.evaluate("OsirisMail.mount(document.getElementById('host'), {scope: {kind: 'global'}})")
            await page.wait_for_selector(".mail-row")
            await page.route("http://osiris.test/messages?**", lambda r: r.abort())   # the network changed under it
            await page.evaluate("MAIL.quiet = false; mailLoad()"); await page.wait_for_timeout(600)
            out = await page.evaluate("[document.querySelectorAll('.mail-row').length, document.getElementById('mail-list').textContent.includes('Could not read')]")
            await browser.close()
            return {"out": out}

    assert _run(go())["out"] == [2, False]
