# ruff: noqa
r"""Long code and wide tables in an answer on a phone scroll inside their own box; the copy button; the details have a
reading width on a wide page; a helper has an address.

    uv run python scripts/preview_readonly.py 8872
    uv run python scripts/check_code_tables.py http://localhost:8872 <session id> OUTDIR"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE, JOB, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
MD = "Here is a table:\n\n| name | a very long column heading to force width | another long heading for the same | and one more heading here |\n|---|---|---|---|\n| one | " + "x" * 60 + " | " + "y" * 60 + " | z |\n\nAnd code:\n\n```python\n" + "result = compute_something(" + "argument, " * 14 + ")\nprint(result)\n```\n"
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w in (390, 1440):
            ctx = await b.new_context(viewport={"width": w, "height": 800}, permissions=["clipboard-read", "clipboard-write"]); pg = await ctx.new_page(); errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto(f"{BASE}/ui/index.html?open=agent%3A{JOB}&v=chat")
            await pg.wait_for_function("typeof TALK!=='undefined'&&TALK.items&&TALK.items.length>3&&document.getElementById('talk-body')", timeout=150000); await pg.wait_for_timeout(1500)
            await pg.evaluate("""(md=>{TALK.follow=false;window.__probe=()=>{if(document.getElementById('probe'))return;var a=document.createElement('article');a.id='probe';a.className='talk-turn agent';a.innerHTML=talkMarkdown(md);var b=document.getElementById('talk-body');b.appendChild(a);a.scrollIntoView();};window.__probe();setInterval(window.__probe,100);})(%s)""" % json.dumps(MD))
            await pg.wait_for_timeout(500)
            r = await pg.evaluate("""(()=>{var t=document.querySelector('#probe .talk-scroll'),c=document.querySelector('#probe .talk-code pre'),box=document.getElementById('talk-body');
              return {pageSideways:document.documentElement.scrollWidth>innerWidth, bodySideways:box.scrollWidth>box.clientWidth+1, tableScrolls:t.scrollWidth>t.clientWidth, codeScrolls:c.scrollWidth>c.clientWidth,
                tableBox:Math.round(t.getBoundingClientRect().width), copyOpacity:getComputedStyle(document.querySelector('#probe .talk-copy')).opacity}})()""")
            await pg.hover("#probe .talk-code"); await pg.wait_for_timeout(300)
            r["copyOpacityHover"] = await pg.evaluate("getComputedStyle(document.querySelector('#probe .talk-copy')).opacity")
            await pg.click("#probe .talk-copy"); await pg.wait_for_timeout(400)
            r["copied_label"] = await pg.evaluate("document.querySelector('#probe .talk-copy').textContent")
            r["clipboard"] = (await pg.evaluate("navigator.clipboard.readText()"))[:40]
            await pg.screenshot(path=f"{OUT}/code-{w}.png")
            if w == 1440:
                await pg.goto(f"{BASE}/ui/index.html?open=global&v=details")
                await pg.wait_for_function("typeof DET!=='undefined'&&DET.loaded&&document.querySelector('#det-host .dr-open')", timeout=150000); await pg.wait_for_timeout(1000)
                r["details_row_width"] = await pg.evaluate("Math.round(document.querySelector('#det-host .dr-open').getBoundingClientRect().width)")
                r["details_col_left"] = await pg.evaluate("Math.round(document.querySelector('#det-host .dg').getBoundingClientRect().left)")
                await pg.screenshot(path=f"{OUT}/details-wide.png")
            r["errors"] = errs[:2]; out[w] = r; await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
