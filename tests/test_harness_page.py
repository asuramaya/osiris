# ruff: noqa: E501
"""The mode menu, the task list and the recap on the page: drawn only from what the program told, changed only by a click."""
from __future__ import annotations

from typing import Any

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

SHOW = """async (phone) => {
  const wait = (ms) => new Promise(r => setTimeout(r, ms)), posts = [], real = window.fetch;
  const until = async (f) => { for (let i = 0; i < 400; i++) { try { const v = f(); if (v) return v; } catch (e) { /* not there yet */ } await wait(50); } return null; };   // a state, not a time: a busy machine draws it late
  const choices = [['manual', 'Ask first'], ['edits', 'Edit freely'], ['plan', 'Plan only'], ['auto', 'Automatic']].map(([id, name]) => ({id, name, says: 'What ' + name + ' means.'}));
  let told = {harness: 'X', mode: {now: 'auto', name: 'Automatic', can_change: true, can_wait: false, why: null, choices},
              tasks: [{id: '1', name: 'Read <it>', state: 'done'}, {id: '2', name: 'Write it', state: 'doing'}], recap: {text: 'We are <b>half</b> way.', at: '2030-01-01T00:00:00Z'}};
  window.fetch = async (u, o) => { const p = String(u);
    if (p.endsWith('/harness')) return new Response(JSON.stringify(told), {status: 200, headers: {'content-type': 'application/json'}});
    if (p.startsWith('/agents/mode')) { const b = JSON.parse(o.body); posts.push([p, b]);
      if (p.endsWith('take-back')) { told = {...told, mode: {...told.mode, waiting: undefined}}; return new Response(JSON.stringify({ok: true, detail: 'Taken back.'}), {status: 200}); }
      if (b.later) { told = {...told, mode: {...told.mode, waiting: {mode: b.mode, name: 'Plan only'}}}; return new Response(JSON.stringify({ok: true, detail: 'Waits.'}), {status: 200}); }
      told = {...told, mode: {...told.mode, now: b.mode, name: 'Ask first'}}; return new Response(JSON.stringify({ok: true, detail: 'Ada is now in Ask first.'}), {status: 200}); }
    return real(u, o); };
  HARN.key = null; harnessTick(); await until(() => document.getElementById('talk-body').innerText.includes('1 of 2 done'));
  const see = (s) => [...document.querySelectorAll(s)].find(e => e.offsetParent), out = {posts};
  out.tail = document.getElementById('talk-body').innerText; out.status = (() => { const d = document.createElement('div'); d.innerHTML = harnessStatusHtml(TALK.job, ''); return d.textContent; })(); out.strip = document.getElementById('talk-strip').innerText; out.side = (document.querySelector('.sd-status') || {innerText: ''}).innerText; out.raw = !!document.querySelector('.hd-status em b, .talk-tasks it');
  if (phone) { document.querySelector('.det-more').open = true; await wait(50); }
  (await until(() => see('.mode-btn'))).click(); await until(() => see('.mode-menu'));
  out.rows = [...document.querySelectorAll('.mode-menu')].find(e => e.offsetParent).querySelectorAll('[role=menuitemradio]').length;
  out.on = see('.mode-menu [aria-checked=true]').innerText; out.off = see('.mode-menu [aria-checked=true]').disabled;
  const r = see('.mode-menu').getBoundingClientRect(); out.inside = r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
  out.none = posts.length;                                     // opening the menu changes nothing
  (await until(() => see('.mode-menu [data-id=manual]'))).click(); await until(() => document.querySelector('.mode-now').textContent === 'Ask first' && !see('.mode-menu')); out.after = document.querySelector('.mode-now').textContent; out.closed = !see('.mode-menu');
  told = {...told, mode: {...told.mode, can_change: false, can_wait: true}}; await harnessRead(TALK.job);
  if (phone) document.querySelector('.det-more').open = true;
  (await until(() => see('.mode-btn'))).click(); (await until(() => see('.mode-menu [data-id=plan]'))).click(); await until(() => document.querySelector('.mode-next'));
  out.next = document.querySelector('.mode-next').textContent;
  const kept = told; told = {...told, mode: {...told.mode, waiting: undefined, now: 'plan', name: 'Plan only'}}; await until(() => !document.querySelector('.mode-next'));
  out.soon = !document.querySelector('.mode-next') && document.querySelector('.mode-now').textContent === 'Plan only';   // seen by itself within seconds
  told = kept; await harnessRead(TALK.job);
  if (phone) document.querySelector('.det-more').open = true;
  (await until(() => see('.mode-btn'))).click(); (await until(() => see('[data-mode=back]'))).click(); await until(() => !document.querySelector('.mode-next')); out.back = !document.querySelector('.mode-next');
  told = {harness: 'X'}; await harnessRead(TALK.job); out.gone = !document.querySelector('.mode-btn') && !document.querySelector('.talk-tasks');
  return out;
}"""


def _look(width: int) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload()
            await page.wait_for_selector(".crew-nm, .talk-pick-name", state="attached", timeout=20000)
            await page.locator(".crew-nm, .talk-pick-name").filter(has_text="Ada").first.click()
            await page.wait_for_selector("#talk-head", state="attached", timeout=20000)
            out: dict[str, Any] = await page.evaluate(SHOW, width < 500)
            await browser.close()
            return out | {"errors": errors}
    return _run(go())


def test_the_mode_changes_on_a_click_now_or_when_the_turn_ends_and_tasks_and_recap_are_shown(chromium_available: bool) -> None:  # noqa: F811
    for width in (1280, 390):
        got = _look(width)
        assert not got["errors"], got["errors"]
        assert "Status" not in got["strip"] and "Status" in got["status"] and "We are <b>half</b> way." in got["status"] and "half" not in got["tail"] and not got["raw"]
        assert "1 of 2 done" in got["tail"] and "now: Write it" in got["tail"]
        assert got["rows"] == 4 and "Automatic" in got["on"] and got["off"] and got["inside"] and got["none"] == 0, (width, got)
        assert got["after"] == "Ask first" and got["closed"] and "Plan only" in got["next"] and got["soon"] and got["back"] and got["gone"]
        assert [(p, b.get("mode"), b.get("later")) for p, b in got["posts"]] == [
            ("/agents/mode", "manual", False), ("/agents/mode", "plan", True), ("/agents/mode/take-back", None, None)]


def test_a_read_asked_for_while_one_is_on_its_way_is_done_right_after_it(chromium_available: bool) -> None:  # noqa: F811
    """After a change the page reads the mode again; an answer already on its way is older than the change."""
    async def go() -> list[Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1280, [])
            got: list[Any] = await page.evaluate("""async () => {
              const real = netJson; let n = 0, now = 'old';
              netJson = async (u) => { if (u.endsWith('/yy/harness')) return {}; if (!u.endsWith('/zz/harness')) return real(u); n++; const say = now; await new Promise(r => setTimeout(r, 60)); return {mode: {now: say}}; };
              const first = harnessRead('zz'); now = 'new'; const second = harnessRead('zz'), other = harnessRead('yy'); await Promise.all([first, second, other]);
              const out = [n, HARN.by.zz.mode.now, 'zz' in HARN.runs]; netJson = real; return out; }""")
            await browser.close()
            return got
    assert _run(go()) == [2, "new", False]
