# ruff: noqa
r"""Screenshots of the conversations page (list, chat, details, chin) for a look: Global, a project and an agent,
at 1440, 1000 and 390, light and dark.

    uv run python scripts/preview_readonly.py 8866
    uv run python scripts/check_look.py http://localhost:8866 OUTDIR"""
import sys, json, asyncio
from playwright.async_api import async_playwright
BASE, OUT = sys.argv[1], sys.argv[2]
async def main():
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for scheme in ("light", "dark"):
            for w, h in [(1440, 900), (1000, 800), (390, 800)]:
                ctx = await b.new_context(viewport={"width": w, "height": h}, color_scheme=scheme); page = await ctx.new_page(); errs = []; page.on("pageerror", lambda e: errs.append(str(e)))
                await page.goto(BASE + "/ui/index.html?open=global&v=details")
                await page.wait_for_function("typeof DET!=='undefined'&&DET.loaded&&document.querySelector('#det-host .dg')", timeout=150000); await page.wait_for_timeout(1500)
                for name, expr, v in [("global", None, "details"), ("project", "talkOpenProject('osiris', false)", "details"), ("agent", "talkOpen(talkSessions()[0].id, true)", "chat")]:
                    if expr: await page.evaluate(expr); await page.wait_for_timeout(5000)
                    if w == 390 and name == "agent":
                        await page.screenshot(path=f"{OUT}/{scheme}-{w}-{name}-chat.png")
                        await page.evaluate("document.querySelector('[data-det-tab=details]').click()"); await page.wait_for_timeout(800)
                    await page.screenshot(path=f"{OUT}/{scheme}-{w}-{name}.png")
                    out[f"{scheme}-{w}-{name}"] = await page.evaluate("document.documentElement.scrollWidth > innerWidth")
                out[f"{scheme}-{w}-errors"] = errs[:2]; await ctx.close()
        await b.close()
    print(json.dumps(out))
asyncio.run(main())
