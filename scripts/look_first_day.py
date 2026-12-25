# ruff: noqa
r"""The console on a newcomer's first day: pictures of Agents and Map on a throwaway install, empty, after one
session, and after a handoff between two programs, at desktop and phone width. Never touches the real graph.

    python scripts/look_first_day.py OUTDIR [--profile core]"""
import asyncio, json, shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import demo_handoff as base
import demo_handoff_core as core   # the small profile's own sessions (orient lifts the open handoff to its top)
from handoff_stack import throwaway_stack
from scripted_model import ScriptedModel, Script

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
SIZES = [("desktop", 1440, 900), ("phone", 390, 800)]


def one_session(cwd: str) -> Script:
    yield "mount", {"cwd": cwd}
    first = json.loads((yield "record_decision", {"summary": "Keep the notes as plain files", "rationale": "Nothing to run for one person.", "kind": "choice", "repo": base.PROJECT}))
    yield "record_decision", {"summary": "Keep the notes in one shared folder", "rationale": "Plain files in many places were hard to find.", "kind": "choice", "repo": base.PROJECT, "supersedes": first["id"]}
    yield "record_decision", {"summary": "Name each export by its day", "rationale": "Two offices overwrote each other's file.", "kind": "choice", "repo": base.PROJECT}
    yield "open_thread", {"summary": "Write the export command", "kind": "obligation", "repo": base.PROJECT}
    return "done"


async def shoot(url: str, state: str) -> dict:
    from playwright.async_api import async_playwright
    seen = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, w, h in SIZES:
            ctx = await b.new_context(viewport={"width": w, "height": h}); page = await ctx.new_page(); errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            await page.goto(url + "/ui/"); await page.wait_for_timeout(6000)
            await page.screenshot(path=str(OUT / f"{state}-{name}-agents.png"))
            row = page.locator("[data-first-open]").nth(2)
            if await row.count() and await row.is_visible():
                await row.click(); await page.wait_for_timeout(2500)
                await page.screenshot(path=str(OUT / f"{state}-{name}-agents-open.png"))
            if await row.count():   # the same record in the other theme
                dctx = await b.new_context(viewport={"width": w, "height": h}, color_scheme="dark"); dpage = await dctx.new_page()
                await dpage.goto(url + "/ui/"); await dpage.wait_for_timeout(5000)
                drow = dpage.locator("[data-first-open]").nth(2)
                if await drow.count():
                    await drow.click(); await dpage.wait_for_timeout(2500)
                    await dpage.screenshot(path=str(OUT / f"{state}-{name}-agents-open-dark.png"))
                await dctx.close()
            await page.goto(url + "/ui/?open=global&v=details"); await page.wait_for_timeout(5000)
            await page.screenshot(path=str(OUT / f"{state}-{name}-details.png"))
            await page.goto(url + "/ui/"); await page.wait_for_timeout(2500)
            # the tap a person makes: the Map tab at the bottom of a phone, the Map button of the rail on a wide page
            tap = page.locator(".chin-tab:visible", has_text="Map").first if w <= 720 else page.locator("#nav-browse:visible").first
            if not await tap.count():
                raise SystemExit(f"{state} {name}: there is no Map button to tap")
            await tap.click()
            await page.wait_for_timeout(7000)
            await page.screenshot(path=str(OUT / f"{state}-{name}-map.png"))
            picked = await page.evaluate("(()=>{const n=(window.OsirisSpace&&window.OsirisSpace.idToNode||[]).find(n=>n.type==='Decision'); if(n){window.OsirisSpace.selectObject(n.id);return n.id;} return null;})()")
            if picked:
                await page.wait_for_timeout(2500); await page.screenshot(path=str(OUT / f"{state}-{name}-map-record.png"))
            nodes = await page.evaluate("(window.OsirisSpace&&window.OsirisSpace.idToNode||[]).filter(n=>n.type!=='Type').map(n=>[n.type,n.name||n.label||n.canonical||n.id])")
            for over in ("Backups", "Settings"):
                await page.goto(url + "/ui/"); await page.wait_for_timeout(2500)
                await page.evaluate(f"switchSurface('{over.lower()}')"); await page.wait_for_timeout(3500)
                await page.screenshot(path=str(OUT / f"{state}-{name}-{over.lower()}.png"))
            nav = await page.evaluate("Array.from(document.querySelectorAll('nav a,nav button,[role=tab],.tab,.nav-item,#surfaces *')).filter(e=>e.offsetParent).map(e=>e.textContent.trim()).filter(Boolean).slice(0,30)")
            text = await page.evaluate("document.body.innerText.slice(0,1500)")
            seen[f"{state}-{name}"] = {"nav": nav, "errors": errs[:3], "text": text, "nodes": nodes}
            await ctx.close()
        await b.close()
    return seen


async def copy_check(url: str) -> dict:
    """The Copy button where the clipboard is allowed (it says Copied and the line is on the clipboard) and where it is not."""
    from playwright.async_api import async_playwright
    out = {}
    async with async_playwright() as p:
        b = await p.chromium.launch()
        for name, perms in (("allowed", ["clipboard-read", "clipboard-write"]), ("refused", [])):
            ctx = await b.new_context(permissions=perms); page = await ctx.new_page()
            await page.goto(url + "/ui/"); await page.wait_for_timeout(4000)
            btn = page.locator("[data-first-copy]").first
            if not await btn.count():
                out[name] = {"button": "no Copy button on this page (the install is not empty)"}; await ctx.close(); continue
            await btn.click(); await page.wait_for_timeout(800)
            out[name] = {"button": await btn.inner_text()}
            if perms: out[name]["clipboard"] = (await page.evaluate("navigator.clipboard.readText()"))[:60]
            await ctx.close()
        await b.close()
    return out


def find_twins(folder: Path) -> list[tuple[str, str]]:
    """Two pictures of one state and size (1-empty-phone-agents, 1-empty-phone-map, ...) that are byte for
    byte the same: a tap that did nothing, or a script that never tapped."""
    import hashlib
    groups: dict[str, dict[str, str]] = {}
    twins = []
    for p in sorted(folder.glob("*.png")):
        seen = groups.setdefault(p.name.rsplit("-", 1)[0], {})
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest in seen:
            twins.append((seen[digest], p.name))
        seen.setdefault(digest, p.name)
    return twins


import contextlib, tempfile
from handoff_stack import Stack


@contextlib.contextmanager
def installed_stack(console_port: int, mcp_port: int):
    """An install `osiris setup` made (its servers are already running): only the two ports are needed."""
    work = Path(tempfile.mkdtemp(prefix="osiris-installed-"))
    stack = Stack(work, "", "", mcp_port, console_port=console_port)
    stack.home.mkdir()
    try:
        yield stack
    finally:
        shutil.rmtree(work, ignore_errors=True)


def made_stack():
    """--installed CONSOLE_PORT MCP_PORT: the install setup made; else a throwaway one with setup's first decision."""
    if "--installed" in sys.argv:
        at = sys.argv.index("--installed")
        return installed_stack(int(sys.argv[at + 1]), int(sys.argv[at + 2]))
    return throwaway_stack(OSIRIS_MCP_PROFILE="core")


def main() -> int:
    claude, crush = shutil.which("claude"), base.find_crush()
    report = {}
    with made_stack() as stack:
        if "--installed" not in sys.argv:
            (stack.home / '.local/state/osiris').mkdir(parents=True); (stack.home / '.local/state/osiris/setup.json').write_text('{}')   # an install made by setup
            # what `osiris setup` itself does after it starts the servers: its first decision, by agent:setup
            subprocess.run([sys.executable, "-m", "src.cli", "decide", "Osiris is installed and can remember",
                            "--rationale", "the first decision, written by osiris setup", "--repo", "first-project",
                            "--actor", "agent:setup"], cwd=base.ROOT, env=stack.server_env, check=True, capture_output=True, timeout=120)
            stack.start_console()
        report |= asyncio.run(shoot(stack.console_url, "1-empty"))
        print("copy:", asyncio.run(copy_check(stack.console_url)))
        project = base.new_project(stack); cwd = str(project)
        a, b = ScriptedModel(base.CLAUDE_MODEL), ScriptedModel(base.CRUSH_MODEL)
        shown, other_model, configure, run_other = base.OTHERS["crush"]
        core._config_crush(stack, project, b)
        try:
            a.play(lambda: one_session(cwd)); base.run_claude(stack, project, claude, scripted=a); print('claude error:', a.error)
            report |= asyncio.run(shoot(stack.console_url, "2-one-session"))
            a.play(lambda: base.first_session(cwd)); base.run_claude(stack, project, claude, scripted=a)
            b.play(lambda: core.second_session(cwd)); print('crush:', run_other(stack, project, crush)[:300]); print('crush error:', b.error, [t[0] for t in b.transcript])
            report |= asyncio.run(shoot(stack.console_url, "3-handoff"))
        finally:
            a.close(); b.close()
    (OUT / "report.json").write_text(json.dumps(report, indent=1))
    twins = find_twins(OUT)
    for a, b in twins:
        print(f"TWIN PICTURES: {a} and {b} are the same picture")
    if twins:
        return 1
    for k, v in report.items(): print(k, v["nav"][:12], v["errors"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
