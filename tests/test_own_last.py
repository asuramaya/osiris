"""The person's own last message, further back than what is loaded: the console names it alone, and
the page neither reads nor draws what stands between until somebody goes there."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.orchestrator import conversation as conv
from src.orchestrator import own_last

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401
from tests.test_sent_midway import _file, _queue, _said, _step, _taken


def _steps(a: int, b: int) -> list[str]:
    return [line for n in range(a, b) for line in _step(n, 100 + 2 * n)]


def _by_pages(f: Path, before: int) -> dict[str, Any] | None:
    """The same message as the pages show it, read back one by one."""
    at: int | None = before
    while at:
        page = conv.read_page(f, before=at, limit=20)
        if own := [i for i in page["items"] if i["who"] == "you"]:
            return own[-1]
        at = int(page["older"]) if page["older"] else None
    return None


def test_it_is_the_one_the_pages_would_show(tmp_path: Path) -> None:
    """An ordinary one, one sent while the agent worked, and one with a tool's name in its words;
    a notice of the system and a tool's answer are nobody's own."""
    asked = _said("user", 1, 'what does "tool_result" mean?', origin={"kind": "human"})
    midway = [_queue("enqueue", 90, "and the lamp"), *_steps(0, 3),
              _queue("remove", 110, "and the lamp", reason="absorbed_mid_turn"),
              _taken(90, "and the lamp")]
    notice = _said("user", 95, "<task-notification>done</task-notification>",
                   origin={"kind": "task-notification"})
    for lines in ([asked, notice, *_steps(0, 90)], [asked, *midway, *_steps(3, 90)]):
        f = _file(tmp_path, *lines)
        older = int(conv.read_page(f)["older"])
        got, seen = own_last.newest_own(f, older), _by_pages(f, older)
        assert got and seen and (got["id"], got["text"]) == (seen["id"], seen["text"])
    assert got["text"] == "and the lamp"


def test_none_where_there_is_none_or_it_is_too_far(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    f = _file(tmp_path, *_steps(0, 90))
    assert own_last.newest_own(f, f.stat().st_size) is None
    f = _file(tmp_path, _said("user", 1, "the lamp"), *_steps(0, 90))
    assert (own_last.newest_own(f, f.stat().st_size) or {})["text"] == "the lamp"
    monkeypatch.setattr(own_last, "REACH", 2000)
    assert own_last.newest_own(f, f.stat().st_size) is None


async def test_the_console_answers_only_this_machine_and_only_a_real_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app

    f = _file(tmp_path, _said("user", 1, "the lamp"), *_steps(0, 90))
    monkeypatch.setattr(conv, "find_job", lambda job: {"sessionId": job})
    monkeypatch.setattr(conv, "find_transcript", lambda state: f)
    app = create_app()

    async def ask(before: str, host: str = "127.0.0.1") -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.get("/sessions/job1/own", params={"before": before})

    got = await ask(str(f.stat().st_size))
    assert got.status_code == 200 and got.json()["own"]["text"] == "the lamp"
    assert (await ask("0")).json() == {"own": None}
    assert (await ask("x")).status_code == 400
    assert (await ask("9", host="192.0.2.7")).status_code == 403


LINES = 900


def _item(i: int) -> dict[str, Any]:
    it: dict[str, Any] = {"id": f"{10000 + i}.0", "at": "2026-12-01T10:00:00Z", "tool": None,
                          "text": f"Words of a made-up talk, {i}. " * 6}
    return it | ({"who": "you", "kind": "operator"} if i == 100 else
                 {"who": "agent", "kind": "note"})


@pytest.mark.parametrize("width", [1500, 390])
def test_opening_reads_one_page_and_a_press_goes_there_in_the_largest_ones(
    chromium_available: bool, width: int,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    asked: list[str] = []

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def talk(r: Any) -> None:
            url = r.request.url
            asked.append(url.split("?")[1])
            end = int(url.split("before=")[1]) - 10000 if "before=" in url else LINES
            lo = max(0, end - int(url.split("limit=")[1].split("&")[0]))
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "done", "can": [],
                "url": "", "items": [_item(i) for i in range(lo, end)],
                "older": str(10000 + lo) if lo else None, "latest": str(10000 + LINES)}))

        async def own(r: Any) -> None:
            asked.append("own")
            await r.fulfill(status=200, content_type="application/json",
                            body=json.dumps({"own": _item(100)}))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.route("**/sessions/*/own?*", own)
            await page.evaluate("talkOpen('aaaa1111')")
            await _until(page, "!document.getElementById('own-bar').hidden && !TALK.holding")
            await page.wait_for_timeout(500)
            out: dict[str, Any] = {"opened": list(asked), "errors": errors}
            out["bar"] = await page.inner_text("#own-bar .own-words")
            asked.clear()
            await page.evaluate("""() => { window.DRAWN = 0; const was = talkPaint;
              talkPaint = older => { if (older) DRAWN++; return was(older); }; }""")
            await page.click("#own-bar")
            out["going"] = await page.inner_text("#own-bar .own-when")
            await _until(page, "TALK.items.some(i => i.id === '10100.0') && !TALK.holding")
            out |= await page.evaluate("""() => {
              const b = document.getElementById('talk-body').getBoundingClientRect(),
                    r = document.querySelector('[data-item="10100.0"]').getBoundingClientRect();
              return { sight: r.top >= b.top && r.top < b.bottom, drawn: DRAWN,
                       ids: TALK.items.map(i => parseInt(i.id)) }; }""")
            out["way"] = list(asked)
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["opened"] == ["limit=60", "own"]
    assert got["bar"].startswith("Words of a made-up talk, 100.")
    assert got["going"] == "Reading back…"
    assert got["sight"] and got["drawn"] == 1
    far = [w for w in got["way"] if "limit=200" in w]
    assert len(far) == 4 and got["ids"] == sorted(set(got["ids"])) and got["ids"][-1] == 10899


def test_nothing_older_is_asked_for_before_the_first_page_is_drawn(
    chromium_available: bool,  # noqa: F811
) -> None:
    """How far somebody had read is answered late, and the window changes its size meanwhile."""
    if not chromium_available:
        pytest.skip("no browser")
    asked: list[str] = []

    async def go() -> dict[str, Any]:
        import asyncio

        from playwright.async_api import async_playwright
        answered = asyncio.Event()

        async def talk(r: Any) -> None:
            asked.append(r.request.url.split("?")[1])
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "done", "can": [],
                "url": "", "items": [_item(i) for i in range(LINES - 60, LINES)],
                "older": str(10000 + LINES - 60), "latest": str(10000 + LINES)}))

        async def looked(r: Any) -> None:
            await answered.wait()
            await r.fulfill(status=200, content_type="application/json", body='{"at": null}')

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.route("**/sessions/*/looked", looked)
            await page.evaluate("void talkOpen('aaaa1111')")
            await _until(page, "TALK.about && TALK.about.latest")
            await page.evaluate("talkHold(null)")
            await _until(page, "!TALK.holding")
            await page.wait_for_timeout(300)   # nothing happens here: a fixed wait is right
            early = list(asked)
            answered.set()
            await _until(page, "document.querySelectorAll('[data-item]').length && !TALK.holding")
            await page.wait_for_timeout(300)
            await browser.close()
            return {"early": early, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["early"] == asked == ["limit=60"]
