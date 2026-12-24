# ruff: noqa
"""Try the phone order of the details view in a real browser: back goes details, chat, list.

    uv run python scripts/check_details_phone.py http://localhost:8863   (a read-only preview)"""
import sys, json, asyncio
from playwright.async_api import async_playwright
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch(); page = await (await b.new_context(viewport={"width": 390, "height": 844})).new_page()
        errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(sys.argv[1] + "/ui/index.html"); await page.wait_for_timeout(2500)
        await page.evaluate("async()=>{await switchSurface('conversations')}"); await page.wait_for_timeout(2500)
        vis = lambda: page.evaluate("""(()=>{const v=s=>{const e=document.querySelector(s);return !!e&&e.offsetParent!==null&&getComputedStyle(e).display!=='none'};
          return {list:v('.talk-list'),chat:v('.talk-chat'),details:v('.det-side'),q:location.search.replace(/&i=.*/,'').slice(0,60)}})()""")
        await page.evaluate("talkPicking(true)"); await page.wait_for_timeout(500); out["1_list"] = await vis()
        await page.evaluate("talkOpen(talkSessions()[0].id, true)"); await page.wait_for_timeout(5000)
        out["2_chat"] = await vis()
        await page.click("[data-det-tab=details]"); await page.wait_for_timeout(1500); out["3_details"] = await vis()
        await page.go_back(); await page.wait_for_timeout(2500); out["4_back_to_chat"] = await vis()
        await page.go_back(); await page.wait_for_timeout(2500); out["5_back_to_list"] = await vis()
        out["errors"] = errs[:3]
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
