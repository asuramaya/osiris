"""A console left open: a tab nobody sees asks only whether there is a new version, and the Map at
rest draws nothing again while nothing changed."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

_SPACE = (Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "space.js").read_text()
_TAB = """away => { Object.defineProperty(document, 'hidden',
  { configurable: true, get: () => away });
  document.dispatchEvent(new Event("visibilitychange")); }"""


def _js(script: str) -> Any:
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def test_a_hidden_tab_asks_only_which_version_runs(
    chromium_available: bool,  # noqa: F811
) -> None:
    if not chromium_available:
        pytest.skip("no browser")

    async def go() -> dict[str, list[str]]:
        from playwright.async_api import async_playwright
        out: dict[str, list[str]] = {}
        async with async_playwright() as p:
            browser, page, _ = await _console(p, 1500, [], "?open=agent%3Ajob1&v=chat")
            asked: list[str] = []
            page.on("request", lambda r: asked.append(r.url.split("/", 3)[3].split("?")[0]))
            await page.wait_for_timeout(1500)
            # the page's clock is the test's: the nine seconds are run through, not waited out
            await page.clock.install()
            for away in (False, True):
                await page.evaluate(_TAB, away)
                await page.clock.run_for(700)
                await page.wait_for_timeout(500)         # what was under way before is over
                asked.clear()
                # every reading comes round in 8 s; an answer needs real time, and while one is
                # on its way the next is not asked for
                for _ in range(9):
                    await page.clock.run_for(1000)
                    await page.wait_for_timeout(200)     # a busy computer answers slowly
                out["hidden" if away else "in front"] = list(asked)
            await browser.close()
        return out

    got = _run(go())
    assert len(got["in front"]) > 3, got                 # the same page does ask when it is seen
    # the kinds ("schema") are read once for a page, late on a busy computer: that is no round
    rounds = [x for x in got["hidden"] if x != "schema"]
    assert got["hidden"].count("schema") <= 1 and rounds in ([], ["global"]), got["hidden"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_rings_of_running_agents_cost_nothing_while_nothing_changed() -> None:
    body = _SPACE.split("  let ringList = [], ringsSaid", 1)[1].split("  const ringAsked", 1)[0]
    got = _js("""let running = true, dirty = false; const said = [];
const el = () => ({ dataset: {}, firstChild: {}, appendChild() {}, remove() {} });
const document = { createElement: el }, wrap = el(), ringEls = new Map(), ringAsked = new Set(),
  liveIds = new Set(), liveRetired = new Set(), nodesById = new Map([['o1', {}]]);
const ringsFor = s => s, scheduleLive = () => said.push('asked for'),
  positionRunningRings = () => said.push('placed'), markDirty = () => said.push('drawn');
let ringList = [], ringsSaid""" + body + """
const a = { job: 'j1', object: 'o1', state: 'working', name: 'Ada' };
setRings([a]); setRings([{ ...a }]); setRings([{ ...a }]);
setRings([{ ...a, state: 'idle' }]); setRings([]); setRings([]);
running = false; setRings([a]);
process.stdout.write(JSON.stringify(said));""")
    # placed once for each change; the picture under them is drawn only when it is due anyway
    assert got == ["placed", "placed", "placed", "drawn"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_tab_that_comes_back_does_not_wake_a_map_that_was_left() -> None:
    body = _SPACE.split("  let left = false;", 1)[1].split("  // WebGL context loss", 1)[0]
    got = _js("""let running = true, wake; const document = { hidden: false,
  addEventListener(_, f) { wake = f; } }, markDirty = () => {}; let left = false;""" + body + """
const tab = h => { document.hidden = h; wake(); return running; }, out = [];
out.push(tab(true), tab(false)); leave(); out.push(running, tab(true), tab(false));
comeBack(); out.push(running); process.stdout.write(JSON.stringify(out));""")
    assert got == [False, True, False, False, False, True]
    assert "pause: leave, resume: comeBack" in _SPACE


_COUNT = """(() => { window.KEPT = { timers: new Set(), open: 0, asked: 0 };
  const si = setInterval, ci = clearInterval, f = fetch;
  window.setInterval = (...a) => { const id = si(...a); KEPT.timers.add(id); return id; };
  window.clearInterval = id => { KEPT.timers.delete(id); return ci(id); };
  window.fetch = function () { KEPT.open++; KEPT.asked++;
    return f.apply(this, arguments).finally(() => { KEPT.open--; }); }; })()"""


def test_after_an_hour_no_timer_and_no_request_has_piled_up(
    chromium_available: bool,  # noqa: F811
) -> None:
    """An hour of made-up time with an agent open: every reading came round some hundred times."""
    if not chromium_available:
        pytest.skip("no browser")

    async def go() -> tuple[list[int], list[int]]:
        from playwright.async_api import async_playwright
        read = "[KEPT.timers.size, document.querySelectorAll('*').length, KEPT.open, KEPT.asked]"
        async with async_playwright() as p:
            browser, page, _ = await _console(p, 1500, [], "?open=agent%3Ajob1&v=chat")
            await page.clock.install()
            await page.add_init_script(_COUNT)
            await page.reload()
            await page.wait_for_timeout(1200)
            await page.clock.run_for(20000)
            await page.wait_for_timeout(200)
            first = await page.evaluate(read)
            for _ in range(60):
                await page.clock.run_for(8000)
                await page.wait_for_timeout(5)
            await page.clock.fast_forward(3_120_000)
            await page.clock.run_for(20000)
            # a busy computer answers the last one late; one that hangs is never answered
            for _ in range(100):
                if await page.evaluate("KEPT.open") == 0:
                    break
                await page.wait_for_timeout(100)
            last = await page.evaluate(read)
            await browser.close()
            return first, last

    first, last = _run(go())
    assert first[0] > 3 and last[3] > first[3] + 300, "the made-up hour did not pass"
    assert last[0] == first[0], "timers pile up"
    assert last[1] <= first[1] + 5, "page elements pile up"
    assert last[2] == 0, "requests stay open"
