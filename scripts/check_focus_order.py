# ruff: noqa
r"""Walk the page with Tab (list, chat, details) and report each stop: what it is, whether it is in view and
whether anything shows it has focus. Reads only.

    uv run python scripts/preview_readonly.py 8871
    uv run python scripts/check_focus_order.py http://localhost:8871 <session id> [width]"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE, JOB = sys.argv[1], sys.argv[2]; W = int(sys.argv[3]) if len(sys.argv) > 3 else 1440
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await (await b.new_context(viewport={"width": W, "height": 900})).new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=details")
        await pg.wait_for_function("typeof DET!=='undefined'&&DET.loaded&&TALK.items&&TALK.items.length>3&&document.querySelector('#det-host .dg')", timeout=150000); await pg.wait_for_timeout(2500)
        await pg.evaluate("document.body.focus()")
        stops = []
        for n in range(140):
            await pg.keyboard.press("Tab")
            s = await pg.evaluate("""(()=>{var e=document.activeElement;if(!e||e===document.body)return null;var r=e.getBoundingClientRect(),cs=getComputedStyle(e);
              var area=e.closest('#talk-list')?'list':e.closest('#talk-body, #talk-box, .talk-head, .det-tabs')?'chat':e.closest('#det-side')?'details':e.closest('nav, .chin, #chin, footer')?'bar':'page';
              var ring=(cs.outlineStyle!=='none'&&parseFloat(cs.outlineWidth)>0)||cs.boxShadow!=='none';
              var name=(e.getAttribute('aria-label')||e.textContent||e.value||e.id||'').trim().replace(/\\s+/g,' ').slice(0,36);
              return {area:area,tag:e.tagName.toLowerCase(),name:name,inView:r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth,ring:ring,opacity:cs.opacity}})()""")
            if s is None: stops.append(None); break
            stops.append(s)
        seen = [s for s in stops if s]
        print(json.dumps({"stops": len(seen), "areas": [a for a in dict.fromkeys(s["area"] for s in seen)],
                          "not_in_view": [s for s in seen if not s["inView"]][:12], "no_ring": [s for s in seen if not s["ring"]][:12],
                          "invisible": [s for s in seen if s["opacity"] == "0"][:6], "errors": errs[:2]}, indent=1))
        print(" > ".join(f'{s["area"][0]}:{s["name"][:14]}' for s in seen[:70]))
        await b.close()
asyncio.run(main())
