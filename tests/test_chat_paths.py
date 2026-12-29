# ruff: noqa: E501
"""Paths an agent names are links, pictures on this machine open large, and nothing else is linked."""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _ada, _console, _now_iso, chromium_available  # noqa: F401
from tests.test_navigation_ui import _run as _in_browser

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _run(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const c=require({json.dumps(str(_STATIC / 'conversation.js'))});(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_only_what_plainly_is_a_path_is_linked_with_its_line() -> None:
    got = _run("""
      const L=(h)=>c.talkLinkPaths(h);
      return {yes:L('<p>See src/ui/static/details.js:42 and /home/me/x.py, <code>tests/test_a.py</code> (docs/a.md). ~/notes/b.txt</p>'),
        no:L('<p>GET /needs/later, 3/4, and/or, client/server, <a href="u">src/a.js</a>, https://x.org/a/b.js</p>'),
        pre:L('<pre><code>src/a.js here</code></pre>')};""")
    assert got["yes"].count('class="talk-path"') == 5 and 'data-line="42"' in got["yes"] and ">src/ui/static/details.js:42<" in got["yes"]
    assert 'data-talk-path="~/notes/b.txt"' in got["yes"] and 'data-talk-path="docs/a.md"' in got["yes"]
    assert 'class="talk-path"' not in got["no"].replace('href="u"', "") and "talk-path" not in got["pre"]


@needs_node
def test_a_local_picture_name_is_found_and_a_web_one_is_not() -> None:
    got = _run("""return {a:c.talkLocalPath('/tmp/shot.png'), b:c.talkLocalPath('out/a.png:3'), web:c.talkLocalPath('https://x.org/a.png'), proto:c.talkLocalPath('data:image/png;base64,xx')};""")
    assert got["a"]["path"] == "/tmp/shot.png" and got["b"] == {"path": "out/a.png", "line": 3} and got["web"] is None and got["proto"] is None


def test_the_chat_opens_pictures_large_and_closes_them_with_escape_and_files_in_the_middle() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("data-talk-img", "role', 'dialog'", "talkLightboxClose()", "e.key === 'Escape' && talkLightboxClose()", "detOpenFile(pth.dataset.talkPath", "loading=\"lazy\"", "/file?raw=1&path="):
        assert part in talk, part
    assert "max-height: 240px" in (_STATIC / "osiris.css").read_text()
    assert "fileOpen(TALK.job, path" in (_STATIC / "details.js").read_text()
    files = (_STATIC / "files.js").read_text()
    assert "Copy path" in files and "Open in the editor" not in files


@needs_node
def test_an_absolute_path_needs_a_known_root_and_a_file_ending_and_a_route_after_a_method_is_not_a_path() -> None:
    got = _run("""
      const L=(h)=>c.talkLinkPaths(h), n=(h)=>(L(h).match(/class="talk-path"/g)||[]).length;
      return {send:n('<p>POST /home/send and /home/send</p>'), after:n('<p>GET /home/me/x.py</p>'), file:n('<p>see /home/me/x.py</p>'), folder:n('<p>in /home/me/code</p>'),
        tmp:n('<p>/tmp/shot.png</p>'), rel:n('<p>src/a.js</p>'), imgs:c.talkImagesHtml([{ref:'0.1',mime:'image/png',bytes:3}])};""")
    assert got["send"] == 0 and got["after"] == 0 and got["folder"] == 0
    assert got["file"] == 1 and got["tmp"] == 1 and got["rel"] == 1
    assert got["imgs"] == ""     # no conversation open in this check: no pictures drawn


def test_a_place_in_a_conversation_has_an_address_and_every_kind_of_line_can_be_found_by_it() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("at: q.get('at')", "q.set('at', here.at)", "async function talkGoTo(", "TALK.want = a.at", "querySelectorAll('[data-item]')", "up.open = true"):
        assert part in talk, part
    steps = (_STATIC / "steps.js").read_text()
    assert (talk + steps).count('data-item="') >= 5     # says, steps, notes, automatic messages


def test_the_phone_header_is_one_row_and_a_new_answer_is_one_polite_line_for_a_screen_reader() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    css = (_STATIC / "osiris.css").read_text()
    for part in ("talk-all-short", "det-phone", "Project: ", "det-modelname", "aria-live=\"polite\" aria-atomic=\"true\"", "function talkAnnounce(", " answered.", "has a question for you."):
        assert part in talk, part
    block = css.split("An agent's header on a phone is one row", 1)[1]
    assert ".talk-head .det-role" in block and "flex-wrap: nowrap" in block
    assert ".talk-body:focus-visible { outline: 2px solid" in css
    # the announcement carries no part of the text
    assert "now.text" not in talk.split("function talkAnnounce(", 1)[1].split("async function talkGoTo", 1)[0]


@needs_node
def test_code_and_tables_scroll_in_their_own_box_code_has_a_copy_button_and_a_helper_has_an_address() -> None:
    got = _run("""
      const m=require(MARKED);
      return {html:c.talkMarkdown('| a | b |\\n|---|---|\\n| 1 | <x> |\\n\\n```py\\nprint(1 < 2)\\n```', m)};""".replace("MARKED", json.dumps(str(_STATIC / "vendor" / "marked.min.js"))))
    html = got["html"]
    assert '<div class="talk-scroll" tabindex="0" role="group"' in html and "&lt;x&gt;" in html
    assert 'class="talk-code"' in html and "data-talk-copy" in html and "print(1 &lt; 2)" in html
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("sub: q.get('sub')", "q.set('sub', here.sub)", "(helper|shell):(.+)", "TALK.wantSub"):
        assert part in talk, part
    css = (_STATIC / "osiris.css").read_text()
    assert ".det > * { max-width: 900px" in css and ".talk-code:hover .talk-copy" in css


@needs_node
def test_a_condensed_memory_draws_as_a_quiet_line_and_a_long_chat_is_patched_not_redrawn() -> None:
    got = _run("""
      const it={id:'5.0',kind:'condensed',at:'2026-12-24T05:35:00Z',condensed:{before:753379,after:18664,by:'itself'}};
      return {line:c.talkCondensedHtml(it,'Ada'), groups:c.talkStretches([it,{id:'6.0',kind:'step',tool:{}}],false).map(g=>g.kind)};""")
    assert "Ada condensed its memory. It did so by itself, it was full." in got["line"] and "753k tokens before and about 19k after" in got["line"] and got["groups"] == ["condensed", "stretch"]
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("function talkPatch(", "function talkBodyParts(", "P[p] === parts[p]", "P[P.length - 1 - q] === parts[parts.length - 1 - q]", "box.firstChild !== old.first", "TALK.items.length > 300"):
        assert part in talk, part


_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.mark.parametrize("width", [1280, 390])
def test_a_picture_in_the_chat_opens_large_by_a_click_and_escape_gives_the_focus_back(chromium_available: bool, width: int) -> None:  # noqa: F811
    path = "/w/.osiris-pasted/p-" + "e" * 24 + ".png"
    said = {"id": "9.0", "kind": "operator", "who": "you", "from": "You", "at": _now_iso(), "text": f"Look at {{image 1}}.\n\nPictures the operator pasted:\n- {{image 1}}: {path}"}

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])

            async def read(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [said], "older": None, "latest": "9.0", "name": "Ada"}))

            async def picture(route: Any) -> None:
                await route.fulfill(status=200, content_type="image/png", body=_PNG)

            await page.route("**/sessions/*/conversation?*", read)
            await page.route("**/sessions/*/file?raw=1*", picture)
            await _ada(page)
            small = page.locator("#talk-body .talk-thumb[data-talk-img]")
            await small.click()
            large = page.locator("#talk-lightbox img")
            await large.wait_for()
            q = page.evaluate
            out: dict[str, Any] = {"same": await large.get_attribute("src") == await small.locator("img").get_attribute("src"), "drawn": await q("(async () => { const i = document.querySelector('#talk-lightbox img'); await i.decode(); return i.naturalWidth; })()"),
                                   "over": await q("(() => { const b = document.getElementById('talk-lightbox').getBoundingClientRect(); return [b.left, b.top, b.width === innerWidth, b.height === innerHeight]; })()"),
                                   "inside": await q("document.getElementById('talk-lightbox').contains(document.activeElement)")}
            await page.keyboard.press("Escape")
            out["gone"] = await q("!document.getElementById('talk-lightbox')")
            out["back"] = await q("document.activeElement === document.querySelector('#talk-body .talk-thumb[data-talk-img]')")
            out["chat"] = await small.is_visible()          # the same Escape closes nothing else
            out["errors"] = errors
            await browser.close()
            return out

    got = _in_browser(go())
    assert got == {"same": True, "drawn": 1, "over": [0, 0, True, True], "inside": True, "gone": True, "back": True, "chat": True, "errors": []}
