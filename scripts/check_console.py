#!/usr/bin/env python3
# ruff: noqa: E501, ASYNC220
r"""One read-only run over the whole console, in a real browser, in under a minute.

    uv run python scripts/check_console.py                    # starts its own read-only preview
    uv run python scripts/check_console.py --url http://127.0.0.1:8864   # or one that is already up
    uv run python scripts/check_console.py --shots OUTDIR     # also a picture of every step

It opens the real pages: the agents list, a chat, Details (Global, each group), the Map, Backups and
Settings (each section), at 1440 wide in the dark, 1000 wide in the light, and 390 wide in both. It
presses nothing that changes anything (it only opens pages, filters and menus; the preview is
read-only as well, see scripts/preview_readonly.py). It FAILS on:

  page error      an uncaught error in the page
  failed request  an answer of 400 or more, or a request that did not finish (not one the page cancelled)
  sideways        the page scrolls sideways
  loading         the word Loading still standing after 5 s
  cut text        text cut off inside a button or a link (it does not fit its box)
  contrast        text under 4.5 to 1 against its background (3 to 1 for large text)

Exit 0 when nothing failed, 1 otherwise; every failure names the width, the step and the thing. When it
starts its own preview it stops only that process, by its id."""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from playwright.async_api import Page, async_playwright

ROOT = Path(__file__).resolve().parents[1]
VERBOSE = bool(os.environ.get("CHECK_CONSOLE_VERBOSE"))
VIEWS = [(1440, 900, "dark"), (1000, 800, "light"), (390, 844, "dark"), (390, 844, "light")]

# in the page: what is wrong with what is on screen now
PROBE = r"""(() => {
  const top = document.querySelector('#overlay:not([hidden])') || document.body;
  const out = {cut: [], contrast: [], loading: false};
  const vis = (el) => { const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    for (let e = el; e; e = e.parentElement) { const s = getComputedStyle(e); if (s.display === 'none' || s.visibility === 'hidden' || e.hidden) return false; }
    return true; };
  const sel = (el) => { let s = el.tagName.toLowerCase(); if (el.id) s += '#' + el.id; else if (el.className && typeof el.className === 'string') s += '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.'); return s; };
  // cut text: a button or link whose text does not fit its box
  top.querySelectorAll('button, a, [role=button], summary').forEach((el) => {
    if (!vis(el) || el.disabled) return;
    if (el.scrollWidth > el.clientWidth + 1 && el.textContent.trim()) {
      const s = getComputedStyle(el); if (s.overflowX !== 'visible' || s.textOverflow === 'ellipsis')
        out.cut.push(sel(el) + ': ' + el.textContent.trim().slice(0, 40));
    }
  });
  // contrast
  const parse = (c) => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; };
  const over = (top, bot) => { const a = top[3] + bot[3] * (1 - top[3]); return a === 0 ? [0, 0, 0, 0] : [0, 1, 2].map((i) => (top[i] * top[3] + bot[i] * bot[3] * (1 - top[3])) / a).concat([a]); };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const seen = new Set();
  const walker = document.createTreeWalker(top, NodeFilter.SHOW_TEXT);
  for (let n; (n = walker.nextNode());) {
    if (!n.nodeValue.trim()) continue;
    const el = n.parentElement; if (!el || !vis(el) || el.closest('svg, script, style, canvas, [disabled], [aria-disabled=true], .home-quiet-ok')) continue;
    const s = getComputedStyle(el); if (s.backgroundImage !== 'none' && !/^rgba?\(0, 0, 0, 0\)/.test(s.backgroundColor)) continue;
    let fg = parse(s.color); if (!fg) continue;
    let op = 1, bg = [0, 0, 0, 0], skip = false;
    for (let e = el; e; e = e.parentElement) {
      const cs = getComputedStyle(e); op *= Number(cs.opacity);
      if (cs.backgroundImage !== 'none') { skip = true; break; }
      const b = parse(cs.backgroundColor); if (b && b[3] > 0) { bg = over(bg, b).length ? over(bg, b) : bg; if (b[3] >= 1) break; }
    }
    if (skip || op < 0.2) continue;      // not painted at all (a control that shows on hover)
    const page = parse(getComputedStyle(document.body).backgroundColor) || [255, 255, 255, 1];
    bg = over(bg, page[3] > 0 ? page : [255, 255, 255, 1]);
    fg = over([fg[0], fg[1], fg[2], fg[3] * op], bg);
    const L1 = lum(fg), L2 = lum(bg), ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const px = parseFloat(s.fontSize), bold = Number(s.fontWeight) >= 700, large = px >= 24 || (px >= 18.66 && bold);
    if (ratio < (large ? 3 : 4.5)) {
      const key = sel(el) + '|' + s.color + '|' + bg.map(Math.round).join(',');
      if (!seen.has(key)) { seen.add(key); out.contrast.push(sel(el) + ' ' + ratio.toFixed(2) + ' "' + n.nodeValue.trim().slice(0, 30) + '"'); }
    }
  }
  // Loading
  top.querySelectorAll('*').forEach((el) => {
    if (el.children.length === 0 && /^\s*Loading/i.test(el.textContent) && vis(el)) out.loading = el.textContent.trim().slice(0, 40);
  });
  out.sideways = document.documentElement.scrollWidth > innerWidth + 1;
  return out;
})()"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def settle(page: Page, ms: int = 1800) -> None:
    """Until the page has been quiet (no request in flight) for 400 ms, or `ms` passed."""
    end = time.monotonic() + ms / 1000
    last = time.monotonic()
    while time.monotonic() < end:
        if page._pending == 0 and time.monotonic() - last > 0.4:  # type: ignore[attr-defined]
            return
        if page._pending:  # type: ignore[attr-defined]
            last = time.monotonic()
        await asyncio.sleep(0.05)


async def check_view(browser, base: str, view: tuple[int, int, str], shots: Path | None) -> list[str]:  # type: ignore[no-untyped-def]
    w, h, scheme = view
    tag = f"{w} {scheme}"
    fails: list[str] = []
    ctx = await browser.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
    page = await ctx.new_page()
    page.set_default_timeout(15000)
    page._pending = 0  # type: ignore[attr-defined]
    step = {"name": "start"}

    told: set[str] = set()

    def fail(kind: str, what: str) -> None:
        if f"{kind}|{what}" in told:      # the same thing on the next step is the same problem
            return
        told.add(f"{kind}|{what}")
        fails.append(f"FAIL {tag:10s} {step['name']:28s} {kind}: {what}")

    page.on("pageerror", lambda e: fail("page error", str(e)[:140]))

    def started(r) -> None:  # type: ignore[no-untyped-def]
        if r.resource_type != "eventsource" and "/stream" not in r.url:
            page._pending += 1  # type: ignore[attr-defined]

    def done(r) -> None:  # type: ignore[no-untyped-def]
        page._pending = max(0, page._pending - 1)  # type: ignore[attr-defined]

    async def finished(r) -> None:  # type: ignore[no-untyped-def]
        done(r)
        resp = await r.response()
        if resp is not None and resp.status >= 400:
            fail("failed request", f"{resp.status} {r.method} {r.url.split('/', 3)[3][:70]}")

    def failed(r) -> None:  # type: ignore[no-untyped-def]
        done(r)
        text = (r.failure or "")
        if "ERR_ABORTED" not in text:    # what the page cancelled itself is not a failure
            fail("failed request", f"{text} {r.url.split('/', 3)[3][:70]}")

    page.on("request", started)
    page.on("requestfinished", lambda r: asyncio.ensure_future(finished(r)))
    page.on("requestfailed", failed)
    phone = w <= 820

    async def look(name: str) -> None:
        step["name"] = name
        t0 = time.monotonic()
        await settle(page)
        probe = await page.evaluate(PROBE)
        if probe["loading"]:
            await asyncio.sleep(5)      # still there after 5 s is a failure
            again = await page.evaluate(PROBE)
            if again["loading"]:
                fail("loading", str(again["loading"]))
            probe = again
        if probe["sideways"]:
            fail("sideways", "the page scrolls sideways")
        for c in probe["cut"][:6]:
            fail("cut text", c)
        for c in probe["contrast"][:6]:
            fail("contrast", c)
        if shots:
            await page.screenshot(path=str(shots / f"{w}-{scheme}-{name.replace(' ', '_').replace(':', '')}.png"))
        if VERBOSE:
            print(f"  {tag:10s} {name:28s} {time.monotonic() - t0:4.1f} s", flush=True)

    async def show_list() -> None:
        if phone and await page.locator("[data-talk=list]:visible").count():
            await page.click("[data-talk=list]")
            await asyncio.sleep(0.4)

    try:
        step["name"] = "open"
        await page.goto(base + "/ui/?open=global&v=list")
        await page.wait_for_selector(".crew-row, .crew-skel", state="attached")
        await look("agents list")
        # a chat: the first agent in the list
        await show_list()
        row = page.locator(".crew-row:visible").first
        if await row.count():
            await row.click()
            await asyncio.sleep(0.4)
            await look("chat")
        # Details of Global, each group
        await page.goto(base + "/ui/?open=global&v=details")
        await page.wait_for_selector("#det-host", state="attached")
        if phone and await page.locator("[data-det-tab=details]:visible").count():
            await page.click("[data-det-tab=details]")
        await look("details: Global")
        n = await page.locator("#det-host .dg-name:visible").count()
        for i in range(n):
            f = page.locator("#det-host .dg-name:visible").nth(i)
            name = (await f.inner_text()).strip().split("\n")[0][:16]
            await f.click()
            await look(f"details: {name}")
            back = page.locator("#det-host .dg-back:visible")
            if await back.count():
                await back.first.click()
        # the Map
        await page.evaluate("switchSurface('browse')")
        await look("map")
        # Backups, then Settings with each of its sections
        await page.evaluate("switchSurface('backups')")
        await look("backups")
        await page.evaluate("switchSurface('settings')")
        await page.wait_for_selector("#set-menu", state="attached")
        await look("settings")
        items = await page.locator("#set-menu button:visible").count()
        for i in range(items):
            b = page.locator("#set-menu button:visible").nth(i)
            name = (await b.inner_text()).strip().split("\n")[0][:16]
            await b.click()
            await look(f"settings: {name}")
    except Exception as e:  # noqa: BLE001 - the run goes on; this width says how far it got
        fail("stuck", f"{type(e).__name__}: {str(e)[:120]}")
    await ctx.close()
    return fails


async def main(args: argparse.Namespace) -> int:
    proc = None
    base = args.url
    if not base:
        port = free_port()
        env = dict(os.environ)
        proc = subprocess.Popen(["uv", "run", "python", "scripts/preview_readonly.py", str(port)], cwd=ROOT, env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        base = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    break
            except OSError:
                await asyncio.sleep(0.5)
    started = time.monotonic()
    shots = Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            views = [v for v in VIEWS if not args.width or v[0] == args.width]
            results = await asyncio.gather(*(check_view(browser, base, v, shots) for v in views))
            await browser.close()
    finally:
        if proc is not None:     # only what this run started, by its own process id
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    fails = [f for r in results for f in r]
    for f in dict.fromkeys(fails):
        print(f)
    took = time.monotonic() - started
    print(f"{'FAILED' if fails else 'OK'}: {len(set(fails))} problem(s) at {len(VIEWS)} widths in {took:.0f} s")
    return 1 if fails else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="one read-only run over the whole console")
    ap.add_argument("--url", help="a console already running (read-only preview), else one is started")
    ap.add_argument("--shots", help="a folder for a picture of every step")
    ap.add_argument("--width", type=int, help="only this width (1440, 1000 or 390)")
    sys.exit(asyncio.run(main(ap.parse_args())))
