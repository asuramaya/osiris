# ruff: noqa
"""Try the details view in a real browser: keys, kept focus and a half-written answer across the 8 s refresh.

    uv run python scripts/preview_readonly.py 8863   # in one shell
    uv run python scripts/check_details_keys.py http://localhost:8863

Needs Playwright with a browser installed. Reads only: it never submits the answer it types."""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE = sys.argv[1]
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch(); page = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page()
        errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(BASE + "/ui/index.html"); await page.wait_for_timeout(2500)
        await page.evaluate("async()=>{await switchSurface('conversations')}"); await page.wait_for_timeout(1500)
        await page.evaluate("talkOpenProject('*', false)"); await page.wait_for_timeout(5000)
        rows = page.locator(".dr-open[data-det-open]")
        out["rows"] = await rows.count()
        # keys: focus the first row, ArrowDown twice, ArrowUp once
        await rows.first.focus()
        await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowUp")
        out["focus_index_after_keys"] = await page.evaluate("Array.from(document.querySelectorAll('.dr-open[data-det-open]')).indexOf(document.activeElement)")
        await page.keyboard.press("Enter"); await page.wait_for_timeout(1500)
        out["opened_row"] = await page.evaluate("DET.sel")
        out["lower_has_title"] = await page.evaluate("!!document.querySelector('.dr-in .det-meta')")
        # answer with the key a, type, wait for two refreshes, check text and focus are kept
        await page.keyboard.press("a"); await page.wait_for_timeout(300)
        has_box = await page.evaluate("!!document.getElementById('det-answer')")
        out["answer_box_by_key"] = has_box
        if has_box:
            await page.keyboard.type("half written answer")
            await page.wait_for_timeout(17000)
            out["draft_after_refresh"] = await page.evaluate("document.getElementById('det-answer') && document.getElementById('det-answer').value")
            out["focus_kept"] = await page.evaluate("document.activeElement && document.activeElement.id")
            await page.keyboard.press("Escape"); await page.wait_for_timeout(300)
            out["after_escape_box"] = await page.evaluate("!!document.getElementById('det-answer')")
        # focus on a row survives a refresh
        await page.locator(".dr-open[data-det-open]").nth(1).focus(); await page.wait_for_timeout(10000)
        out["row_focus_after_refresh"] = await page.evaluate("Array.from(document.querySelectorAll('.dr-open[data-det-open]')).indexOf(document.activeElement)")
        out["errors"] = errs[:3]
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
