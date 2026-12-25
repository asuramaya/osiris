# ruff: noqa: E501, E702
"""One agent's right pane is its files: find, what changed, all files as a tree, an opened file with tabs and a way back.
The server's answers are made up here (the shapes are the ones files.js names at its top)."""
from __future__ import annotations

import json
from typing import Any

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

CHANGED = {"folder": "/w/gate", "name": "gate", "root": "/w", "git": True, "branch": "new-gate", "base": "main", "more": 0, "hidden": 0, "reading": False, "changed": [
    {"path": "src/api/app.py", "state": "changed", "added": 12, "removed": 3, "when": "2026-12-25T19:02:11+00:00", "by_this_agent": True},
    {"path": "docs/NEW.md", "state": "new", "added": 20, "removed": 0, "when": None, "by_this_agent": False},
    {"path": "old/gone.txt", "state": "removed", "added": 0, "removed": 9, "when": None, "by_this_agent": None}]}
DIFF = {"kind": "edit", "state": "changed", "diffs": [{"path": "src/api/app.py", "added": 12, "removed": 3, "hunks": [{"old": 10, "new": 10, "lines": [
    " def create_app():", "-    return None",
    "+    return FastAPI(title='a very long line that has to scroll sideways instead of wrapping ' * 4)"]}]}]}
FOLDERS = {".": [("src", "folder"), ("docs", "folder"), ("README.md", "file")], "src": [("api", "folder"), ("cli.py", "file")], "src/api": [("app.py", "file")]}


def _file(path: str) -> dict[str, Any]:
    return {"kind": "text", "name": path.split("/")[-1], "path": path, "size": 40, "text": "line one\nline two\nline three\n", "page": 0, "pages": 1, "first_line": 1}


async def _stub(page: Any) -> None:
    async def route(r: Any) -> None:
        from urllib.parse import unquote
        path, _, query = r.request.url.replace("http://osiris.test", "").partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        want = unquote(q.get("path", ""))
        if path.endswith("/job1/files"):
            body: Any = CHANGED
        elif path.endswith("/files/find"):
            body = {"found": [{"path": "src/api/app.py", "name": "app.py"}, {"path": "tests/test_app.py", "name": "test_app.py"}], "more": 0} if "app" in unquote(q.get("q", "")) else {"found": [], "more": 0}
        elif path.endswith("/files/diff"):
            body = DIFF
        elif path.endswith("/job1/file"):
            assert q.get("files") == "1", "the files pane reads from the folder the agent works in"
            body = ({"kind": "folder", "path": want, "entries": [{"name": n, "kind": k, "size": 1} for n, k in FOLDERS[want]]} if want in FOLDERS else _file(want))
        else:
            await r.fallback()
            return
        await r.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    await page.route("**/sessions/job1/**", route)


MOUNT = """() => {
  const h = document.createElement('div'); h.id = 'files-host'; h.style.cssText = 'position:fixed;top:0;right:0;bottom:0;width:min(440px,100vw);overflow:auto;background:var(--bg);z-index:99999';
  document.body.appendChild(h); window.__files = filesMount(h, 'job1');
}"""


def _go(width: int, steps: Any) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await _stub(page)
            await page.evaluate(MOUNT); await page.wait_for_timeout(700)
            out = await steps(page)
            out["errors"] = errors
            await browser.close()
            return out
    return _run(go())  # type: ignore[no-any-return]


async def _basic(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    out["field"] = await q("(document.getElementById('fp-q') || {}).placeholder")
    out["changed"] = await q("[...document.querySelectorAll('#files-host .fp-sec:first-of-type .fp-row')].map(r => [r.querySelector('.fp-name').textContent, (r.querySelector('.fp-dir') || {}).textContent || '', r.querySelector('.fp-count').textContent])")
    out["tree_top"] = await q("[...document.querySelectorAll('.fp-tree > .fp-row')].map(r => r.textContent.trim())")
    await page.click("[data-fp-folder='src']"); await page.wait_for_timeout(300)
    await page.click("[data-fp-folder='src/api']"); await page.wait_for_timeout(300)
    out["tree_open"] = await q("[...document.querySelectorAll('.fp-tree .fp-row')].map(r => r.textContent.trim())")
    await page.click("[data-fp-open='src/api/app.py'][data-fp-mode='change']"); await page.wait_for_timeout(500)
    out["diff"] = await q("[...document.querySelectorAll('.df-line')].map(l => l.className.replace('df-line ', ''))")
    out["sideways"] = await q("(() => { const c = document.querySelector('.df-code'); return c.scrollWidth > c.clientWidth; })()")
    out["switch"] = await q("[...document.querySelectorAll('.fp-switch button')].map(b => b.textContent + ':' + b.getAttribute('aria-pressed'))")
    await page.click("[data-fp-mode-set='file']"); await page.wait_for_timeout(300)
    out["file"] = await q("[...document.querySelectorAll('.df-line')].length")
    out["tabs"] = await q("[...document.querySelectorAll('.fp-tab > button:first-child')].map(b => b.textContent)")
    await page.click("[data-fp-back]"); await page.wait_for_timeout(300)
    out["back"] = await q("!!document.getElementById('fp-q')")
    return out


def test_the_pane_shows_find_changed_and_a_tree_that_opens_in_place_and_a_change_with_a_switch(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _basic)
    assert not got["errors"], got["errors"]
    assert got["field"] == "Find a file"
    assert got["changed"][0][0] == "app.py" and got["changed"][0][1] == "src/api" and "+12" in got["changed"][0][2] and "\u22123" in got["changed"][0][2]
    assert "new" in got["changed"][1][2] and "removed" in got["changed"][2][2]
    assert got["tree_top"] == ["\u25B8src", "\u25B8docs", "README.md"]
    assert got["tree_open"][:5] == ["\u25BEsrc", "\u25BEapi", "app.py", "cli.py", "\u25B8docs"]   # opened in place, the others stay
    assert got["diff"] == ["ctx", "del", "add"] and got["sideways"] is True
    assert got["switch"] == ["Change:true", "File:false"]
    assert got["file"] == 3 and got["tabs"] == ["app.py"] and got["back"] is True


async def _find(page: Any) -> dict[str, Any]:
    await page.click("#fp-q"); await page.keyboard.type("app"); await page.wait_for_timeout(500)
    out: dict[str, Any] = {"hits": await page.evaluate("[...document.querySelectorAll('#fp-results .fp-row')].length")}
    out["focus"] = await page.evaluate("document.activeElement.id")
    await page.keyboard.press("ArrowDown"); await page.keyboard.press("Enter"); await page.wait_for_timeout(500)
    out["opened"] = await page.evaluate("(document.querySelector('.fp-viewhead .dg-name') || {}).title")
    return out


def test_find_keeps_the_field_and_arrows_and_enter_open_the_file(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _find)
    assert not got["errors"], got["errors"]
    assert got["hits"] == 2 and got["focus"] == "fp-q" and got["opened"] == "tests/test_app.py"


async def _chat_path(page: Any) -> dict[str, Any]:
    await page.evaluate("window.__files.open('src/cli.py', 2)"); await page.wait_for_timeout(500)
    return {"name": await page.evaluate("(document.querySelector('.fp-viewhead .dg-name') || {}).textContent"),
            "tabs": await page.evaluate("[...document.querySelectorAll('.fp-tab > button:first-child')].map(b => b.textContent)"),
            "switch": await page.evaluate("!!document.querySelector('.fp-switch')")}


def test_a_path_named_in_the_chat_opens_here_as_a_file_without_the_change_switch(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _chat_path)
    assert got["name"] == "cli.py" and got["tabs"] == ["cli.py"] and got["switch"] is False


async def _phone(page: Any) -> dict[str, Any]:
    return {"row": await page.evaluate("Math.round(document.querySelector('#files-host .fp-row').getBoundingClientRect().height)"),
            "field": await page.evaluate("Math.round(document.getElementById('fp-q').getBoundingClientRect().height)"),
            "wide": await page.evaluate("document.getElementById('files-host').scrollWidth <= document.getElementById('files-host').clientWidth")}


def test_on_a_phone_rows_and_the_field_are_thumb_high_and_nothing_runs_over(chromium_available: bool) -> None:  # noqa: F811
    got = _go(390, _phone)
    assert got["row"] >= 40 and got["field"] >= 40 and got["wide"] is True


async def _states(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    await page.evaluate("() => { const S = filesState('job1'); S.info = {folder: '/w', git: true, branch: 'b', base: 'main', changed: [], more: 0, hidden: 2, reading: false}; window.__files.refresh = window.__files.refresh; document.getElementById('files-host').innerHTML = filesHtml(S); }")
    out["joined"] = await page.evaluate("document.querySelector('#files-host .fp-sec .fp-list').textContent")
    await page.evaluate("() => { const S = filesState('job1'); S.info = {folder: null, why: 'The folder it worked in is gone.'}; document.getElementById('files-host').innerHTML = filesHtml(S); }")
    out["gone"] = await page.evaluate("document.querySelector('#files-host .fp-sec .fp-list').textContent")
    await page.evaluate("() => { const S = filesState('job1'); S.info = {folder: '/w', git: false, changed: [], more: 0, hidden: 0}; document.getElementById('files-host').innerHTML = filesHtml(S); }")
    out["nogit"] = await page.evaluate("document.querySelector('#files-host .fp-sec .fp-list').textContent")
    return out


def test_what_the_server_says_about_a_joined_folder_a_gone_one_and_no_git_is_said_in_words(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _states)
    assert "joined" in got["joined"] and "main" in got["joined"] and "2 not named" in got["joined"]
    assert got["gone"] == "The folder it worked in is gone."
    assert "not under git" in got["nogit"]
