# ruff: noqa
r"""Open a place inside a conversation by its address (&at=<item>): read back as far as it takes, open the folds, scroll to it.

    uv run python scripts/preview_readonly.py 8870
    uv run python scripts/check_chat_at.py http://localhost:8870 <session id>"""
import sys, json, asyncio, urllib.request
from playwright.async_api import async_playwright
BASE, JOB = sys.argv[1], sys.argv[2]
async def main():
    items = json.load(urllib.request.urlopen(f"{BASE}/sessions/{JOB}/conversation?limit=400"))["items"]
    pick = [i for i in items if i.get("kind") == "step"][3]            # a step far behind the newest page
    out = {"target": pick["id"], "of": len(items)}
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=chat&at={pick['id']}")
        await pg.wait_for_function("typeof TALK!=='undefined'&&TALK.at", timeout=150000); await pg.wait_for_timeout(1500)
        out["state"] = await pg.evaluate("""(()=>{var box=document.getElementById('talk-body'),el=Array.from(box.querySelectorAll('[data-item]')).find(e=>e.dataset.item===TALK.at);
          var r=el&&el.getBoundingClientRect(),b=box.getBoundingClientRect();
          var folds=[];for(var u=el&&el.parentElement;u&&u!==box;u=u.parentElement)if(u.tagName==='DETAILS')folds.push(u.open);
          return {found:!!el,inView:!!el&&r.top>=b.top-2&&r.bottom<=b.bottom+2,folds:folds,url:location.search.slice(0,90),items:TALK.items.length}})()""")
        out["errors"] = errs[:2]; await pg.screenshot(path=sys.argv[3] if len(sys.argv) > 3 else "/dev/null")
        await b.close()
    print(json.dumps(out))
asyncio.run(main())
