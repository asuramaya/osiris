# ruff: noqa
r"""Prove the file panel on the real route in a read-only preview: text with a line, a picture, a folder, a refused
secret and a missing file, for the first listed session.

    uv run python scripts/preview_readonly.py 8867
    uv run python scripts/check_chat_files_real.py http://localhost:8867 OUTDIR"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
CASES = [("text_line", "src/ui/static/details.js", 60), ("image", "docs/reference/images/notion-product.png", 0), ("folder", "src/ui/static", 0),
         ("secret", ".env", 0), ("missing", "src/ui/static/not_here.js", 0), ("text_later_page", "src/ui/static/osiris.css", 0)]
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w, h in [(1440, 900), (390, 800)]:
            ctx = await b.new_context(viewport={"width": w, "height": h}); page = await ctx.new_page(); errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
            await page.goto(BASE + "/ui/index.html?open=global&v=chat")
            await page.wait_for_function("typeof DET!=='undefined'&&typeof TALK!=='undefined'&&talkSessions().length>0", timeout=150000)
            await page.evaluate("talkOpen(talkSessions()[0].id, true)"); await page.wait_for_timeout(4000)
            for name, path, line in CASES:
                await page.evaluate(f"detOpenFile({json.dumps(path)}, {line})")
                await page.wait_for_function("filesState(TALK.job).view && (filesState(TALK.job).view.data || filesState(TALK.job).view.error)", timeout=60000); await page.wait_for_timeout(500)
                r = await page.evaluate("({kind: filesState(TALK.job).view.data && filesState(TALK.job).view.data.kind, err: filesState(TALK.job).view.error, text: document.querySelector('#fileview').innerText.slice(0,160), hit: (document.querySelector('.df-line.hit')||{}).dataset && document.querySelector('.df-line.hit').dataset.n, lines: document.querySelectorAll('.df-line').length, img: !!document.querySelector('.df-img img'), imgW: (document.querySelector('.df-img img')||{}).naturalWidth, entries: document.querySelectorAll('#det-host .dr-open[data-fv-go]').length})")
                if name == "text_later_page":
                    r["pager"] = await page.evaluate("!!document.querySelector('[data-fv-page]')")
                    if r["pager"]:
                        await page.click("[data-fv-page] >> nth=-1"); await page.wait_for_function("filesState(TALK.job).view.data && filesState(TALK.job).view.data.page >= 1", timeout=60000)
                        r["page2_first_line"] = await page.evaluate("filesState(TALK.job).view.data.first_line"); r["page2_numbered"] = await page.evaluate("!!document.querySelector('.df-line[data-n]')")
                out[f"{w}-{name}"] = r; await page.screenshot(path=f"{OUT}/real-{w}-{name}.png")
            await page.evaluate("document.querySelector('[data-fv-go]') || 0")
            out[f"{w}-errors"] = errs[:2]; await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
