"""Opening the Map: its files are asked for together, the graph is read while they still come, and a pointer that only rests
on Map fetches the files and never the graph."""
# ruff: noqa: E501, F811
from __future__ import annotations

from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401


def test_the_graph_is_asked_for_once_and_before_the_files_are_there(chromium_available: bool) -> None:
    if not chromium_available:
        pytest.skip("no browser")

    async def go() -> dict[str, Any]:
        import asyncio

        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [], "?open=global&v=chat")
            asked: list[str] = []
            came: list[str] = []

            async def file(r: Any) -> None:
                name = r.request.url.split("/ui/")[1].split("?")[0]
                asked.append(name)
                await asyncio.sleep(0.4)
                came.append(name)
                await r.fallback()

            async def graph(r: Any) -> None:
                asked.append("graph")
                came.append("graph")
                await r.fulfill(status=503, content_type="application/json", body="{}")
            await page.route("**/ui/*space*.js", file)
            await page.route("**/ui/vendor/three*.js", file)
            await page.route("**/graph/stream", graph)
            await page.evaluate("osirisMapAhead()")
            await page.wait_for_timeout(900)
            out: dict[str, Any] = {"ahead": sorted(asked)}
            asked.clear()
            came.clear()
            await page.reload()
            await page.wait_for_timeout(500)
            asked.clear()
            came.clear()
            await page.evaluate("osirisMapStart().catch(() => 0), 0")
            await page.wait_for_timeout(1800)
            out |= {"asked": list(asked), "first": came[0] if came else None, "errors": errors}
            await browser.close()
            return out
    got = _run(go())
    assert "graph" not in got["ahead"] and "vendor/three.core.js" in got["ahead"] and "space.js" in got["ahead"], got
    assert got["asked"].count("graph") == 1 and got["first"] == "graph", got
