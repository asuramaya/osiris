# ruff: noqa
r"""Measure the chat on a very long conversation: time to first lines, the cost of a repaint, DOM size and memory after
reading back, and what a quiet minute costs. Reads only.

    uv run python scripts/preview_readonly.py 8874
    uv run python scripts/check_long_chat.py http://localhost:8874 <session id> [seconds idle]"""
import sys, json, asyncio, time
from playwright.async_api import async_playwright
BASE, JOB = sys.argv[1], sys.argv[2]; IDLE = int(sys.argv[3]) if len(sys.argv) > 3 else 60
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--enable-precise-memory-info"]); pg = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        heap = lambda: pg.evaluate("Math.round(performance.memory.usedJSHeapSize/1048576)")
        dom = lambda: pg.evaluate("document.getElementsByTagName('*').length")
        t0 = time.time()
        await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=chat")
        await pg.wait_for_function("typeof TALK!=='undefined'&&TALK.items&&TALK.items.length>3&&document.querySelector('#talk-body details, #talk-body article')", timeout=150000)
        out["first_lines_s"] = round(time.time() - t0, 2); out["items_at_open"] = await pg.evaluate("TALK.items.length"); out["heap_open_mb"] = await heap(); out["dom_open"] = await dom()
        out["repaint_ms"] = await pg.evaluate("(()=>{var t=performance.now();for(var i=0;i<5;i++)talkPaint(true);return Math.round((performance.now()-t)/5)})()")
        t1 = time.time(); pages = 0
        for _ in range(30):
            if not await pg.evaluate("!!TALK.older"): break
            await pg.evaluate("talkOlder()"); await pg.wait_for_function("!TALK.reading", timeout=60000); pages += 1
        out["older_pages_read"] = pages; out["older_read_s"] = round(time.time() - t1, 2); out["items_after"] = await pg.evaluate("TALK.items.length")
        out["heap_after_mb"] = await heap(); out["dom_after"] = await dom()
        out["repaint_after_ms"] = await pg.evaluate("(()=>{var t=performance.now();for(var i=0;i<5;i++)talkPaint(true);return Math.round((performance.now()-t)/5)})()")
        out["json_kb"] = await pg.evaluate("Math.round(JSON.stringify(TALK.items).length/1024)")
        samples = []
        for _ in range(IDLE // 15):
            await pg.wait_for_timeout(15000); samples.append([await heap(), await dom(), await pg.evaluate("TALK.items.length")])
        out["idle_samples_heap_dom_items"] = samples
        out["errors"] = errs[:2]; await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
