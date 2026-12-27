"""The place of somebody who reads further up in a long chat is found without walking every line,
and it is the same place that walking every line gives."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401
from tests.test_scroll_back import _item

LINES = 700
# every line from the top, as it was found before: slow, and the measure for the answer
_WALK = """() => { window.walked = box => {
  const r0 = box.getBoundingClientRect(), seen = [];
  for (const e of box.querySelectorAll('[data-item]')) {
    if (seen.length >= 12) break;
    const r = e.getBoundingClientRect(); if (r.top > r0.bottom) break;
    if (r.height && r.bottom > r0.top + 1 && !e.parentElement.closest('details:not([open])'))
      seen.push({ id: e.dataset.item, top: r.top - r0.top });
  }
  return seen; }; }"""
_COMPARE = """async () => {
  const box = document.getElementById('talk-body'), wrong = [];
  let places = 0, folds = 0, hid = 0;
  const frame = () => new Promise(d => requestAnimationFrame(() => requestAnimationFrame(d)));
  talkHold = () => {};                                    // nothing else moves the page meanwhile
  for (let k = 0; k <= 60; k++) {
    box.scrollTop = (box.scrollHeight - box.clientHeight) * k / 60;
    const all = box.querySelectorAll('details');
    // from the middle on some lines are hidden: they have no place at all
    if (k === 30) Array.from(box.children).forEach((c, i) => {
      if (i % 3 === 1) { c.style.display = 'none'; hid++; } });
    if (k % 5 === 3 && all[k]) { all[k].open = !all[k].open; folds++; }
    await frame();
    const was = walked(box), now = talkPlace(box) || []; places++;
    // the walk stops at a folded line below the view, so one more at the lower edge may follow
    if (!was.length || was.some((x, i) => JSON.stringify(x) !== JSON.stringify(now[i])))
      wrong.push([k, was, now]);
  }
  const lost = Array.from(box.querySelectorAll('[data-item]')).filter(e =>
    talkItem(box, e.dataset.item) !== e).length;
  Array.from(box.children).forEach(c => { c.style.display = ''; });
  return { places, folds, hid, wrong: wrong.slice(0, 2), lost,
           none: talkItem(box, 'no "such] line') || null }; }"""
_AT_ONCE = """async () => {
  const box = document.getElementById('talk-body'), out = { tried: 0, spilled: 0, wrong: [] };
  const frame = () => new Promise(d => requestAnimationFrame(() => requestAnimationFrame(d)));
  const folds = Array.from(box.querySelectorAll(':scope > details')).slice(2, 32);
  for (const fold of folds) for (const above of [40, 130]) {
    fold.open = false; box.scrollTop = box.scrollHeight; await frame();     // it is far out of view
    fold.open = true;                                     // and read before the page is laid out
    box.scrollTop += fold.getBoundingClientRect().bottom - box.getBoundingClientRect().top + above;
    const r0 = box.getBoundingClientRect(), now = talkPlace(box) || []; out.tried++;
    const inView = id => { let g = talkItem(box, id); while (g.parentElement !== box)
      g = g.parentElement; const r = g.getBoundingClientRect();
      return r.bottom > r0.top + 1 && r.top <= r0.bottom; };
    if (walked(box).some(x => !inView(x.id))) out.spilled++;
    if (!now.length || now.some(x => !inView(x.id))) out.wrong.push([above, now]);
    fold.open = false;
  }
  return out; }"""
_LOOKS = """() => { const box = document.getElementById('talk-body');
  box.scrollTop = box.scrollHeight / 2; let n = 0;
  const real = Element.prototype.getBoundingClientRect;
  Element.prototype.getBoundingClientRect = function() { n++; return real.call(this); };
  try { talkPlace(box); } finally { Element.prototype.getBoundingClientRect = real; } return n; }"""


def test_the_place_is_the_same_and_is_found_without_walking_every_line(
    chromium_available: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")
    items = [_item(i) | {"id": f"{10000 + i}.0"} for i in range(LINES)]

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def talk(r: Any, _req: Any = None) -> None:
            await r.fulfill(status=200, content_type="application/json", body=json.dumps({
                "id": "aaaa1111", "name": "Ada", "project": "alpha", "state": "done", "can": [],
                "url": "", "items": items, "older": None, "latest": str(10000 + LINES)}))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/sessions/*/conversation?*", talk)
            await page.evaluate("talkOpen('aaaa1111')")
            await _until(page, f"TALK.items.length >= {LINES} && !TALK.holding")
            await page.evaluate(_WALK)
            out = {"same": await page.evaluate(_COMPARE), "looks": await page.evaluate(_LOOKS),
                   "once": await page.evaluate(_AT_ONCE), "errors": errors}
            await browser.close()
            return out

    got = _run(go())
    assert got["errors"] == []
    same, once = got["same"], got["once"]
    assert same["places"] == 61 and same["folds"] > 5 and same["hid"] > 20
    assert same["wrong"] == [] and same["lost"] == 0 and same["none"] is None
    # a fold opened above the view a moment ago has not its height yet, and its lines hang out of
    # it into the view: none of them is the place somebody reads at
    assert once["spilled"] > 5 and once["wrong"] == [], once
    assert got["looks"] < 120, got["looks"]
