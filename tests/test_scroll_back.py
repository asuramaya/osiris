"""Scrolling up in a long conversation, watched on every drawn frame: no line jumps when earlier
messages come in above it, and the page before is already there when the top comes near."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401

LINES = 900
_WATCH = """() => {
  const box = document.getElementById('talk-body'); window.F = []; window.RUN = true;
  const see = () => { if (!RUN) return;
    const b = box.getBoundingClientRect(), at = {}; let cover = b.top, gap = 0, load = false;
    for (const e of box.children) { const r = e.getBoundingClientRect();
      if (r.bottom <= b.top) continue; if (r.top >= b.bottom) break;
      gap = Math.max(gap, r.top - cover); cover = Math.max(cover, r.bottom);
      load = load || (e.classList.contains('talk-older') && e.textContent.includes('Loading')); }
    for (const e of box.querySelectorAll('[data-item]')) { const r = e.getBoundingClientRect();
      if (r.top >= b.bottom) break;
      if (r.bottom > b.top && r.height && !e.parentElement.closest('details:not([open])'))
        at[e.dataset.item] = Math.round(r.top); }
    F.push({ t: performance.now(), gap: Math.max(gap, b.bottom - cover), load, at });
    requestAnimationFrame(see); };
  requestAnimationFrame(see); }"""


def _item(i: int) -> dict[str, Any]:
    """The mix of a working agent's chat: four of five lines are steps, which fold into one row."""
    it: dict[str, Any] = {"id": str(10000 + i), "at": f"2026-12-0{1 + i // 200}T10:00:00Z",
                          "tool": None, "text": "Words of a made-up talk. " * (3 + i % 17)}
    if i % 150 == 0:
        return it | {"who": "you", "kind": "operator"}
    if i % 11 in (3, 8):
        return it | {"who": "agent", "kind": "note" if i % 2 else "answer"}
    return it | {"who": "tool", "kind": "step", "text": "", "tool": {
        "name": "Command", "raw": "Bash", "summary": f"look {i}", "detail": "ls", "ok": True,
        "view": {"kind": "command", "command": "ls", "output": "a"}, "files": []}}


def test_nothing_jumps_and_the_page_before_is_there_when_the_top_comes_near(
    chromium_available: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    items = [_item(i) for i in range(LINES)]
    asked: list[tuple[int, int]] = []

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def talk(r: Any) -> None:
            url, end = r.request.url, LINES
            many = int(url.split("limit=")[1].split("&")[0])
            if "before=" in url:
                end = int(url.split("before=")[1].split("&")[0]) - 10000
                await asyncio.sleep(0.25)
            asked.append((end, many))
            lo = max(0, end - many)
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "done", "can": [],
                "url": "", "items": items[lo:end], "older": str(10000 + lo) if lo else None,
                "latest": str(10000 + LINES)}))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.evaluate("talkOpen('aaaa1111')")
            await _until(page, "TALK.items.length >= 60 && !TALK.holding && !TALK.reading")
            await page.wait_for_timeout(700)
            out: dict[str, Any] = {"opened": list(asked), "errors": errors}
            await page.hover("#talk-body")
            await page.evaluate(_WATCH)
            for _ in range(90):
                await page.mouse.wheel(0, -400)
                await page.wait_for_timeout(50)
                if await page.evaluate(
                        "!TALK.older && document.getElementById('talk-body').scrollTop < 2"):
                    break
            await page.wait_for_timeout(500)
            out["frames"] = await page.evaluate("(RUN = false, F)")
            out["there"] = await page.evaluate("TALK.items.map(i => i.id)")
            out["began"] = await page.evaluate(
                "document.getElementById('talk-body').textContent.includes('This is where it')")
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    # opening at the end reads no page ahead of need, and no page is ever asked for twice
    assert all(many == 60 for _, many in got["opened"]), got["opened"]
    assert len(asked) == len(set(asked)), asked
    assert got["began"] and got["there"] == [i["id"] for i in items]
    frames = got["frames"]
    for a, c in zip(frames, frames[1:], strict=False):
        both = [c["at"][k] - a["at"][k] for k in a["at"] if k in c["at"]]
        assert not both or min(both) >= -2, (min(both), a["at"], c["at"])     # only ever downwards
    assert max(f["gap"] for f in frames) < 60
    waited = sum(c["t"] - a["t"] for a, c in zip(frames, frames[1:], strict=False) if c["load"])
    whole = frames[-1]["t"] - frames[0]["t"]
    assert waited < whole / 3, (waited, whole)
