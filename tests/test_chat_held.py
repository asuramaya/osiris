"""A long chat that was read far back is held from a few screens above the reader: coming back draws
only that, stands where it was left, and what is further up is read again with nothing missing."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import conversation as conv

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401
from tests.test_scroll_back import LINES, _item
from tests.test_sent_midway import MID, WORK, _file, _queue, _said, _step

_HELD = Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "held.js"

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
    items = [_item(i) | {"id": f"{10000 + i}.0"} for i in range(LINES)]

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
    assert older + ".0" == first and 60 <= many < LINES * 2 / 3, got["drawn"]
    assert got["asked_more"] == many                 # enough is held that nothing older is read
    assert got["bar"] and got["bar_back"] == got["bar"]      # the line that names your last message
    was, now = dict(got["left"]), dict(got["back"])
    assert was.keys() & now.keys(), (was, now)
    assert all(abs(was[k] - now[k]) <= 2 for k in was.keys() & now.keys()), (was, now)
    assert got["whole"] == [i["id"] for i in items]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_wherever_a_chat_is_cut_the_record_gives_back_exactly_what_was_above(
    tmp_path: Path,
) -> None:
    both = _said("assistant", 30, [{"type": "text", "text": "first I look"},
                                   {"type": "tool_use", "id": "c9", "name": "Bash",
                                    "input": {"command": "ls"}}])
    record = _file(tmp_path, WORK, MID, both, _step(10, 32), _queue("enqueue", 40, "and red"),
                   [_said("assistant", 41, [{"type": "text", "text": f"so {n}"}])
                    for n in range(4)], _step(11, 50))
    items = conv.read_page(record, limit=200)["items"]
    script = (f"const h=require({json.dumps(str(_HELD))}), items={json.dumps(items)};"
              "process.stdout.write(JSON.stringify(items.map((_, n) => {"
              "const from = h.heldChatCut(items, n);"
              "return [from, h.heldChatOlder({ items, older: null }, from)]; })))")
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    cuts = json.loads(done.stdout)
    assert all(start <= n for n, (start, _) in enumerate(cuts))
    assert len({start for start, _ in cuts}) > 4                  # there are places to cut at
    for start, older in cuts:
        if start:
            before = conv.read_page(record, before=int(older), limit=200)["items"]
            assert [i["id"] for i in before] == [i["id"] for i in items[:start]], (start, older)


def test_a_chat_followed_for_hours_stays_short_and_what_is_typed_meanwhile_stays_whole(
    chromium_available: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    items = [_item(i) | {"id": f"{10000 + i}.0"} for i in range(1500)]
    words = "typed while the agent works " * 2

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def talk(r: Any) -> None:
            url, end = r.request.url, 60
            many = int(url.split("limit=")[1].split("&")[0])
            if "before=" in url:
                end = int(url.split("before=")[1].split("&")[0]) - 10000
            lo = max(0, end - many)
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "working",
                "can": ["send"], "url": "", "items": items[lo:end],
                "older": str(10000 + lo) if lo else None, "latest": "10060"}))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.evaluate("""() => { const real = liveStream;
              liveStream = (url, on, more) => /conversation.stream/.test(url(''))
                ? (window.ON = on, { close() {} }) : real(url, on, more); }""")
            await page.evaluate("talkOpen('aaaa1111', true)")
            await _until(page, f"TALK.items.length >= 60 && window.ON && {_STILL}")
            await page.click("#talk-text")
            await page.evaluate("""lines => { window.MOST = 0; window.TOPS = new Set(); let n = 0;
              window.FEED = setInterval(() => {
                for (let k = 0; k < 20 && n < lines.length; k++)
                  ON.item({ data: JSON.stringify(lines[n++]) });
                if (n >= lines.length) window.FED = true;
              }, 40);
              const see = () => { MOST = Math.max(MOST, document.querySelectorAll(
                  '#talk-body [data-item]').length);
                const box = document.getElementById('talk-text').getBoundingClientRect();
                TOPS.add(Math.round(box.bottom)); requestAnimationFrame(see); };
              requestAnimationFrame(see); }""", items[60:])
            for letter in words:
                await page.keyboard.press("Space" if letter == " " else letter)
                await page.wait_for_timeout(25)
            # it is cut at the next drawing, which a busy computer does late
            await _until(page, "window.FED && TALK.items.length < 400")
            await page.wait_for_timeout(300)
            out: dict[str, Any] = await page.evaluate("""() => {
              const b = document.getElementById('talk-body');
              return { typed: document.getElementById('talk-text').value, most: MOST,
                now: TALK.items.length, tops: Array.from(TOPS),
                end: b.scrollHeight - b.scrollTop - b.clientHeight }; }""")
            for _ in range(80):
                await page.evaluate("""() => { const b = document.getElementById('talk-body');
                  b.scrollTop = 0; b.dispatchEvent(new Event('scroll')); }""")
                await page.wait_for_timeout(40)
                if await page.evaluate(f"!TALK.older && {_STILL}"):
                    break
            out["whole"] = await page.evaluate("TALK.items.map(i => i.id)")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["typed"] == words
    assert got["now"] < 400 and got["most"] < 700, (got["now"], got["most"])
    assert len(got["tops"]) == 1 and got["end"] <= 1         # box and page stay where they are
    assert got["whole"] == [i["id"] for i in items]          # nothing is missing further up
