# ruff: noqa: E501
"""Words on their way out: a message that finds no console is never an error. It waits, goes out by itself and in order when
the console answers, is kept over a reload, can be taken back, and is never done twice (the server knows its id for some
minutes). Made-up people only."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.api.sent_once import SentOnce

from tests.test_navigation_ui import _console, _until, chromium_available  # noqa: F401
from tests.test_navigation_ui import _run as _go

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _node(script: str) -> Any:
    assert _NODE is not None
    pre = """const store={}; global.localStorage={getItem:k=>k in store?store[k]:null,setItem:(k,v)=>{store[k]=String(v)}};
global.homeText=s=>String(s==null?'':s); const sent=[]; let away=true, status=200;
global.fetch=async(path,o)=>{ if(away) throw new Error('Failed to fetch'); if(!o||o.method!=='POST') return {ok:true,status:200,json:async()=>({items:[]})}; sent.push({path,id:o.headers['X-Client-Id'],body:JSON.parse(o.body)}); return {status,ok:status<400,json:async()=>({ok:status<400,detail:status<400?'':'No.'})}; };
const load=()=>{ delete require.cache[require.resolve(@@)]; return require(@@); }; let r=load();""".replace("@@", json.dumps(str(_STATIC / "outbox.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(x=>process.stdout.write(JSON.stringify(x)))"], capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_words_wait_when_the_console_is_away_go_out_in_order_and_keep_their_id() -> None:
    got = _node("""
      const a=r.outboxHold('c0000001','/talks/k/write',{text:'first'},'away'), b=r.outboxHold('c0000002','/talks/k/write',{text:'second'},'away');
      await r.outboxFlush(); const still=r.outboxLoad().map(i=>i.state+':'+i.text);     // the console is still away
      away=false; await r.outboxFlush();
      return {a, still, sent:sent.map(s=>s.id+':'+s.body.text), left:r.outboxLoad().length, kept:JSON.parse(store['osiris.outbox']).length,
              is:[r.outboxIs('/talks/9/write',{}), r.outboxIs('/home/send',{}), r.outboxIs('/work/act',{act:'answer'}), r.outboxIs('/work/act',{act:'close'}), r.outboxIs('/needs/later',{})]};""")
    assert got["a"]["ok"] is True and got["a"]["queued"] is True and got["a"]["detail"] == "Waits, goes out when the console is back."
    assert got["still"] == ["waiting:first", "waiting:second"] and got["sent"] == ["c0000001:first", "c0000002:second"] and got["left"] == 0 and got["kept"] == 0
    assert got["is"] == [True, True, True, False, False]              # messages queue; Later and close do not


@needs_node
def test_words_waiting_are_kept_over_a_reload_and_can_be_taken_back() -> None:
    got = _node("""
      r.outboxHold('c0000011','/home/send',{session:'j1',text:'keep me'},'away'); r.outboxHold('c0000012','/home/send',{session:'j1',text:'take me back'},'away');
      const back=r.outboxBack('c0000012'); r=load();                                  // the page is read again
      const after=r.outboxLoad().map(i=>i.text); away=false; await r.outboxFlush();
      return {back:back&&back.text, after, sent:sent.map(s=>s.body.text), html:r.outboxHtml()};""")
    assert got["back"] == "take me back" and got["after"] == ["keep me"] and got["sent"] == ["keep me"] and got["html"] == ""


@needs_node
def test_a_message_to_an_agent_that_condenses_its_memory_goes_out_when_that_is_over() -> None:
    got = _node("""
      let state='condensing'; global.talkSessions=()=>[{id:'j1',state}];
      const h=r.outboxHold('c0000021','/home/send',{session:'j1',text:'later'},'condensing'); away=false;
      await r.outboxFlush(); const waiting=sent.length; const words=r.outboxHtml(); state='idle'; await r.outboxFlush();
      return {h, waiting, words, sent:sent.map(s=>s.body.text)};""")
    assert got["h"]["why"] == "condensing" and got["h"]["detail"] == "Goes out when its memory is condensed." and got["waiting"] == 0
    assert "Goes out when its memory is condensed" in got["words"] and "Take back" in got["words"] and got["sent"] == ["later"]


@needs_node
def test_a_refusal_stays_in_words_until_it_is_taken_back_and_is_not_sent_again() -> None:
    got = _node("""
      away=false; status=400; r.outboxHold('c0000031','/talks/k/write',{text:'no'},'away'); await r.outboxFlush(); await r.outboxFlush();
      return {n:sent.length, html:r.outboxHtml()};""")
    assert got["n"] == 1 and "Not sent. No." in got["html"] and "Take back" in got["html"]


async def test_the_server_does_a_message_once_however_often_its_id_comes_and_keeps_a_failure_open() -> None:
    calls: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        calls.append(scope["path"])
        await asyncio.sleep(0.05)
        fail = scope["path"] == "/fail" and calls.count("/fail") == 1
        await send({"type": "http.response.start", "status": 503 if fail else 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": json.dumps({"n": len(calls)}).encode()})

    transport = httpx.ASGITransport(app=SentOnce(app))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        one = {"X-Client-Id": "c0000abcdef1"}
        a, b = await asyncio.gather(c.post("/w", headers=one, json={}), c.post("/w", headers=one, json={}))   # both at once
        again = await c.post("/w", headers=one, json={})
        other = await c.post("/w", headers={"X-Client-Id": "c0000abcdef2"}, json={})
        plain = [await c.post("/w", json={}), await c.post("/w", json={})]
        first = await c.post("/fail", headers=one, json={})
        second = await c.post("/fail", headers=one, json={})
    assert a.json() == b.json() == again.json() == {"n": 1} and again.headers["x-replayed"] == "1" and calls.count("/w") == 4
    assert other.json()["n"] == 2 and not other.headers.get("x-replayed")           # another id is another message
    assert [p.json()["n"] for p in plain] == [3, 4]                                  # no id: nothing is held back
    assert first.status_code == 503 and second.status_code == 200 and "x-replayed" not in second.headers   # a failure was not kept: it can be sent again


async def _page(p: Any, calls: list[tuple[str, str, Any]], gate: dict[str, Any]) -> tuple[Any, Any, list[str]]:
    browser, page, errors = await _console(p, 1440, calls)
    await page.set_viewport_size({"width": 1440, "height": 900})
    at = "2026-12-23T10:00:00+00:00"
    talks = [{"id": "d:ada|bo", "kind": "direct", "project": None, "title": "Ada and Bo", "people": ["Ada", "Bo"], "last": {"from": "Bo", "text": "Hello", "at": at}, "waiting": []}]

    async def route(r: Any) -> None:
        path = r.request.url.replace("http://osiris.test", "")
        bare = path.split("?")[0]
        if r.request.method == "POST" and bare.endswith("/write"):
            gate["tries"].append(r.request.headers.get("x-client-id"))
            if gate["away"]:
                return await r.abort("connectionrefused")
            gate["done"].append(json.loads(r.request.post_data or "{}").get("text"))
            return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')
        if r.request.method == "GET" and bare == "/talks":
            return await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": talks, "older": None}))
        if r.request.method == "GET" and bare == "/messages":
            return await r.fulfill(status=200, content_type="application/json", body='{"waiting": 0}')
        if r.request.method == "GET" and bare.startswith("/talks/"):
            return await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None}))
        return await r.fallback()
    await page.route("**/talks**", route)
    await page.route("**/messages", route)
    await page.reload()
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    await page.evaluate("talkOpenProject('*', false)")
    await _until(page, "document.querySelector('[data-gm=messages]')")
    return browser, page, errors


def test_a_page_whose_console_goes_away_and_comes_back_sends_once_and_keeps_words_over_a_reload(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _page(p, [], gate)
            await page.locator("[data-gm=messages]").first.click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"d:ada|bo\"]')")
            await page.locator("#mb-list .mb-row[data-id='d:ada|bo']").click()
            await _until(page, "document.querySelector('#mb-say')")
            await page.fill("#mb-say", "Is the lamp lit?")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.mb-waits')")
            waits = await page.evaluate("document.querySelector('.mb-waits').innerText")
            strip = await page.evaluate("!!document.querySelector('#outbox')")             # it stands in the open talk, so not also at the foot
            kept = await page.evaluate("JSON.parse(localStorage.getItem('osiris.outbox') || '[]').length")
            await page.reload()                                                  # the words survive a reload, still away
            await _until(page, "document.getElementById('outbox')")
            reloaded = await page.evaluate("document.querySelector('#outbox').innerText")
            gate["away"] = False                                                 # the console is back: it goes out by itself
            await _until(page, "!document.getElementById('outbox')", )
            left = await page.evaluate("JSON.parse(localStorage.getItem('osiris.outbox') || '[]').length")
            await browser.close()
            return {"waits": waits, "strip": strip, "kept": kept, "reloaded": reloaded, "left": left, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["waits"] and "Take back" in got["waits"] and got["strip"] is False
    assert got["kept"] == 1 and "Is the lamp lit?" in got["reloaded"] and got["left"] == 0
    assert got["gate"]["done"] == ["Is the lamp lit?"]                           # it arrived once
    assert len({t for t in got["gate"]["tries"] if t}) == 1 and len(got["gate"]["tries"]) >= 2   # every try carried the same id


def test_words_that_wait_can_be_taken_back_into_the_box(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _page(p, [], gate)
            await page.locator("[data-gm=messages]").first.click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"d:ada|bo\"]')")
            await page.locator("#mb-list .mb-row[data-id='d:ada|bo']").click()
            await _until(page, "document.querySelector('#mb-say')")
            await page.fill("#mb-say", "Wait, not yet")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.mb-waits')")
            await page.locator(".mb-waits [data-ob-back]").click()
            await _until(page, "document.getElementById('mb-say') && document.getElementById('mb-say').value === 'Wait, not yet'")
            box = await page.evaluate("document.getElementById('mb-say').value")
            waiting = await page.evaluate("document.querySelectorAll('.mb-waits').length + (document.getElementById('outbox') ? 1 : 0)")
            gate["away"] = False
            await page.wait_for_timeout(3200)
            await browser.close()
            return {"box": box, "waiting": waiting, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert got["box"] == "Wait, not yet" and got["waiting"] == 0 and got["gate"]["done"] == []   # the words are the person's again and are never sent


def test_a_word_to_an_agent_stands_in_its_chat_as_waiting_and_goes_out_when_the_console_is_back(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            async def route(r: Any) -> None:
                gate["tries"].append(r.request.headers.get("x-client-id"))
                if gate["away"]:
                    return await r.abort("connectionrefused")
                gate["done"].append(json.loads(r.request.post_data or "{}").get("text"))
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')
            async def read(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None, "latest": None, "name": "Ada"}))
            await page.route("**/home/send", route)
            await page.route("**/sessions/*/conversation?*", read)
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await page.fill("#talk-text", "Please look at the lamp")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.talk-turn.you.waiting .ob-back')")
            line = await page.evaluate("document.querySelector('.talk-turn.you.waiting').innerText")
            box = await page.evaluate("document.getElementById('talk-text').value")
            await page.evaluate("OUTBOX.maybe = 0")                         # a working agent takes words after its step; the test does not wait a minute for that
            foot = await page.evaluate("!!document.getElementById('outbox')")            # in the open chat it stands only there
            gate["away"] = False
            for _ in range(100):
                if gate["done"]:
                    break
                await page.wait_for_timeout(100)
            await _until(page, "JSON.parse(localStorage.getItem('osiris.outbox') || '[]').length === 0")
            await page.wait_for_timeout(300)
            gone = await page.evaluate("!document.querySelector('.talk-turn.you.waiting .ob-back')")
            await browser.close()
            return {"line": line, "box": box, "gone": gone, "foot": foot, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["line"] and "Take back" in got["line"] and "Please look at the lamp" in got["line"]
    assert got["foot"] is False and got["box"] == "" and got["gone"] is True and got["gate"]["done"] == ["Please look at the lamp"]    # it stood in the chat at once, went out once
    assert len({t for t in got["gate"]["tries"] if t}) == 1


def test_a_word_to_an_agent_without_a_process_starts_it_as_start_does_and_goes_out_once(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        seen: list[str] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            async def send(r: Any) -> None:
                body = json.loads(r.request.post_data or "{}")
                seen.append("send:" + body.get("text", ""))
                if seen.count("send:" + body.get("text", "")) == 1:
                    return await r.fulfill(status=400, content_type="application/json", body='{"ok": false, "detail": "That session is not running. Resume it first."}')
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')

            async def resume(r: Any) -> None:
                seen.append("resume")
                return await r.fulfill(status=200, content_type="application/json", body='{"results": [{"ok": true}]}')
            await page.route("**/home/send", send)
            await page.route("**/home/resume", resume)
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await page.fill("#talk-text", "Are you there?")
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(1500)
            said = await page.evaluate("(TALK.said && TALK.said.detail) || ''")
            await browser.close()
            return {"seen": seen, "said": said, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert got["seen"] == ["send:Are you there?", "resume", "send:Are you there?"] and "not running" not in got["said"]   # no red line: it was started, then the words went out


async def test_a_message_the_console_delivered_before_it_died_is_not_done_again_after_the_restart(actions: Any) -> None:
    """The kept answers live in memory and are gone with a restart. The page says since when it has been trying; the same words
    from the person in the store since then mean it arrived."""
    import time

    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    since = int(time.time() * 1000) - 1000
    await send_message(actions.pool, from_agent=OPERATOR_ADDR, from_project=None, to_agent="agent:aa00aa00", body="Is the lamp lit?")
    ran: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        got = b""
        while True:
            m = await receive()
            got += m.get("body", b"")
            if not m.get("more_body"):
                break
        ran.append(got.decode())                                                # the body is still there for the route to read
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b'{"ok": true}'})

    fresh = SentOnce(app, pool_of=lambda scope: actions.pool)                    # a console that has just started: it knows no id
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh), base_url="http://t") as c:
        arrived = await c.post("/talks/x/write", headers={"X-Client-Id": "c0000abcdef9", "X-Client-Since": str(since)}, json={"text": "Is the lamp lit?"})
        new = await c.post("/talks/x/write", headers={"X-Client-Id": "c0000abcdef8", "X-Client-Since": str(since)}, json={"text": "Never said before"})
        old = await c.post("/talks/x/write", headers={"X-Client-Id": "c0000abcdefa", "X-Client-Since": str(int(time.time() * 1000) + 60000)}, json={"text": "Is the lamp lit?"})
    assert arrived.json()["arrived_before"] is True and arrived.headers["x-replayed"] == "1" and len(ran) == 2     # not done again
    assert new.json() == {"ok": True} and json.loads(ran[0]) == {"text": "Never said before"}                  # other words are sent, with their body intact
    assert old.json() == {"ok": True}                                           # the same words from before the first try are another message


@needs_node
def test_words_typed_into_an_agent_that_were_taken_before_the_console_died_are_not_typed_again() -> None:
    got = _node("""
      const at = new Date(Date.now() + 1000).toISOString(); let said = [{kind:'operator', text:'it arrived', at}];
      const post = global.fetch; global.fetch = async (p, o) => (o && o.method === 'POST') ? post(p, o) : {ok:true, status:200, json: async () => ({items: said})};
      r.outboxHold('c0000041','/home/send',{session:'j1',text:'it arrived'},'away'); r.outboxHold('c0000042','/home/send',{session:'j1',text:'it did not'},'away');
      away = false; await r.outboxFlush();
      return {sent: sent.map(s => s.body.text), left: r.outboxLoad().length};""")
    assert got["sent"] == ["it did not"] and got["left"] == 0                    # the words seen in the conversation since the first try are not sent again


def test_files_sent_with_words_wait_in_the_browser_with_their_pictures_go_out_once_and_come_back_when_taken_back(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            async def route(r: Any) -> None:
                gate["tries"].append(r.request.headers.get("x-client-id"))
                if gate["away"]:
                    return await r.abort("connectionrefused")
                gate["done"].append(json.loads(r.request.post_data or "{}"))
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')

            async def read(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None, "latest": None, "name": "Ada"}))
            await page.route("**/sessions/j1/picture", route)
            await page.route("**/sessions/*/conversation?*", read)
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await page.evaluate("""(() => { const c = document.createElement('canvas'); c.width = 40; c.height = 30; const x = c.getContext('2d'); x.fillStyle = '#cc3'; x.fillRect(0, 0, 40, 30);
              return new Promise(done => c.toBlob(b => { pasteAdd([new File([b], 'lamp.png', { type: 'image/png' })], 'j1'); done(); }, 'image/png')); })()""")
            await page.fill("#talk-text", "Is this the lamp?")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.talk-turn.you.waiting .ob-back')")
            line = await page.evaluate("document.querySelector('.talk-turn.you.waiting').innerText")
            thumbs = await page.evaluate("document.querySelectorAll('.talk-turn.you.waiting .ob-thumb').length")
            kept = await page.evaluate("new Promise(ok => { const q = indexedDB.open('osiris-outbox', 1); q.onsuccess = () => { const g = q.result.transaction('bodies').objectStore('bodies').getAllKeys(); g.onsuccess = () => ok(g.result.length); }; })")
            left = await page.evaluate("pasteCount('j1')")
            await page.evaluate("OUTBOX.maybe = 0")
            foot = await page.evaluate("!!document.getElementById('outbox')")            # in the open chat it stands only there
            gate["away"] = False
            for _ in range(100):
                if gate["done"]:
                    break
                await page.wait_for_timeout(100)
            await _until(page, "JSON.parse(localStorage.getItem('osiris.outbox') || '[]').length === 0")
            await page.wait_for_timeout(300)
            after = await page.evaluate("new Promise(ok => { const q = indexedDB.open('osiris-outbox', 1); q.onsuccess = () => { const g = q.result.transaction('bodies').objectStore('bodies').getAllKeys(); g.onsuccess = () => ok(g.result.length); }; })")
            await browser.close()
            return {"line": line, "thumbs": thumbs, "kept": kept, "left": left, "after": after, "foot": foot, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["line"] and got["thumbs"] == 1 and got["kept"] == 1 and got["left"] == 0 and got["foot"] is False   # kept in the browser, shown with its picture
    assert len(got["gate"]["done"]) == 1 and got["gate"]["done"][0]["pictures"] and "Is this the lamp?" in got["gate"]["done"][0]["text"] and got["after"] == 0
    assert len({t for t in got["gate"]["tries"] if t}) == 1                                              # the files went once, under one id



async def test_an_answer_through_the_work_door_is_found_in_the_store_after_a_restart_and_only_an_answer(actions: Any) -> None:
    import time

    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    since = int(time.time() * 1000) - 1000
    await send_message(actions.pool, from_agent=OPERATOR_ADDR, from_project=None, to_agent="agent:aa00aa00", body="Yes, paint it.")
    ran: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        got = b""
        while True:
            m = await receive()
            got += m.get("body", b"")
            if not m.get("more_body"):
                break
        ran.append(got.decode())
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b'{"ok": true}'})

    fresh = SentOnce(app, pool_of=lambda scope: actions.pool)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=fresh), base_url="http://t") as c:
        said = await c.post("/work/act", headers={"X-Client-Id": "c0000abcdefb", "X-Client-Since": str(since)}, json={"ids": [1], "act": "answer", "text": "Yes, paint it."})
        other = await c.post("/work/act", headers={"X-Client-Id": "c0000abcdefc", "X-Client-Since": str(since)}, json={"ids": [1], "act": "close", "text": "Yes, paint it."})
    assert said.json()["arrived_before"] is True and len(ran) == 1               # the answer was in the store: not done again
    assert other.json() == {"ok": True} and json.loads(ran[0])["act"] == "close"   # a close is not words of the person: it goes through


def test_files_that_wait_survive_a_reload_show_at_the_foot_where_their_chat_is_not_open_and_come_back_when_taken_back(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            async def route(r: Any) -> None:
                if gate["away"]:
                    return await r.abort("connectionrefused")
                gate["done"].append(1)
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')

            async def read(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None, "latest": None, "name": "Ada"}))
            await page.route("**/sessions/j1/picture", route)
            await page.route("**/sessions/*/conversation?*", read)
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await page.evaluate("""(() => { const c = document.createElement('canvas'); c.width = 40; c.height = 30; const x = c.getContext('2d'); x.fillStyle = '#3c9'; x.fillRect(0, 0, 40, 30);
              return new Promise(done => c.toBlob(b => { pasteAdd([new File([b], 'lamp.png', { type: 'image/png' })], 'j1'); done(); }, 'image/png')); })()""")
            await page.fill("#talk-text", "Is this the lamp?")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.talk-turn.you.waiting .ob-back')")
            await page.evaluate("talkOpenProject('*', false)")                       # the chat is not open any more: the foot says it
            await _until(page, "document.querySelector('#outbox .ob-thumb')")
            await page.reload()                                                       # a reload with the files waiting
            await _until(page, "document.querySelector('#outbox .ob-thumb')")
            after_reload = await page.evaluate("document.querySelector('#outbox').innerText")
            await page.locator("#outbox [data-ob-back]").first.click()               # taken back from the foot
            await _until(page, "!document.getElementById('outbox')")
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await _until(page, "pasteCount('j1') === 1")
            box = await page.evaluate("document.getElementById('talk-text').value")
            stored = await page.evaluate("new Promise(ok => { const q = indexedDB.open('osiris-outbox', 1); q.onsuccess = () => { const g = q.result.transaction('bodies').objectStore('bodies').getAllKeys(); g.onsuccess = () => ok(g.result.length); }; })")
            await browser.close()
            return {"after_reload": after_reload, "box": box, "stored": stored, "done": gate["done"], "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["after_reload"] and "Is this the lamp?" in got["after_reload"]
    assert got["box"].startswith("Is this the lamp?") and got["stored"] == 0 and got["done"] == []          # the words and the file are the person's again, nothing was sent


def test_words_to_an_agent_that_does_not_run_wait_when_the_console_is_away_and_start_it_once_when_it_is_back(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])

            async def start(r: Any) -> None:
                gate["tries"].append(r.request.headers.get("x-client-id"))
                if gate["away"]:
                    return await r.abort("connectionrefused")
                gate["done"].append(json.loads(r.request.post_data or "{}"))
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')

            async def read(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None, "latest": None, "name": "Dee"}))
            await page.route("**/home/start", start)
            await page.route("**/seats/**", read)
            await page.evaluate("talkOpenSeat('seat:x', 'Dee', 'alpha')")
            await _until(page, "!!document.getElementById('talk-text')")
            await page.fill("#talk-text", "Please carry on")
            await page.locator(".talk-send").first.click()                       # on a phone Enter is a new line
            await _until(page, "document.querySelector('.talk-turn.you.waiting .ob-back')")
            line = await page.evaluate("document.querySelector('.talk-turn.you.waiting').innerText")
            box = await page.evaluate("document.getElementById('talk-text').value")
            foot = await page.evaluate("!!document.getElementById('outbox')")
            await page.evaluate("OUTBOX.maybe = 0")
            gate["away"] = False
            for _ in range(100):
                if gate["done"]:
                    break
                await page.wait_for_timeout(100)
            await browser.close()
            return {"line": line, "box": box, "foot": foot, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["line"] and got["box"] == "" and got["foot"] is False   # in the chat, once, not at the foot
    assert got["gate"]["done"] == [{"seat": "seat:x", "text": "Please carry on"}] and len({t for t in got["gate"]["tries"] if t}) == 1   # started once, under one id


def test_the_box_to_wake_an_agent_opens_inside_the_page_on_a_phone(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, [])
            await page.set_viewport_size({"width": 390, "height": 844})
            await page.evaluate("openConversation('j1')")
            await _until(page, "TALK.job === 'j1' && !!document.getElementById('talk-text') && !!TALK.ready")
            await page.evaluate("WAKE.open = 'j1'; talkPaintFrame()")
            await _until(page, "document.querySelector('.wake-menu')")
            box = await page.evaluate("(() => { const r = document.querySelector('.wake-menu').getBoundingClientRect(); return [r.top, r.left, r.right, innerWidth, innerHeight, document.documentElement.scrollWidth]; })()")
            await browser.close()
            return {"box": box, "errors": errors}
    got = _go(go())
    top, left, right, width, height, scroll = got["box"]
    assert not got["errors"] and top >= 48 and left >= 0 and right <= width and top < height and scroll <= width    # under the top bar, within the sides, no sideways scroll


def test_files_and_words_to_an_agent_that_does_not_run_start_it_together_in_one_request_and_wait_with_the_words(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        gate: dict[str, Any] = {"away": True, "tries": [], "done": []}
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            async def start(r: Any) -> None:
                gate["tries"].append(r.request.headers.get("x-client-id"))
                if gate["away"]:
                    return await r.abort("connectionrefused")
                gate["done"].append(json.loads(r.request.post_data or "{}"))
                return await r.fulfill(status=200, content_type="application/json", body='{"ok": true}')

            async def read(r: Any) -> None:
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "older": None, "latest": None, "name": "Dee"}))
            await page.route("**/home/start", start)
            await page.route("**/seats/**", read)
            await page.evaluate("talkOpenSeat('seat:x', 'Dee', 'alpha')")
            await _until(page, "!!document.getElementById('talk-text')")
            await page.evaluate("""(() => { const c = document.createElement('canvas'); c.width = 40; c.height = 30; const x = c.getContext('2d'); x.fillStyle = '#39c'; x.fillRect(0, 0, 40, 30);
              return new Promise(done => c.toBlob(b => { pasteAdd([new File([b], 'lamp.png', { type: 'image/png' })], 'seat:x'); done(); }, 'image/png')); })()""")
            await page.fill("#talk-text", "Is this the lamp?")
            await page.keyboard.press("Enter")
            await _until(page, "document.querySelector('.talk-turn.you.waiting .ob-back')")
            line = await page.evaluate("document.querySelector('.talk-turn.you.waiting').innerText")
            left = await page.evaluate("pasteCount('seat:x')")
            await page.evaluate("OUTBOX.maybe = 0")
            gate["away"] = False
            for _ in range(100):
                if gate["done"]:
                    break
                await page.wait_for_timeout(100)
            await browser.close()
            return {"line": line, "left": left, "gate": gate, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert "Waits, goes out when the console is back" in got["line"] and got["left"] == 0
    done = got["gate"]["done"]
    assert len(done) == 1 and done[0]["seat"] == "seat:x" and done[0]["pictures"] and "Is this the lamp?" in done[0]["text"]      # the start and the files in one request, once
    assert len({t for t in got["gate"]["tries"] if t}) == 1
