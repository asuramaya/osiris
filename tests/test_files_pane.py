# ruff: noqa: E501, E702
"""The Files tab is a small explorer: a search field, the folder tree, and what changed under it; a file opens in the middle.
The server's answers are made up here (the shapes are the ones files.js names at its top)."""
from __future__ import annotations

import json
from typing import Any

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

CHANGED = {"folder": "/w/gate", "name": "gate", "root": "/w", "git": True, "branch": "new-gate", "base": "main", "more": 0, "hidden": 0, "reading": False, "changed": [
    {"path": "src/api/app.py", "state": "changed", "added": 12, "removed": 3, "when": "2026-12-25T19:02:11+00:00", "by_this_agent": True},
    {"path": "docs/NEW.md", "state": "new", "added": 20, "removed": 0, "when": None, "by_this_agent": False},
    {"path": "old/gone.txt", "state": "removed", "added": 0, "removed": 9, "when": None, "by_this_agent": None}]}
CHANGED["open"] = CHANGED["changed"]
COMMITS = [{"id": f"{n:040x}", "title": f"Work number {n}", "who": "Ada", "when": "2026-12-24T10:00:00+00:00"} for n in range(1, 26)]
DIFF = {"kind": "edit", "state": "changed", "diffs": [{"path": "src/api/app.py", "added": 12, "removed": 3, "hunks": [{"old": 10, "new": 10, "lines": [
    " def create_app():", "-    return None",
"+    return FastAPI(title='" + 'a very long line that has to scroll sideways ' * 6 + "')"]}]}]}
FOLDERS = {".": [("src", "folder"), ("docs", "folder"), ("README.md", "file")], "src": [("api", "folder"), ("cli.py", "file")], "src/api": [("app.py", "file")],
           "docs": [(f"page{i}.md", "file") for i in range(1, 3001)]}

WORDS = {"files": [
    {"path": "src/api/app.py", "name": "app.py", "hits": 22, "lines": [{"line": 2, "text": "def create_app(<b>):  # CREATE_APP"}, {"line": 3, "text": "create_app()"}]},
    {"path": "tests/test_app.py", "name": "test_app.py", "hits": 1, "lines": [{"line": 3, "text": "app = create_app()"}]}], "more": 4, "part": True}

SAID: list[str] = []
TREES = {"repos": [{"name": "gate", "more": 0, "trees": [
    {"id": "aaa", "name": "gate", "folder": "/w/gate", "branch": "new-gate", "main": True, "changes": 3, "agents": [{"id": "job1", "name": "Ada"}], "job": "job1"},
    {"id": "ccc", "name": "a spare one", "folder": "/w/spare", "branch": None, "main": False, "changes": 0, "agents": [], "job": "job1"},
    {"id": "bbb", "name": "second", "folder": "/w/gate/second", "branch": "other-work", "main": False, "changes": 1, "agents": [{"id": "job2", "name": "Bo"}], "job": "job2"}]}], "reading": False, "why": None}
MANY = {"on": False}      # the repository of these tests has one worktree unless a test asks for more


def _file(path: str) -> dict[str, Any]:
    return {"kind": "text", "name": path.split("/")[-1], "path": path, "size": 40, "text": "line one\nline two\nline three\n", "page": 0, "pages": 1, "first_line": 1}


async def _stub(page: Any) -> None:
    async def route(r: Any) -> None:
        from urllib.parse import unquote
        path, _, query = r.request.url.replace("http://osiris.test", "").partition("?")
        q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        want = unquote(q.get("path", ""))
        SAID.append("tree " + q.get("tree", "") + " " + path.rsplit("/", 1)[-1])
        if path.endswith("/files/worktrees"):
            body: Any = TREES if MANY["on"] else {"repos": [], "reading": False, "why": None}
        elif path.endswith("/job1/files"):
            body = CHANGED | {"tree": "aaa"} if not q.get("tree") else CHANGED | {"tree": q["tree"], "name": "second", "branch": "other-work", "folder": "/w/gate/second", "open": CHANGED["changed"][1:2]}
        elif path.endswith("/files/find"):
            body = {"found": [{"path": "src/api/app.py", "name": "app.py"}, {"path": "tests/test_app.py", "name": "test_app.py"}], "more": 0} if "app" in unquote(q.get("q", "")) else {"found": [], "more": 0}
        elif path.endswith("/files/words"):
            SAID.append("words " + unquote(q.get("q", "")))
            body = WORDS if unquote(q.get("q", "")).lower() == "create_app" else {"files": [], "more": 0, "part": False}
        elif path.endswith("/files/commits"):
            at = int(q.get("skip", "0"))
            body = {"commits": COMMITS[at:at + 20], "more": at + 20 < len(COMMITS)}
        elif "/files/commits/" in path:
            body = {"changed": [{"path": "src/cli.py", "state": "changed", "added": 4, "removed": 1}, {"path": "docs/page7.md", "state": "new", "added": 9, "removed": 0}], "more": 0, "hidden": 0}
        elif path.endswith("/files/history"):
            at = int(q.get("skip", "0"))
            SAID.append(f"history {want} {at}")
            body = {"commits": [c | ({"path": "src/old.py"} if c["id"].endswith("019") else {}) for c in COMMITS[at:at + 20]], "more": at + 20 < len(COMMITS), "next": at + 20, "hidden": 1, "part": False} if want == "src/api/app.py" else {"commits": [], "more": False, "next": 0, "hidden": 0, "part": False}
        elif path.endswith("/files/diff"):
            SAID.append("of " + want)
            SAID.append("diff " + q.get("commit", ""))
            body = DIFF
        elif path.endswith("/job1/file"):
            SAID.append(want)
            body = ({"kind": "folder", "path": want, "entries": [{"name": n, "kind": k, "size": 1} for n, k in FOLDERS[want]]} if want in FOLDERS else _file(want))
            if q.get("files") != "1":   # a path the chat named: the server says where it really lies
                body["path"] = "/w/gate/" + want if not want.startswith("/") else want
        else:
            await r.fallback()
            return
        await r.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    await page.route("**/sessions/job1/**", route)


MOUNT = """() => {
  document.querySelectorAll('.talk-chat').forEach(e => e.classList.remove('talk-chat'));
  const c = document.createElement('div'); c.className = 'talk-chat'; c.id = 'chat-host'; c.style.cssText = 'position:fixed;inset:0 440px 0 0;background:var(--bg);z-index:99998'; if (innerWidth < 720) c.style.right = 0;
  const h = document.createElement('div'); h.id = 'files-host'; h.style.cssText = 'position:fixed;top:0;right:0;bottom:0;width:min(440px,100vw);overflow:hidden;background:var(--bg);z-index:' + (innerWidth < 720 ? 99997 : 99999);
  document.body.append(c, h); window.__files = filesMount(h, 'job1');
}"""
NAMES = "[...document.querySelectorAll('#fx-tree .fx-row')].filter(r => r.querySelector('.fx-name')).map(r => r.querySelector('.fx-name').textContent)"


def _go(width: int, steps: Any) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await _stub(page)
            await page.evaluate("localStorage.removeItem('osiris.files')")
            await page.evaluate(MOUNT); await page.wait_for_selector("#fx-changes .fx-row", state="attached"); await page.wait_for_selector("#fx-tree .fx-folder", state="attached")
            out = await steps(page)
            out["errors"] = errors
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    return got  # type: ignore[no-any-return]


async def _list(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {"field": await q("document.getElementById('fp-q').placeholder")}
    out["heads"] = await q("[...document.querySelectorAll('.fx-h')].map(h => [h.querySelector('.fx-title').textContent, h.querySelector('.fx-more').textContent])")
    out["changes"] = await q("[...document.querySelectorAll('#fx-changes .fx-row[data-fp-open]')].map(r => [r.querySelector('.fx-name').textContent, r.querySelector('.fx-dir').textContent, r.querySelector('.fx-count').textContent, r.querySelector('.fx-mark').textContent])")
    out["top"] = await q(NAMES)
    await page.click("[data-fp-folder='src']"); await page.wait_for_selector("[data-fp-folder='src/api']")
    await page.click("[data-fp-folder='src/api']"); await page.wait_for_selector("#fx-tree [data-fp-open='src/api/app.py']")
    out["open"] = await q(NAMES)
    out["marks"] = await q("Object.fromEntries([...document.querySelectorAll('#fx-tree .fx-row')].map(r => [r.title, r.querySelector('.fx-mark').textContent]))")
    out["heights"] = await q("[...new Set([...document.querySelectorAll('.fx-row')].map(r => r.getBoundingClientRect().height))]")
    out["sizes"] = await q("[...new Set([...document.querySelectorAll('.fx-row *')].filter(e => e.textContent).map(e => getComputedStyle(e).fontSize))]")
    return out


def test_the_list_is_a_tree_with_the_changes_under_it_in_rows_of_one_height(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _list)
    assert got["field"] == "Find a file, or words in the files"
    assert got["heads"] == [["gate", "new-gate"], ["Changes", "3"]]
    # what this agent changed stands first, and each row says what happened to the file
    assert got["changes"] == [["app.py", "src/api", "+12\u22123", "M"], ["NEW.md", "docs", "+20", "A"], ["gone.txt", "old", "\u22129", "D"]]
    assert got["top"] == ["docs", "src", "README.md"]           # folders first, then by name
    assert got["open"] == ["docs", "src", "api", "app.py", "cli.py", "README.md"]   # opened in place
    assert got["marks"]["src"] == got["marks"]["src/api"] == got["marks"]["docs"] == "\u2022"
    assert got["marks"]["src/api/app.py"] == "M" and got["marks"]["README.md"] == ""
    assert got["heights"] == [26] and got["sizes"] == ["13px"]


async def _keys(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    at = "filesState('job1').at.tree"
    await page.focus("#fx-tree")
    for name, key in [("first", "ArrowDown"), ("second", "ArrowDown"), ("opened", "ArrowRight")]:
        await page.keyboard.press(key); out[name] = await page.evaluate(at)
    await page.wait_for_selector("[data-fp-folder='src/api']")
    for name, key in [("child", "ArrowRight"), ("parent", "ArrowLeft"), ("folded", "ArrowLeft"), ("last", "End")]:
        await page.keyboard.press(key); out[name] = [await page.evaluate(at), await page.evaluate("!!filesState('job1').open.src")]
    out["told"] = await page.evaluate("document.getElementById(document.getElementById('fx-tree').getAttribute('aria-activedescendant')).title")
    await page.keyboard.press("Enter"); await page.wait_for_selector("#fileview .df-line")
    out["file"] = await page.evaluate("document.querySelector('.fv-path').title")
    out["focus"] = await page.evaluate("document.activeElement.id")
    await page.keyboard.press("Escape"); out["closed"] = await page.evaluate("!document.getElementById('fileview')")
    return out


def test_the_arrow_keys_walk_open_and_fold_the_tree_and_enter_opens_the_file(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _keys)
    assert [got["first"], got["second"], got["opened"]] == ["docs", "src", "src"]
    assert got["child"] == ["src/api", True] and got["parent"] == ["src", True] and got["folded"] == ["src", False]
    assert got["last"][0] == got["told"] == got["file"] == "README.md"
    assert got["focus"] == "fx-tree" and got["closed"] is True   # the list keeps the keys, Escape shows the chat again


async def _large(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    await page.click("[data-fp-folder='docs']"); await page.wait_for_function("filesState('job1').dirs.docs")
    await q("LINES.io.disconnect(); LINES.io = null")   # this test presses the line itself; by itself it is read in when seen (test_lines.py)
    await q("document.getElementById('fx-tree').scrollTop = 203 * 26"); await page.wait_for_selector("[data-fx-rest='docs']")
    rest = await q("[document.querySelector('#fx-tree .fx-all').offsetHeight, document.querySelector('[data-fx-rest]').textContent]")
    await page.click("[data-fx-rest='docs']"); await page.evaluate("document.getElementById('fx-tree').scrollTop = 0")
    await q("document.getElementById('fx-tree').scrollTop = 40000"); await page.wait_for_timeout(100)
    before = await q(NAMES)
    out: dict[str, Any] = {"rest": rest, "drawn": len(before), "all": await q("document.querySelector('#fx-tree .fx-all').offsetHeight"), "sorted": before[:3]}
    await page.click(f"[data-fp-open='docs/{before[20]}']"); await page.wait_for_selector("#fileview .df-line")
    SAID.clear(); await q("window.__files.refresh()"); await page.wait_for_timeout(400)
    out["read"] = sorted(p for p in SAID if p in FOLDERS)
    out["same"] = await q(NAMES) == before and await q("document.getElementById('fx-tree').scrollTop") == 40000
    out["on"] = [before[20], await q("document.querySelector('#fx-tree .fx-row.on .fx-name').textContent")]
    # the list is taken away and drawn again, as when another tab was looked at
    await q("() => { window.__files.destroy(); window.__files = filesMount(document.getElementById('files-host'), 'job1'); }"); await page.wait_for_timeout(300)
    out["again"] = await q("document.getElementById('fx-tree').scrollTop")
    return out


def test_thousands_of_files_are_drawn_by_the_screenful_and_nothing_jumps_when_read_again(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _large)
    assert got["rest"] == [204 * 26, "Reading 2800 more…"]      # a folder of thousands does not bury the others
    assert got["all"] == 3003 * 26 and got["drawn"] < 80
    assert [int(n[4:-3]) for n in got["sorted"]] == list(range(int(got["sorted"][0][4:-3]), int(got["sorted"][0][4:-3]) + 3))   # 2 before 10
    assert got["read"] == [".", "docs"] and got["same"] is True and got["on"][0] == got["on"][1] and got["again"] == 40000


async def _line(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    share = "document.querySelector('[data-fx-part=tree]').offsetHeight"
    out: dict[str, Any] = {"start": await q(share)}
    b = await page.locator(".fx-line").bounding_box()
    await page.mouse.move(b["x"] + 50, b["y"] + 3); await page.mouse.down(); await page.mouse.move(b["x"] + 50, b["y"] - 150, steps=4); await page.mouse.up()
    out["dragged"] = await q(share)
    await page.focus(".fx-line"); await page.keyboard.press("ArrowDown"); out["key"] = await q(share)
    kept = await q("JSON.parse(localStorage.getItem('osiris.files')).share")
    await page.click("[data-fx-fold='changes']")
    out["shut"] = await q("[document.getElementById('fx-changes').offsetHeight, document.querySelector('.fx-line').offsetHeight, document.querySelector('[data-fx-fold=changes]').getAttribute('aria-expanded')]")
    await q("() => { window.__files.destroy(); window.__files = filesMount(document.getElementById('files-host'), 'job1'); }")
    out["kept"] = [await q("document.getElementById('fx-changes').offsetHeight"), abs(await q("filesKept().share") - kept) < .001]
    return out


def test_the_line_between_the_parts_is_dragged_or_moved_by_key_and_both_parts_fold(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _line)
    assert got["start"] - 170 < got["dragged"] < got["start"] - 130 and got["key"] > got["dragged"] + 10
    assert got["shut"] == [0, 0, "false"] and got["kept"] == [0, True]


async def _find(page: Any) -> dict[str, Any]:
    await page.click("#fp-q"); await page.keyboard.type("app"); await page.wait_for_selector("#fx-tree [data-fp-open='tests/test_app.py']")
    out: dict[str, Any] = {"hits": await page.evaluate("[...document.querySelectorAll('#fx-tree .fx-row[data-fp-open] .fx-name')].map(n => n.textContent)"), "focus": await page.evaluate("document.activeElement.id"),
                           "changes": await page.evaluate("[document.querySelectorAll('#fx-changes .fx-row').length, document.querySelector('.fx-n').textContent]")}
    await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowDown"); await page.keyboard.press("Enter"); await page.wait_for_selector("#fileview .df-line")
    out["opened"] = await page.evaluate("document.querySelector('.fv-path').title")
    await page.focus("#fp-q"); await page.keyboard.press("Escape")
    out["back"] = await page.evaluate(NAMES)
    return out


def test_the_search_filters_both_parts_and_the_keys_open_what_it_found(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _find)
    assert got["hits"] == ["app.py", "test_app.py"] and got["focus"] == "fp-q" and got["changes"] == [1, "1 of 3"]
    assert got["opened"] == "tests/test_app.py" and got["back"] == ["docs", "src", "README.md"]


async def _middle(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    await page.click("#fx-changes [data-fp-open='src/api/app.py']"); await page.wait_for_selector("#fileview .df-line.add")
    out["inside"] = await q("document.getElementById('fileview').parentNode.id")
    out["list"] = await q("[document.querySelectorAll('#fx-changes .fx-row[data-fp-open]').length, document.querySelector('#fx-changes .fx-row.on').title]")
    out["diff"] = await q("[...document.querySelectorAll('#fileview .df-line')].map(l => l.className.replace('df-line ', ''))")
    out["sideways"] = await q("(() => { const c = document.querySelector('.fv-body'); return c.scrollWidth > c.clientWidth; })()")
    out["switch"] = await q("[...document.querySelectorAll('.fp-switch button')].map(b => b.textContent + ':' + b.getAttribute('aria-pressed'))")
    await page.click("[data-fv-mode='file']"); out["file"] = await q("[...document.querySelectorAll('#fileview .df-line')].map(l => l.dataset.n)")
    # a path the chat named is the same file as in the list, and has no change to switch to when it is not changed
    await q("fileOpen('job1', 'src/cli.py', {line: 2, from: 'chat'})"); await page.wait_for_selector("#fileview .df-line.hit")
    out["chat"] = await q("({title: document.querySelector('.fv-path').title, hit: document.querySelector('.df-line.hit').dataset.n, sw: !!document.querySelector('.fp-switch'), own: filesState('job1').view.own, focus: document.activeElement.id})")
    await q("fileOpen('job1', '/w/other.py', {line: 1})"); await page.wait_for_selector("#fileview .df-line.hit"); out["outside"] = await q("[document.querySelector('.fv-path').title, filesState('job1').view.own]"); await q("fileCloseTab('job1', '/w/other.py')")
    await q("fileOpen('job1', 'note.txt', {text: '<b>not sent</b>'})")
    out["given"] = await q("[document.querySelector('.fv-body').textContent, !!document.querySelector('.fv-body b'), !!document.querySelector('[data-fv-copy]')]")
    out["tabs"] = await q("filesTabs('job1').map(t => [t.name, t.on])")
    await q("fileCloseTab('job1', filesTabs('job1')[2].key)"); out["next"] = await q("filesTabs('job1').map(t => [t.name, t.on])")
    for i in range(1, 11):
        await q(f"fileOpen('job1', 'docs/page{i}.md', {{own: true}})")
    out["most"] = await q("filesTabs('job1').map(t => t.name)")
    await page.keyboard.press("Escape"); out["closed"] = await q("[!document.getElementById('fileview'), filesTabs('job1').length, filesTabs('job1').some(t => t.on)]")
    return out


def test_a_file_opens_in_the_middle_with_its_change_and_the_list_stays(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _middle)
    assert got["inside"] == "chat-host" and got["list"] == [3, "src/api/app.py"]
    assert got["diff"] == ["ctx", "del", "add"] and got["sideways"] is True
    assert got["switch"] == ["Change:true", "File:false", "History:false"] and got["file"] == ["1", "2", "3"]
    assert got["chat"] == {"title": "src/cli.py", "hit": "2", "sw": True, "own": True, "focus": "fileview"}
    assert got["outside"] == ["/w/other.py", False]
    assert got["given"] == ["<b>not sent</b>", False, False]      # shown as text, and there is no path to copy
    assert got["tabs"] == [["app.py", False], ["cli.py", False], ["note.txt", True]] and got["next"] == [["app.py", False], ["cli.py", True]]
    assert got["most"] == [f"page{i}.md" for i in range(3, 11)] and got["closed"] == [True, 8, False]


async def _phone(page: Any) -> dict[str, Any]:
    out = {"row": await page.evaluate("[...new Set([...document.querySelectorAll('.fx-row, .fx-h button:not([hidden])')].map(r => r.getBoundingClientRect().height))]"),
           "field": await page.evaluate("document.getElementById('fp-q').getBoundingClientRect().height"),
           "wide": await page.evaluate("[...document.querySelectorAll('#files-host, .fx-scroll')].every(e => e.scrollWidth <= e.clientWidth)")}
    await page.evaluate("fileOpen('job1', 'src/api/app.py', {own: true, mode: 'change', from: 'list'})"); await page.wait_for_selector("#fileview .df-line.add")
    out["covers"] = await page.evaluate("[document.getElementById('fileview').offsetWidth, document.documentElement.scrollWidth, document.querySelector('.fv-back').offsetHeight]")
    await page.click(".fv-back"); out["back"] = await page.evaluate("!document.getElementById('fileview')")
    return out


def test_on_a_phone_rows_are_thumb_high_and_the_file_covers_the_chat(chromium_available: bool) -> None:  # noqa: F811
    got = _go(390, _phone)
    assert got["row"] == [40] and got["field"] >= 40 and got["wide"] is True
    assert got["covers"] == [390, 390, 40] and got["back"] is True


async def _touch(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    await q("document.getElementById('chat-host').style.display = 'none'")   # on a phone one thing is shown at a time
    cdp = await page.context.new_cdp_session(page); await cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    high = "['tree', 'changes'].map(p => document.getElementById('fx-' + p).clientHeight)"
    at = await q("document.querySelector('.fx-line').getBoundingClientRect().top + 3")
    out: dict[str, Any] = {"before": await q(high)}
    # a finger comes down a little above the line, not on it
    for kind, y in [("touchStart", at - 9), *[("touchMove", at - 9 - n * 10) for n in range(1, 9)], ("touchEnd", None)]:
        await cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [] if y is None else [{"x": 200, "y": y}]})
    await page.wait_for_timeout(200); out["after"] = await q(high)
    return out


def test_a_finger_moves_the_line_on_a_phone(chromium_available: bool) -> None:  # noqa: F811
    got = _go(390, _touch)
    assert got["after"][0] < got["before"][0] - 40 and got["after"][1] > got["before"][1] + 40


async def _short(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    look = "['tree', 'changes'].map(p => document.querySelector(`[data-fx-fold=${p}]`).getAttribute('aria-expanded')).concat(document.querySelector('.fx-line').hidden)"
    await q("document.getElementById('chat-host').style.display = 'none'")
    out: dict[str, Any] = {"tall": await q(look)}
    await q("document.getElementById('files-host').style.height = '300px'"); await page.wait_for_timeout(200); out["short"] = await q(look)
    await page.click("[data-fx-fold=changes]"); out["other"] = await q(look); out["rows"] = await q("document.getElementById('fx-changes').clientHeight >= 120")
    await page.click("[data-fx-fold=changes]"); out["back"] = await q(look)
    await q("document.getElementById('files-host').style.height = 'auto'"); await page.wait_for_timeout(200); out["again"] = await q(look)
    return out


def test_on_a_short_screen_one_part_is_open_at_a_time(chromium_available: bool) -> None:  # noqa: F811
    got = _go(390, _short)
    both, tree, changes = ["true", "true", False], ["true", "false", True], ["false", "true", True]
    assert got["tall"] == both and got["short"] == tree and got["other"] == changes and got["rows"] is True
    assert got["back"] == tree and got["again"] == both


async def _leave(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    await page.focus("#fx-changes"); await page.keyboard.press("Home"); await page.keyboard.press("Enter"); await page.wait_for_selector("#fileview .df-line")
    await page.focus("#fileview"); await page.keyboard.press("Escape"); out["escape"] = await q("[!!document.getElementById('fileview'), document.activeElement.id]")
    await page.keyboard.press("Enter"); await page.wait_for_selector("#fileview"); await page.focus(".fv-back"); await page.keyboard.press("Enter"); out["back"] = await q("document.activeElement.id")
    await page.focus("#fx-tree"); await page.keyboard.press("Home"); first = "filesState('job1').at.tree"
    await page.keyboard.press("s"); out["letter"] = await q(first); await page.keyboard.press("#"); out["none"] = await q(first) == out["letter"]
    return out


def test_the_keyboard_goes_back_to_the_list_and_a_letter_finds_a_name(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _leave)
    assert got["escape"] == [False, "fx-changes"] and got["back"] == "fx-changes"
    assert got["letter"].startswith("s") and got["none"] is True


async def _tabs(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    await q("talkOpenProject('osiris', false); TALK.project = null")   # the page first opens Global; this test stands in an agent's chat
    await page.wait_for_selector("#chat-host", state="attached")
    await q("""() => { TALK.job = 'job1'; TALK.sub = null; TALK.about = {id: 'job1', name: 'Agent'}; document.getElementById('chat-host').prepend(document.getElementById('talk-strip')); talkStripPaint(true); }""")
    await q("fileOpen('job1', 'src/<b>.py', {own: true})"); await q("fileOpen('job1', 'src/cli.py', {own: true})"); await page.wait_for_selector("#fileview .df-line")
    look = "[...document.querySelectorAll('.fv-tab')].map(t => [t.querySelector('.fv-tabname').textContent, t.hasAttribute('data-on')])"
    out: dict[str, Any] = {"two": await q(look), "under": await q("document.getElementById('fileview').getBoundingClientRect().top >= document.getElementById('talk-strip').getBoundingClientRect().bottom - 1")}
    await page.click(".fv-tabname >> nth=0"); out["first"] = await q(look)
    await page.click(".fv-x >> nth=0"); out["left"] = [await q(look), await q("document.activeElement.id")]
    await page.click(".fv-x >> nth=0"); out["none"] = [await q(look), await q("!!document.getElementById('fileview')"), await q("document.activeElement.id === 'fx-changes' || document.activeElement.tagName === 'TEXTAREA'")]
    await q("for (let n = 0; n < 10; n++) fileOpen('job1', 'f' + n + '.py', {own: true})"); out["most"] = await q("filesTabs('job1').map(t => t.name)")
    return out


def test_every_opened_file_is_a_tab_with_an_x_and_there_are_at_most_eight(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _tabs)
    assert got["two"] == [["<b>.py", False], ["cli.py", True]] and got["under"] is True
    assert got["first"] == [["<b>.py", True], ["cli.py", False]] and got["left"] == [[["cli.py", True]], "fileview"]
    assert got["none"] == [[], False, True] and got["most"] == [f"f{n}.py" for n in range(2, 10)]


async def _commits(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    rows = "[...document.querySelectorAll('#fx-changes .fx-row')].map(r => r.textContent)"
    await page.wait_for_function("filesState('job1').commits")
    out: dict[str, Any] = {"rows": (await q(rows))[:6]}
    await page.focus("#fx-changes"); await q("filesState('job1').at.changes = 'old/gone.txt'")
    await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowRight"); await page.wait_for_selector("[data-fx-of]")
    out["files"] = await q("[...document.querySelectorAll('[data-fx-of]')].map(r => r.textContent)")
    seen = "(() => { const b = document.querySelector('.fx-by').getBoundingClientRect(), w = document.querySelector('.fx-who').getBoundingClientRect(); return w.top < b.bottom - 1 && w.right <= b.right + 1; })()"
    out["told"] = await q("document.querySelector('[data-fx-commit]').title")
    out["by"] = [await q("document.querySelector('.fx-by').textContent"), await q(seen)]
    await q("() => { filesState('job1').commits.list[0].who = 'architect of infinity '.repeat(6); window.__files.paint(); }"); out["by"].append(await q(seen))
    await page.keyboard.press("ArrowRight"); SAID.clear(); await page.keyboard.press("Enter"); await page.wait_for_selector("#fileview .df-line.add")
    out["asked"] = [s for s in SAID if s.startswith("diff")]
    out["head"] = await q("[document.querySelector('.fv-path').title, document.querySelector('.fv-size').textContent]")
    out["on"] = await q("[...document.querySelectorAll('#fx-changes .on')].map(r => !!r.dataset.fxOf)")
    # the same file as it is now is another tab
    await q("fileOpen('job1', 'src/cli.py', {own: true})"); out["tabs"] = await q("filesTabs('job1').map(t => [t.name, t.on])")
    await page.keyboard.press("Escape"); await page.focus("#fx-changes")
    await page.keyboard.press("ArrowLeft"); await page.keyboard.press("ArrowLeft"); out["folded"] = await q("document.querySelectorAll('[data-fx-of]').length")
    await page.keyboard.press("End"); await page.keyboard.press("Enter"); await page.wait_for_function("filesState('job1').commits.list.length > 20")
    out["all"] = await q("[filesState('job1').commits.list.length, !!document.querySelector('[data-fx-earlier]')]")
    await q("window.__files.refresh()"); await page.wait_for_timeout(300); out["kept"] = await q("filesState('job1').commits.list.length")
    return out


def test_under_the_changes_stand_the_last_commits_each_opening_to_its_files(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _commits)
    assert got["rows"][3] == "Commits" and got["rows"][4].startswith("Work number 1") and "Ada" not in got["rows"][4]   # the row has the time, the title who
    assert got["told"].startswith("Work number 1, Ada, ") and "2026" in got["told"]
    assert got["by"][0].endswith("Ada") and "2026" in got["by"][0] and got["by"][1:] == [True, False]   # whole, or not at all
    assert got["files"] == ["cli.pysrc+4\u22121M", "page7.mddocs+9A"]
    assert got["asked"] == ["diff " + COMMITS[0]["id"]] and got["head"] == ["src/cli.py", "Work number 1"] and got["on"] == [True]
    assert got["tabs"] == [["cli.py", False], ["cli.py", True]] and got["folded"] == 0
    assert got["all"] == [25, False] and got["kept"] == 25


async def _states(page: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, info in {"joined": {"folder": "/w", "git": True, "changed": [], "open": [], "open_hidden": 2}, "gone": {"folder": None, "why": "The folder it worked in is gone."}, "nogit": {"folder": "/w", "git": False, "changed": []}}.items():
        await page.evaluate("i => { filesState('job1').info = i; window.__files.paint(); }", info)
        out[name] = await page.evaluate("document.getElementById('fx-changes').textContent")
    return out


def test_what_the_server_says_about_a_finished_folder_a_gone_one_and_no_git_is_said_in_words(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _states)
    assert "Everything is committed." in got["joined"] and "2 not named" in got["joined"]
    assert got["gone"] == "The folder it worked in is gone."
    assert "Not under git" in got["nogit"]


async def _quiet(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    names = [".pytest_cache", "__pycache__", "node_modules", ".venv", ".github", ".claude", "admin", "core", "fleet"]
    await page.evaluate("""n => { const S = filesState('job1'); S.dirs['.'] = {entries: n.map(name => ({name, kind: 'folder'})).concat([{name: '.gitignore', kind: 'file'}, {name: 'cache', kind: 'file'}])};
      S.dirs.core = {entries: [{name: '__pycache__', kind: 'folder'}, {name: 'a.py', kind: 'file'}]}; window.__files.paint(); }""", names)
    out: dict[str, Any] = {"first": await q(NAMES)}
    await q("() => { filesState('job1').open.core = true; window.__files.paint(); }"); out["inside"] = await q(NAMES)
    await page.focus("#fx-tree"); await page.keyboard.press("End"); await page.keyboard.press("Enter"); out["all"] = await q(NAMES)
    await page.click("[data-fx-quiet]"); out["again"] = await q(NAMES)
    out["high"] = await q("document.querySelector('[data-fx-quiet]').offsetHeight")
    await page.fill("#fp-q", "app"); await page.wait_for_function("filesState('job1').found"); out["finding"] = await q("!!document.querySelector('[data-fx-quiet]')")
    return out


def test_caches_and_packages_are_left_out_of_the_tree_until_asked_for(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _quiet)
    files = [".gitignore", "cache"]
    assert got["first"] == ["admin", ".claude", "core", "fleet", ".github", *files, "Show 4 hidden"]   # a dot does not count
    assert got["inside"] == ["admin", ".claude", "core", "a.py", "fleet", ".github", *files, "Show 5 hidden"] == got["again"]
    assert got["all"] == ["__pycache__", "admin", ".claude", "core", "__pycache__", "a.py", "fleet", ".github", "node_modules", ".pytest_cache", ".venv", *files, "Hide 5 hidden"]
    assert got["high"] == 26 and got["finding"] is False


async def _called(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    stored, long = "/w/gate/.osiris-pasted/d-" + "a" * 24 + ".csv", "Minutes of the <b>long</b> meeting about the bridge and the river, last version.csv"
    async def sent(r: Any) -> None:
        await r.fulfill(status=200, content_type="application/json", body=json.dumps(_file(stored) | {"path": stored, "given_name": long}))
    await page.route("**/sessions/job1/file?*osiris-pasted*", sent)
    await page.evaluate("p => fileOpen('job1', p, {})", stored); await page.wait_for_function("filesState('job1').view.called")
    await page.wait_for_selector("#fileview .df-line")
    return {"tab": await q("filesTabs('job1').map(t => [t.name, t.path])[0]"), "head": await q("[document.querySelector('.fv-path').title, document.querySelector('.fv-path').textContent]"),
            "read": await q("filesTabsHtml('job1').replace(/data-fv-[a-z]+=\"[^\"]*\"/g, '') + document.querySelector('.fv-head').outerHTML"), "long": long}


def test_a_sent_document_is_called_by_its_own_name_in_its_tab_and_above_it(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1280, _called)
    assert got["tab"][1] == got["long"] and got["tab"][0].startswith("Minutes of") and got["tab"][0].endswith("sion.csv") and len(got["tab"][0]) == 28
    assert got["head"][0] == got["long"] and got["head"][1].endswith("sion.csv")
    assert "aaaa" not in got["read"] and "osiris-pasted" not in got["read"] and "<b>" not in got["read"]   # the stored name is read nowhere


async def _worktrees(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    await page.wait_for_selector("[data-fx-pick]")
    says = "[document.querySelector('.fx-pick .fx-tname').textContent, document.querySelector('.fx-pick .fx-more').textContent]"
    out["first"] = await q(says)
    await page.click("[data-fp-folder='src']"); await page.wait_for_selector("[data-fp-folder='src/api']")
    await page.click("[data-fx-pick]")
    out["list"] = await q("[...document.querySelectorAll('.fx-tree')].map(t => [...t.children].map(c => c.textContent))")
    out["marked"] = await q("[...document.querySelectorAll('.fx-tree[aria-current]')].map(t => t.dataset.fxTree)")
    out["focus"] = await q("document.activeElement.dataset.fxTree")
    await page.keyboard.press("Escape"); out["shut"] = await q("[document.querySelector('.fx-trees').hidden, document.activeElement.hasAttribute('data-fx-pick')]")
    await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowDown")
    SAID.clear()
    await page.keyboard.press("Enter")
    await page.wait_for_function("document.querySelector('.fx-pick .fx-tname').textContent === 'second' && document.querySelector('#fx-tree .fx-folder') && document.querySelectorAll('#fx-changes [data-fp-open]').length === 1")
    out["second"], out["folders"] = await q(says), await q(NAMES)
    out["asked"] = sorted({s.split()[1] for s in SAID if s.startswith("tree ") and not s.endswith("worktrees")})
    await page.click("#fx-tree [data-fp-open='README.md']"); await page.wait_for_selector("#fileview .df-line")
    out["head"] = await q("[document.querySelector('.fv-path').title, document.querySelector('.fv-tree').textContent]")
    out["here"] = await q("fileHere()")
    out["image"] = await q("fileUrl({ path: 'a.png', own: true, tree: 'bbb' }, 'job1', true)") if await q("typeof fileUrl === 'function'") else None
    await page.click("[data-fx-pick]"); await page.click("[data-fx-tree='aaa']")
    await page.wait_for_function("document.querySelector('.fx-pick .fx-tname').textContent === 'gate'")
    out["back"], out["marked_row"] = await q(NAMES), await q("document.querySelectorAll('#fx-tree .fx-row.on').length")
    await page.click("#fx-tree [data-fp-open='README.md']"); await page.wait_for_function("filesState('job1').tabs.length === 2")
    out["two"] = await q("filesState('job1').tabs.map(t => [t.path, t.tree])")
    # a whole path the chat names is found in the worktree it lies in, the innermost one
    out["placed"] = await q("['/w/gate/a/b.py', '/w/gate/second/a/b.py', '/w/spare/x', '/elsewhere/x'].map(p => { const r = filesPlace(filesState('job1'), p); return r && [r.tree, r.path]; })")
    return out


def test_the_switch_names_every_worktree_and_shows_the_chosen_one(chromium_available: bool) -> None:  # noqa: F811
    MANY["on"] = True
    try:
        got = _go(1500, _worktrees)
    finally:
        MANY["on"] = False
    assert got["first"] == ["gate", "new-gate"]
    assert got["list"] == [["gate", "3 changed", "new-gate \u00b7 works here"], ["second", "1 changed", "other-work \u00b7 Bo"], ["a spare one", "", "no branch"]]
    assert got["marked"] == ["aaa"] and got["focus"] == "aaa" and got["shut"] == [True, True]
    assert got["second"] == ["second", "other-work"] and got["folders"] == ["docs", "src", "README.md"]
    assert got["asked"] == ["bbb"]      # nothing of the first is read for the second
    assert got["head"] == ["README.md", "in second"] and got["here"]["pt"] == "bbb"
    # the first is as it was left: its folder is open, and the file of the other one is not marked in it
    assert got["back"] == ["docs", "src", "api", "cli.py", "README.md"] and got["marked_row"] == 0
    assert got["two"] == [["README.md", "bbb"], ["README.md", ""]]
    assert got["placed"] == [["", "a/b.py"], ["bbb", "a/b.py"], ["ccc", "x"], None]


async def _project(page: Any) -> dict[str, Any]:
    async def answer(r: Any) -> None:
        await r.fulfill(status=200, content_type="application/json", body=json.dumps(TREES))
    await page.route("**/worktrees?project=*", answer)
    await page.evaluate("""() => { window.went = []; window.openDetails = (o, f) => went.push([o, f]);
      const h = document.getElementById('files-host'); window.__files.destroy(); h.innerHTML = ''; window.__all = filesTreesMount(h, 'gate'); }""")
    await page.wait_for_selector(".fx-project .fx-tree")
    out: dict[str, Any] = {"names": await page.evaluate("[...document.querySelectorAll('.fx-project .fx-tname')].map(t => t.textContent)")}
    await page.click("[data-fx-tree='ccc']"); await page.click("[data-fx-tree='bbb']")
    out["went"] = await page.evaluate("window.went")
    out["shown"] = await page.evaluate("[filesState('job1').tree, filesState('job2').tree]")
    return out


def test_a_project_shows_all_its_worktrees_and_opens_one_with_who_works_there(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _project)
    assert got["names"] == ["gate", "second", "a spare one"]
    assert got["went"] == [["agent:job1", "files"], ["agent:job2", "files"]]
    assert got["shown"] == ["ccc", ""]      # where nobody works it is read through an agent of the repository


async def _draft(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    await q("""() => { window.handed = []; window.fileEditor = (host, v, job) => { handed.push([v.path, job, host.className]); v.editing = true; host.innerHTML = '<textarea id="ed"></textarea>'; host.firstChild.value = v.draft || v.data.text; document.querySelector('.fv-tools').innerHTML = '<button id="ed-save">Save</button>'; }; }""")
    await page.click("#fx-tree [data-fp-open='README.md']"); await page.wait_for_selector("#ed")
    await page.fill("#ed", "my words"); await q("filesState('job1').view.draft = 'my words'; fileTold(); filePaint()")
    out: dict[str, Any] = {"kept": await q("document.getElementById('ed').value")}
    out["tabs"] = await q("filesTabs('job1').map(t => [t.dirty, t.asked])")
    # a save makes the file a changed one: the switch appears, the editor and its buttons stay
    await q("() => { const S = filesState('job1'); S.info = Object.assign({}, S.info, { open: S.info.open.concat([{ path: 'README.md', state: 'changed', added: 1, removed: 0 }]) }); filePaint(); }")
    out["saved"] = await q("[document.querySelectorAll('[data-fv-mode]').length, !!document.getElementById('ed-save'), document.getElementById('ed').value]")
    await page.click("[data-fv-mode='change']"); out["in_change"] = await q("[!!document.getElementById('ed-save'), !!document.getElementById('ed')]"); await page.click("[data-fv-mode='file']"); await page.wait_for_selector("#ed-save"); await q("handed.pop()")
    await q("fileCloseTab('job1', filesTabs('job1')[0].key)"); out["asked"] = await q("filesTabs('job1').map(t => t.asked)")
    await q("fileOpen('job1', 'src/cli.py', { own: true })"); await page.wait_for_function("handed.length === 2")
    await q("fileOpen('job1', 'README.md', { own: true })"); await page.wait_for_function("handed.length === 3")
    out["again"] = await q("document.getElementById('ed').value")
    await q("fileCloseTab('job1', filesTabs('job1')[0].key)"); out["left"] = await q("filesTabs('job1').length")
    out["handed"] = await q("handed")
    return out


def test_an_editor_takes_over_a_text_file_and_words_not_saved_are_not_lost(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _draft)
    assert got["kept"] == got["again"] == "my words" and got["tabs"] == [[True, False]]
    assert got["saved"] == [3, True, "my words"] and got["in_change"] == [False, False]
    assert got["asked"] == [True] and got["left"] == 1      # the first click asks, the second closes
    assert got["handed"][0][:2] == ["README.md", "job1"] and "fv-body" in got["handed"][0][2]


async def _folders(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {"button": await q("document.querySelector('[data-fx-foldall]').hidden")}
    again = "() => { window.__files.destroy(); FILES.by = {}; window.__files = filesMount(document.getElementById('files-host'), 'job1'); }"
    await page.click("[data-fp-folder='src']"); await page.wait_for_selector("[data-fp-folder='src/api']")
    await page.click("[data-fp-folder='src/api']"); await page.wait_for_selector("#fx-tree [data-fp-open='src/api/app.py']")
    # the page is opened anew: the same folders are open
    await q(again); await page.wait_for_selector("#fx-tree [data-fp-open='src/api/app.py']"); out["anew"] = await q(NAMES)
    await page.click("#fx-tree [data-fp-open='src/api/app.py']"); await page.wait_for_selector("#fileview .df-line")
    await page.click("[data-fp-folder='src/api']")
    marked = "[...document.querySelectorAll('#fx-tree .fx-row.on, #fx-tree .fx-row.inside')].map(r => r.className.match(/\\b(on|inside)\\b/)[0] + ' ' + r.querySelector('.fx-name').textContent)"
    out["shut"] = await q(marked)
    out["button_open"] = await q("document.querySelector('[data-fx-foldall]').hidden")
    await page.click("[data-fx-foldall]"); out["folded"], out["marked"] = await q(NAMES), await q(marked)
    out["gone"] = await q("[document.querySelector('[data-fx-foldall]').hidden, document.activeElement.id]")
    # a file opened from somewhere else is found in the tree
    await q("fileOpen('job1', '/w/gate/src/api/app.py', {})"); await page.wait_for_selector("#fx-tree .fx-row.on"); out["found"] = [await q(NAMES), await q(marked)]
    await q("fileOpen('job1', 'node_modules/x/y.js', { own: true })"); out["not_there"] = await q(NAMES)
    await page.click("[data-fx-foldall]"); await q(again); await page.wait_for_selector("#fx-tree .fx-folder"); await page.wait_for_function("!!filesState('job1').info"); out["last"] = await q(NAMES)
    await q("() => { filesState('job1').dirs['.'] = {entries: [{name: 'build', kind: 'folder', ignored: true}, {name: 'src', kind: 'folder'}]}; window.__files.paint(); }")
    out["ignored"] = await q("[...document.querySelectorAll('#fx-tree .fx-row')].map(r => [r.title, r.classList.contains('ignored')])")
    return out


def test_folders_stay_open_the_open_file_is_marked_and_all_fold_at_once(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _folders)
    whole = ["docs", "src", "api", "app.py", "cli.py", "README.md"]
    assert got["button"] is True and got["button_open"] is False and got["anew"] == whole
    assert got["shut"] == ["inside api"]                 # in a shut folder, the folder is marked
    assert got["folded"] == ["docs", "src", "README.md"] and got["marked"] == ["inside src"] and got["gone"] == [True, "fx-tree"]
    assert got["found"] == [whole, ["on app.py"]] and got["not_there"] == whole
    assert got["last"] == ["docs", "src", "README.md"]
    assert got["ignored"] == [["build (left out of git)", True], ["src", False]]


async def _folders_by_tree(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    await page.wait_for_selector("[data-fx-pick]"); await page.click("[data-fp-folder='src']"); await page.wait_for_selector("[data-fp-folder='src/api']")
    await page.click("[data-fx-pick]"); await page.click("[data-fx-tree='bbb']"); await page.wait_for_function("document.querySelector('.fx-pick .fx-tname').textContent === 'second' && document.querySelector('#fx-tree .fx-folder')")
    await page.click("[data-fp-folder='docs']"); await page.wait_for_function("filesState('job1').dirs.docs")
    return {"kept": await q("JSON.parse(localStorage.getItem('osiris.folders'))")}


def test_open_folders_are_kept_for_each_worktree_apart(chromium_available: bool) -> None:  # noqa: F811
    MANY["on"] = True
    try:
        got = _go(1500, _folders_by_tree)
    finally:
        MANY["on"] = False
    assert got["kept"] == [["bbb", ["docs"]], ["aaa", ["src"]]]


def _edit(n: int, path: str, *lines: str, ok: bool = True) -> dict[str, Any]:
    return {"kind": "step", "id": f"e{n}", "at": f"2026-12-25T10:0{n}:00Z", "tool": {"name": "Edit", "summary": path, "ok": ok, "ended": f"2026-12-25T10:0{n}:01Z", "view": {"kind": "edit", "diffs": [
        {"path": path, "added": sum(ln[0] == "+" for ln in lines), "removed": sum(ln[0] == "-" for ln in lines), "hunks": [{"old": 1, "new": 1, "lines": [" line one", *lines]}]}]}}}


STEPS = [_edit(1, "/w/gate/src/cli.py", "-old", "+new"), _edit(2, "/w/gate/src/api/app.py", "+more"), _edit(3, "/w/gate/src/cli.py", "+later"), _edit(4, "/w/gate/README.md", "+never", ok=False)]
CHAT = """items => { TALK.job = 'job1'; TALK.project = null; TALK.sub = null; TALK.items = items; window.went = []; window.talkGoTo = id => went.push(id);
  let c = document.getElementById('chat-steps'); if (!c) { c = document.createElement('div'); c.id = 'chat-steps'; c.className = 'talk talk-body'; document.getElementById('chat-host').append(c); }
  c.innerHTML = talkStretchHtml({ kind: 'stretch', id: items[0].id, items }); }"""


async def _chat(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    head = "[document.querySelector('.fv-path').textContent, document.querySelector('.fv-size').textContent.split(',')[0], !!document.querySelector('[data-fv-place]'), [...document.querySelectorAll('[data-fv-mode]')].map(b => b.getAttribute('aria-pressed'))]"
    lines = "[...document.querySelectorAll('#fileview .df-line')].map(l => l.textContent)"
    await page.evaluate(CHAT, STEPS)
    out: dict[str, Any] = {"line": await q("document.querySelector('.st-files').textContent")}
    # one step: its short change stays in the chat, and the name above it opens the same change in the middle
    await q("document.querySelector('.talk-stretch').open = true"); await page.click("#chat-steps details.st[data-item='e1'] > summary")
    await page.click("#chat-steps [data-st-change='e1']"); await page.wait_for_selector("#fileview .df-line")
    await page.wait_for_function("filesState('job1').view.own")
    out["one"], out["lines"], out["short"] = await q(head), await q(lines), await q("document.querySelectorAll('#chat-steps .df-l').length")
    await page.click("[data-fv-mode='file']"); await page.wait_for_function("document.querySelector('#fileview .df-line.hit')"); out["file"], out["hit"] = await q(lines), await q("document.querySelector('#fileview .df-line.hit').textContent")
    # the way back is there on both sides of the switch
    out["both"] = await q("!!document.querySelector('[data-fv-place]')"); await page.click("[data-fv-mode='change']"); await page.click("[data-fv-place]"); out["back"] = await q("[window.went, !!document.getElementById('fileview'), filesTabs('job1').length]")
    # the same file from the tree is the same tab
    await q("fileOpen('job1', 'src/cli.py', { own: true, from: 'list', mode: 'file' })"); await page.wait_for_selector("#fileview .df-line"); out["same"] = await q("[filesTabs('job1').length, !!document.querySelector('[data-fv-place]')]")
    await page.keyboard.press("Escape"); await q("fileClose()")
    # all of a stretch: one tab, each file once with what every step did, and the summary does not fold
    was = await q("document.querySelector('.talk-stretch').open")
    await page.click(".st-files"); await page.wait_for_selector("#fileview .fv-file")
    out["kept"] = await q("document.querySelector('.talk-stretch').open") == was
    out["set"] = await q("[...document.querySelectorAll('.fv-file')].map(h => h.textContent)"); out["set_lines"], out["set_head"] = await q(lines), await q(head)
    await page.keyboard.press("Shift+Tab"); await page.click("[data-fv-file='1']"); await page.wait_for_function("filesState('job1').view.own"); out["from_set"] = [await q("document.querySelector('.fv-path').textContent"), await q(lines)]
    out["tabs"] = await q("filesTabs('job1').map(t => t.name)")
    await q("fileTab('job1', filesTabs('job1').find(t => /changed/.test(t.name)).key)"); out["again"] = await q("document.querySelectorAll('.fv-file').length")
    await page.click("[data-fv-place]"); out["went"] = await q("window.went")
    return out


def test_a_change_in_the_chat_opens_in_the_tab_of_its_file_and_leads_back(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _chat)
    assert got["line"] == "2 files changed +3 \u22121"       # a step that failed changed nothing
    assert got["one"] == ["src/cli.py", "Changed in the chat", True, ["true", "false", "false"]]
    assert got["lines"] == ["line one", "\u2212old", "+new"] and got["short"] == 3
    assert got["file"] == ["line one", "line two", "line three"] and got["hit"] == "line two" and got["both"]
    assert got["back"] == [["e1"], False, 1] and got["same"] == [1, False]
    assert got["kept"] is True and got["set"] == ["src/cli.py+2\u22121".replace("src", "/w/gate/src"), "…/gate/src/api/app.py+1"]
    assert got["set_lines"] == ["line one", "\u2212old", "+new", "line one", "+later", "line one", "+more"]
    assert got["set_head"] == ["2 files changed", "Changed in the chat", True, []]
    assert got["from_set"] == ["src/api/app.py", ["line one", "+more"]]
    assert got["tabs"] == ["cli.py", "2 files changed", "app.py"] and got["again"] == 2 and got["went"] == ["e1", "e1"]


async def _never_open(page: Any) -> dict[str, Any]:
    await page.evaluate("() => { window.__files.destroy(); FILES.by = {}; }")
    await page.evaluate(CHAT, STEPS[:1]); await page.click("#chat-steps details.st > summary"); await page.click("[data-st-change='e1']")
    await page.wait_for_function("filesState('job1').view.own")
    await page.evaluate("filesState('job1').view.tree = 'aaa'")      # it was read before it was known who works where
    await page.evaluate("() => { window.__files = filesMount(document.getElementById('files-host'), 'job1'); }"); await page.wait_for_function("filesState('job1').info")
    return {"head": await page.evaluate("document.querySelector('.fv-path').textContent"), "tree": await page.evaluate("filesState('job1').view.tree")}


def test_a_change_opened_before_the_list_of_files_still_knows_its_folder(chromium_available: bool) -> None:  # noqa: F811
    MANY["on"] = True
    try:
        got = _go(1500, _never_open)
    finally:
        MANY["on"] = False
    assert got["head"] == "src/cli.py" and got["tree"] == ""


def test_on_a_phone_the_editors_buttons_and_the_newer_text_can_be_reached(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        from tests.test_editor import START, _page, _state
        state = _state()
        async with async_playwright() as p:
            browser, page, errors = await _page(p, state, 390)
            page.set_default_timeout(20000)
            await page.evaluate(START); await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.type("mine")
            out: dict[str, Any] = {"seen": [await page.is_visible(s) for s in (".ed-edit", ".ed-wrap", ".ed-save")]}
            state["conflict"] = {"text": "newer\n", "hash": "h1"}
            await page.click(".ed-save"); await page.wait_for_selector(".ed-note.warn")
            out["newer"] = [await page.is_visible(s) for s in ("[data-ed=load]", "[data-ed=mine]")]
            out["errors"] = errors
            await browser.close(); return out
    got = _run(go())
    assert got["seen"] == [True, True, True] and got["newer"] == [True, True], got
    assert not got["errors"], got["errors"]


async def _words(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    rows = "[...document.querySelectorAll('#fx-tree .fx-row')].map(r => r.textContent)"
    await page.fill("#fp-q", "create_app"); await page.wait_for_selector("#fx-tree .fx-hit")
    out: dict[str, Any] = {"rows": await q(rows), "marks": await q("[...document.querySelectorAll('#fx-tree mark')].map(m => m.textContent)"), "heights": await q("[...new Set([...document.querySelectorAll('#fx-tree .fx-row')].map(r => r.getBoundingClientRect().height))]")}
    await page.click("[data-fx-holds='src/api/app.py']"); out["shut"] = await q("document.querySelectorAll('#fx-tree .fx-hit').length")
    await page.click("[data-fx-holds='src/api/app.py']")
    # an editor that comes a moment later is brought to the line that was pressed, once; the same tab again to another line
    await q("""() => { window.went = []; window.fileEditor = (host, v) => { v.editing = true; return Promise.resolve().then(() => { v.editor = { api: { goto: n => went.push([v.path, n]) } }; }); }; }""")
    await page.click("#fx-tree .fx-hit[data-fx-line='3'][data-fx-in='src/api/app.py']"); await page.wait_for_function("went.length === 1")
    await page.click("#fx-tree .fx-hit[data-fx-line='2']"); await page.wait_for_function("went.length === 2")
    await q("fileOpen('job1', 'README.md', { own: true })"); await q("fileOpen('job1', 'src/api/app.py', { own: true })"); await page.wait_for_timeout(100)
    out["went"] = await q("went")
    # the keys: down through the lines, left to their file, left again folds it, Enter on a line opens it
    await page.focus("#fp-q"); await page.keyboard.press("ArrowDown")
    for key in ("Home", "ArrowDown", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowLeft"):
        await page.keyboard.press(key)
    out["key"] = await q("[filesState('job1').at.tree, document.querySelectorAll('#fx-tree .fx-hit').length]")
    await page.keyboard.press("End"); await page.keyboard.press("Enter"); await page.wait_for_function("went.length === 3"); out["entered"] = await q("went[2]")
    await page.fill("#fp-q", "zzz"); await page.wait_for_function("[...document.querySelectorAll('#fx-tree .fx-row')].some(r => r.textContent === 'No file holds these words.')"); out["none"] = await q(rows)
    SAID.clear(); await page.fill("#fp-q", "z"); await page.wait_for_timeout(500); out["one"], out["asked"] = await q(rows), [s for s in SAID if s.startswith("words")]
    return out


def test_words_are_found_in_the_files_and_a_press_opens_the_line(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _words)
    # what was typed holds no known name: the names say so, the text stands under it, by file
    assert got["rows"] == ["app.pysrc/apiM", "test_app.pytests", "In the text", "app.pysrc/api22", "2def create_app(<b>):  # CREATE_APP", "3create_app()", "20 more in this file.",
                           "test_app.pytests1", "3app = create_app()", "4 more files hold them: type more.", "Not everything could be searched in time: type more."]
    assert got["marks"] == ["create_app", "CREATE_APP", "create_app", "create_app"] and got["heights"] == [26]
    assert got["shut"] == 1 and got["went"] == [["src/api/app.py", 3], ["src/api/app.py", 2]]
    assert got["key"] == ["w:src/api/app.py", 1] and got["entered"] == ["tests/test_app.py", 3]
    assert got["none"] == ["No file by that name.", "In the text", "No file holds these words."]
    assert got["one"] == ["No file by that name."] and got["asked"] == []


async def _history(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    rows = "document.querySelectorAll('.fv-commit').length"
    await q("fileOpen('job1', 'src/api/app.py', {own: true, mode: 'change', from: 'list'})"); await page.wait_for_selector("#fileview .df-line.add")
    out["switch"] = await q("[...document.querySelectorAll('.fp-switch button')].map(b => [b.textContent, b.closest('.fp-switch').offsetHeight])")
    SAID.clear(); await page.click("[data-fv-mode=history]"); await page.wait_for_selector(".fv-commit")
    out["first"] = await q("[" + rows + ", [...document.querySelectorAll('.fv-commit')][0].innerText.split('\\n').slice(1), document.querySelector('.fv-commit').offsetHeight, document.activeElement.textContent, fileHere().pm, !!document.querySelector('.df-code')]")
    await page.focus("[data-fv-hist=more]"); await page.keyboard.press("Enter"); await page.wait_for_function(rows + " === 25"); out["more"] = await q("[document.activeElement.dataset.fvHist, !!document.querySelector('[data-fv-hist=more]'), document.querySelector('.fv-hist').parentNode.innerText.includes('2 not named')]")
    # a press shows what that commit did to the file, by the name it had there, in the same tab
    await page.focus("[data-fv-hist='24']"); await page.keyboard.press("Enter"); await page.wait_for_selector(".fv-part .df-line.add")
    out["did"] = await q("[document.querySelector('.fv-didsay').innerText.includes('then called src/old.py'), document.querySelector('.fv-didsay b').textContent, document.activeElement.dataset.fvHist, filesState('job1').tabs.length]")
    out["asked"] = [x for x in SAID if x.startswith(("history", "diff", "of "))]
    await page.keyboard.press("Enter"); await page.wait_for_selector(".fv-commit"); out["back"] = await q("[document.activeElement.dataset.fvHist, " + rows + "]")
    await page.click("[data-fv-mode=file]"); await page.wait_for_selector("#fileview .df-line"); out["file"] = await q("[document.querySelectorAll('.fv-commit').length, fileHere().pm]")
    # one no commit knows, one that is not of the folder, and a folder without git
    await q("fileOpen('job1', 'README.md', {own: true, mode: 'history'})"); await page.wait_for_function("document.querySelector('.fv-body').innerText.includes('No commit')")
    await q("fileOpen('job1', '/w/other.py')"); await page.wait_for_selector("#fileview .df-line"); out["other"] = await q("!!document.querySelector('.fp-switch')")
    out["nogit"] = await q("(() => { const S = filesState('job1'), v = S.tabs.find(t => t.path === 'README.md'); S.info.git = false; return [fileHasHistory(S, v), fileShows(S, v)]; })()")
    out["bad"] = await q("[filesHistoryHtml({path: 'a', hist: {list: [], error: '<b>no</b>'}}), filesHistoryHtml({path: 'a', hist: {list: [{id: '1', title: '<i>x</i>', who: '<u>', when: ''}]}})].some(h => /<(b|i|u)>/.test(h))")
    return out


def test_the_history_of_a_file_is_the_third_view_and_a_commit_opens_in_the_same_tab(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _history)
    assert got["switch"] == [["Change", 32], ["File", 32], ["History", 32]]
    assert got["first"] == [20, ["Ada", "Work number 1"], 32, "History", "history", False]
    assert got["more"] == ["20", False, True] and got["back"] == ["24", 25]
    assert got["did"] == [True, "Work number 25", "list", 1]
    assert got["asked"] == ["history src/api/app.py 0", "history src/api/app.py 20", "of src/old.py", "diff " + COMMITS[24]["id"]]
    assert got["file"] == [0, None] and got["other"] is False and got["nogit"] == [False, "file"] and got["bad"] is False


async def _quick(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    out: dict[str, Any] = {}
    # beside a chat: the tab is turned to the files and the field has the keys
    await q("() => { window.turned = []; TALK.job = 'job1'; DET.scope = { kind: 'agent', id: 'job1', name: 'Ada' }; DET.base = DET.scope; DET.shown = true; window.sideTab = () => 'work'; window.sideGo = t => turned.push(t); document.activeElement.blur(); }")
    await page.keyboard.press("Control+p"); out["at"] = await q("[document.activeElement.id, turned]")
    # typed and entered before the answer is there: the best name is opened when it comes, the field is empty again
    await page.keyboard.type("app"); await page.keyboard.press("Enter"); out["early"] = await q("!!FILES.open")
    await page.wait_for_function("FILES.open === 'job1'"); out["open"] = await q("[filesState('job1').view.path, document.getElementById('fp-q').value, document.activeElement.id, filesState('job1').q]")
    # a line of a text leaves what was found, to go on to the next one
    await page.keyboard.press("Control+p"); await page.keyboard.type("create_app"); await page.wait_for_selector("#fx-tree .fx-hit"); await page.click("#fx-tree .fx-hit"); out["stays"] = await q("[document.getElementById('fp-q').value, document.querySelectorAll('#fx-tree .fx-hit').length]")
    # without an agent on show the key is the browser's own
    await q("() => { TALK.job = null; window.kept = null; document.addEventListener('keydown', e => { if (e.key === 'p') { kept = e.defaultPrevented; e.preventDefault(); } }); }")
    await page.keyboard.press("Control+p"); out["kept"] = await q("kept")
    # a search that was under way when the list was put away is asked again
    await q("() => { TALK.job = 'job1'; const f = document.getElementById('fp-q'); f.value = 'create_app'; f.dispatchEvent(new Event('input', { bubbles: true })); window.__files.destroy(); window.__files = filesMount(document.getElementById('files-host'), 'job1'); }")
    await page.wait_for_selector("#fx-tree .fx-hit"); out["again"] = await q("document.getElementById('fp-q').value")
    return out


def test_ctrl_p_opens_a_file_by_its_name(chromium_available: bool) -> None:  # noqa: F811
    got = _go(1500, _quick)
    assert got["at"] == ["fp-q", ["files"]] and got["early"] is False
    assert got["open"] == ["src/api/app.py", "", "fileview", ""]
    assert got["stays"] == ["create_app", 3]
    assert got["kept"] is False and got["again"] == "create_app"


async def _make(page: Any) -> dict[str, Any]:
    q = lambda js: page.evaluate(js)  # noqa: E731
    asked: list[Any] = []
    answer: dict[str, Any] = {}

    async def post(r: Any) -> None:
        asked.append([r.request.url.rsplit("/", 1)[-1], r.request.post_data_json])
        await r.fulfill(status=200 if answer["ok"] else 409, content_type="application/json", body=json.dumps(answer))
    await page.route("**/files/new", post); await page.route("**/files/rename", post)
    label, said = "document.querySelector('.fx-make label').textContent", "document.querySelector('.fx-make [role=alert]').textContent"
    out: dict[str, Any] = {"rename_at_first": await q("document.querySelector('[data-fx-rename]').hidden")}
    # nothing chosen: at the top; a name that is taken is said and the words stay
    await page.click("[data-fx-new='file']"); out["top"] = await q(f"[{label}, document.activeElement.id]")
    await page.keyboard.press("Enter"); out["empty"] = [await q(said), len(asked)]
    answer.update(ok=False, detail="There is something by that name already.", taken=True)
    await page.keyboard.type("README.md"); await page.keyboard.press("Enter"); await page.wait_for_function(f"{said}.includes('already')")
    out["taken"] = await q("[document.getElementById('fx-newname').value, document.activeElement.id]")
    await page.keyboard.press("Escape"); out["shut"] = await q("[document.querySelector('.fx-make').hidden, document.activeElement.id]")
    # into the chosen folder; the new file is opened
    await page.click("[data-fp-folder='src']"); await page.wait_for_selector("[data-fp-folder='src/api']")
    await page.click("[data-fx-new='file']"); out["in"] = await q(label)
    FOLDERS["src"].append(("fresh.py", "file")); answer.clear(); answer.update(ok=True, path="src/fresh.py", kind="file")
    await page.keyboard.type("fresh.py"); await page.keyboard.press("Enter"); await page.wait_for_function("FILES.open === 'job1'"); await page.wait_for_selector("#fx-tree .fx-row.on")
    out["made"] = await q("[filesState('job1').view.path, document.querySelector('.fx-make').hidden, document.querySelector('#fx-tree .fx-row.on').title]")
    # words not saved: the file keeps its name until they are
    await q("filesState('job1').view.draft = 'mine'"); await page.focus("#fx-tree"); await page.keyboard.press("F2")
    out["chosen"] = await q(f"[{label}, document.getElementById('fx-newname').value, getSelection().toString()]"); count = len(asked)
    await page.keyboard.type("other"); await page.keyboard.press("Enter"); out["unsaved"] = [await q(said), len(asked) - count]
    # another name: its tab goes by it
    FOLDERS["src"][-1] = ("other.py", "file"); answer.update(path="src/other.py"); await q("filesState('job1').view.draft = null"); await page.keyboard.press("Enter")
    await page.wait_for_function("filesState('job1').view.path === 'src/other.py'"); await page.wait_for_selector("#fx-tree [data-fp-open='src/other.py']"); out["tabs"] = await q("filesTabs('job1').map(t => t.name)")
    # a folder: what is open in it goes along, and it stays open
    FOLDERS["source"] = FOLDERS["src"]; FOLDERS["source/api"] = FOLDERS["src/api"]; FOLDERS["."][0] = ("source", "folder"); answer.update(path="source", kind="folder")
    await page.click("[data-fp-folder='src']"); await page.click("[data-fp-folder='src']"); await page.click("[data-fx-rename]"); await page.fill("#fx-newname", "source"); await page.click(".fx-make [type=submit]")
    await page.wait_for_selector("#fx-tree [data-fp-open='source/other.py']"); out["folder"] = await q("[filesState('job1').view.path, !!document.querySelector(\"[data-fp-folder='src']\"), document.activeElement.id]")
    out["asked"] = asked; out["tall"] = await q("[...document.querySelectorAll('.fx-h button')].filter(b => b.offsetParent).every(b => b.getBoundingClientRect().height >= 32)")
    await page.fill("#fp-q", "app"); out["finding"] = await q("document.querySelector('.fx-acts').hidden")
    return out


def test_a_file_a_folder_and_another_name_from_the_tree(chromium_available: bool) -> None:  # noqa: F811
    kept = {k: list(v) for k, v in FOLDERS.items()}
    try:
        got = _go(1500, _make)
    finally:
        FOLDERS.clear(); FOLDERS.update(kept)
    assert got["rename_at_first"] is True and got["top"] == ["New file at the top", "fx-newname"] and got["empty"] == ["Give it a name.", 0]
    assert got["taken"] == ["README.md", "fx-newname"] and got["shut"] == [True, "fx-tree"]
    assert got["in"] == "New file in src" and got["made"] == ["src/fresh.py", True, "src/fresh.py"]
    assert got["chosen"] == ["Rename fresh.py", "fresh.py", "fresh"] and got["unsaved"] == ["It is open with words that are not saved. Save them first.", 0]
    assert got["tabs"] == ["other.py"] and got["folder"] == ["source/other.py", False, "fx-tree"]
    assert got["asked"] == [["new", {"path": "README.md", "kind": "file", "tree": ""}], ["new", {"path": "src/fresh.py", "kind": "file", "tree": ""}],
                            ["rename", {"path": "src/fresh.py", "name": "other.py", "tree": ""}], ["rename", {"path": "src", "name": "source", "tree": ""}]]
    assert got["tall"] is True and got["finding"] is True


def test_the_files_say_there_are_none_beside_the_reason_in_the_changes(chromium_available: bool) -> None:  # noqa: F811
    async def steps(page: Any) -> dict[str, Any]:
        q = lambda js: page.evaluate(js)  # noqa: E731
        await q("filesState('job1').info = { folder: null, why: 'It sits in a folder that is never shown here.' }; window.__files.paint()")
        return {"tree": await q("document.querySelector('#fx-tree .fx-say').textContent"), "changes": await q("document.querySelector('#fx-changes .fx-say').textContent")}
    got = _go(1280, steps)
    assert got["tree"] == "No folder to list files of." and got["changes"] == "It sits in a folder that is never shown here."
