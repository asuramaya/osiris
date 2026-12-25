# ruff: noqa
r"""Try paths and pictures in the chat in a real browser, against stub routes (the real route is not built yet).

    uv run python scripts/preview_readonly.py 8865
    uv run python scripts/check_chat_files.py http://localhost:8865 OUTDIR"""
import sys, json, asyncio, base64
from playwright.async_api import async_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w, h in [(1440, 900), (390, 800)]:
            ctx = await b.new_context(viewport={"width": w, "height": h}); page = await ctx.new_page(); errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
            seen = []
            async def view(route):
                seen.append(route.request.url.split("8865")[1])
                await route.fulfill(json={"kind": "text", "path": "/home/me/code/src/ui/static/details.js", "from": 30, "lines": [f"line {n} of the file <b>" for n in range(30, 90)], "total": 400, "truncated": "Lines after 89 are not shown."})
            await page.route("****/sessions/*/file?path=*", view)
            await page.route("**/files/raw**", lambda r: r.fulfill(body=PNG, content_type="image/png"))
            await page.goto(BASE + "/ui/index.html?open=global&v=chat"); 
            await page.wait_for_function("typeof DET!=='undefined'&&typeof TALK!=='undefined'", timeout=150000)
            await page.wait_for_function("talkSessions().length>0", timeout=150000); await page.evaluate("talkOpen(talkSessions()[0].id, true)")
            await page.wait_for_function("TALK.items && TALK.items.length > 3 && document.querySelector('#talk-body article')", timeout=150000)
            # a real conversation seldom has a picture; put a message with a path and a picture through the same drawing
            await page.evaluate("""(()=>{var h=talkMarkdown('Changed src/ui/static/details.js:42 and see ![the shot](/tmp/shot.png) or `tests/test_details.py`.');
              var a=document.createElement('article');a.id='probe';a.className='talk-say';a.innerHTML=h;document.getElementById('talk-body').appendChild(a);a.scrollIntoView();})()""")
            r = {"links": await page.evaluate("document.querySelectorAll('#probe .talk-path').length"), "thumb": await page.evaluate("!!document.querySelector('#probe .talk-img img')")}
            r["real_links_in_chat"] = await page.evaluate("document.querySelectorAll('#talk-body .talk-path').length - 2")
            await page.wait_for_timeout(500); await page.screenshot(path=f"{OUT}/chat-{w}.png")
            await page.click("#probe .talk-path >> nth=0"); await page.wait_for_timeout(1500)
            r["file_view"] = await page.evaluate("({hit:(document.querySelector('.df-line.hit')||{}).dataset&&document.querySelector('.df-line.hit').dataset.n, back:!!document.querySelector('[data-fv-close]'), shown:DET.shown, copy:!!document.querySelector('[data-fv-copy]')})")
            r["asked"] = seen[:1]; await page.screenshot(path=f"{OUT}/file-{w}.png")
            await page.keyboard.press("Escape"); await page.wait_for_timeout(300)
            r["closed_by_escape"] = await page.evaluate("!document.getElementById('fileview')")
            if w == 390: await page.evaluate("document.querySelector('[data-det-tab=chat]').click()"); await page.wait_for_timeout(300)
            await page.click("#probe .talk-img"); await page.wait_for_timeout(400)
            r["lightbox"] = await page.evaluate("!!document.getElementById('talk-lightbox')"); await page.screenshot(path=f"{OUT}/large-{w}.png")
            await page.keyboard.press("Escape"); await page.wait_for_timeout(200)
            r["lightbox_after_escape"] = await page.evaluate("!!document.getElementById('talk-lightbox')")
            r["focus_back"] = await page.evaluate("document.activeElement && document.activeElement.className")
            r["sideways"] = await page.evaluate("document.documentElement.scrollWidth > innerWidth"); r["errors"] = errs[:3]
            out[w] = r; await page.unroute_all(behavior='ignoreErrors'); await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
