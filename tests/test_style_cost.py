"""A line that comes into a chat must not make the browser look through the whole page for a style:
what `:has()` looks for from the top of the page is named by its place, child by child."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
# these hold the chat: a search through one of them is a search through every line
_ABOVE = r"(?:html|body|:root|#app|#main|#stage(?:\.panel)?|#result|#talk-body|\.talk|\.talk-body)"


def _inside_has(css: str) -> list[tuple[str, str]]:
    out = []
    for m in re.finditer(r"([^\s,{}>+~]+):has\(", css):
        depth, at = 1, m.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(css[at], 0)
            at += 1
        out.append((m[1], css[m.end():at - 1]))
    return out


def _searches(what: str) -> bool:
    """Whether a part of it stands anywhere below, not at a named place."""
    flat = re.sub(r"\[[^\]]*\]", "", what)
    while "(" in flat:
        flat = re.sub(r"\([^()]*\)", "", flat)
    return any(not p.strip().startswith((">", "+", "~")) or
               re.search(r"[^\s>+~]\s+[^\s>+~]", p) for p in flat.split(","))


def test_no_style_looks_through_the_whole_page_at_every_line() -> None:
    assert _searches(".talk") and _searches("> #main .talk") and _searches("#a:not([hidden])")
    assert not _searches("> #main > #stage > #overlay:not([hidden])")
    found, seen = [], 0
    for sheet in sorted(STATIC.glob("*.css")):
        css = re.sub(r"/\*.*?\*/", "", sheet.read_text(), flags=re.S)
        for who, what in _inside_has(css):
            seen += 1
            if re.fullmatch(_ABOVE, who) and _searches(what):
                found.append(f"{sheet.name}: {who}:has({what})")
    assert seen > 10 and not found, found


def test_the_same_things_are_hidden_as_before(chromium_available: bool) -> None:  # noqa: F811
    if not chromium_available:
        pytest.skip("no browser")

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.evaluate("talkOpen('aaaa1111')")
            await page.wait_for_selector("#talk-body")
            out: dict[str, Any] = await page.evaluate("""() => {
              const see = (s, k) => getComputedStyle(document.querySelector(s))[k], out = {};
              const main = document.getElementById('main');
              const over = document.getElementById('overlay');
              const home = main.classList.contains('on-home'), shut = over.hidden;
              const strip = document.getElementById('entity-taxonomy-bar');
              strip.style.display = 'flex';
              for (const on of [true, false]) { main.classList.toggle('on-home', on);
                out['line ' + on] = see('.bar-divider', 'visibility'); }
              for (const open of [true, false]) { over.hidden = !open;
                out['strip ' + open] = see('#entity-taxonomy-bar', 'display');
                out['pill ' + open] = see('#repo-pill-wrap', 'display') === 'none'; }
              out.room = see('#result', 'paddingTop') + ' ' + see('#result', 'overflow');
              main.classList.toggle('on-home', home); over.hidden = shut; return out; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["errors"] == []
    assert (got["line true"], got["line false"]) == ("hidden", "visible")
    assert (got["strip true"], got["strip false"]) == ("none", "flex")
    assert got["pill true"] is True and got["pill false"] is False
    assert got["room"] == "0px hidden"
