# ruff: noqa
r"""Try the grouped details panel in a real browser: the look at three widths in light and dark, a group
alone, an item opened in place, Later and You decide (against stubs, nothing is written).

    uv run python scripts/preview_readonly.py 8864
    uv run python scripts/check_details_groups.py http://localhost:8864 OUTDIR"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
async def main():
    out = {"posts": []}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for w, h, scheme in [(1440, 900, "light"), (1440, 900, "dark"), (1000, 800, "light"), (390, 800, "dark")]:
            ctx = await b.new_context(viewport={"width": w, "height": h}, color_scheme=scheme)
            page = await ctx.new_page(); errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
            await page.add_init_script("""(()=>{const f=window.fetch;window.fetch=async function(u,o){const r=await f.apply(this,arguments);
              if(typeof u==='string'&&/^\\/needs(\\?|$)/.test(u)){const d=await r.clone().json();
                (d.items||[]).forEach((it,i)=>{it.decide={ok:i!==1,why:i===1?'Its words suggest deleting, so only you should decide.':null};if(i===2)it.back_again={why:'its time came',was:'until this evening'}});
                d.put_off=[{source:'thread',id:'zz',title:'Something put off',put_off:{words:'until tomorrow morning'}}];d.put_off_count=1;
                return new Response(JSON.stringify(d),{status:200,headers:{'content-type':'application/json'}})}
              return r}})()""")
            async def post(route):
                out["posts"].append([route.request.url.split("/", 3)[3], route.request.post_data])
                await route.fulfill(json={"done": ["thread:x"], "failed": [], "left": [], "words": "until this evening"})
            await page.route("**/needs/later", post); await page.route("**/needs/decide", post)
            await page.goto(BASE + "/ui/index.html?open=global&v=details"); 
            try: await page.wait_for_function("typeof DET !== 'undefined' && DET.loaded && !DET.error && document.querySelector('#det-host .dg')", timeout=150000)
            except Exception: print("STUCK", await page.evaluate("typeof DET + location.search"), errs); raise
            await page.wait_for_timeout(500)
            if w == 390: await page.evaluate("document.querySelector('[data-det-tab=details]') && document.querySelector('[data-det-tab=details]').click()"); await page.wait_for_timeout(500)
            tag = f"{w}-{scheme}"; r = {}
            r["groups"] = await page.evaluate("Array.from(document.querySelectorAll('#det-host .dg')).map(g=>g.dataset.group+':'+g.querySelectorAll('.dr').length)")
            r["sideways"] = await page.evaluate("document.documentElement.scrollWidth > innerWidth")
            await page.screenshot(path=f"{OUT}/{tag}-overview.png")
            if w == 1440 and scheme == "light":
                await page.locator("#det-host .dr-open[data-det-open]").first.click(); await page.wait_for_timeout(1200)
                r["open_in_place"] = await page.evaluate("!!document.querySelector('.dr.on .dr-in .det-acts')")
                r["acts"] = await page.evaluate("Array.from(document.querySelectorAll('.dr.on .det-acts [data-det-act]')).map(b=>b.textContent+(b.getAttribute('aria-disabled')?'(refused:'+b.title+')':''))")
                await page.screenshot(path=f"{OUT}/{tag}-open.png")
                await page.click(".dr.on [data-det-act=later]"); await page.click("[data-det-later=evening]"); await page.wait_for_timeout(1200)
                r["said"] = await page.evaluate("DET.said && DET.said.text")
                await page.click("#det-host [data-det-group=work]"); await page.wait_for_timeout(800)
                r["work_alone"] = await page.evaluate("({sub:document.querySelectorAll('.dg-sub').length,rows:document.querySelectorAll('#det-host li.dr').length,back:!!document.querySelector('[data-det-back]'),url:location.search})")
                await page.screenshot(path=f"{OUT}/{tag}-work.png")
                await page.click("[data-det-back]"); await page.wait_for_timeout(500)
                r["back_url"] = await page.evaluate("location.search")
            r["errors"] = errs[:3]; out[tag] = r; await page.unroute_all(behavior='ignoreErrors'); await ctx.close()
        await b.close()
    print(json.dumps(out, indent=1))
asyncio.run(main())
