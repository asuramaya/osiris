# ruff: noqa: E501, E702
"""The right side: the same five tabs in the same place at every level, and a Status at the foot at one height.

Everything, a project and an agent show Files, Work, Messages, Running and History, in that order. The tab strip
stands at the same y and the Status at the same y and height at each level, so nothing moves when the level changes.
At the top level Files lists the projects, each as a line that opens onto its folders.
"""
from __future__ import annotations

from typing import Any

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401

_LEVELS = ["global", "project:alpha", "agent:j1"]
_TABS = ["Files", "Work", "Messages", "Running", "History"]
_MEASURE = """(() => {
  const r = e => e && e.getBoundingClientRect();
  const tabs = [...document.querySelectorAll('#det-host .sd-tab')], st = document.querySelector('#det-host .sd-status');
  return { names: tabs.map(t => t.firstChild.textContent.trim()), y: Math.round(r(tabs[0]).top), x: tabs.map(t => Math.round(r(t).left)),
           sy: Math.round(r(st).top), sh: Math.round(r(st).height), bottom: Math.round(r(document.querySelector('#det-host .sd')).bottom) };
})()"""


def test_every_level_has_the_same_tabs_and_a_status_that_stays_put(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors, "at": {}}
            for level in _LEVELS:
                await page.evaluate(f"openDetails('{level}', 'work', null)")
                await _until(page, f"!!DET.scope && DET.scope.kind === '{level.split(':')[0]}' && document.querySelectorAll('#det-host .sd-tab').length === 5")
                await _until(page, "!!document.querySelector('#det-host .sd-status')")
                out["at"][level] = await page.evaluate(_MEASURE)
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    first = got["at"][_LEVELS[0]]
    for level, m in got["at"].items():
        assert m["names"] == _TABS, (level, m["names"])
        assert (m["y"], m["x"], m["sh"]) == (first["y"], first["x"], first["sh"]), (level, m, first)
        assert m["sh"] == 92 and m["sy"] + m["sh"] <= m["bottom"], (level, m)


def test_files_at_the_top_level_lists_the_projects(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', 'files', null)")
            await _until(page, "!!document.querySelector('#det-host .sd-files .rm-line')")
            out = {"errors": errors, "tab": await page.evaluate("sideTab(DET)"),
                   "projects": await page.evaluate("[...document.querySelectorAll('#det-host .sd-files .rm-line summary')].map(s => s.textContent.trim())")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["tab"] == "files" and "alpha" in got["projects"], got
