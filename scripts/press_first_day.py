# ruff: noqa
r"""Press every button of the console on a throwaway small install (after a handoff between two programs) and write down
what each one does: the words that appear, the requests the server refused, the page errors. Never the real graph.

    python scripts/press_first_day.py OUTFILE.json"""
import asyncio, json, shutil, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_handoff as base
import demo_handoff_core as core   # the small profile's own sessions (orient lifts the open handoff to its top)
from handoff_stack import throwaway_stack
from scripted_model import ScriptedModel

PAGES = [("Map", "/ui/?page=map", None), ("Backups", "/ui/", '[title="Backups"]'), ("Settings", "/ui/", '[title="Settings"]')]
ALL = "Array.from(document.querySelectorAll('button,[role=tab],summary,a[href]')).filter(e=>e.offsetParent&&!e.closest('#overlay[hidden]')&&!e.closest('#talk-list'))"


async def press(url: str) -> list:
    from playwright.async_api import async_playwright
    out = []
    async with async_playwright() as p:
        b = await p.chromium.launch()
        ctx = await b.new_context(viewport={"width": 1440, "height": 900}); page = await ctx.new_page()
        page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
        for name, path, pre in PAGES:
            await page.goto(url + path); await page.wait_for_timeout(4000)
            if pre: await page.locator(pre).first.click(); await page.wait_for_timeout(2500)
            labels = await page.evaluate(f"{ALL}.map((e,i)=>[i,(e.getAttribute('aria-label')||e.title||e.textContent||'').trim().replace(/\\s+/g,' ').slice(0,50)])")
            for i, label in labels:
                bad, errs = [], []
                page.on("response", lambda r, bad=bad: bad.append(f"{r.status} {r.url.split('/',3)[-1][:60]}") if r.status >= 400 else None)
                page.on("pageerror", lambda e, errs=errs: errs.append(str(e)[:100]))
                await page.goto(url + path); await page.wait_for_timeout(3000)
                if pre: await page.locator(pre).first.click(); await page.wait_for_timeout(2000)
                before = await page.evaluate("document.body.innerText")
                try:
                    await page.evaluate(f"{ALL}[{i}].click()"); await page.wait_for_timeout(1500)
                except Exception as e:
                    out.append({"page": name, "button": label, "result": f"click failed: {str(e)[:80]}"}); continue
                after = await page.evaluate("document.body.innerText")
                new = [l for l in after.split("\n") if l.strip() and l not in before.split("\n")][:4]
                out.append({"page": name, "button": label, "now": page.url.replace(url, ""), "new_text": new, "refused": bad[:3], "errors": errs[:2]})
                page.remove_listener("response", page.listeners("response")[-1]) if False else None
        await b.close()
    return out


def main() -> int:
    claude, crush = shutil.which("claude"), base.find_crush()
    with throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:
        stack.start_console()
        project = base.new_project(stack); cwd = str(project)
        a, b = ScriptedModel(base.CLAUDE_MODEL), ScriptedModel(base.CRUSH_MODEL)
        shown, other_model, configure, run_other = base.OTHERS["crush"]; core._config_crush(stack, project, b)
        try:
            a.play(lambda: base.first_session(cwd)); base.run_claude(stack, project, claude, scripted=a)
            b.play(lambda: core.second_session(cwd)); run_other(stack, project, crush)
        finally:
            a.close(); b.close()
        rows = asyncio.run(press(stack.console_url))
    Path(sys.argv[1]).write_text(json.dumps(rows, indent=1))
    for r in rows: print(r["page"], "|", r["button"], "|", r.get("new_text") or r.get("result"), r.get("refused") or "", r.get("errors") or "")
    return 0

if __name__ == "__main__":
    sys.exit(main())
