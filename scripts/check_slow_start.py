# ruff: noqa
"""Slow and failing starts in a real browser: details.js arriving late, the first reads failing, and a phone
with no agent picked.

    uv run python scripts/preview_readonly.py 8863   # in one shell
    uv run python scripts/check_slow_start.py http://localhost:8863"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE = sys.argv[1]
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        # 1. details.js arrives late and the address opens the page at once
        ctx = await b.new_context(viewport={"width": 390, "height": 844}); page = await ctx.new_page(); errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        async def slow(route): await asyncio.sleep(3); await route.continue_()
        await page.route("**/ui/details.js", slow)
        await page.goto(BASE + "/ui/index.html?files=1&open=global&v=details&f=needs"); await page.wait_for_timeout(1500)
        out["early_text"] = (await page.inner_text("#result"))[:80]
        await page.wait_for_timeout(9000)
        out["after"] = await page.evaluate("[ACTIVE_SURFACE, !!document.querySelector('.det'), document.querySelectorAll('.det-row').length, (document.getElementById('result').innerText||'').length > 40]")
        out["errors_1"] = errs[:3]; await ctx.close()
        # 2. the first reads fail, then work
        ctx = await b.new_context(viewport={"width": 1440, "height": 900}); page = await ctx.new_page(); errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
        count = {"n": 0}
        async def flaky(route):
            count["n"] += 1
            if count["n"] <= 4: await route.abort()
            else: await route.continue_()
        await page.route("**/needs", flaky)
        await page.goto(BASE + "/ui/index.html"); await page.wait_for_timeout(2500)
        await page.evaluate("async()=>{await switchSurface('conversations')}"); await page.wait_for_timeout(2000)
        await page.evaluate("talkOpenProject('*', false)"); await page.wait_for_timeout(1500)
        out["quiet_line"] = await page.evaluate("(document.querySelector('.det .home-quiet')||{}).innerText||''")
        await page.wait_for_timeout(9000)
        out["recovered_rows"] = await page.evaluate("document.querySelectorAll('.det-row').length")
        out["errors_2"] = errs[:3]; await ctx.close()
        # 3. a phone with no agent picked opens on the list
        ctx = await b.new_context(viewport={"width": 390, "height": 844}); page = await ctx.new_page()
        await page.goto(BASE + "/ui/index.html"); await page.wait_for_timeout(2500)
        await page.evaluate("sessionStorage.clear(); TALK.job=null; TALK.project=null"); await page.evaluate("async()=>{await switchSurface('home'); await switchSurface('conversations')}"); await page.wait_for_timeout(3500)
        out["phone_list"] = await page.evaluate("(()=>{const v=s=>{const e=document.querySelector(s);return !!e&&e.offsetParent!==null};return {list:v('.talk-list'),main:v('.talk-main')}})()")
        await ctx.close(); await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
