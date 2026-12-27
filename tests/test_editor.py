# ruff: noqa: E501, E702
"""The file editor of the middle tab (static/editor.js around the CodeMirror in static/vendor/codemirror): read-only until
edited, Ctrl+S saves with the hash it read, a file changed meanwhile is never overwritten, Alt+Z wraps, a draft survives a
reload, and the keys the console owns stay the console's."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from tests.test_navigation_ui import chromium_available  # noqa: F401

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
PAGE = """<!doctype html><html><head><link rel="stylesheet" href="/ui/osiris.css"></head><body>
<div id="fileview"><header class="fv-head"><span class="fv-tools"></span></header><div class="fv-body" style="height:360px;width:700px"></div></div>
<script>function homeText(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); }
var TALK = { about: { id: 'j1', name: 'Ada', state: 'idle' } };</script>
<script src="/ui/editor.js"></script></body></html>"""
TEXT = "def f(a):\n    return a + 1\n\n" + "# long " * 40 + "\n"


def _run(coro: Any) -> Any:
    return asyncio.run(coro)  # unbounded-wait-ok: every wait inside has a timeout of its own


async def _page(p: Any, state: dict[str, Any], width: int = 1100) -> tuple[Any, Any, list[str]]:
    browser = await p.chromium.launch()
    page = await browser.new_page(viewport={"width": width, "height": 700})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.posts = []   # type: ignore[attr-defined]

    async def route(r: Any) -> None:
        req = r.request
        path = req.url.split("http://osiris.test")[1].split("?")[0]
        if path == "/ui/":
            await r.fulfill(status=200, content_type="text/html", body=PAGE)
        elif path.startswith("/ui/"):
            f = _STATIC / path[4:]
            await r.fulfill(status=200 if f.is_file() else 404, content_type="text/css" if path.endswith(".css") else "text/javascript", body=f.read_text() if f.is_file() else "")
        elif path.endswith("/files/edit"):
            await r.fulfill(status=200, content_type="application/json", body=json.dumps(state["disk"]))
        elif path.endswith("/files/save"):
            body = json.loads(req.post_data)
            page.posts.append(body)
            if state.get("slow"):
                await asyncio.sleep(state["slow"])
            if state.get("conflict"):
                await r.fulfill(status=409, content_type="application/json", body=json.dumps({"ok": False, "conflict": True, "text": state["conflict"]["text"], "hash": state["conflict"]["hash"], "detail": "changed"}))
            else:
                state["disk"] = {**state["disk"], "text": body["text"], "hash": "h-" + str(len(page.posts))}
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "hash": state["disk"]["hash"]}))
        else:
            await r.fulfill(status=404, body="")

    await page.route("http://osiris.test/**", route)
    await page.goto("http://osiris.test/ui/")
    return browser, page, errors


START = "window.V = { own: true, path: 'a.py', tree: '', draft: null }; fileEditor(document.querySelector('.fv-body'), V, 'j1');"


def _state() -> dict[str, Any]:
    return {"disk": {"ok": True, "text": TEXT, "hash": "h0", "name": "a.py", "eol": "\n", "folder": "/w"}}


def test_a_file_opens_read_only_coloured_with_numbers_and_is_saved_with_the_hash_it_read(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _page(p, _state())
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror .cm-keyword", timeout=20000)
            out: dict[str, Any] = {"errors": errors}
            out["ro"] = await page.evaluate("V.editor.api.cm.getOption('readOnly')")
            out["numbers"] = await page.evaluate("document.querySelectorAll('.CodeMirror-linenumber').length > 2")
            out["colour"] = await page.evaluate("getComputedStyle(document.querySelector('.cm-keyword')).color !== getComputedStyle(document.querySelector('.CodeMirror')).color")
            out["tools"] = await page.evaluate("[...document.querySelectorAll('.fv-tools button')].map(b => b.textContent)")
            out["editing_flag"] = await page.evaluate("V.editing")
            await page.click(".ed-edit")
            await page.click(".CodeMirror-code")
            await page.keyboard.press("Control+End"); await page.keyboard.type("x = 1")
            out["draft"] = await page.evaluate("V.draft !== null && V.draft.endsWith('x = 1')")
            out["dot"] = await page.evaluate("!!document.querySelector('.ed-dot')")
            out["saveable"] = await page.evaluate("!document.querySelector('.ed-save').disabled")
            await page.keyboard.press("Control+s")
            await page.wait_for_function("V.draft === null", timeout=20000)
            out["posts"] = page.posts
            out["dot_after"] = await page.evaluate("!!document.querySelector('.ed-dot')")
            out["undo"] = await page.evaluate("(() => { V.editor.api.cm.undo(); return V.editor.api.get().endsWith('x = 1'); })()")
            await browser.close()
            return out

    got = _run(go())
    assert got["ro"] is True and got["numbers"] is True and got["colour"] is True and got["editing_flag"] is True
    assert got["tools"] == ["Edit", "Wrap", "Save"], got["tools"]
    assert got["draft"] is True and got["dot"] is True and got["saveable"] is True
    assert len(got["posts"]) == 1 and got["posts"][0]["base"] == "h0" and got["posts"][0]["path"] == "a.py" and got["posts"][0]["text"].endswith("x = 1")
    assert got["dot_after"] is False
    assert got["undo"] is False                                  # undo works: the typed words come off
    assert not got["errors"], got["errors"]


def test_a_file_changed_meanwhile_is_not_overwritten_the_newer_text_is_offered(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        state = _state()
        async with async_playwright() as p:
            browser, page, errors = await _page(p, state)
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.press("Control+End"); await page.keyboard.type("mine")
            state["conflict"] = {"text": "newer by the agent\n", "hash": "h1"}
            await page.keyboard.press("Control+s")
            await page.wait_for_selector(".ed-note.warn", timeout=20000)
            out: dict[str, Any] = {"errors": errors, "note": await page.inner_text(".ed-note"), "mine_kept": await page.evaluate("V.editor.api.get().endsWith('mine')"), "draft": await page.evaluate("V.draft !== null")}
            state["conflict"] = None
            await page.click("[data-ed=mine]")
            await page.wait_for_function("V.draft === null", timeout=20000)
            out["second"] = page.posts[-1]["base"]
            await browser.close()
            return out

    got = _run(go())
    assert "changed on disk" in got["note"] and "Nothing was saved" in got["note"] and got["mine_kept"] is True and got["draft"] is True
    assert got["second"] == "h1"                                  # saving over it needs the person's word, on the newer hash
    assert not got["errors"], got["errors"]


def test_alt_z_wraps_and_is_remembered_and_the_consoles_own_keys_are_left_to_it(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _page(p, _state())
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            out: dict[str, Any] = {"errors": errors, "before": await page.evaluate("V.editor.api.cm.getOption('lineWrapping')")}
            await page.click(".CodeMirror-code"); await page.keyboard.press("Alt+z")
            out["after"] = await page.evaluate("[V.editor.api.cm.getOption('lineWrapping'), localStorage.getItem('osiris.editor.wrap'), document.querySelector('.ed-wrap').getAttribute('aria-pressed')]")
            await page.keyboard.press("Alt+z")
            out["again"] = await page.evaluate("V.editor.api.cm.getOption('lineWrapping')")
            await page.keyboard.press("Alt+z")
            await page.evaluate("window.heard = []; document.addEventListener('keydown', e => e.key !== 'Control' && window.heard.push([e.key, e.ctrlKey, e.defaultPrevented]));")
            await page.keyboard.press("Control+k"); await page.keyboard.press("Escape")
            out["heard"] = await page.evaluate("window.heard")
            await page.reload()
            await page.evaluate(START); await page.wait_for_selector(".CodeMirror", timeout=20000)
            out["remembered"] = await page.evaluate("V.editor.api.cm.getOption('lineWrapping')")
            await browser.close()
            return out

    got = _run(go())
    assert got["before"] is False and got["after"] == [True, "1", "true"] and got["again"] is False and got["remembered"] is True
    assert got["heard"] == [["k", True, False], ["Escape", False, False]]      # heard by the page, not taken by the editor
    assert not got["errors"], got["errors"]


def test_an_unsaved_draft_survives_a_reload_and_the_agent_working_and_changing_the_file_is_said(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        state = _state()
        async with async_playwright() as p:
            browser, page, errors = await _page(p, state)
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.press("Control+End"); await page.keyboard.type("unsaved words")
            await page.reload()
            await page.evaluate(START); await page.wait_for_selector(".CodeMirror", timeout=20000)
            out: dict[str, Any] = {"errors": errors, "kept": await page.evaluate("V.draft !== null && V.editor.api.get().endsWith('unsaved words')"), "said": await page.inner_text(".ed-note"), "editing": await page.evaluate("!V.editor.api.cm.getOption('readOnly')")}
            await page.evaluate("TALK.about.state = 'working'")
            state["disk"] = {**state["disk"], "text": TEXT + "by the agent\n", "hash": "h9"}
            await page.wait_for_function("document.querySelector('.ed-who') && document.querySelector('.ed-note')?.innerText.includes('changed on disk')", timeout=20000)
            out["who"] = await page.inner_text(".ed-who"); out["changed"] = await page.inner_text(".ed-note")
            await browser.close()
            return out

    got = _run(go())
    assert got["kept"] is True and "kept" in got["said"] and got["editing"] is True
    assert got["who"] == "Ada is working here" and "changed on disk" in got["changed"]
    assert not got["errors"], got["errors"]


def test_words_typed_while_a_save_is_on_its_way_are_not_counted_as_saved(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        state = _state()
        async with async_playwright() as p:
            browser, page, errors = await _page(p, state)
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.press("Control+End"); await page.keyboard.type("first")
            state["slow"] = 1.5
            await page.keyboard.press("Control+s")
            await page.keyboard.type("second")                      # while the answer is on its way
            await page.wait_for_function("document.querySelector('.ed-note') && !document.querySelector('.ed-note').hidden", timeout=20000)
            out: dict[str, Any] = {"errors": errors, "draft": await page.evaluate("V.draft"), "dot": await page.evaluate("!!document.querySelector('.ed-dot')"),
                                   "stored": await page.evaluate("JSON.parse(sessionStorage.getItem(editorDraftKey('j1', V))).base"), "said": await page.inner_text(".ed-note")}
            state["slow"] = 0
            await page.keyboard.press("Control+s")
            await page.wait_for_function("V.draft === null", timeout=20000)
            out["second_post"] = page.posts[-1]["text"].endswith("firstsecond"); out["second_base"] = page.posts[-1]["base"]
            await browser.close()
            return out

    got = _run(go())
    assert got["draft"] is not None and got["draft"].endswith("firstsecond") and got["dot"] is True      # what came after the save stays unsaved
    assert got["stored"] == "h-1" and "not saved yet" in got["said"]                                     # and is kept on the new hash
    assert got["second_post"] is True and got["second_base"] == "h-1"
    assert not got["errors"], got["errors"]


def test_a_tab_that_comes_back_takes_its_words_from_memory_and_the_buttons_are_not_written_again_without_a_change(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _page(p, _state())
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.press("Control+End"); await page.keyboard.type("in memory")
            await page.evaluate("sessionStorage.clear()")                         # the storage lost it (full, or cleared)
            await page.evaluate("fileEditor(document.querySelector('.fv-body'), V, 'j1')")   # the tab comes back
            await page.wait_for_function("V.editor.api && V.editor.api.get().endsWith('in memory')", timeout=20000)
            out: dict[str, Any] = {"errors": errors, "draft": await page.evaluate("V.draft.endsWith('in memory')")}
            await page.evaluate("document.querySelector('.ed-wrap').focus(); window.__same = document.querySelector('.ed-wrap')")
            await page.wait_for_timeout(5600)                                     # one look of the clock, nothing changed
            out["kept_focus"] = await page.evaluate("document.activeElement === window.__same && document.querySelector('.ed-wrap') === window.__same")
            out["one_clock"] = await page.evaluate("document.querySelectorAll('.fv-tools').length === 1")
            await browser.close()
            return out

    got = _run(go())
    assert got["draft"] is True and got["kept_focus"] is True and got["one_clock"] is True
    assert not got["errors"], got["errors"]


def test_no_function_of_the_page_hides_one_of_the_browser_that_the_editor_calls() -> None:
    """The console once had a global `focus` of its own: pressing Edit opened the map."""
    import re
    static = Path(__file__).parent.parent / "src/ui/static"
    for page in sorted(static.glob("*.js")):
        assert not re.search(r"^(?:async )?function (?:focus|getSelection|getComputedStyle)\(", page.read_text(), re.M), page.name


def test_alt_z_still_wraps_after_going_to_another_file_and_back(chromium_available: bool) -> None:  # noqa: F811
    """Every tab is drawn into the same place; the listeners of the ones left must not answer too."""
    async def go() -> tuple[Any, list[str]]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _page(p, _state())
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror .cm-keyword", timeout=20000)
            await page.evaluate("(async () => { const h = document.querySelector('.fv-body'); window.W = { own: true, path: 'b.py', tree: '', draft: null };"
                                " await fileEditor(h, W, 'j1'); await fileEditor(h, V, 'j1'); })()")
            await page.locator(".ed-edit").click()
            before = await page.evaluate("V.editor.api.cm.getOption('lineWrapping')")
            await page.keyboard.press("Alt+z")
            after = await page.evaluate("V.editor.api.cm.getOption('lineWrapping')")
            gutter = await page.evaluate("getComputedStyle(document.querySelector('.CodeMirror-gutters')).backgroundColor")
            await browser.close()
            return (before, after, gutter), errors
    (before, after, gutter), errors = _run(go())
    assert (before, after) == (False, True) and errors == []
    assert gutter != "rgb(247, 247, 247)", "the strip of line numbers has the console's colour, not the editor's own white"


def test_the_answer_to_a_newer_file_touches_only_the_tab_it_was_given_in_and_a_new_head_gets_its_buttons(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> tuple[list[str], bool, list[str]]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            state = _state()
            browser, page, errors = await _page(p, state)
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            state["conflict"] = {"text": "newer by the agent\n", "hash": "h1"}
            for name in ("", "b.py"):
                if name:
                    await page.evaluate("fileEditor(document.querySelector('.fv-body'), (window.W = { own: true, path: 'b.py', tree: '', draft: null }), 'j1')")
                await page.click(".ed-edit"); await page.click(".CodeMirror-code"); await page.keyboard.type("mine ")
                await page.keyboard.press("Control+s")
                await page.wait_for_selector("[data-ed=mine]", timeout=20000)
            state["conflict"] = None
            posted = len(page.posts)
            await page.click("[data-ed=mine]")                       # in b.py: the first file is not saved over with it
            await page.wait_for_function("W.draft === null", timeout=20000)
            paths = [x["path"] for x in page.posts[posted:]]
            await page.evaluate("(() => { const t = document.querySelector('.fv-tools'), n = document.createElement('span'); n.className = 'fv-tools'; t.replaceWith(n); })()")
            await page.click(".CodeMirror-code"); await page.keyboard.type("x")
            back = bool(await page.query_selector(".fv-tools .ed-save:not([disabled])"))
            await browser.close()
            return paths, back, errors
    paths, back, errors = _run(go())
    assert paths == ["b.py"] and back is True and errors == []


def test_find_and_replace_in_the_file_have_a_bar_of_their_own(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        state = _state()
        state["disk"]["text"] = "alpha beta\nBeta gamma beta\nend\n"
        async with async_playwright() as p:
            browser, page, errors = await _page(p, state)
            await page.evaluate(START)
            await page.wait_for_selector(".CodeMirror", timeout=20000)
            await page.click(".CodeMirror-code"); await page.keyboard.press("Control+f")
            out: dict[str, Any] = {"errors": errors, "bar": await page.evaluate("!document.querySelector('.ed-bar').hidden && document.activeElement.className")}
            await page.keyboard.type("beta")
            out["count"] = await page.inner_text(".ed-count")
            await page.keyboard.press("Enter"); out["first"] = await page.evaluate("V.editor.api.cm.getSelection() + '@' + V.editor.api.cm.getCursor('from').line")
            await page.keyboard.press("Enter"); out["second"] = await page.evaluate("V.editor.api.cm.getCursor('from').line + ',' + V.editor.api.cm.getCursor('from').ch")
            await page.keyboard.press("Shift+Enter"); out["back"] = await page.evaluate("V.editor.api.cm.getCursor('from').line")
            await page.fill(".ed-rep", "X"); await page.click("[data-find=all]")
            out["after_all"] = await page.evaluate("V.editor.api.get()"); out["draft"] = await page.evaluate("V.draft !== null"); out["editing"] = await page.evaluate("!V.editor.api.cm.getOption('readOnly')")
            await page.keyboard.press("Escape")
            out["closed"] = await page.evaluate("document.querySelector('.ed-bar').hidden")
            await browser.close()
            return out

    got = _run(go())
    assert got["bar"] == "ed-find" and got["count"] == "1 of 3" and got["first"] == "beta@0" and got["second"] == "1,0" and got["back"] == 0
    assert got["after_all"] == "alpha X\nX gamma X\nend\n" and got["draft"] is True and got["editing"] is True   # all three, whatever their case, and the file is then being edited
    assert got["closed"] is True and not got["errors"], got


def test_a_press_on_a_changed_line_leads_to_that_line_in_the_editor(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _page(p, _state())
            await page.evaluate("""() => { window.V = { own: true, path: 'a.py', tree: 't1', mode: 'change', commit: '' }; window.FILES = { open: 'j1' }; window.filesState = () => ({ view: V });
              window.fileOpen = (job, path, opt) => { window.opened = [job, path, opt]; };
              document.querySelector('.fv-body').innerHTML = '<div class="df-line del" data-n="3">-x</div><div class="df-line add" data-n="7">+y</div><div class="df-line ctx" data-n="8"> z</div>'; }""")
            await page.click(".df-line.del"); gone = await page.evaluate("window.opened || null")
            await page.click(".df-line.add"); out: dict[str, Any] = {"errors": errors, "removed": gone, "added": await page.evaluate("window.opened")}
            await browser.close()
            return out

    got = _run(go())
    assert got["removed"] is None                                                       # a line that is gone has no place in the file
    assert got["added"] == ["j1", "a.py", {"line": 7, "own": True, "tree": "t1"}] and not got["errors"], got
