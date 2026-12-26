# ruff: noqa
"""Try the address of the details view in a real browser: back, forward and reload walk through what was open.

    uv run python scripts/preview_readonly.py 8863   # in one shell
    uv run python scripts/check_details_address.py http://localhost:8863 [PROJECT]"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE = sys.argv[1]
PROJECT = sys.argv[2] if len(sys.argv) > 2 else "osiris"
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch(); page = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page()
        errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(BASE + "/ui/index.html"); await page.wait_for_timeout(2500)
        await page.evaluate("async()=>{await switchSurface('conversations')}"); await page.wait_for_timeout(2500)
        st = lambda: page.evaluate("[location.search, TALK.project, TALK.job, DET.scope && DET.scope.kind, DET.filter, DET.sel, DET.shown]")
        await page.evaluate("talkOpenProject('*', false)"); await page.wait_for_timeout(4500); out["1_global"] = await st()
        await page.evaluate("p => talkOpenProject(p, false)", PROJECT); await page.wait_for_timeout(4500); out["2_project"] = await st()
        await page.click("[data-det-group=work]"); await page.wait_for_timeout(800); out["3_filter"] = await st()
        await page.evaluate("document.querySelector('.dr-open[data-det-open]').click()"); await page.wait_for_timeout(2000); out["4_row"] = await st()
        await page.go_back(); await page.wait_for_timeout(2500); out["5_back_row"] = await st()
        await page.go_back(); await page.wait_for_timeout(2500); out["6_back_filter"] = await st()
        await page.go_back(); await page.wait_for_timeout(4000); out["7_back_global"] = await st()
        await page.go_forward(); await page.wait_for_timeout(4000); out["8_forward_project"] = await st()
        await page.go_forward(); await page.wait_for_timeout(2500); out["8b_forward_filter"] = await st()
        url = page.url; await page.reload(); await page.wait_for_timeout(15000); out["9_reload"] = await st()
        out["url"] = url; out["errors"] = errs[:3]
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
