# ruff: noqa: E501, E702
"""The two pages and the menu: where every old name leads, the slim menu rail, the phone's bottom tabs,
Details' two ways in (openNeeds, openMail), and Backups and Settings as pages that close again.

The page logic runs under node; the console itself runs in a real browser whose requests are answered
by the test (page.route), so there is no backend and no database."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from datetime import UTC
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _node(expression: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const s=require({json.dumps(str(_STATIC / 'surfaces.js'))});"
                      f"process.stdout.write(JSON.stringify({expression}))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_every_old_name_leads_to_the_right_place() -> None:
    assert _node("s.surfaceTarget('conversations')") == {"page": "conversations", "details": None}
    assert _node("s.surfaceTarget('browse')") == {"page": "browse", "details": None}
    for old in ("home", "work"):
        assert _node(f"s.surfaceTarget('{old}')") == {"page": "conversations", "details": "needs"}
    assert _node("s.surfaceTarget('messages')") == {"page": "conversations", "details": "mail"}
    for over in ("backups", "settings"):
        assert _node(f"s.surfaceTarget('{over}')") == {"overlay": over}
    assert _node("s.surfaceTarget('projects')") is None and _node("s.surfaceTarget('')") is None


@needs_node
def test_the_bare_address_opens_agents_with_what_was_open_last() -> None:
    first = "s.surfaceFirst"
    assert _node(f"{first}(null, '', '')") == "conversations"
    assert _node(f"{first}('browse', '', '')") == "browse"
    assert _node(f"{first}('conversations', '', '')") == "conversations"
    assert _node(f"{first}(null, '', '#lens=x')") == "browse"           # a hash still means the map
    assert _node(f"{first}('home', '', '')") == "home"                  # an old stored page is mapped when opened
    assert _node(f"{first}('backups', '', '')") == "conversations"      # a page that opens over another is not a place to start
    assert _node(f"{first}('browse', '?open=global&v=details', '')") == "conversations"


@needs_node
def test_the_pages_are_named_agents_and_map() -> None:
    assert _node("[s.surfaceLabel('conversations'), s.surfaceLabel('browse'), s.surfaceLabel('backups'), s.surfaceLabel('settings')]") == ["Agents", "Map", "Backups", "Settings"]
    assert [p[0] for p in _node("s.SURFACE_PAGES")] == ["conversations", "browse"]


_ISO = "2026-12-23T12:00:00+00:00"
_HOME: dict[str, Any] = {
    "since": _ISO, "unsure": False, "needs_you": [], "older_requests": 0,
    "happened": [{"project": "alpha", "commits": 2, "decisions": 1, "closed": 0}],
    "sessions": [
        {"id": "j1", "name": "Ada", "project": "alpha", "state": "working", "line": "busy", "at": _ISO, "can": ["send"], "object": None, "url": "", "session": "j1"},
        {"id": "j2", "name": "Bo", "project": "alpha", "state": "stopped", "line": "", "at": _ISO, "can": ["resume"], "object": None, "url": "", "session": "j2"},
        {"id": "j3", "name": "Cy", "project": "alpha", "state": "stopped", "line": "", "at": _ISO, "can": ["resume"], "object": None, "url": "", "session": "j3"}],
}
_ROW = {"id": 1, "people": ["Ada"], "last_from": "Ada", "text": "Can I delete the old logs?", "project": "alpha",
        "at": _ISO, "count": 1, "waiting": 1, "asks": True}


async def _probe() -> bool:
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(headless=True)
        await b.close()
    return True


@pytest.fixture(scope="session")
def chromium_available() -> bool:
    try:
        return asyncio.run(_probe())  # unbounded-wait-ok: the browser start-up has its own timeout
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"chromium is not available: {exc}")


async def _console(p: Any, width: int, calls: list[tuple[str, str, Any]], search: str = "") -> tuple[Any, Any, list[str]]:
    browser = await p.chromium.launch(headless=True)
    ctx = await browser.new_context(viewport={"width": width, "height": 800}, has_touch=width < 500, is_mobile=width < 500)
    page = await ctx.new_page()
    page.set_default_timeout(60000)   # clicks and reads wait for a state, and a machine under load draws it late
    reads: list[str] = []
    page.reads = reads   # type: ignore[attr-defined]  # every address asked for, in order
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    inflight: set[Any] = set()   # the requests asked for and not answered yet: a page with none is quiet
    page.on("request", lambda r: inflight.add(r))
    page.on("requestfinished", lambda r: inflight.discard(r))
    page.on("requestfailed", lambda r: inflight.discard(r))
    page.inflight = inflight   # type: ignore[attr-defined]

    def json_body(data: Any) -> dict[str, Any]:
        return {"status": 200, "content_type": "application/json", "body": json.dumps(data)}

    async def route(r: Any) -> None:
        req = r.request
        path = req.url.replace("http://osiris.test", "")
        bare = path.split("?")[0]
        body = json.loads(req.post_data) if req.post_data else None
        if req.method != "GET" or bare.startswith("/home/visit"):
            calls.append((req.method, path, body))
        reads.append(path)
        if bare.startswith("/ui/"):
            name = bare[4:]
            if name == "space.js":
                await r.fulfill(status=200, content_type="text/javascript", body="export async function initSpace(){return {pause(){},resume(){},showAgent(){},clearFocus(){},idToNode:Array.from({length:82},()=>({type:'File',id:'x'})),pathFocusId:null,trail:[],setHiddenTypes(){}}}")
                return
            f = _STATIC / name
            if f.is_file():
                ctype = "text/html" if name.endswith(".html") else "text/css" if name.endswith(".css") else "text/javascript"
                await r.fulfill(status=200, content_type=ctype, body=f.read_text())
                return
            await r.fulfill(status=404, body="")
        elif req.method == "POST" and bare == "/home/start" and (body or {}).get("text") == "trusty":
            await r.fulfill(**json_body({"ok": False, "detail": "Not trusted yet.", "trust": {"folder": "/x/dee", "brings": []}}))
        elif req.method == "POST" and bare == "/compositions/run-spec":
            await r.fulfill(**json_body({"composition": "browse", "kind": "objects", "count": 0, "items": []}))   # an empty list, not a failed read
        elif req.method == "POST":
            await r.fulfill(**json_body({"ok": True, "rev": 1, "detail": ""}))
        elif bare == "/home":
            await r.fulfill(**json_body(_HOME))
        elif bare == "/home/startable":
            await r.fulfill(**json_body({"seats": [{"id": "seat:x", "name": "Dee", "project": "alpha", "last_worked": _ISO}]}))
        elif bare in ("/agents/status",):
            await r.fulfill(**json_body({"sessions": {}, "usage": None}))
        elif bare == "/agents/roles":
            await r.fulfill(**json_body({"roles": {}}))
        elif bare == "/needs":
            await r.fulfill(**json_body({"items": [], "needs_you": 0, "flags": {}}))
        elif bare == "/story":   # a finished work item
            await r.fulfill(**json_body({"ref": "thread:old", "id": "x", "state": "resolved", "kind": "work item", "project": "alpha", "changed": [], "took": {}, "around": None, "exchange": None,
                                         "asked": {"text": "The whole text of the old thread.", "who": "agent:a", "at": _ISO}, "answered": {"kind": "closed", "who": "agent:a", "at": _ISO, "text": "Done."}}))
        elif bare == "/needs/item":
            await r.fulfill(**json_body({"ok": True, "source": "thread", "id": "x", "text": "The whole text of the old thread."}))
        elif bare == "/needs/since":
            await r.fulfill(**json_body({"since": _ISO, "projects": []}))
        elif bare == "/work":
            await r.fulfill(**json_body({"items": [], "piles": [], "projects": []}))
        elif bare == "/messages":
            await r.fulfill(**json_body({"items": [_ROW], "older": None, "waiting": 1}))
        elif bare == "/messages/people":
            await r.fulfill(**json_body({"people": [{"id": "agent:ada", "name": "Ada", "project": "alpha"}]}))
        elif bare.startswith("/messages/"):
            await r.fulfill(**json_body({"id": 1, "people": ["Ada"], "waiting": 1, "can": ["reply"], "older": None, "items": [
                {"id": 9, "from": "Ada", "to": "You", "you": False, "at": _ISO, "text": "Can I delete the old logs?", "asks": True, "waiting": True}]}))
        elif bare == "/settings":
            await r.fulfill(**json_body({"settings": [{"key": "backup_hour", "label": "When backups run", "help": "Backups at night, when this computer is idle", "group": "backups", "type": "bool", "value": True, "default": True, "effect": "immediate", "when": "At once."}, {"key": "backup.thin_weeks", "label": "Keep weekly backups for", "help": "How long the weekly copies are kept.", "group": "backups", "type": "bool", "value": True, "default": True, "effect": "immediate", "when": "At once."}], "groups": [{"key": "backups", "name": "Backups"}], "repairs": []}))
        elif bare == "/find":
            await r.fulfill(**json_body({"threads": [{"id": "0a1b2c3d-0000-4000-8000-0000000000c1", "title": "Old logs thread", "state": "closed", "project": "alpha"}, {"id": "0a1b2c3d-0000-4000-8000-0000000000c2", "title": "Live logs thread", "state": "open", "project": "alpha"}], "decisions": [{"id": "d1", "title": "We keep logs for a year", "project": "alpha"}], "messages": [{"id": 1, "text": "Can I delete the old logs?", "people": ["Ada"], "project": "alpha"}, {"id": 5, "text": "Other logs note", "people": ["Bo"], "project": "beta"}]}))
        elif bare.endswith("/commands"):
            await r.fulfill(**json_body({"commands": [{"name": "compact", "about": "Sum up this conversation"}, {"name": "cost", "about": "What it has cost"}]}))
        elif bare.endswith("/conversation"):
            await r.fulfill(**json_body({"items": [], "older": None, "latest": "0", "name": "Ada"}))
        elif bare == "/objects/kinds":
            def _k(t: str, name: str, n: int) -> dict[str, Any]:
                return {"type": t, "name": name, "count": n, "opens": "page", "opens_words": "its page"}
            await r.fulfill(**json_body({"total": 43, "systems": [], "groups": [
                {"key": "work", "name": "Work", "count": 13, "kinds": [_k("Decision", "Decisions", 10), _k("Thread", "Threads", 3)]},
                {"key": "changes", "name": "Changes", "count": 8, "kinds": [_k("File", "Files", 8)]},
                {"key": "messages", "name": "Messages", "count": 12, "kinds": [_k("Message", "Messages", 12)]},
                {"key": "people", "name": "Agents and people", "count": 7, "kinds": [_k("Seat", "Seats", 5), _k("Person", "People", 2)]},
                {"key": "suggestions", "name": "Suggestions", "count": 3, "kinds": [_k("Proposal", "Proposals", 3)]}]}))
        elif bare == "/objects/counts":
            await r.fulfill(**json_body({"total": 50, "by_type": {"Decision": 10, "File": 8, "Seat": 5, "Person": 2, "Message": 12, "Type": 7, "Proposal": 3, "Thread": 3}}))
        elif bare == "/schema":
            await r.fulfill(**json_body({"object_types": [], "link_types": []}))
        elif bare.startswith("/objects") or bare.startswith("/compositions") or bare == "/schema":
            await r.fulfill(**json_body([] if bare == "/objects" or bare == "/compositions" else {}))
        else:
            await r.fulfill(status=404, content_type="application/json", body="{}")

    await page.route("http://osiris.test/**", route)
    await page.goto("http://osiris.test/ui/index.html" + search)
    await page.wait_for_function("typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE", timeout=15000)
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    return browser, page, errors


async def _until(page: Any, js: str, arg: Any = None) -> None:
    """Wait for the thing the next line reads or clicks, not for a fixed time: a busy machine draws it later, a real fault never draws it."""
    await page.wait_for_function(f"(a) => {{ try {{ return !!({js}); }} catch (e) {{ return false; }} }}", arg=arg, timeout=20000)


async def _seen(page: Any, selector: str, state: str = "attached") -> None:
    await page.wait_for_selector(selector, state=state, timeout=20000)


async def _asked(page: Any, words: str) -> None:
    """The one search has answered for these words (the debounce and the server's groups are in)."""
    await _until(page, "OMNI_LAST && OMNI_LAST.q === a && !OMNI_PENDING", words)


async def _posted(page: Any, calls: list[tuple[str, str, Any]], path: str) -> None:
    """The console has been sent this POST (and gave its answer back to the page)."""
    for _ in range(200):
        if any(m == "POST" and pth == path for m, pth, _b in calls):
            await page.wait_for_timeout(100)
            return
        await page.wait_for_timeout(100)
    raise AssertionError(f"no POST to {path} within 20 seconds")


async def _quiet(page: Any) -> None:
    """Every read asked for has been answered and no new one comes for a moment, so nothing redraws under a test that measures."""
    quiet = 0
    for _ in range(200):
        quiet = quiet + 1 if not page.inflight else 0
        if quiet >= 4:
            return
        await page.wait_for_timeout(100)
    raise AssertionError("the page did not go quiet in 20 seconds")


async def _ada(page: Any) -> None:
    """Ada's conversation is open and its first read has come in (a later answer would redraw what a test is measuring)."""
    await page.locator(".crew-nm, .talk-pick-name").filter(has_text="Ada").first.click()
    await _until(page, "!!document.getElementById('talk-text') && !!TALK.ready")
    await _quiet(page)


async def _pressed(page: Any, key: str, js: str) -> None:
    """A key pressed before the page has set its handlers is lost: press again until what it does has happened (20 seconds at most)."""
    for _ in range(10):
        await page.keyboard.press(key)
        try:
            await page.wait_for_function(f"() => {{ try {{ return !!({js}); }} catch (e) {{ return false; }} }}", timeout=2000)
            return
        except Exception:
            await page.evaluate("document.activeElement && document.activeElement.blur && document.activeElement.blur()")
    raise AssertionError(f"{key} did nothing in 20 seconds")


async def _ready(page: Any) -> None:
    """A reloaded console has drawn its list of agents."""
    await page.wait_for_function("typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE", timeout=20000)
    await _seen(page, ".crew-nm, .talk-pick-name")


def _run(coro: Any) -> Any:
    return asyncio.run(coro)  # unbounded-wait-ok: every wait inside has a timeout of its own


def test_the_menu_is_a_slim_rail_that_opens_and_is_remembered(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            out["items"] = await page.eval_on_selector_all("#nav-items .lens-item", "els => els.map(e => [e.dataset.surface, e.getAttribute('aria-label'), e.title])")
            out["slim"] = await page.evaluate("document.getElementById('left').getBoundingClientRect().width")
            out["title"] = await page.inner_text("#page-title")
            out["current"] = await page.eval_on_selector_all("#nav-items [aria-current]", "els => els.map(e => e.dataset.surface)")
            out["top_tabs"] = await page.evaluate("!!document.querySelector('#bar .chin-tab')")
            await page.click("#rail-btn"); await _until(page, "document.getElementById('left').getBoundingClientRect().width > 150")
            out["open"] = await page.evaluate("document.getElementById('left').getBoundingClientRect().width")
            out["expanded"] = await page.get_attribute("#rail-btn", "aria-expanded")
            await page.reload(); await page.wait_for_function("typeof ACTIVE_SURFACE !== 'undefined' && ACTIVE_SURFACE"); await _until(page, "!!document.querySelector('#nav-items .lens-item')")
            out["kept"] = await page.evaluate("document.getElementById('main').classList.contains('railopen')")
            await browser.close()
            return out

    got = _run(go())
    assert got["items"] == [["conversations", "Agents", "Agents"], ["browse", "Map", "Map"], ["backups", "Backups", "Backups"], ["settings", "Settings", "Settings"]]
    assert got["slim"] == 48 and got["open"] > 150 and got["expanded"] == "true" and got["kept"] is True
    assert got["title"] == "Agents" and got["current"] == ["conversations"] and got["top_tabs"] is False
    assert not got["errors"], got["errors"]


def test_old_names_open_global_details_on_the_right_filter(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            state = "[location.search, DET.scope && DET.scope.kind, DET.filter, ACTIVE_SURFACE, document.getElementById('page-title').textContent]"
            for old in ("home", "work", "messages"):
                await page.evaluate(f"switchSurface('{old}')"); await _until(page, "ACTIVE_SURFACE === 'conversations' && DET.scope && DET.scope.kind === 'global' && DET.filter === ({home: 'work', work: 'work', messages: 'mail'})[a] && location.search.startsWith('?open=global') && document.getElementById('page-title').textContent === 'Agents'", old)
                out[old] = await page.evaluate(state)
            out["mail_drawn"] = await page.evaluate("!!document.querySelector('.sd-list [data-side-person]')")
            await page.evaluate("openNeeds()"); await _until(page, "DET.filter === 'work' && location.search.includes('f=work')")
            out["needs"] = await page.evaluate(state)
            await page.evaluate("openMail(1)"); await _until(page, "DET.filter === 'mail' && location.search.includes('i=m%3A1') && !!document.querySelector('#det-mail .talk-turn')")
            out["mail1"] = await page.evaluate(state)
            out["read"] = await page.evaluate("!!document.querySelector('#det-mail .talk-turn')")
            await page.evaluate("switchSurface('browse')"); await _until(page, "MP.open && !MP.dots && ACTIVE_SURFACE === 'conversations' && new URLSearchParams(location.search).get('open') === 'global'")   # the picture stands in Global
            await page.evaluate("mapDots()"); await _until(page, "ACTIVE_SURFACE === 'browse' && document.getElementById('page-title').textContent === 'Map'")
            out["map"] = await page.evaluate("[ACTIVE_SURFACE, document.getElementById('page-title').textContent]")
            await page.evaluate("switchSurface('nonsense')"); await page.wait_for_timeout(200)   # checks that nothing happens: a fixed wait is right here
            out["typo"] = await page.evaluate("ACTIVE_SURFACE")
            out["visits"] = [b["page"] for m, pth, b in calls if pth.startswith("/home/visit")]
            out["console_posts"] = [b for m, pth, b in calls if pth == "/console"]
            await browser.close()
            return out

    got = _run(go())
    for old in ("home", "work"):
        assert got[old][0].startswith("?open=global") and got[old][1:4] == ["global", "work", "conversations"] and got[old][4] == "Agents"
    assert got["messages"][2] == "mail" and "f=mail" in got["messages"][0] and got["mail_drawn"] is True
    assert got["needs"][2] == "work" and "f=work" in got["needs"][0]
    assert got["mail1"][2] == "mail" and "i=m%3A1" in got["mail1"][0] and got["read"] is True
    assert got["map"] == ["browse", "Map"] and got["typo"] == "browse"
    assert "conversations" in got["visits"] and "browse" in got["visits"]      # the visit note is still sent
    assert all("surface" not in (b or {}) for b in got["console_posts"])       # and the page name no longer is
    assert not got["errors"], got["errors"]


def test_an_old_stored_page_and_the_bare_address(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("sessionStorage.setItem('osiris.surface', 'messages')")
            await page.goto("http://osiris.test/ui/index.html"); await _until(page, "ACTIVE_SURFACE === 'conversations' && DET.scope && DET.scope.kind === 'global' && DET.filter === 'mail'")
            out = await page.evaluate("[ACTIVE_SURFACE, DET.filter, DET.scope && DET.scope.kind]")
            await page.evaluate("sessionStorage.setItem('osiris.surface', 'work')")
            await page.goto("http://osiris.test/ui/index.html"); await _until(page, "ACTIVE_SURFACE === 'conversations' && DET.scope && DET.scope.kind === 'global' && DET.filter === 'work'")
            out2 = await page.evaluate("[ACTIVE_SURFACE, DET.filter, DET.scope && DET.scope.kind]")
            await page.evaluate("sessionStorage.clear()")
            await page.goto("http://osiris.test/ui/index.html"); await _until(page, "ACTIVE_SURFACE === 'conversations' && !!HOME_DATA")
            out3 = await page.evaluate("[ACTIVE_SURFACE, location.search]")
            await browser.close()
            return {"messages": out, "work": out2, "bare": out3, "errors": errors}

    got = _run(go())
    assert got["messages"] == ["conversations", "mail", "global"]
    assert got["work"] == ["conversations", "work", "global"]
    assert got["bare"][0] == "conversations"
    assert not got["errors"], got["errors"]


def test_backups_and_settings_close_with_the_button_and_escape_and_give_the_place_back(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openMail()"); await _seen(page, ".sd-list .sd-open")
            await page.click(".sd-list .sd-open >> nth=0"); await _until(page, "!!document.querySelector(\".sd-list [data-det-open^='m:']\") || !!document.getElementById('mail-text')")
            if await page.query_selector(".sd-list [data-det-open^='m:']"):
                await page.click(".sd-list [data-det-open^='m:'] >> nth=0")
            await page.wait_for_selector("#mail-text")
            await page.fill("#mail-text", "half a thought")
            await page.evaluate("document.querySelector('#det-mail').dataset.mark = 'same node'")
            before = await page.evaluate("location.search")
            out: dict[str, Any] = {"errors": errors}
            await page.click("#nav-backups"); await page.wait_for_selector(".bk-page", state="attached", timeout=20000)
            out["backups_open"] = await page.evaluate("[!document.getElementById('overlay').hidden, document.getElementById('overlay-title').textContent, ACTIVE_SURFACE, document.querySelector('.bk-page') !== null]")
            out["closebtn"] = await page.is_visible("#overlay-close")
            await page.keyboard.press("Escape"); await _until(page, "document.getElementById('overlay').hidden")
            out["after_escape"] = await page.evaluate("[document.getElementById('overlay').hidden, document.getElementById('overlay-body').innerHTML === '']")
            out["draft"] = await page.eval_on_selector("#mail-text", "e => e.value")
            out["node"] = await page.evaluate("document.querySelector('#det-mail').dataset.mark")
            out["same_place"] = (await page.evaluate("location.search")) == before
            await page.click("#nav-settings"); await page.wait_for_selector(".settings", state="attached", timeout=20000)
            out["settings_open"] = await page.evaluate("[!document.getElementById('overlay').hidden, document.getElementById('overlay-title').textContent, !!document.querySelector('.settings')]")
            await page.click("#overlay-close"); await _until(page, "document.getElementById('overlay').hidden")
            out["after_button"] = await page.evaluate("document.getElementById('overlay').hidden")
            out["draft2"] = await page.eval_on_selector("#mail-text", "e => e.value")
            # the at-home link lands on its anchor inside Backups
            await page.evaluate("openBackupsAt('bk-sec-waiting')"); await page.wait_for_selector("#bk-sec-waiting", state="attached", timeout=20000)
            out["anchor"] = await page.evaluate("[document.getElementById('overlay-title').textContent, !!document.getElementById('bk-sec-waiting')]")
            await browser.close()
            return out

    got = _run(go())
    assert got["backups_open"] == [True, "Backups", "conversations", True] and got["closebtn"] is True
    assert got["after_escape"] == [True, True]
    assert got["draft"] == "half a thought" and got["node"] == "same node" and got["same_place"] is True
    assert got["settings_open"] == [True, "Settings", True] and got["after_button"] is True and got["draft2"] == "half a thought"
    assert got["anchor"] == ["Backups", True]
    assert not got["errors"], got["errors"]


def test_on_a_phone_the_bottom_line_is_one_row_also_when_a_new_version_is_there(chromium_available: bool) -> None:
    look = """() => { chinPaint(); const e = [...document.querySelectorAll('#chin-bar button')], b = e.map(x => x.getBoundingClientRect());
      return {tops: new Set(b.map(r => Math.round(r.top))).size, right: Math.max(...b.map(r => r.right)) <= innerWidth, mark: !!document.querySelector('.chin-stale'),
              words: getComputedStyle(document.querySelector('.chin-stale .chin-text')).display, name: document.querySelector('.chin-stale').getAttribute('aria-label')}; }"""

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            out: dict[str, Any] = {"errors": errors}
            await page.evaluate("STALE.mine = 'a'; STALE.now = 'b'; CHIN.old = true")
            for width in (390, 320):
                await page.set_viewport_size({"width": width, "height": 700}); out[str(width)] = await page.evaluate(look)
            await browser.close()
            return out

    got = _run(go())
    for width in ("390", "320"):
        assert got[width]["tops"] == 1 and got[width]["right"] and got[width]["mark"], got[width]
        assert got[width]["words"] == "none" and "Reload to use it" in got[width]["name"]
    assert not got["errors"], got["errors"]


def test_on_a_phone_agents_and_map_are_tabs_in_the_bottom_bar(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            out: dict[str, Any] = {"errors": errors}
            out["tabs"] = await page.eval_on_selector_all(".chin-tab", "els => els.map(e => [e.textContent, e.getBoundingClientRect().width > 0, e.getAttribute('aria-current')])")
            out["rail"] = await page.is_visible("#left")
            out["items"] = await page.eval_on_selector_all("#chin-bar .chin-item", "els => els.map(e => e.dataset.chin)")
            await page.click(".chin-tab[data-tab=browse]"); await _until(page, "ACTIVE_SURFACE === 'browse'")
            out["map"] = await page.evaluate("ACTIVE_SURFACE")
            await page.click(".chin-tab[data-tab=conversations]"); await _until(page, "ACTIVE_SURFACE === 'conversations'")
            out["back"] = await page.evaluate("ACTIVE_SURFACE")
            await page.click("[data-chin=more]"); await _seen(page, "#chin-sheet [data-chin-go=needs]")
            out["sheet"] = await page.eval_on_selector_all("#chin-sheet [data-chin-go]", "els => els.map(e => e.dataset.chinGo + ':' + e.textContent.trim())")
            await page.click("#chin-sheet [data-chin-go=needs]"); await _until(page, "location.search.includes('open=global') && location.search.includes('v=chat')")
            out["needs"] = await page.evaluate("[location.search, DET.filter]")
            await browser.close()
            return out

    got = _run(go())
    assert [t[0] for t in got["tabs"]] == ["Agents", "Map"] and all(t[1] for t in got["tabs"]) and got["tabs"][0][2] == "page"
    assert got["rail"] is False
    assert "backup" not in got["items"] and "settings" not in got["items"]       # those two are behind More
    assert got["map"] == "browse" and got["back"] == "conversations"
    assert "needs:Open what needs you" in got["sheet"] and "mail:Open Mail" in got["sheet"] and "backups:Open Backups" in got["sheet"] and "settings:Open Settings" in got["sheet"]
    assert "v=chat" in got["needs"][0] and "open=global" in got["needs"][0]   # the page itself, which asks one question at a time
    assert not got["errors"], got["errors"]


def test_the_chin_has_no_settings_item_on_a_wide_screen_and_centres_its_items(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _seen(page, "#chin-bar [data-chin=needs]")   # the bar is drawn once the first answers are in
            out["items"] = await page.eval_on_selector_all("#chin-bar .chin-item", "els => els.map(e => e.dataset.chin)")
            out["centre"] = await page.evaluate("(() => { const b = document.getElementById('chin').getBoundingClientRect(), i = document.querySelector('.chin-items').getBoundingClientRect(); return Math.abs((i.left + i.right) / 2 - (b.left + b.right) / 2) })()")
            out["more_right"] = await page.evaluate("document.querySelector('.chin-more').getBoundingClientRect().right > document.getElementById('chin').getBoundingClientRect().right - 40")
            out["tabs_shown"] = await page.is_visible(".chin-tabs")
            await browser.close()
            return out

    got = _run(go())
    assert "settings" not in got["items"] and "needs" in got["items"]
    assert got["centre"] < 60 and got["more_right"] is True and got["tabs_shown"] is False
    assert not got["errors"], got["errors"]


def test_resume_all_start_box_digest_and_the_quiet_line_in_the_page(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, "[data-hi=confirm-all]")
            out: dict[str, Any] = {"errors": errors}
            out["resume"] = await page.inner_text("[data-hi=confirm-all]")
            await page.click("[data-hi=confirm-all]")
            out["ask"] = await page.inner_text(".home-confirm")
            await page.click("[data-hi=resume-all]"); await _posted(page, calls, "/home/resume")
            await page.evaluate("openDetails('global', 'running', null)"); await _seen(page, "[data-side-part=start]")
            await page.click("[data-side-part=start]"); await page.click(".sd-list .sd-open >> nth=0"); await _seen(page, ".sd-read textarea")
            out["last_worked"] = await page.inner_text(".sd-read"); out["ask_first"] = await page.get_attribute(".sd-read textarea", "placeholder")
            await page.fill(".sd-read textarea", "Please carry on")
            await page.click(".sd-read button[type=submit]"); await _posted(page, calls, "/home/start")
            out["posts"] = [(pth, b) for m, pth, b in calls if m == "POST" and pth.startswith("/home/")]
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, "[data-hi=confirm-all]")
            await page.evaluate("HOME_DATA.unsure = true; talkPaintFrame()")
            out["unsure"] = await page.inner_text(".hi-unsure")
            await browser.close()
            return out

    got = _run(go())
    assert got["resume"] == "Resume all 2 stopped sessions…" and "costs money" in got["ask"]
    assert ("/home/resume", {"sessions": ["j2", "j3"]}) in got["posts"]
    assert "Last worked" in got["last_worked"] and got["ask_first"] == "First message (optional)"
    assert ("/home/start", {"seat": "seat:x", "text": "Please carry on"}) in got["posts"]
    assert got["unsure"] == "These states are from the last saved report and may be out of date."
    assert not got["errors"], got["errors"]


@needs_node
def test_openmail_and_opennedes_exist_and_set_the_right_filter() -> None:
    assert _NODE is not None
    script = (f"const d=require({json.dumps(str(_STATIC / 'details.js'))});"
              "const calls=[]; global.openDetails=(...a)=>{calls.push(a)};"
              "d.openMail(); d.openMail(5); d.openNeeds();"
              "process.stdout.write(JSON.stringify(calls))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(done.stdout) == [["global", "mail", None], ["global", "mail", "m:5"], ["global", "work", None]]


def test_a_first_message_survives_the_trust_question(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', 'running', null)"); await _until(page, "typeof homeLoad === 'function' && typeof detPaint === 'function' && !!HOME_DATA")
            # the agents not running arrive a moment after the first answer on a busy machine: read again and wait for them
            await page.evaluate("homeLoad().then(() => detPaint(true))"); await page.wait_for_selector("[data-side-part=start]", state="attached", timeout=20000)
            out: dict[str, Any] = {"errors": errors}
            await page.click("[data-side-part=start]"); await page.click(".sd-list .sd-open >> nth=0"); await _seen(page, ".sd-read textarea")
            await page.fill(".sd-read textarea", "trusty")
            await page.click(".sd-read button[type=submit]")
            # the refusal comes back when it comes back: a busy computer needs longer than a fixed wait
            await page.wait_for_function("sessionStorage.getItem('osiris.start.first') && document.querySelector('.sd-read .home-result')", timeout=20000); await page.wait_for_timeout(300)
            out["box"] = await page.eval_on_selector(".sd-read textarea", "e => e.value")
            out["kept"] = await page.evaluate("sessionStorage.getItem('osiris.start.first')")
            out["said"] = await page.inner_text(".sd-read .home-result")
            # the agent is started from the list after the trust answer: it now runs, the words are offered again
            await page.evaluate("window.homeLoad = async () => {}")   # the poll must not overwrite what the test sets up, however slow the computer is
            await page.evaluate("HOME_DATA.startable = []; HOME_DATA.sessions.push({id: 'j9', name: 'Dee', project: 'alpha', state: 'idle', line: '', at: new Date().toISOString(), can: ['send'], object: null, url: '', session: 'j9'}); detPaint(true)")
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, ".hi-first-msg")
            out["offer"] = await page.inner_text(".hi-first-msg")
            await page.click("[data-hi=send-first]")
            for _ in range(40):   # until it is sent: a busy computer needs longer than a fixed wait
                if any(pth == "/home/send" for _m, pth, _b in calls):
                    break
                await page.wait_for_timeout(200)
            await _until(page, "[null, '{}'].includes(sessionStorage.getItem('osiris.start.first'))")
            out["posts"] = [(pth, b) for m, pth, b in calls if m == "POST" and pth in ("/home/send", "/home/start")]
            out["after"] = await page.evaluate("sessionStorage.getItem('osiris.start.first')")
            await browser.close()
            return out

    got = _run(go())
    assert got["box"] == "trusty" and "trusty" in got["kept"] and "Dee" in got["kept"]
    assert "not trusted" in got["said"].lower()
    assert "was not sent yet" in got["offer"] and "trusty" in got["offer"]
    assert ("/home/send", {"session": "j9", "text": "trusty"}) in got["posts"]
    assert got["after"] in (None, "{}")
    assert not got["errors"], got["errors"]


def test_a_search_hit_for_a_closed_thread_opens_its_story_and_says_closed(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            hits = "searchEverything({threads: [{id: '0a1b2c3d-0000-4000-8000-000000000001', title: 'Old thing', project: 'alpha', state: 'closed'}, {id: '0a1b2c3d-0000-4000-8000-000000000002', title: 'Live thing', project: 'alpha', state: 'open'}], messages: []}, [])"
            await page.evaluate(f"{hits}[1].run()"); await _until(page, "((document.getElementById('story-page') || {}).textContent || '').includes('The whole text of the old thread.')")   # open hits come first
            out: dict[str, Any] = {"errors": errors}
            out["story"] = await page.text_content("#story-page") or ""
            await page.evaluate("storyClose()")
            await page.evaluate(f"{hits}[0].run()"); await _until(page, "location.search.includes('open=project%3Aalpha') && location.search.includes('f=work')")
            out["open_hit"] = await page.evaluate("[location.search, DET.scope && DET.scope.kind + ':' + DET.scope.id, DET.filter]")
            await browser.close()
            return out

    got = _run(go())
    assert "Closed" in got["story"] and "The whole text of the old thread." in got["story"] and "Reopen" in got["story"]
    assert "open=project%3Aalpha" in got["open_hit"][0] and "f=work" in got["open_hit"][0]
    assert not got["errors"], got["errors"]


def test_unread_means_one_thing_in_the_bar_the_tab_and_the_heading(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', '', null)"); await _until(page, "!!DET.data && !!DET.data.mail && !!document.querySelector('[data-side-tab=mail]')")
            out: dict[str, Any] = {"errors": errors}
            count = "(document.querySelector('[data-side-tab=mail] .sd-n') || {}).textContent || ''"
            await page.evaluate("DET.data.mail.waiting = 7; detPaint(true)"); out["seven"] = await page.evaluate(count)
            await page.evaluate("DET.data.mail.waiting = 0; detPaint(true)"); out["none"] = await page.evaluate(count)
            out["chin"] = await page.evaluate("(document.querySelector('.chin-unread .chin-text') || {}).textContent || ''")
            await browser.close()
            return out

    got = _run(go())
    assert got["seven"] == "7" and got["none"] == ""         # nothing unread: no number, never a 0
    assert "1" in got["chin"]                                # the bar reads the same /messages count the mail does
    assert not got["errors"], got["errors"]



def test_reads_go_through_netget_and_an_old_number_is_called_old(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            out["order"] = await page.evaluate("[...document.scripts].map(s => s.src.split('/').pop()).filter(Boolean).slice(0, 3)")
            out["wakers"] = await page.evaluate("NET.wakers.length")
            out["fresh"] = await page.evaluate("!!document.querySelector('.chin-old')")
            await page.evaluate("CHIN.old = true; chinPaint()")
            out["old"] = await page.evaluate("document.querySelector('.chin-old') && document.querySelector('.chin-old').textContent")
            # a read that drops keeps the last good home data and does not blank it
            await page.evaluate("window.__fetch = window.fetch; window.fetch = (u, i) => String(u).startsWith('/home') ? Promise.reject(new TypeError('net::ERR_NETWORK_CHANGED')) : window.__fetch(u, i)")
            await page.evaluate("NET.retry = [10, 10, 10]")
            out["kept"] = await page.evaluate("homeLoad().then(() => 'read', () => 'failed').then(r => [r, HOME_DATA.sessions.length])")
            await browser.close()
            return out

    got = _run(go())
    assert got["order"][:2] == ["theme.js", "netget.js"]
    assert got["wakers"] >= 3 and got["fresh"] is False and got["old"] == "old" and got["kept"] == ["failed", 3]   # the read fails, what was on screen is not blanked
    assert not got["errors"], got["errors"]


def test_none_of_my_files_opens_an_event_source_itself() -> None:
    for name in ("mail.js", "homeitems.js", "surfaces.js", "chin.js", "home.js", "details.js"):
        assert "new EventSource" not in (_STATIC / name).read_text(), name


def test_the_top_bar_says_what_is_open_over_the_page(chromium_available: bool) -> None:
    async def go() -> list[str]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1440, calls)
            got = [await page.inner_text("#page-title")]
            await page.click("#nav-backups"); await _until(page, "document.getElementById('page-title').textContent === 'Backups'")
            got.append(await page.inner_text("#page-title"))
            await page.click("#nav-settings"); await _until(page, "document.getElementById('page-title').textContent === 'Settings'")
            got.append(await page.inner_text("#page-title"))
            await page.keyboard.press("Escape"); await _until(page, "document.getElementById('page-title').textContent === 'Agents'")
            got.append(await page.inner_text("#page-title"))
            await browser.close()
            return got

    assert _run(go()) == ["Agents", "Backups", "Settings", "Agents"]


def test_agents_not_running_come_last_in_the_running_group(chromium_available: bool) -> None:
    async def go() -> list[str]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, "[data-hi=confirm-all]")
            await page.evaluate("openDetails('global', 'running', null)"); await _seen(page, "[data-side-part=start]")
            order = await page.evaluate("[...document.querySelectorAll('.sd-part')].map(e => e.dataset.sidePart)")
            await browser.close()
            return order

    order = _run(go())
    assert order[-1] == "start" and "start" not in order[:-1]


def _type(page: Any, text: str) -> Any:
    return page.evaluate("(t) => { const i = document.getElementById('search'); i.focus(); i.value = t; handleOmniSearchInput(t); }", text)


def test_the_one_search_has_its_groups_in_order_and_instant_ones_come_first(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openDetails('global', '', null)"); await _until(page, "!!DET.data && !!HOME_DATA && !!document.querySelector('[data-hi=confirm-all]')")
            out: dict[str, Any] = {"errors": errors}
            # an agent by a few letters, at once (no server): Agents group only
            await _type(page, "cy")
            out["instant"] = await page.evaluate("OMNI_ITEMS.map(i => [i.cat, i.label])")
            await _asked(page, "cy")
            await _type(page, "logs"); await _asked(page, "logs")
            out["groups"] = await page.evaluate("OMNI_ITEMS.map(i => i.cat).filter((c, n, a) => a.indexOf(c) === n)")
            out["everything"] = await page.evaluate("OMNI_ITEMS.filter(i => i.cat === 'Everything').map(i => i.hint)")
            out["listed"] = await page.evaluate("[...document.querySelectorAll('#omni-list .omni-cat')].map(e => e.textContent)")
            await browser.close()
            return out

    got = _run(go())
    assert got["instant"] and got["instant"][0] == ["Agents", "Cy"]
    assert got["groups"].index("In mail") < got["groups"].index("Everything")
    assert "Agents" not in got["groups"] or got["groups"].index("Agents") < got["groups"].index("Everything")
    assert any(h.startswith("Thread · open") for h in got["everything"]) and any(h.startswith("Thread · closed") for h in got["everything"])
    assert any(h.startswith("Decision") for h in got["everything"])
    # what was said in conversations comes last, under every other group
    others = [c for c in got["listed"] if c != "In conversations"]
    assert others[-1] == "Everything" and got["listed"][0] == "In mail"
    assert "In conversations" not in got["listed"] or got["listed"][-1] == "In conversations"
    assert not got["errors"], got["errors"]


def test_a_hit_inside_the_open_conversation_and_in_its_work_opens_by_address(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("openConversation('j1')"); await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            out: dict[str, Any] = {"errors": errors}
            await page.evaluate("TALK.items = [{id: '7.2', who: 'agent', text: 'We moved the zebra fence to the north side'}, {id: '8.1', who: 'tool', tool: {name: 'Edit', summary: 'a file'}}]")
            await _type(page, "zebra"); await _asked(page, "zebra")
            out["cats"] = await page.evaluate("OMNI_ITEMS.map(i => [i.cat, i.hint])")
            await page.keyboard.press("Enter"); await _until(page, "location.search.includes('at=7.2')")
            out["address"] = await page.evaluate("location.search")
            await browser.close()
            return out

    got = _run(go())
    assert got["cats"][0][0] == "In Ada"
    assert "open=agent%3Aj1" in got["address"] and "v=chat" in got["address"] and "at=7.2" in got["address"]
    assert not got["errors"], got["errors"]


def test_each_kind_of_hit_opens_where_it_lives(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _type(page, "logs"); await _asked(page, "logs")
            pick = "(h) => { const i = OMNI_ITEMS.findIndex(x => x.hint.startsWith(h)); execOmniItem(i); }"
            await page.evaluate(pick, "Thread · open"); await _until(page, "location.search.includes('open=project%3Aalpha') && location.search.includes('i=w%3A0a1b2c3d')")
            out["thread"] = await page.evaluate("location.search")
            await _type(page, "logs"); await _asked(page, "logs")
            await page.evaluate(pick, "Thread · closed"); await _until(page, "((document.getElementById('story-page') || {}).textContent || '').includes('The whole text of the old thread.')")
            out["closed"] = await page.text_content("#story-page") or ""
            await page.evaluate("storyClose()")
            await _type(page, "logs"); await _asked(page, "logs")
            await page.evaluate("(() => { const i = OMNI_ITEMS.findIndex(x => x.cat === 'In mail'); execOmniItem(i); })()"); await _until(page, "STORY.ref === 'message:1' && !!document.getElementById('story-page')")
            out["mail"] = await page.evaluate("STORY.ref"); await page.evaluate("storyClose()")
            await _type(page, "agent:ada"); await _asked(page, "agent:ada")
            await _type(page, "ada"); await _asked(page, "ada")
            await page.evaluate("execOmniItem(OMNI_ITEMS.findIndex(x => x.cat === 'Agents'))"); await _until(page, "ACTIVE_SURFACE === 'conversations' && TALK.job === 'j1'")
            out["agent"] = await page.evaluate("[ACTIVE_SURFACE, TALK.job]")
            await browser.close()
            return out

    got = _run(go())
    assert "open=project%3Aalpha" in got["thread"] and "f=work" in got["thread"] and "i=w%3A0a1b2c3d" in got["thread"]
    assert "Closed" in got["closed"] and "The whole text of the old thread." in got["closed"]
    assert got["mail"] == "message:1"      # a mail that is found opens its story, as every other thing does
    assert got["agent"] == ["conversations", "j1"]
    assert not got["errors"], got["errors"]


def test_the_keys_move_open_and_close_the_list(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _pressed(page, "Control+k", "document.activeElement.id === 'search'")
            out["ctrlk"] = await page.evaluate("document.activeElement.id")
            await page.keyboard.press("Escape"); await page.evaluate("document.activeElement.blur()")
            await _pressed(page, "/", "document.activeElement.id === 'search'")
            out["slash"] = await page.evaluate("document.activeElement.id")
            await page.keyboard.type("c"); await _asked(page, "c")
            await page.keyboard.press("ArrowDown"); await page.keyboard.press("ArrowDown")
            out["sel"] = await page.evaluate("OMNI_SEL")
            await page.keyboard.press("ArrowUp")
            out["up"] = await page.evaluate("OMNI_SEL")
            await page.keyboard.press("Escape"); await _until(page, "document.getElementById('omni-dropdown').style.display === 'none'")
            out["closed"] = await page.evaluate("document.getElementById('omni-dropdown').style.display")
            await browser.close()
            return out

    got = _run(go())
    assert got["ctrlk"] == "search" and got["slash"] == "search"
    assert got["sel"] == got["up"] + 1 and got["closed"] == "none"
    assert not got["errors"], got["errors"]


def test_a_setting_is_found_by_name_and_opens_in_place(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _type(page, "x"); await _until(page, "!!SEARCH.settings")   # the settings list is read the first time the search opens
            await _type(page, "backups night"); await _asked(page, "backups night")
            out["hits"] = await page.evaluate("OMNI_ITEMS.filter(i => i.hint.startsWith('Setting')).map(i => [i.label, i.hint])")
            await page.evaluate("execOmniItem(OMNI_ITEMS.findIndex(x => x.hint.startsWith('Setting')))"); await _until(page, "!document.getElementById('overlay').hidden && !!document.querySelector('.set-row.set-flash') && !!document.getElementById('set-title')")
            out["open"] = await page.evaluate("[!document.getElementById('overlay').hidden, document.getElementById('page-title').textContent, !!document.querySelector('.set-row.set-flash'), document.getElementById('set-title').textContent]")
            await page.keyboard.press("Escape"); await _until(page, "document.getElementById('overlay').hidden")
            await _type(page, "dark"); await _asked(page, "dark")
            out["dark"] = await page.evaluate("OMNI_ITEMS.filter(i => i.hint.startsWith('Setting')).map(i => i.label)")
            await browser.close()
            return out

    got = _run(go())
    assert got["hits"] == [["When backups run", "Setting · Backups"]]
    assert got["open"][:3] == [True, "Settings", True] and got["open"][3] == "Backups"
    assert got["dark"] == ["Colours"]
    assert not got["errors"], got["errors"]


def test_there_is_no_other_search_box_on_the_page(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            seen = "[...document.querySelectorAll('input[type=search], input[placeholder*=Find], input[placeholder*=find]')].map(e => e.id || e.placeholder)"
            await page.evaluate("openMail()"); await _until(page, "!!DET.data && DET.filter === 'mail' && !!document.querySelector('.sd-list')")
            out["mail"] = await page.evaluate(seen)
            await page.click("#nav-settings"); await _until(page, "!document.getElementById('overlay').hidden && !!document.querySelector('.settings')")
            out["settings"] = await page.evaluate(seen)
            await page.keyboard.press("Escape")
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, "[data-hi=confirm-all]")
            out["details"] = await page.evaluate(seen)
            out["agents"] = await page.evaluate("[!!document.querySelector('.crew-find'), (document.getElementById('talk-list').textContent.indexOf('Find an agent') >= 0)]")
            await browser.close()
            return out

    got = _run(go())
    assert got["mail"] == [] and got["settings"] == [] and got["details"] == [] and got["agents"] == [False, False]
    assert not got["errors"], got["errors"]


def test_on_a_phone_the_search_is_a_whole_screen(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            out: dict[str, Any] = {"errors": errors}
            await page.click("#search-compact-btn"); await _until(page, "document.getElementById('search-container').classList.contains('expanded')")
            out["box"] = await page.evaluate("(() => { const r = document.getElementById('global-search-box').getBoundingClientRect(); return [r.left, r.top, r.width] })()")
            await page.fill("#search", "ada"); await _asked(page, "ada")
            out["list"] = await page.evaluate("(() => { const r = document.getElementById('omni-dropdown').getBoundingClientRect(); return [r.left, r.top, r.width, r.height, innerHeight] })()")
            await page.click(".search-close"); await _until(page, "!document.getElementById('search-container').classList.contains('expanded')")
            out["closed"] = await page.evaluate("[document.getElementById('search-container').classList.contains('expanded'), document.getElementById('search').value]")
            await browser.close()
            return out

    got = _run(go())
    assert got["box"][0] == 0 and got["box"][1] == 0 and got["box"][2] == 390
    left, t, w, h, vh = got["list"]
    assert left == 0 and w == 390 and t < 60 and abs((t + h) - vh) < 2          # under the box, to the bottom edge
    assert got["closed"] == [False, ""]
    assert not got["errors"], got["errors"]


def test_settings_pages_and_commands_match_on_every_word_in_any_order(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _type(page, "x"); await _until(page, "!!SEARCH.settings")            # the settings list is read once
            mine = "OMNI_ITEMS.filter(i => ['Page', 'Setting', 'Command'].includes(i.hint.split(' ')[0])).map(i => i.hint.split(' ')[0] + ':' + i.label)"
            await _type(page, "weekly backups"); await _asked(page, "weekly backups")
            out["weekly"] = await page.evaluate(mine)
            await _type(page, "backups weekly"); await _asked(page, "backups weekly")
            out["reversed"] = await page.evaluate(mine)
            await _type(page, "backups"); await _asked(page, "backups")
            out["backups"] = await page.evaluate(mine)
            await _type(page, "backups qqzzxx"); await _asked(page, "backups qqzzxx")
            out["nowhere"] = await page.evaluate(mine)
            await browser.close()
            return out

    got = _run(go())
    assert "Setting:Keep weekly backups for" in got["weekly"] and got["weekly"] == got["reversed"]
    assert got["backups"][0] == "Page:Backups"                     # the page itself comes first, above the settings
    assert got["backups"].index("Page:Backups") < got["backups"].index("Setting:When backups run")
    assert got["nowhere"] == []
    assert not got["errors"], got["errors"]


def test_typing_never_filters_the_map_and_escape_empties_the_box(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await page.click("#search"); await page.keyboard.type("logs"); await _asked(page, "logs")
            out["typed"] = await page.evaluate("ENTITY_SEARCH_QUERY")
            await page.keyboard.press("Escape"); await _until(page, "document.getElementById('search').value === ''")
            out["first_escape"] = await page.evaluate("[document.getElementById('search').value, document.activeElement.id, ENTITY_SEARCH_QUERY]")
            await page.keyboard.press("Escape"); await _until(page, "document.activeElement.id !== 'search'")
            out["second_escape"] = await page.evaluate("document.activeElement.id")
            await page.evaluate("switchSurface('browse')"); await _until(page, "MP.open")
            out["map"] = await page.evaluate("TB.q")
            # the deliberate entry is the only way to filter it, and emptying the box lifts it again
            await page.click("#search"); await page.keyboard.type("logs"); await _asked(page, "logs")
            await page.evaluate("execOmniItem(OMNI_ITEMS.findIndex(x => x.hint === 'Map'))"); await _until(page, "TB.q === 'logs'")
            out["shown"] = await page.evaluate("TB.q")
            await page.click("#search"); await page.keyboard.press("Escape"); await _until(page, "document.getElementById('search').value === '' && TB.q === ''")
            out["lifted"] = await page.evaluate("[document.getElementById('search').value, TB.q]")
            await browser.close()
            return out

    got = _run(go())
    assert got["typed"] == "" and got["first_escape"] == ["", "search", ""] and got["second_escape"] != "search"
    assert got["map"] == "" and got["shown"] == "logs" and got["lifted"] == ["", ""]
    assert not got["errors"], got["errors"]


def test_the_rows_use_the_whole_width_and_a_graph_hit_says_what_it_is(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            long_text = "A long line of mail text that has to run on across most of the row before any ellipsis shows up at all, never at twenty-five characters"
            await page.evaluate("(t) => { OMNI_ITEMS = [{cat: 'Everything', label: t, hint: 'Commit \u00b7 24 Dec', run() {}}]; document.getElementById('omni-dropdown').style.display = 'flex'; renderOmniList('x'); }", long_text)
            out["row"] = await page.evaluate("(() => { const l = document.querySelector('.omni-label'), r = document.querySelector('.omni-row'); return [l.getBoundingClientRect().width, r.getBoundingClientRect().width, l.scrollWidth > l.clientWidth] })()")
            out["graph"] = await page.evaluate("[searchGraphHit({type: 'Commit', canonical: 'commit:7cd078d16a85', snippet: 'Fix the zebra fence\\n\\nlong body', when: '2026-12-20T10:00:00Z'}), searchGraphHit({type: 'File', canonical: 'file:src/ui/static/search.js', snippet: 'x'}), searchGraphHit({type: 'Decision', canonical: 'decision:ab12cd34', snippet: 'We keep logs for a year'})].map(g => [g.label, g.kind])")
            await browser.close()
            return out

    got = _run(go())
    label_w, row_w, clipped = got["row"]
    assert label_w > row_w * 0.5, got["row"]         # not cut at about 25 characters with room to its right
    assert got["graph"] == [["Fix the zebra fence", "Commit"], ["src/ui/static/search.js", "File"], ["We keep logs for a year", "Decision"]]
    assert not got["errors"], got["errors"]


def test_global_on_a_phone_keeps_the_way_back_to_the_list(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 390, calls)
            await page.evaluate("openDetails('global', '', null)"); await _seen(page, ".talk-head .talk-all")
            back = "document.querySelector('.talk-head .talk-all').getBoundingClientRect()"
            out: dict[str, Any] = {"height": await page.evaluate(back + ".height")}
            out["head"] = await page.evaluate(
                "document.querySelector('.talk-head').getBoundingClientRect().height")
            await page.click(".talk-head .talk-all"); await _seen(page, "#talk-list", "visible")
            out["list"] = await page.is_visible("#talk-list")
            await browser.close()
            return out

    got = _run(go())
    assert got["height"] >= 36 and got["head"] >= got["height"] and got["list"]


def test_the_menu_keeps_its_place_on_the_map(chromium_available: bool) -> None:
    async def go() -> list[list[float]]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        tops = "[...document.querySelectorAll('#nav-items .lens-item')].map(e => e.getBoundingClientRect().top)"
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1440, calls)
            bar = "document.getElementById('entity-taxonomy-bar').style.display = "
            await page.evaluate(bar + "'none'")
            out = [await page.evaluate(tops)]
            await page.evaluate(bar + "'flex'")
            out.append(await page.evaluate(tops))
            await browser.close()
            return out

    without, with_types = _run(go())
    assert without and without == with_types


def test_the_map_says_one_total_in_words_and_the_six_groups_in_our_words(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _seen(page, "#entity-type-pills .tax-title")
            out: dict[str, Any] = {"errors": errors}
            out["total"] = await page.evaluate("document.querySelector('.taxonomy-total').textContent.replace(/\\s+/g, ' ').trim()")
            out["pills"] = await page.eval_on_selector_all("#entity-type-pills .tax-title", "els => els.map(e => e.textContent)")
            out["pill"] = await page.evaluate("[document.getElementById('repo-pill-label').textContent, document.getElementById('repo-pill').title, document.querySelector('#repo-dropdown .dd-action').textContent]")
            out["status"] = await page.evaluate("(() => { try { return document.getElementById('space-status-line').textContent } catch (e) { return '' } })()")
            await browser.close()
            return out

    got = _run(go())
    assert got["total"] == "43 in all"   # one number for the list and the map; the 7 type definitions in the fake census are not counted
    assert got["pills"] == ["ALL", "Work", "Changes", "Messages", "Agents and people", "Suggestions"]
    assert got["pill"][0] == "All projects" and got["pill"][2] == "All projects" and "project" in got["pill"][1] and "repo" not in got["pill"][1].lower()
    assert not got["errors"], got["errors"]


def test_the_right_panel_stays_closed_until_something_is_clicked_and_the_hint_shows_once(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            main = "document.getElementById('main').classList.contains('righthidden')"
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse' && !document.getElementById('map-hint').hidden")
            out["first"] = await page.evaluate(f"[{main}, !document.getElementById('map-hint').hidden, localStorage.getItem('osiris.maphint')]")
            await page.evaluate("onSpaceFocus('abc')"); await _until(page, "document.getElementById('map-hint').hidden")
            out["clicked"] = await page.evaluate(f"[{main}, document.getElementById('map-hint').hidden]")
            await page.evaluate("toggleRight()")
            out["closed_again"] = await page.evaluate(main)
            await page.evaluate("switchSurface('conversations')"); await _until(page, "ACTIVE_SURFACE === 'conversations'")
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse'")
            out["second_open"] = await page.evaluate("document.getElementById('map-hint').hidden")
            await browser.close()
            return out

    got = _run(go())
    assert got["first"] == [True, True, "1"]            # closed, hint on the map, remembered at once
    assert got["clicked"] == [False, True]              # a click opens the panel and takes the hint away
    assert got["closed_again"] is True                  # closing it again works
    assert got["second_open"] is True                   # shown once per browser
    assert not got["errors"], got["errors"]


def test_the_map_and_back_never_leaves_the_conversation_blank(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        look = ("({head: document.getElementById('talk-head').innerText, box: !!document.getElementById('talk-text'),"
                " body: document.getElementById('talk-body').innerText.length})")
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            # opened with no address at all: the page itself picks the conversation
            await page.evaluate("ADDR.applied = false; TALK.project = null; MP.dots = true; switchSurface('browse')")
            await _until(page, "ACTIVE_SURFACE === 'browse'")
            await page.evaluate("history.replaceState({}, '', '?open=agent:j1&v=chat'); TALK.job = 'j1';"
                                " switchSurface('conversations')")
            await _until(page, "!!document.getElementById('talk-text') && document.getElementById('talk-body').innerText.length > 0 && !!document.getElementById('talk-head').innerText.trim()")
            out["back"] = await page.evaluate(look)
            await browser.close()
            return out

    got = _run(go())
    assert got["back"]["head"].strip() and got["back"]["box"] and got["back"]["body"] > 0, got


@needs_node
def test_the_map_has_an_address_of_its_own_and_the_two_ways_of_leaving_it_are_wired() -> None:
    first = "s.surfaceFirst"
    assert _node(f"{first}('conversations', '?page=map', '')") == "browse"          # a reload on the Map stays on the Map
    assert _node(f"{first}('browse', '?page=map&open=global', '')") == "browse"
    console = (Path(__file__).parent.parent / "src" / "ui" / "static" / "console.js").read_text()
    talk = (Path(__file__).parent.parent / "src" / "ui" / "static" / "conversation.js").read_text()
    assert "'?page=map' +" in console and "talkAddressPush();   // coming back from the Map" in console
    assert "TALK.ready" in console and "get('page') === 'map'" in talk and "TALK.ready = false" in talk


def test_from_the_map_to_the_list_on_a_phone_the_address_is_the_lists(
        chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            where = "ACTIVE_SURFACE + ' ' + (new URLSearchParams(location.search).get('page') || '')"
            await page.evaluate("talkPicking(true); TALK.job = null; TALK.project = null")
            await page.evaluate("switchSurface('browse')")
            await _until(page, "(ACTIVE_SURFACE + ' ' + (new URLSearchParams(location.search).get('page') || '')) === 'browse map'")
            out: dict[str, Any] = {"map": await page.evaluate(where)}
            await page.evaluate("switchSurface('conversations')")
            await _until(page, "(ACTIVE_SURFACE + ' ' + (new URLSearchParams(location.search).get('page') || '')) === 'conversations '")
            out["list"] = await page.evaluate(where)
            await page.go_back()
            await _until(page, "(ACTIVE_SURFACE + ' ' + (new URLSearchParams(location.search).get('page') || '')) === 'browse map'")
            out["back"] = await page.evaluate(where)
            await browser.close()
            return out | {"errors": errors}

    got = _run(go())
    assert got == {"map": "browse map", "list": "conversations ", "back": "browse map",
                   "errors": []}


def test_agents_that_cannot_be_read_are_said_and_come_by_themselves(
        chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            words = "document.getElementById('talk-list').innerText"
            await page.evaluate("""() => {
              window.__load = homeLoad; HOME_DATA = null; TALK.job = null; TALK.project = null;
              sessionStorage.clear(); history.replaceState({}, '', location.pathname);
              homeLoad = () => Promise.reject(new Error('down')); return renderConversations(); }""")
            await _until(page, "document.getElementById('talk-list').innerText.includes('could not be read')")
            out: dict[str, Any] = {"down": await page.evaluate(words)}
            await page.evaluate("homeLoad = window.__load; homeLoad().then(talkPaintFrame)")
            await _until(page, "!document.getElementById('talk-list').innerText.includes('could not be read') && document.getElementById('talk-list').innerText.length > 10")
            out["up"] = await page.evaluate(words)
            await browser.close()
            return out | {"errors": errors}

    got = _run(go())
    assert "could not be read" in got["down"]
    assert "could not be read" not in got["up"] and len(got["up"]) > 10, got
    assert not got["errors"], got["errors"]


def test_while_the_first_answer_is_slow_the_page_shows_that_it_is_loading(
        chromium_available: bool) -> None:
    async def go() -> list[Any]:
        from playwright.async_api import async_playwright
        out: list[Any] = []
        async with async_playwright() as p:
            for width in (390, 1440):
                browser, page, errors = await _console(p, width, [])
                seen = await page.evaluate("""() => {
                  HOME_DATA = null; TALK.job = null; TALK.project = null; ADDR.applied = true;
                  sessionStorage.clear(); history.replaceState({}, '', location.pathname);
                  homeLoad = () => new Promise(() => {}); crewTick = () => {};
                  renderConversations();
                  const high = q => { const e = document.querySelector(q);
                    return e ? e.getBoundingClientRect().height : 0; };
                  return new Promise(r => setTimeout(() => r([high('#talk-list .crew-skel') > 20,
                    high('#talk-body .home-quiet') > 0]), 50)); }""")
                out.append([seen, errors])
                await browser.close()
        return out

    assert _run(go()) == [[[True, False], []], [[True, True], []]]


_MAP_PARTS = ["fit-btn", "back-btn", "legend-btn", "repo-pill", "entity-taxonomy-bar", "browse-drawer", "inspector-btn", "space-status-line", "cy"]


def test_nothing_of_the_map_shows_before_any_script_has_run(chromium_available: bool) -> None:
    """The first paint is the plain page: the markup itself hides the map's buttons, the project picker,
    the kinds row, the table and the detail button, so there is nothing to flash on Agents."""
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        shown = (
            "(ids) => Object.fromEntries(ids.map(i => { const el = document.getElementById(i); let e = el, hidden = !el; "
            "while (e && e !== document.body) { const cs = getComputedStyle(e); if (cs.display === 'none' || cs.visibility === 'hidden' || e.hidden) hidden = true; e = e.parentElement; } "
            "return [i, !hidden]; }))")
        out: dict[str, Any] = {}
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            for width in (390, 1440):
                page = await (await browser.new_context(viewport={"width": width, "height": 780})).new_page()

                async def no_scripts(route: Any) -> None:
                    await route.abort() if route.request.url.split("?")[0].endswith(".js") else await route.continue_()

                async def serve(route: Any) -> None:
                    name = route.request.url.split("/ui/")[-1].split("?")[0]
                    f = _STATIC / (name or "index.html")
                    if f.is_file() and not name.endswith(".js"):
                        ctype = "text/html" if name.endswith(".html") else "text/css" if name.endswith(".css") else "application/octet-stream"
                        await route.fulfill(status=200, content_type=ctype, body=f.read_bytes())
                    else:
                        await route.abort()

                await page.route("http://osiris.test/**", serve)
                await page.goto("http://osiris.test/ui/index.html", wait_until="domcontentloaded")
                out[str(width)] = await page.evaluate(shown, _MAP_PARTS)
            await browser.close()
        return out

    got = _run(go())
    for width, parts in got.items():
        assert not any(parts.values()), (width, parts)


def test_opening_the_map_still_shows_all_of_it(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            before = await page.evaluate("[document.getElementById('stage').classList.contains('panel'), document.getElementById('entity-taxonomy-bar').style.display]")
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _seen(page, ".taxonomy-total")
            after = await page.evaluate("[document.getElementById('stage').classList.contains('panel'), document.getElementById('entity-taxonomy-bar').style.display, getComputedStyle(document.getElementById('repo-pill')).visibility, document.getElementById('inspector-btn').hidden, getComputedStyle(document.querySelector('#cy')).visibility, getComputedStyle(document.getElementById('browse-drawer')).display, document.getElementById('main').classList.contains('on-home')]")
            await browser.close()
            return {"before": before, "after": after, "errors": errors}

    got = _run(go())
    assert got["before"] == [True, "none"]
    assert got["after"] == [False, "flex", "visible", False, "visible", "block", False] or got["after"][:5] == [False, "flex", "visible", False, "visible"]
    assert not got["errors"], got["errors"]


def test_a_whole_command_stands_first_and_the_selection_stays_on_what_was_chosen(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors}
            await _until(page, "!!HOME_DATA && !!document.querySelector('#nav-items .lens-item')")
            rows = "OMNI_ITEMS.slice(0, 3).map(i => i.label)"
            await _type(page, "launch dee"); out["launch_first_draw"] = await page.evaluate(f"[{rows}, OMNI_SEL]")
            await _asked(page, "launch dee"); out["launch_late"] = await page.evaluate(f"[{rows}, OMNI_SEL]")
            await _type(page, "new project"); await _asked(page, "new project"); out["new"] = await page.evaluate(f"[{rows}, OMNI_SEL]")
            await _type(page, "launch"); await _asked(page, "launch")   # no name: not a whole command
            out["bare"] = await page.evaluate("[OMNI_ITEMS[0].label, OMNI_ITEMS.some(i => i.label === 'Launch Dee')]")
            # rows that arrive later keep the selection on the very row that was chosen
            await _type(page, "stop ada"); await _asked(page, "stop ada")
            out["kept"] = await page.evaluate("""(() => {
              OMNI_SEL = OMNI_ITEMS.length - 1; const was = OMNI_ITEMS[OMNI_SEL].label;
              const key = omniSelKey(); OMNI_ITEMS = [{cat: 'X', label: 'a', hint: ''}, {cat: 'X', label: 'b', hint: ''}].concat(OMNI_ITEMS); omniFollow(key);
              return [was, OMNI_ITEMS[OMNI_SEL].label]; })()""")
            await _type(page, "stop ada"); await _asked(page, "stop ada"); await page.keyboard.press("Enter"); await _until(page, "(document.getElementById('peek').className || '').includes('on')")
            out["ask"] = await page.evaluate("[document.getElementById('peek').className.includes('on'), document.querySelector('.peek-head') && document.querySelector('.peek-head').textContent]")
            out["stopped_yet"] = [c for c in calls if c[1].startswith("/agents/stop")]
            await browser.close()
            return out

    got = _run(go())
    assert got["launch_first_draw"][0][0] == "Launch Dee" and got["launch_first_draw"][1] == 0
    assert got["launch_late"][0][0] == "Launch Dee" and got["launch_late"][1] == 0
    assert got["new"][0][0] == "New project" and got["new"][1] == 0
    assert got["bare"] == [got["bare"][0], True] and got["bare"][0] != "Launch Dee"
    assert got["kept"][0] == got["kept"][1]
    assert got["ask"][0] is True and "Stop Ada" in got["ask"][1] and got["stopped_yet"] == []
    assert not got["errors"], got["errors"]


def test_on_a_phone_back_from_a_conversation_comes_to_the_list_and_not_out_of_the_console(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            out: dict[str, Any] = {"errors": errors, "before": await page.evaluate("history.length")}
            await _ada(page)
            out["opened"] = await page.evaluate("[history.length, location.search]")
            await page.go_back(); await _until(page, "document.querySelector('.talk').classList.contains('picking')")
            out["back"] = await page.evaluate("[location.pathname, location.search, document.querySelector('.talk').classList.contains('picking')]")
            await browser.close()
            return out

    got = _run(go())
    assert got["opened"][0] == got["before"] + 1 and "open=agent" in got["opened"][1], got
    assert got["back"][0].endswith("index.html") and got["back"][1] == "" and got["back"][2] is True, got
    assert not got["errors"], got["errors"]


def test_on_a_phone_enter_is_a_new_line_and_a_round_button_inside_the_box_sends(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        out: dict[str, Any] = {}
        async with async_playwright() as p:
            for width in (390, 1440):
                calls: list[tuple[str, str, Any]] = []
                browser, page, errors = await _console(p, width, calls)
                await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
                await page.reload(); await _ready(page)
                await _ada(page)
                shown = "(() => { const b = document.querySelector('.talk-send'); const r = b && b.getBoundingClientRect(); return b ? [getComputedStyle(b).display !== 'none' && !b.hidden, r.width, r.height] : null; })()"
                row: dict[str, Any] = {"empty": await page.evaluate(shown)}
                box = page.locator("#talk-text"); await box.click(); await page.keyboard.type("first line")
                row["typed"] = await page.evaluate(shown)
                await page.keyboard.press("Enter")
                if width < 500:   # a new line and no send: the line is the thing to wait for, then a short wait shows that nothing is sent
                    await _until(page, "document.getElementById('talk-text').value.includes('\\n')"); await page.wait_for_timeout(500)
                else:
                    await _posted(page, calls, "/home/send")
                row["after_enter"] = [await box.input_value(), [c for c in calls if c[1].startswith("/home/send")]]
                if width < 500:
                    await page.keyboard.type("second line")
                    inside = await page.evaluate("(() => { const b = document.querySelector('.talk-send').getBoundingClientRect(), t = document.getElementById('talk-text').getBoundingClientRect(); return b.left >= t.left && b.right <= t.right && b.top >= t.top && b.bottom <= t.bottom + 1; })()")
                    row["inside"] = inside
                    await page.locator(".talk-send").click(); await _posted(page, calls, "/home/send")
                    row["sent"] = [c[2] for c in calls if c[1].startswith("/home/send")]
                    row["hidden_after"] = await page.evaluate(shown)
                out[str(width)] = row | {"errors": errors}
                await browser.close()
        return out

    got = _run(go())
    phone, wide = got["390"], got["1440"]
    assert phone["empty"][0] is False and phone["typed"][0] is True and phone["typed"][1] >= 36 and phone["typed"][2] >= 36
    assert phone["after_enter"][0] == "first line\n" and phone["after_enter"][1] == [] and phone["inside"] is True
    assert phone["sent"] and phone["sent"][0]["text"] == "first line\nsecond line" and phone["hidden_after"][0] is False
    assert wide["typed"][0] is False and wide["after_enter"][1] and wide["after_enter"][1][0][2]["text"] == "first line"
    assert not phone["errors"] and not wide["errors"]


def test_on_a_phone_a_tap_on_a_slash_command_still_fills_the_box(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            await page.locator("#talk-text").click(); await page.keyboard.type("/"); await _seen(page, "[data-slash]")
            rows = await page.locator("[data-slash]").count()
            first = "compact"
            await page.locator('[data-slash="compact"]').click(); await _until(page, "document.getElementById('talk-text').value.startsWith('/compact')")
            out = {"rows": rows, "first": first, "value": await page.locator("#talk-text").input_value(), "errors": errors}
            await browser.close()
            return out

    got = _run(go())
    assert got["rows"] > 0 and got["value"].startswith("/" + got["first"]), got
    assert not got["errors"], got["errors"]


def test_the_first_reads_start_with_the_page_and_the_first_real_read_takes_them(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await page.evaluate("sessionStorage.clear(); localStorage.clear(); history.replaceState({}, '', location.pathname)")
            page.reads.clear()
            await page.reload(); await _until(page, "!!HOME_DATA && Object.keys(NET_EARLY).filter(u => u.startsWith('/home') || u === '/needs' || u === '/agents/status').length === 0")
            out = await page.evaluate("({left: Object.keys(NET_EARLY)})")
            out["home"] = [r for r in page.reads if r.split("?")[0] == "/home"]
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    # every early read was taken by the real one (an address that did not match would be left over, and asked twice)
    left = [u for u in got["left"] if u.startswith("/home") or u in ("/needs", "/agents/status")]
    assert left == [], got
    # the list never waits for the count of what happened, which it does not show
    assert set(got["home"]) == {"/home?happened=no"}, got
    assert not got["errors"], got["errors"]


def test_a_send_whose_answer_is_lost_is_not_sent_twice_and_typed_words_survive_a_reload(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        out: dict[str, Any] = {}
        async with async_playwright() as p:
            for case in ("arrived", "lost", "busy"):
                posts: list[Any] = []
                browser, page, errors = await _console(p, 390, [])
                await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
                await page.reload(); await _ready(page)
                sent = {"text": ""}

                async def send(route: Any, _req: Any = None, *, posts: list[Any] = posts, sent: dict[str, str] = sent) -> None:
                    posts.append(route.request.post_data)
                    sent["text"] = json.loads(route.request.post_data)["text"]
                    await route.abort("connectionreset")   # the console went away before it answered

                async def read(route: Any, _req: Any = None, *, sent: dict[str, str] = sent, case: str = case, posts: list[Any] = posts) -> None:
                    said = [{"id": "9", "kind": "operator", "who": "you", "from": "You", "text": sent["text"], "at": _now_iso()}] if case == "arrived" and posts else []
                    await route.fulfill(**{"status": 200, "content_type": "application/json", "body": json.dumps({"items": said, "older": None, "latest": "9", "name": "Ada"})})

                await page.route("**/home/send", send)
                await page.route("**/sessions/*/conversation?*", read)
                await _ada(page)
                # the page looks three times, 1.5, 3 and 5 s apart, before it says the words did not arrive:
                # the same three looks, a tenth of a second apart (the array is the page's own, the code is not)
                await page.evaluate("TALK_LOOKS.splice(0, TALK_LOOKS.length, 60, 120, 200)")
                await page.locator("#talk-text").click(); await page.keyboard.type("do the thing")
                kept = await page.evaluate("sessionStorage.getItem('osiris.drafts')")
                if case == "lost":   # an agent between two steps takes words in at once: not seen means not there
                    await page.evaluate("(() => { let v = TALK.about; Object.defineProperty(TALK, 'about', { get: () => v && Object.assign({}, v, { state: 'idle' }), set: x => { v = x; } }); })()")
                await page.locator(".talk-send").click()
                await _until(page, {"arrived": "!sessionStorage.getItem('osiris.drafts') && document.getElementById('talk-body').innerText.includes('do the thing')",
                                    "lost": "document.getElementById('talk-box').innerText.includes('did not arrive')",
                                    "busy": "document.getElementById('talk-box').innerText.includes('may still have arrived')"}[case])
                row = {"posts": len(posts), "kept_before": kept, "draft_after": await page.evaluate("TALK.drafts[TALK.about.id] || ''"),
                       "said": await page.evaluate("document.getElementById('talk-box').innerText"),
                       "stored_after": await page.evaluate("sessionStorage.getItem('osiris.drafts')"), "errors": errors}
                if case == "lost":   # a reload brings the unsent words back
                    await page.reload(); await _ready(page)
                    if not await page.locator("#talk-text").count():
                        await _ada(page)
                    row["after_reload"] = await page.locator("#talk-text").input_value()
                out[case] = row
                await browser.close()
        return out

    got = _run(go())
    assert got["arrived"]["posts"] == 1 and got["arrived"]["draft_after"] == "" and got["arrived"]["stored_after"] is None, got
    assert "do the thing" in got["arrived"]["kept_before"]
    assert got["lost"]["posts"] == 1 and got["lost"]["draft_after"] == "do the thing", got
    assert "did not arrive" in got["lost"]["said"] and got["lost"]["after_reload"] == "do the thing", got
    # in the middle of a step the words show only after it, so nothing claims they are lost
    assert got["busy"]["posts"] == 1 and got["busy"]["draft_after"] == "do the thing", got
    assert "did not arrive" not in got["busy"]["said"] and "may still have arrived" in got["busy"]["said"], got
    assert not any(got[c]["errors"] for c in got)


def _now_iso() -> str:
    from datetime import datetime
    return datetime.now(UTC).isoformat()


def test_a_long_project_name_is_cut_with_an_ellipsis_in_the_list() -> None:
    css = (_STATIC / "osiris.css").read_text()
    assert ".crew-phead .crew-name > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }" in css


def test_a_long_conversation_works_out_and_draws_only_what_changed(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const mk = (i) => i % 3 === 0 ? { id: i + '.0', kind: 'operator', who: 'you', from: 'You', text: 'ask ' + i, at: new Date().toISOString() }
                : { id: i + '.0', kind: 'agent', who: 'agent', from: 'Ada', text: 'answer ' + i, at: new Date().toISOString() };
              // the words "5 minutes ago" are drawn anew when the minute turns: the clock stands still, or a turn in between counts them all
              let clock = Date.now(); netNow = () => clock;
              let calls = 0; const say = talkSayHtml, str = talkStretchHtml;
              talkSayHtml = function() { calls++; return say.apply(this, arguments); }; talkStretchHtml = function() { calls++; return str.apply(this, arguments); };
              TALK.older = null; TALK.follow = false; TALK.items = Array.from({ length: 400 }, (_, k) => mk(k + 200)); talkPaint();
              const first = calls; const box = document.getElementById('talk-body'), mark = box.querySelector('[data-item="300.0"]'); mark.dataset.same = 'yes';
              calls = 0; TALK.items = talkMerge(TALK.items, [mk(700)]); talkPaint(); const afterLine = calls;
              calls = 0; TALK.items = Array.from({ length: 100 }, (_, k) => mk(k + 100)).concat(TALK.items); talkPaint(true); const afterEarlier = calls;
              const kept = box.querySelector('[data-item="300.0"]'), nodes = box.querySelectorAll('[data-item]').length;
              const mid = box.querySelector('[data-item="402.0"]'); mid.dataset.same = 'mid';
              TALK.items = talkMerge(TALK.items, [Object.assign(mk(303), { text: 'changed above' }), Object.assign(mk(501), { text: 'changed below' })]); talkPaint();
              const midNow = box.querySelector('[data-item="402.0"]'), text = box.textContent;
              const between = !!midNow && midNow.dataset.same === 'mid' && text.includes('changed above') && text.includes('changed below') && box.querySelectorAll('[data-item]').length === 501;
              return { between, first, afterLine, afterEarlier, same: !!kept && kept.dataset.same === 'yes', nodes, newest: !!box.querySelector('[data-item="700.0"]'), oldest: !!box.querySelector('[data-item="100.0"]') }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["first"] >= 200 and got["afterLine"] <= 3, got        # one new line: the rest are not worked out again
    assert got["afterEarlier"] <= 80, got                            # the earlier ones only (some join into groups), not the 400 after them
    assert got["between"], got                                       # two changes: what stands between them is not written again
    assert got["same"] and got["newest"] and got["oldest"] and got["nodes"] == 501, got   # nothing hidden, the old nodes are the same nodes
    assert not got["errors"], got["errors"]


def test_steps_open_where_they_stand_and_fold_in_place_when_words_follow(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const at = new Date(Date.now() - 65000).toISOString(), wait = (ms) => new Promise(r => setTimeout(r, ms));
              const box = document.getElementById('talk-body'), say = (id, kind, text) => ({ id, kind, who: kind === 'operator' ? 'you' : 'agent', text, at });
              const cmd = (id, ok) => ({ id, kind: 'step', who: 'tool', text: '', at, tool: { name: 'Command', summary: 'a rather long description of what command ' + id + ' is there for', ok, ended: ok == null ? null : new Date().toISOString(), detail: '',
                view: Object.assign({ kind: 'command', command: 'make ' + id }, ok == null ? {} : { output: Array.from({ length: 40 }, (_, n) => id + ' line ' + n).join('\\n'), diffs: [{ path: '/w/a.py', added: 1, removed: 0, hunks: [{ old: 4, new: 4, lines: [' x', '+y'] }] }] }) } });
              TALK.about = Object.assign({}, TALK.about, { state: 'working' }); TALK.older = null; TALK.follow = true;
              TALK.items = [say('1', 'operator', 'please'), say('2', 'note', 'First I look.'), cmd('a', true), cmd('b', null)]; talkPaint(); await wait(1200);
              const live = { order: [...box.querySelectorAll('[data-item]')].map(e => e.dataset.item), open: box.querySelectorAll('.st.now').length, tick: box.querySelector('.st.now .st-tick').textContent, last: box.lastElementChild.textContent, wide: box.scrollWidth > box.clientWidth };
              TALK.items = talkMerge(TALK.items, [cmd('b', true), say('3', 'note', 'Then I write.')]); talkPaint(); await wait(200);
              const after = { order: [...box.querySelectorAll('[data-item]')].map(e => e.dataset.item), open: box.querySelectorAll('.st.now').length };
              const block = box.querySelector('details.talk-stretch'); block.open = true; const row = block.querySelector('details.st'); const empty = !row.querySelector('.st-body').firstChild; row.open = true; await wait(200);
              const more = row.querySelector('.st-out [data-st-all]'), rest = row.querySelector('.st-out .st-rest'), hid = rest.hidden; more.click();
              const body = row.textContent; TALK.items = talkMerge(TALK.items, [say('4', 'answer', 'Done.')]); talkPaint(); await wait(100);
              return { live, after, empty, hid, shown: !rest.hidden, body, kept: row.isConnected && row.open, line: row.querySelector('.talk-path').dataset.line }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["live"]["order"] == ["1", "2", "a", "b"] and got["live"]["open"] == 1, got["live"]
    assert got["live"]["tick"].startswith("1 min") and "This turn has run" in got["live"]["last"] and not got["live"]["wide"], got["live"]
    assert got["after"]["order"] == ["1", "2", "a", "b", "3"] and got["after"]["open"] == 0, got["after"]
    assert got["empty"] and got["hid"] and got["shown"] and "a line 0" in got["body"] and "a line 39" in got["body"]
    assert got["kept"] and got["line"] == "5"                     # new words leave an opened step alone
    assert not got["errors"], got["errors"]


def test_the_foot_of_a_working_conversation_is_patched_where_it_stands_and_nothing_jumps(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const at = new Date(Date.now() - 5000).toISOString(), box = document.getElementById('talk-body');
              const say = (id, kind, text) => ({ id, kind, who: kind === 'operator' ? 'you' : 'agent', text, at });
              const cmd = (id, ok, what) => ({ id, kind: 'step', who: 'tool', text: '', at, tool: { name: 'Command', summary: what || ('step ' + id), ok, ended: ok == null ? null : new Date().toISOString(), detail: '', view: Object.assign({ kind: 'command', command: 'make ' + id }, ok == null ? {} : { output: 'done ' + id }) } });
              TALK.about = Object.assign({}, TALK.about, { state: 'working' }); TALK.older = null; TALK.follow = true;
              TALK.items = [say('1', 'operator', 'please'), cmd('a', true), cmd('b', null)]; talkPaint(); await frame();
              const working = box.querySelector('.talk-writing'), live = box.querySelector('.talk-stretch.live'), nowB = box.querySelector('.st.now[data-item=b]');
              const shifts = []; new PerformanceObserver(l => l.getEntries().forEach(e => { if (!e.hadRecentInput) shifts.push(e.value); })).observe({ type: 'layout-shift' });
              // the same step goes on (its words change): everything stays the same nodes
              TALK.items = talkMerge(TALK.items, [cmd('b', null, 'step b, a little further')]); talkPaint(); await frame();
              const same1 = [box.querySelector('.talk-writing') === working, box.querySelector('.talk-stretch.live') === live, box.querySelector('.st.now[data-item=b]') === nowB];
              // b ends and c begins: the foot's blocks are the same nodes, only the step that changed kind is made again
              TALK.items = talkMerge(TALK.items, [cmd('b', true), cmd('c', null)]); talkPaint(); await frame();
              const same2 = [box.querySelector('.talk-writing') === working, box.querySelector('.talk-stretch.live') === live], now = [...box.querySelectorAll('.st.now')].map(e => e.dataset.item);
              const tick = box.querySelector('.st.now .st-tick').textContent;
              await frame(); await frame();
              return { same1, same2, now, tick, hint: document.getElementById('talk-text').placeholder, border: getComputedStyle(document.querySelector('.talk-field')).borderBottomWidth, shifts: shifts.reduce((a, b) => a + b, 0) }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["same1"] == [True, True, True], got           # a step that goes on is patched, not drawn again
    assert got["same2"] == [True, True] and got["now"] == ["c"], got   # the working line and the block at the foot keep their nodes
    assert got["hint"] == "Message Ada" and got["border"] == "1px", got   # the box says where to write, also while the agent works, and its writing line has an edge
    assert got["tick"] != "", got                              # a new clock says its time at once, so the line does not grow a moment later
    assert not got["errors"], got["errors"]


def test_the_status_is_three_lines_at_most_at_the_foot_of_the_right_and_a_press_shows_all_of_it(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              HARN.by[TALK.job] = Object.assign(HARN.by[TALK.job] || {}, { recap: { text: 'we are moving the whole workday into the console, ' .repeat(12), at: new Date().toISOString() } });
              const host = document.createElement('div'); host.style.cssText = 'position:fixed;top:60px;right:0;width:420px;z-index:9'; host.innerHTML = '<div class="sd"><div class="sd-status">' + harnessStatusHtml(TALK.job, '') + '</div></div>'; document.body.appendChild(host); await frame();
              const em = () => host.querySelector('.hd-status em'), line = parseFloat(getComputedStyle(em()).lineHeight);
              const shut = em().getBoundingClientRect().height, italic = getComputedStyle(em()).fontStyle;
              host.querySelector('.hd-status').click(); host.innerHTML = '<div class="sd"><div class="sd-status">' + harnessStatusHtml(TALK.job, '') + '</div></div>'; await frame();
              const open = em().getBoundingClientRect().height, body = getComputedStyle(document.getElementById('talk-body'));
              return { lines: shut / line, italic, openLines: open / line, mask: body.maskImage || body.webkitMaskImage }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["lines"] == 3 and got["italic"] == "italic" and got["openLines"] > 2, got      # three lines at most (the band is 92 px), in italics; the whole text on a press
    assert "linear-gradient" in got["mask"], got                                                   # the words go out under the band's edge, not cut half through
    assert not got["errors"], got["errors"]


def test_what_is_read_has_four_text_sizes_and_what_is_pressed_is_32_px_high(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""() => { const sizes = {}, own = (el) => [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
              for (const root of ['#talk-list', '.talk-head', '#talk-body', '#det-host', '#talk-strip', '.talk-box', '#talk-tools']) for (const el of document.querySelectorAll(root + ' *')) if (own(el) && el.getBoundingClientRect().width) sizes[getComputedStyle(el).fontSize] = 1;
              const small = [...document.querySelectorAll('.talk-pick, .crew-name, .sd-part, .sd-tab, .home-act, .crew-more-btn, .sd-arrow, .model-btn, .hd-seg')].filter(e => e.getBoundingClientRect().width && getComputedStyle(e).display !== 'inline').map(e => [e.className.split(' ')[0], Math.round(e.getBoundingClientRect().height)]).filter(x => x[1] < 32);
              return { sizes: Object.keys(sizes).sort(), small }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert set(got["sizes"]) <= {"11px", "12px", "13px", "14px"}, got["sizes"]        # the sizes of what is read: no half pixels, no fifth size
    assert got["small"] == [], got["small"]                                           # things to press are at least 32 px high
    assert not got["errors"], got["errors"]


def test_the_place_is_said_once_in_the_head_as_one_path_and_the_status_stands_on_the_right(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out: dict[str, Any] = {"errors": errors}
            look = """() => ({ path: document.querySelector('.hd-path').innerText.replace(/\\s+/g, ' ').trim(), steps: [...document.querySelectorAll('.hd-path .hd-step')].map(b => [b.textContent, b.dataset.id]),
              last: [(document.querySelector('.hd-here') || {}).textContent, getComputedStyle(document.querySelector('.hd-here')).fontWeight, !!document.querySelector('.hd-here .hd-mark .crew-sym')],
              side: !!document.querySelector('.sd-path'), hint: getComputedStyle(document.querySelector('.hd-statushint') || document.body).display, headers: document.querySelectorAll('.talk-head .hd-path').length })"""
            out["agent"] = await page.evaluate(look)
            await page.locator(".hd-step[data-id='alpha']").click(); await page.wait_for_timeout(2000)
            out["project"] = await page.evaluate("document.querySelector('.hd-path').innerText.replace(/\\s+/g, ' ').trim()")
            await page.locator(".hd-step[data-id='*']").click(); await page.wait_for_timeout(2000)
            out["global"] = await page.evaluate("document.querySelector('.hd-path').innerText.replace(/\\s+/g, ' ').trim()")
            await browser.close()
            return out

    got = _run(go())
    assert got["agent"]["path"] == "Global / alpha / Ada" and got["agent"]["steps"] == [["Global", "*"], ["alpha", "alpha"]], got["agent"]
    assert got["agent"]["last"][0].strip() == "Ada" and got["agent"]["last"][1] in ("600", "700", "bold") and got["agent"]["last"][2] is True   # the last step, bold, with its state dot
    assert got["agent"]["side"] is False and got["agent"]["headers"] == 1, got["agent"]                 # the right side has no path of its own
    assert got["project"] == "Global / alpha" and got["global"] == "Global", got               # the same line at the project and the global level, shorter
    assert not got["errors"], got["errors"]


def test_scrolling_up_a_long_conversation_never_moves_the_page_against_the_reader(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const box = document.getElementById('talk-body'); box.style.cssText = 'height:400px;overflow:auto;flex:none';
              const mk = (i) => i % 3 ? { id: i + '.0', kind: 'step', who: 'tool', at: new Date().toISOString(), tool: { name: 'Bash', summary: 'run ' + i, detail: 'out\\n'.repeat(5 + i % 40), ok: true } }
                : { id: i + '.0', kind: 'answer', who: 'agent', from: 'Ada', text: 'answer ' + i + ' ' + 'words '.repeat(5 + (i * 7) % 60), at: new Date().toISOString() };
              TALK.older = null; TALK.follow = false;
              TALK.items = Array.from({ length: 300 }, (_, k) => mk(k + 300)); talkPaint(); await frame();
              box.scrollTop = 900; await frame(); await frame();
              const st0 = box.scrollTop;
              // 1. what stands in a closed fold is never the thing that is held, though its box has a place
              const folded = Array.from(box.querySelectorAll('details:not([open]) [data-item]')), seen = new Set((talkPlace(box) || []).map(x => x.id));
              const inFold = folded.some(e => seen.has(e.dataset.item));
              // 2. the reader scrolls while the hold is still running: nothing is pulled back to the old place
              const d = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop');
              talkHold(talkPlace(box)); await frame();
              d.set.call(box, st0 - 120); await frame(); await frame(); await frame(); await frame();
              const pulled = d.get.call(box) - (st0 - 120);
              // 3. earlier messages added above: what the reader sees stays, and the page's scroll is not written to
              await frame();
              const shown = () => Array.from(box.querySelectorAll('[data-item]')).filter(e => !e.parentElement.closest('details:not([open])') && e.getBoundingClientRect().bottom > box.getBoundingClientRect().top + 5 && e.getBoundingClientRect().top < box.getBoundingClientRect().bottom).slice(0, 5).map(e => [e.dataset.item, Math.round(e.getBoundingClientRect().top)]);
              const before = shown(); let writes = 0;
              Object.defineProperty(box, 'scrollTop', { get() { return d.get.call(this); }, set(v) { writes++; d.set.call(this, v); }, configurable: true });
              TALK.items = Array.from({ length: 100 }, (_, k) => mk(k + 200)).concat(TALK.items); talkPaint(true); await frame(); await frame(); await frame();
              return { sh: box.scrollHeight, inFold, folded: folded.length, pulled, before, after: shown(), writes }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["sh"] > 2000 and got["folded"] > 5 and got["inFold"] is False, got
    assert abs(got["pulled"]) <= 1, got
    assert len(got["before"]) >= 3 and [b[0] for b in got["before"]] == [a[0] for a in got["after"]], got
    assert all(abs(b[1] - a[1]) <= 2 for b, a in zip(got["before"], got["after"], strict=True)), got
    assert got["writes"] <= 1, got
    assert not got["errors"], got["errors"]


def test_a_message_has_the_same_height_whether_it_is_drawn_or_skipped() -> None:
    css = (_STATIC / "osiris.css").read_text()
    assert ".talk-turn.agent > :last-child, .talk-turn.you > :last-child, .talk-working > :last-child," in css
    assert "content-visibility: auto; contain-intrinsic-size: auto 90px;" in css   # kept: it is what makes a long conversation cheap


def test_code_in_an_answer_is_coloured_when_it_comes_near_the_view_with_the_same_text_and_height(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
            await page.reload(); await _ready(page)
            await _ada(page)
            out = await page.evaluate("""async () => {
              const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const box = document.getElementById('talk-body'); box.style.cssText = 'height:400px;overflow:auto;flex:none';
              const code = 'def f(a, b=1):\\n    return a + b  # <b>x</b>\\n';
              codeHtml('x', 'python'); for (let i = 0; i < 200 && !codeReady('python'); i++) await new Promise(r => setTimeout(r, 100));   // the mode is fetched when code is first coloured
              TALK.older = null; TALK.follow = false;
              TALK.items = Array.from({ length: 120 }, (_, k) => ({ id: k + '.0', kind: 'answer', who: 'agent', from: 'Ada', text: 'Item ' + k + '\\n\\n```python\\n' + code + '```\\n\\n```\\nwords only\\n```', at: new Date().toISOString() }));
              talkPaint(); box.scrollTop = 0; await frame(); await frame(); await frame();
              const blocks = Array.from(box.querySelectorAll('pre code')), py = blocks.filter(c => c.hasAttribute('data-cx') || c.querySelector('.cx-k') || c.textContent.includes('def f'));
              const state = (c) => c.hasAttribute('data-cx') ? 'plain' : c.querySelector('[class^=cx-]') ? 'coloured' : 'none';
              const near = py[0], far = py[py.length - 1];
              const before = { near: state(near), far: state(far), plainBlock: blocks.find(c => c.textContent.startsWith('words only')).querySelector('span') === null };
              const text = far.textContent, h = far.getBoundingClientRect().height;
              box.scrollTop = box.scrollHeight; await frame(); await frame(); await frame(); await frame();
              const after = { far: state(far), same: far.textContent === text, high: Math.abs(far.getBoundingClientRect().height - h) <= 1 };
              return { n: py.length, before, after, escaped: far.innerHTML.includes('&lt;b&gt;') && !far.innerHTML.includes('<b>') }; }""")
            out["errors"] = errors
            await browser.close()
            return out

    got = _run(go())
    assert got["n"] >= 100 and got["before"] == {"near": "coloured", "far": "plain", "plainBlock": True}, got
    assert got["after"] == {"far": "coloured", "same": True, "high": True} and got["escaped"], got
    assert not got["errors"], got["errors"]


def test_pictures_stand_as_a_row_of_thumbnails_above_the_words_in_the_box_and_in_the_message(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        out: dict[str, Any] = {}
        async with async_playwright() as p:
            for width in (1440, 390):
                calls: list[tuple[str, str, Any]] = []
                browser, page, errors = await _console(p, width, calls)
                await page.evaluate("sessionStorage.clear(); history.replaceState({}, '', location.pathname)")
                await page.reload(); await _ready(page)
                await _ada(page)
                await page.locator("#talk-text").click()
                row: dict[str, Any] = {}
                row["added"] = await page.evaluate("""() => {
                  const f = (n, t) => new File([new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10, 1, 2, 3, 4])], n, { type: t });
                  const t = document.getElementById('talk-text'), dt = new DataTransfer(); dt.items.add(f('one.png', 'image/png')); dt.items.add(f('two.png', 'image/png'));
                  t.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
                  const d2 = new DataTransfer(); d2.items.add(f('three.png', 'image/png')); d2.items.add(new File(['hello'], 'notes.txt', { type: 'text/plain' }));
                  document.querySelector('.talk-box').dispatchEvent(new DragEvent('drop', { dataTransfer: d2, bubbles: true, cancelable: true }));
                  return { value: t.value, thumbs: document.querySelectorAll('.paste-pic').length, mirror: !!document.querySelector('.talk-field.has-marks .talk-mark'), marks: /\\{(image|document) \\d+\\}/.test(document.querySelector('.talk-box').innerText) }; }""")
                await page.locator("#talk-text").fill("Look at Image 3 now, and Image 9 in my own words.")
                # the layer holds the very same letters in the box's own metrics, so a name has the box's width, line breaks and caret
                row["layer"] = await page.evaluate("""() => { const t = document.getElementById('talk-text'), m = document.querySelector('.talk-mirror'), k = m.querySelector('.talk-mark'), a = getComputedStyle(t), b = getComputedStyle(m), c = getComputedStyle(k);
                  return { same: m.textContent.replace('\\u200b', '') === t.value, names: Array.from(m.querySelectorAll('.talk-mark')).map(e => e.textContent), box: ['fontSize', 'lineHeight', 'letterSpacing', 'wordSpacing', 'fontFamily', 'paddingLeft', 'paddingTop'].map(p => a[p]), layer: ['fontSize', 'lineHeight', 'letterSpacing', 'wordSpacing', 'fontFamily', 'paddingLeft', 'paddingTop'].map(p => b[p]), mark: [c.fontSize, c.paddingLeft, c.paddingRight, c.marginLeft, c.fontFamily, c.letterSpacing], width: [t.clientWidth, m.clientWidth], pointer: b.pointerEvents }; }""")
                await page.locator(".paste-pic").nth(1).locator(".paste-x").click(); await _until(page, "document.querySelectorAll('.paste-pic').length === 3")   # the middle one: a tap must hold at 390 too
                row["left"] = await page.evaluate("[document.querySelectorAll('.paste-pic').length, PASTE.by[TALK.about.id].map(p => p.kind[0] + p.n)]")
                if width < 500:
                    await page.locator(".talk-send").click()
                else:
                    await page.locator("#talk-text").press("Enter")
                await _until(page, "!document.querySelectorAll('.paste-pic').length && document.getElementById('talk-text').value === ''")   # sent: the row and the box are emptied when the console has answered
                row["posted"] = [c[2] for c in calls if c[1].endswith("/picture")]
                row["after_send"] = await page.evaluate("[document.querySelectorAll('.paste-pic').length, document.getElementById('talk-text').value]")
                # messages: new and old, a missing file
                P = "/w/.osiris-pasted/p-" + "a" * 24 + ".png"
                D = "/w/.osiris-pasted/d-" + "b" * 24 + ".pdf"
                row["shown"] = await page.evaluate("""([P, D]) => {
                  const when = new Date().toISOString();
                  TALK.items = [
                    { id: '1.0', kind: 'operator', who: 'you', from: 'You', at: when, text: '{image 1} {document 1}\\nthe new way, Image 2 is mine\\n\\nPictures the operator pasted:\\n- {image 1}: ' + P + '\\n\\nDocuments the operator attached:\\n- {document 1}: ' + D },
                    { id: '2.0', kind: 'operator', who: 'you', from: 'You', at: when, text: 'compare {image 1} with {image 2} now\\n\\nPictures the operator pasted:\\n- {image 1}: ' + P + '\\n- {image 2}: ' + P },
                  ];
                  talkPaint(); const body = document.getElementById('talk-body'), turns = body.querySelectorAll('.talk-turn.you:not(.waiting)');
                  return { thumbs: Array.from(turns).map(t => t.querySelectorAll('.talk-thumb').length), above: Array.from(turns).map(t => { const th = t.querySelector('.talk-thumbs'), w = t.querySelector('.talk-plain'); return !!th && th.getBoundingClientRect().bottom <= (t.querySelector('.talk-plain').lastChild.nodeType === 3 ? w.getBoundingClientRect().bottom : 1e9); }),
                    text: body.innerText.replace(/\\s+/g, ' '), links: body.querySelectorAll('.talk-picref').length }; }""", [P, D])
                await _until(page, "document.querySelectorAll('#talk-body .talk-thumb.gone').length === 3")   # the three missing files each say so
                row["gone"] = await page.evaluate("Array.from(document.querySelectorAll('#talk-body .talk-thumb.gone')).map(e => e.innerText.replace(/\\s+/g, ' '))")
                row["errors"] = errors
                out[str(width)] = row
                await browser.close()
        return out

    got = _run(go())
    for width, row in got.items():
        assert row["added"]["value"].split() == ["Image", "1", "Image", "2", "Image", "3", "Document", "1"] and row["added"]["thumbs"] == 4 and row["added"]["mirror"] is True and row["added"]["marks"] is False, (width, row)   # the names are in the words, and coloured
        lay = row["layer"]
        assert lay["same"] is True and lay["names"] == ["Image 3"] and lay["box"] == lay["layer"] and lay["width"][0] == lay["width"][1] and lay["pointer"] == "none", (width, lay)
        assert lay["mark"][0] == lay["box"][0] and lay["mark"][1:4] == ["0px", "0px", "0px"] and lay["mark"][4] == lay["box"][4] and lay["mark"][5] == lay["box"][2], (width, lay)   # no chip, no padding, no other size
        assert row["left"][0] == 3 and row["left"][1] == ["i1", "i3", "d1"], (width, row)                      # the middle one is out; numbers are not reused
        assert len(row["posted"]) == 1 and row["posted"][0]["text"] == "{image 1} {document 1}\nLook at {image 3} now, and Image 9 in my own words.", (width, row)
        assert row["posted"][0]["numbers"] == [1, 3, 1] and row["after_send"] == [0, ""], (width, row)
        assert row["shown"]["thumbs"] == [2, 2] and row["shown"]["links"] == 4, (width, row)
        assert "{image" not in row["shown"]["text"] and "{document" not in row["shown"]["text"], (width, row)
        assert row["gone"] == ["Image 1 is not there any more", "Image 1 is not there any more", "Image 2 is not there any more"], (width, row)   # a missing file is said in words, in its place
        assert "the new way, Image 2 is mine" in row["shown"]["text"] and "compare Image 1 with Image 2 now" in row["shown"]["text"], (width, row)   # a person's own "Image 2" stays; an old message keeps the plain name inside its sentence
        assert not row["errors"], row["errors"]


def test_the_tabs_at_the_right_keep_their_place_whatever_the_counts_on_them(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("openDetails('global', '', null)"); await _until(page, "!!DET.data && !!DET.data.mail && !!document.querySelector('[data-side-tab=mail]')")
            at = "[...document.querySelectorAll('[data-side-tab]')].map(e => Math.round(e.getBoundingClientRect().left))"
            await page.evaluate("DET.data.mail.waiting = 0; detPaint(true)"); none = await page.evaluate(at)
            await page.evaluate("DET.data.mail.waiting = 7; detPaint(true)"); seven = await page.evaluate(at)
            await page.evaluate("DET.data.mail.waiting = 12; detPaint(true)"); twelve = await page.evaluate(at)
            await browser.close()
            return {"none": none, "seven": seven, "twelve": twelve, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["none"] == got["seven"] == got["twelve"], got        # a count appears or grows and no tab moves


def test_ctrl_enter_makes_a_new_line_and_the_box_grows_also_at_a_phone_width(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await _ada(page)
            box = page.locator("#talk-text"); await box.click(); await page.keyboard.type("first")
            one = await page.evaluate("document.getElementById('talk-text').getBoundingClientRect().height")
            await page.keyboard.press("Control+Enter"); await page.keyboard.type("second")
            out = {"value": await page.evaluate("document.getElementById('talk-text').value"), "one": one,
                   "two": await page.evaluate("document.getElementById('talk-text').getBoundingClientRect().height"), "errors": errors}
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["value"] == "first\nsecond" and got["two"] > got["one"], got


def test_a_text_of_three_megabytes_pasted_in_the_box_goes_as_a_document_and_is_never_refused(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await _ada(page)
            await page.evaluate("""() => { const t = Array.from({length: 60000}, (_, i) => 'line ' + i + ': some words that make a long pasted log').join('\\n');
                TALK.drafts[TALK.about.id] = t; const b = document.getElementById('talk-text'); b.value = t; talkSendMark(); }""")
            await page.evaluate("talkSend()")
            await _until(page, "!TALK.busy && TALK.said && TALK.said.ok")
            said = await page.evaluate("TALK.said.detail")
            await browser.close()
            posts = [c for c in calls if c[0] == "POST" and (c[1].endswith("/picture") or c[1].endswith("/home/send"))]
            return {"posts": [(c[1].rsplit("/", 1)[1], len(json.dumps(c[2]))) for c in posts], "text": posts[0][2]["text"] if posts else "", "pictures": len(posts[0][2].get("pictures", [])) if posts else 0, "said": said, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert [p[0] for p in got["posts"]] == ["picture"], got                     # as a document, never as words (/home/send would be refused over 1 MB)
    assert got["text"].startswith("{document 1}\nline 0: some words") and got["pictures"] == 1
    assert "attached document" in got["said"] and "first lines" in got["said"]


def test_the_cross_on_a_finished_helper_clears_its_row_undo_brings_it_back_and_nothing_is_sent(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            import time
            now = time.time()
            kids = [{"id": "h1", "job": "j1", "kind": "helper", "name": "Research the rules", "running": False, "started": now - 900, "ended": now - 300, "model": "haiku"},
                    {"id": "h2", "job": "j1", "kind": "helper", "name": "Still running", "running": True, "started": now - 60, "ended": None}]

            async def status(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"sessions": {"j1": {"children": kids}}, "usage": None}))
            await page.route("**/agents/status", status)
            await page.evaluate("sessionStorage.clear()")
            await _ada(page)
            await page.evaluate(f"CREW.live = {{sessions: {{j1: {{children: {json.dumps(kids)}}}}}}}; detPaint(true)")
            await _seen(page, "[data-side-tab=running]"); await page.click("[data-side-tab=running]")
            await _until(page, "document.querySelectorAll('.sd-run1').length === 2")
            out: dict[str, Any] = {"cross_on": await page.evaluate("[...document.querySelectorAll('.sd-run1')].map(li => !!li.querySelector('.sd-x'))")}
            await page.click(".sd-x"); await _until(page, "document.querySelectorAll('.sd-run1').length === 1")
            out["after_cross"] = await page.evaluate("({rows: [...document.querySelectorAll('.sd-run1 .sd-rn')].map(e => e.textContent), says: document.querySelector('.sd-sub') && document.querySelector('.sd-sub').textContent})")
            await page.click("[data-side-undo]"); await _until(page, "document.querySelectorAll('.sd-run1').length === 2")
            out["after_undo"] = await page.evaluate("[...document.querySelectorAll('.sd-run1 .sd-rn')].map(e => e.textContent)")
            await page.locator(".sd-run1 .sd-open").first.click()
            out["writes"] = [c for c in calls if c[0] != "GET"]
            out["errors"] = errors
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["cross_on"] == [False, True]                      # only a finished one has a cross
    assert got["after_cross"]["rows"] == ["Still running"] and "cleared" in (got["after_cross"]["says"] or "")
    assert got["after_undo"] == ["Research the rules", "Still running"] or sorted(got["after_undo"]) == ["Research the rules", "Still running"]
    assert not [w for w in got["writes"] if "clear" in w[1] or "dismiss" in w[1]], got["writes"]     # the cross changes nothing on the server


_STORY = {"ref": "message:2", "kind": "mail", "project": "alpha",
          "asked": {"kind": "mail", "ref": "message:1", "who": "agent:bo-i", "name": "Bo", "at": _ISO, "text": "Please make the lamp in the yard bright again. It went dim after the last change."},
          "answered": {"kind": "reply", "ref": "message:2", "who": "agent:ada-i", "name": "Ada", "at": _ISO, "text": "Done in aaaaaaaa: the bulb setting was reset."},
          "changed": [{"hash": "aaaaaaaa", "title": "Make the lamp bright", "by_name": "Ada", "at": _ISO, "files": [{"status": "M", "path": "src/lamp.py"}, {"status": "A", "path": "tests/test_lamp.py"}], "files_n": 2}],
          "took": {"ask_to_answer_s": 2400, "answer_to_change_s": None, "ask_to_last_change_s": None},
          "around": {"agent": "agent:ada-i", "name": "Ada", "before": [{"kind": "mail", "ref": "message:0", "words": "Looked at the wiring of the yard", "at": _ISO}], "after": [{"kind": "mail", "ref": "message:3", "words": "Checked the lamp again at dusk", "at": _ISO}]},
          "exchange": [{"ref": "message:1", "who": "agent:bo-i", "to": "agent:ada-i", "at": _ISO, "text": "Please make the lamp in the yard bright again. It went dim after the last change."},
                       {"ref": "message:2", "who": "agent:ada-i", "to": "agent:bo-i", "at": _ISO, "text": "Done in aaaaaaaa: the bulb setting was reset."}]}
_THING = {"ref": "ref:g", "kind": "reference", "project": "alpha", "asked": None, "answered": None, "changed": [], "around": None, "exchange": None,
          "took": {"ask_to_answer_s": None, "answer_to_change_s": None, "ask_to_last_change_s": None},
          "thing": {"title": "How to mend a shed roof", "text": "Beams first, then felt. The gutter last.", "fields": [{"label": "from", "value": "the yard notebook"}],
                    "made_by": "ref:yard", "made_at": _ISO, "changed_at": _ISO},
          "links": [{"direction": "out", "type": "informs", "n": 2, "words": "informs: 2 decisions", "kinds": [{"kind": "Decision", "n": 2}], "sampled": False, "last": _ISO,
                     "examples": [{"ref": "decision:aa", "kind": "Decision", "text": "Use felt on the north shed", "at": _ISO}]},
                    {"direction": "in", "type": "cites", "n": 412, "words": "cited by: 412 people", "kinds": [{"kind": "Person", "n": 300}, {"kind": "Agent", "n": 112}], "sampled": True, "last": _ISO,
                     "examples": [{"ref": "person:ada", "kind": "Person", "text": "Ada Example", "at": _ISO}]}], "links_total": 414}


def test_a_story_opens_in_the_middle_quickly_names_what_is_unknown_and_closes_with_escape(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            out: dict[str, Any] = {}
            for width in (1440, 390):
                browser, page, errors = await _console(p, width, [])

                async def story(route: Any) -> None:
                    ref = route.request.url.split("ref=")[1]
                    body = _THING if ref.startswith("ref") else _STORY | ({"moment": {"session": "job1", "at": _ISO, "line": 200}} if ref.endswith("%3Am") else {})
                    await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

                async def talk(route: Any) -> None:
                    items = [{"id": "100.0", "at": _ISO, "who": "you", "tool": None, "text": "Make the lamp bright"},
                             {"id": "200.0", "at": _ISO, "who": "agent", "tool": None, "text": "Done, the lamp is bright again"}]
                    await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": items, "older": None, "latest": 300, "name": "Ada"}))
                await page.route("**/story?*", story)
                await page.route("**/sessions/job1/conversation*", talk)
                await _ada(page)
                # the quickest of three stories, none read before: a busy computer slows one of them, a slow page all three
                took = await page.evaluate("""async () => { let best = 1e9; for (const ref of ['message:21', 'message:22', 'message:2']) { storyClose(); const t0 = performance.now(); storyOpen(ref); await new Promise(r => { const f = () => document.querySelector('#story-page .sty-cols') ? r() : setTimeout(f, 5); f(); }); best = Math.min(best, performance.now() - t0); } return Math.round(best); }""")
                shot = await page.evaluate("({text: document.getElementById('story-page').innerText, wide: document.getElementById('story-page').scrollWidth - document.getElementById('story-page').clientWidth, small: [...document.querySelectorAll('#story-page *')].filter(e => e.children.length === 0 && e.textContent.trim() && parseFloat(getComputedStyle(e).fontSize) < 11).length})")
                await page.click("#story-page [data-story='message:0']"); await _until(page, "document.querySelectorAll('#story-page .sty-card').length >= 1 && STORY.ref === 'message:0'")
                await page.click("[data-story-back]"); await _until(page, "STORY.ref === 'message:2'")
                await page.keyboard.press("ArrowRight"); await _until(page, "STORY.ref === 'message:3'")              # the same agent's next thing
                await page.keyboard.press("ArrowLeft"); await _until(page, "STORY.ref === 'message:0' || STORY.ref === 'message:2'")
                await page.evaluate("storyOpen('decision:m')"); await _until(page, "document.querySelector('#story-page .sty-here')")
                moment = await page.evaluate("({here: document.querySelector('#story-page .sty-here').innerText, chat: !!document.querySelector('#story-page [data-story-chat]'), card: Math.round(document.querySelector('#story-page .sty-card').getBoundingClientRect().width), files: document.querySelectorAll('#story-page .sty-file').length, fn: document.querySelector('#story-page .sty-fn').getBoundingClientRect().height < 24})")
                await page.evaluate("storyOpen('ref:g')"); await _until(page, "document.querySelector('#story-page .sty-thing')")
                thing = await page.evaluate("document.getElementById('story-page').innerText")
                await page.keyboard.press("Escape"); await _until(page, "!document.getElementById('story-page')")
                out[str(width)] = {"took": took, "shot": shot, "thing": thing, "moment": moment, "errors": errors}
                await browser.close()
            return out
    got = _run(go())
    for width, r in got.items():
        assert not r["errors"], r["errors"]
        assert r["took"] < 200, (width, r["took"])
        assert "Asked" in r["shot"]["text"] and "40 min later" in r["shot"]["text"] and "The mails then" in r["shot"]["text"], r["shot"]["text"]
        assert "lamp.py" in r["shot"]["text"] and "M src/lamp.py" not in r["shot"]["text"]
        assert "Done, the lamp is bright again" in r["moment"]["here"] and r["moment"]["chat"] and r["moment"]["fn"]   # the real conversation, the moment marked, one press into the chat
        assert width == "390" or r["moment"]["card"] >= 500, r["moment"]                              # a card is as wide as the room, not a narrow column
        assert r["shot"]["wide"] <= 0 and r["shot"]["small"] == 0                                    # nothing sideways, nothing under 11 px
        assert "ref:yard" not in r["thing"] and "cited by 412" in r["thing"] and "used by 2 decisions" in r["thing"] and "Ada Example" in r["thing"] and "Linked with (414)" in r["thing"]


def test_a_name_in_the_chat_leads_to_its_story_and_back_leads_to_the_same_place(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            asked: list[Any] = []
            words = "Done in decision:954bb8ee31df and commit 9c27176d, see mail 27363. Not deadbeef1. `decision:954bb8ee31df` in code."
            filler = [{"id": f"{n}.0", "at": _ISO, "who": "agent", "tool": None, "text": f"Line {n} of a long talk about nothing named."} for n in range(20, 60)]
            items = filler + [{"id": "100.0", "at": _ISO, "who": "agent", "tool": None, "text": words}] + filler[:5]

            async def conv(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": items, "older": None, "latest": "300", "name": "Ada"}))

            async def known(route: Any) -> None:
                asked.append(json.loads(route.request.post_data or "{}")["names"])
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"known": {"decision:954bb8ee31df": "decision:954bb8ee31df", "9c27176d": "commit:9c27176d0000", "27363": "message:27363"}}))

            async def story(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(_STORY))
            await page.route("**/sessions/*/conversation*", conv)
            await page.route("**/story/known", known)
            await page.route("**/story?*", story)
            await _ada(page)
            await _until(page, "document.querySelectorAll('#talk-body .sty-ref').length === 3")
            before = await page.evaluate("({links: [...document.querySelectorAll('#talk-body .sty-ref')].map(a => a.textContent), code: document.querySelectorAll('#talk-body code .sty-ref').length, plain: document.querySelector('#talk-body').innerText.includes('deadbeef1'), top: document.getElementById('talk-body').scrollTop})")
            await page.evaluate("document.querySelectorAll('#talk-body .sty-ref')[2].scrollIntoView({block: 'center'})")
            await page.wait_for_timeout(300)
            top = await page.evaluate("document.getElementById('talk-body').scrollTop")
            await page.locator("#talk-body .sty-ref").nth(2).click()
            await _until(page, "document.querySelector('#story-page .sty-cols') && STORY.ref === 'message:27363'")
            await page.keyboard.press("Escape")
            await _until(page, "!document.getElementById('story-page')")
            after = await page.evaluate("({top: document.getElementById('talk-body').scrollTop, focus: document.activeElement && document.activeElement.className})")
            out = {"before": before, "asked": asked, "top": top, "after": after, "errors": errors}
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["before"]["links"] == ["decision:954bb8ee31df", "9c27176d", "mail 27363"] and got["before"]["code"] == 0 and got["before"]["plain"]
    assert len(got["asked"]) == 1 and "deadbeef1" in got["asked"][0] and "27363" in got["asked"][0]       # one read, and a name nobody knows is asked about, not linked
    assert got["after"]["top"] == got["top"] and "sty-ref" in str(got["after"]["focus"])                  # the chat stands where it stood


def test_a_short_project_conversation_starts_under_the_bar_and_a_long_one_stands_at_its_newest_line(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            out: dict[str, Any] = {}
            for count in (3, 60):
                browser, page, errors = await _console(p, 1440, [])

                def msg(i: int) -> dict[str, Any]:
                    return {"id": i, "from": f"Ada{i % 9}", "to": [f"Bo{i % 7}"], "text": f"Message {i} about the yard lamp.", "at": _ISO, "ask": False, "event": False, "thread": i, "reply_to": None}

                def serve(count: int) -> Any:
                    async def more(route: Any) -> None:
                        bare = route.request.url.replace("http://osiris.test", "").split("?")[0]
                        if bare.startswith("/projects/") and bare.endswith("/conversation"):
                            await route.fulfill(status=200, content_type="application/json", body=json.dumps({"id": 7}))
                        elif bare == "/conversations/7":
                            await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [msg(i) for i in range(1, count + 1)], "older": None, "total": count}))
                        else:
                            await route.fallback()
                    return more
                await page.route("**/*", serve(count))
                await page.reload()
                await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
                await page.evaluate("talkOpenProject('alpha', false)")
                await _until(page, "document.querySelector('#talk-body .pp-line')")
                await page.wait_for_timeout(500)
                out[str(count)] = await page.evaluate("""() => { const b = document.getElementById('talk-body'), l = [...b.querySelectorAll('.pp-line')], first = l[0].getBoundingClientRect(), last = l[l.length - 1].getBoundingClientRect(), box = b.getBoundingClientRect(); return { gap: Math.round(first.top - box.top), lastIn: last.bottom <= box.bottom + 2 && last.top >= box.top, scrolls: b.scrollHeight > b.clientHeight + 4 }; }""")
                out[str(count)]["errors"] = errors
                await browser.close()
            return out
    got = _run(go())
    assert not got["3"]["errors"] and not got["60"]["errors"]
    assert got["3"]["gap"] < 260 and not got["3"]["scrolls"]            # a few messages begin under the bar: no blank half page above them
    assert got["60"]["scrolls"] and got["60"]["lastIn"]                  # more than a page: the newest line is in view


def test_the_table_can_be_sorted_by_when_a_thing_last_moved_and_reads_on_from_that_key(chromium_available: bool) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            specs: list[dict[str, Any]] = []

            def rows(n: int) -> list[dict[str, Any]]:
                return [{"id": f"o{i}", "type": "Decision", "title": f"Thing {i}", "who_name": "Ada", "project": "alpha", "created_at": _ISO, "made_at": _ISO,
                         "last_moved": f"2026-12-2{i % 9}T10:00:00+00:00", "canonical": f"decision:{i}"} for i in range(n)]

            async def more(route: Any) -> None:
                bare = route.request.url.replace("http://osiris.test", "").split("?")[0]
                if bare == "/compositions/run-spec":
                    specs.append(json.loads(route.request.post_data or "{}")["spec"]["scope"])
                    await route.fulfill(status=200, content_type="application/json", body=json.dumps({"composition": "table", "kind": "objects", "count": 3, "items": rows(3)}))
                else:
                    await route.fallback()
            await page.route("**/*", more)
            await page.reload()
            await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
            await page.evaluate("talkOpenProject('*', false)")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length === 3")
            heads = await page.evaluate("[...document.querySelectorAll('#tb .tb-head button')].map(b => b.textContent.trim())")
            await page.locator("#tb .tb-sort[data-col='moved']").click()
            await _until(page, "TB.sort === 'moved' && !TB.loading")
            first = specs[-1]
            await page.locator("#tb .tb-sort[data-col='moved']").click()
            await _until(page, "TB.dir === 'asc' && !TB.loading")
            out = {"heads": heads, "first": first, "second": specs[-1], "next": await page.evaluate("TB.next"), "errors": errors}
            await browser.close()
            return out
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert any(h.startswith("Moved") for h in got["heads"]) and any(h.startswith("Made") for h in got["heads"])
    assert got["first"]["sort"] == "moved" and got["first"]["direction"] == "desc" and got["second"]["direction"] == "asc"
    assert got["next"]["last_moved"].startswith("2026-12-2")             # the next page reads on from the last line's own moved time
