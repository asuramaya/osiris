# ruff: noqa
r"""The agent header on a phone is one row; pictures and a place in a conversation on a phone; a helper's conversation.

    uv run python scripts/preview_readonly.py 8871
    uv run python scripts/check_phone_head.py http://localhost:8871 <session id> OUTDIR"""
import sys, json, asyncio, urllib.request
from playwright.async_api import async_playwright
BASE, JOB, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
async def main():
    items = json.load(urllib.request.urlopen(f"{BASE}/sessions/{JOB}/conversation?limit=400"))["items"]
    pick = [i for i in items if i.get("kind") == "step"][3]
    pic = [i for i in items if i.get("images") or (i.get("tool") or {}).get("images")]
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for scheme in ("light", "dark"):
            ctx = await b.new_context(viewport={"width": 390, "height": 800}, color_scheme=scheme); pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=chat")
            await pg.wait_for_function("typeof TALK!=='undefined'&&TALK.items&&TALK.items.length>3&&document.querySelector('.talk-head .det-name')", timeout=150000); await pg.wait_for_timeout(1500)
            r = await pg.evaluate("""(()=>{var h=document.querySelector('.talk-head').getBoundingClientRect(),m=document.querySelector('.det-more summary').getBoundingClientRect();
              return {headHeight:Math.round(h.height),rows:new Set(Array.from(document.querySelectorAll('.talk-head > *')).filter(e=>e.offsetParent).map(e=>Math.round(e.getBoundingClientRect().top))).size,
                visible:Array.from(document.querySelectorAll('.talk-head > *')).filter(e=>e.offsetParent).map(e=>(e.className||e.tagName).toString().split(' ')[0]),
                pct:(document.querySelector('.talk-head .det-pct')||{}).textContent}})()""")
            await pg.screenshot(path=f"{OUT}/phone-head-{scheme}.png")
            await pg.click(".det-more summary"); await pg.wait_for_timeout(400)
            r["menu"] = await pg.evaluate("Array.from(document.querySelectorAll('.det-menu > *')).filter(e=>e.offsetParent).map(e=>e.textContent.trim().slice(0,40))")
            await pg.screenshot(path=f"{OUT}/phone-more-{scheme}.png")
            if scheme == "light":
                await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=chat&at={pick['id']}")
                await pg.wait_for_function("typeof TALK!=='undefined'&&TALK.at", timeout=150000); await pg.wait_for_timeout(1500)
                r["at_on_phone"] = await pg.evaluate("""(()=>{var box=document.getElementById('talk-body'),el=Array.from(box.querySelectorAll('[data-item]')).find(e=>e.dataset.item===TALK.at);var rr=el&&el.getBoundingClientRect(),bb=box.getBoundingClientRect();return {found:!!el,inView:!!el&&rr.top>=bb.top-2&&rr.top<=bb.bottom-2}})()""")
                await pg.screenshot(path=f"{OUT}/phone-at.png")
                if pic:
                    pid = pic[0]["id"]
                    await pg.evaluate("(async()=>{var r=await (await fetch('/sessions/%s/conversation?limit=400')).json(); TALK.items=talkMerge(TALK.items,r.items); TALK.follow=false; talkPaint();})()" % JOB); await pg.wait_for_timeout(1500)
                    await pg.evaluate("document.querySelectorAll('#talk-body details').forEach(d=>d.open=true)"); await pg.wait_for_timeout(800)
                    t = pg.locator(".talk-imgs .talk-img").first
                    await t.scroll_into_view_if_needed(); await pg.wait_for_timeout(1500)
                    r["thumb"] = await pg.evaluate("(()=>{var i=document.querySelector('.talk-imgs img'),b=document.querySelector('.talk-imgs .talk-img').getBoundingClientRect();return {w:i.naturalWidth,boxW:Math.round(b.width),boxH:Math.round(b.height),sideways:document.documentElement.scrollWidth>innerWidth}})()")
                    await pg.screenshot(path=f"{OUT}/phone-thumb.png")
                    await t.click(); await pg.wait_for_timeout(500)
                    r["lightbox"] = await pg.evaluate("!!document.getElementById('talk-lightbox')"); await pg.screenshot(path=f"{OUT}/phone-large.png")
                    await pg.keyboard.press("Escape"); r["lightbox_closed"] = await pg.evaluate("!document.getElementById('talk-lightbox')")
            r["errors"] = errs[:2]; out[scheme] = r; await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
