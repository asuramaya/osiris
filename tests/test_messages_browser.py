# ruff: noqa: E501
"""Messages on Global (messages.js): a narrow list of talks (Everything, Direct, Projects, the quiet ones behind one line, notices
apart), the chosen talk as a chat, one message sent to several people standing once, and one box that says who gets what is
written. Made-up people and projects only."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

from tests.test_navigation_ui import _ada, _console, _until, chromium_available  # noqa: F401
from tests.test_navigation_ui import _run as _go

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")
_PRE = """global.homeText=s=>String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;');
global.homeAgo=()=>'1 h ago'; global.netNow=()=>Date.parse('2026-12-28T12:00:00Z'); const r=require(@@);
const T=(id,kind,project,people,at,text,x)=>Object.assign({id,kind,project,people,last:{from:people[0],text,at},unread_for_you:0,waiting:[]},x||{});"""


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = _PRE.replace("@@", json.dumps(str(_STATIC / "messages.js")))
    done = subprocess.run([_NODE, "-e", f"{pre}(async()=>{{{script}}})().then(x=>process.stdout.write(JSON.stringify(x)))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_the_talks_are_split_newest_first_notices_apart_and_the_quiet_ones_behind_a_line() -> None:
    got = _run("""
      const talks=[T(1,'project','barn',['Ada','Bo'],'2026-11-01T10:00:00Z','Old words'),T(2,'project','harbor',['Cy'],'2026-12-27T10:00:00Z','Newer words',{unread_for_you:3}),
        T(3,'pair','',['Ada','Bo'],'2026-12-23T10:00:00Z','Between two'),T(4,'private','',['Ada','Cy','You'],'2026-12-26T10:00:00Z','A group'),T(5,'notices','barn',['Osiris'],'2026-12-27T10:00:00Z','deploy')];
      const s=r.msgsSplit(talks);
      r.MSGB.talks=talks; r.MSGB.proj='barn'; const barn=talks.filter(r.msgsKeep).map(c=>c.id); r.MSGB.proj=''; r.MSGB.q='group'; const found=talks.filter(r.msgsKeep).map(c=>c.id); r.MSGB.q='';
      const list=r.msgsListHtml(); r.MSGB.notes=true; const notes=r.msgsListHtml(); r.MSGB.notes=false;
      return {projects:s.projects.map(c=>c.id),direct:s.direct.map(c=>c.id),notices:s.notices.map(c=>c.id),barn,found,names:r.msgsProjects(talks),quiet:[1,2].map(i=>r.msgsQuiet(talks[i-1])),list,notes};""")
    assert got["projects"] == [2, 1] and got["direct"] == [4, 3] and got["notices"] == [5]
    assert got["barn"] == [1, 5] and got["found"] == [4] and got["names"] == ["barn", "harbor"]
    assert got["quiet"] == [True, False]                                  # nothing said for 14 days is quiet; unread never is
    assert "Quiet, 1" in got["list"] and 'class="mb-count"' in got["list"] and 'data-mb="notes"' in got["list"] and 'data-id="5"' not in got["list"] and 'data-id="5"' in got["notes"] and 'data-id="2"' not in got["notes"]
    assert got["list"].index("Direct") < got["list"].index("Projects")      # direct ones are seen without passing every project


@needs_node
def test_a_chat_stands_like_one_short_whole_long_ones_open_and_programs_fold_into_one_line() -> None:
    got = _run("""
      const M=(id,from,text,at,x)=>Object.assign({id,from,text,line:text.slice(0,30),at,event:false,to:[]},x||{});
      const long='A long message that goes on and on and says a good deal more than its title does. '.repeat(6);
      const items=[M(1,'Ada','Short words.','2026-12-01T09:00:00Z',{to:['Bo']}),M(2,'Ada','Short words.','2026-12-01T09:00:05Z',{to:['Cy']}),
        M(3,'Ada','Next one','2026-12-01T09:02:00Z'),M(4,'Bo',long,'2026-12-02T09:00:00Z',{reply_to:3}),
        M(5,'Osiris','deploy happened','2026-12-02T09:05:00Z',{event:true}),M(6,'Osiris','another','2026-12-02T09:06:00Z',{event:true}),
        M(7,'An agent without a name','Who am I','2026-12-02T10:00:00Z')];
      const html=r.msgsFlowHtml(items,null,'barn'); r.MSGB.open[4]=true; const open=r.msgsFlowHtml(items,null,'barn');
      return {html,open,names:{a:r.msgsName('An agent without a name','barn')},merged:r.msgsMerge(items).length,who1:r.msgsWho({kind:'project',project:'barn',people:['Ada','Bo','You']}),who2:r.msgsWho({kind:'direct',people:['Ada','You']}),none:r.msgsWho(null)};""")
    html = got["html"]
    assert html.count('class="mb-day"') == 2 and html.count("<header>") == 3     # Ada has one head for what is said within five minutes
    assert "to Bo, Cy" in html and got["merged"] == 6                           # one message sent to two people stands once
    assert html.count('class="mb-open"') == 1 and ">Show all<" in html and "<details" not in html
    assert "<p>Short words.</p>" in html and "2 system notices folded" in html and "deploy happened" not in html
    assert 'data-mb="jump"' in html and "answers Ada: Next one" in html          # an answer says what it answers
    assert "barn" in html and "An agent without a name" not in html            # a name an agent does not have is the place's name
    assert ">Show less<" in got["open"] and got["who1"] == "Goes to: everyone in barn" and got["who2"] == "" and got["none"] == "Choose a talk to write"


async def _page(p: Any, talks: list[dict[str, Any]], turns: dict[str, list[dict[str, Any]]], calls: list[tuple[str, str, Any]]) -> tuple[Any, Any, list[str]]:
    browser, page, errors = await _console(p, 1440, calls)
    await page.set_viewport_size({"width": 1440, "height": 900})

    async def route(r: Any) -> None:
        path = r.request.url.replace("http://osiris.test", "")
        bare = path.split("?")[0]
        body: Any = None
        if r.request.method == "GET":
            if bare == "/messages":
                body = {"waiting": 2}
            elif bare == "/talks":
                body = {"items": talks, "older": None}
            elif bare.startswith("/talks/") and bare.count("/") == 2:
                body = {"items": turns.get(unquote(bare.split("/")[2]), []), "older": None}
        if body is None:
            return await r.fallback()
        await r.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    await page.route("**/talks**", route)
    await page.route("**/messages", route)
    await page.reload()
    await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
    await page.evaluate("talkOpenProject('*', false)")
    await _until(page, "document.querySelector('#nav-messages')")
    return browser, page, errors


def test_messages_open_in_the_middle_with_the_talks_at_the_left_one_box_and_the_right_side_closed(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        at = "2026-12-23T10:00:00+00:00"
        talks = [{"id": "1", "kind": "project", "project": "barn", "title": "", "people": ["Ada", "Bo", "You"], "last": {"from": "Ada", "text": "The lamp is bright again", "at": at}, "unread_for_you": 2, "waiting": []},
                 {"id": "2", "kind": "direct", "project": "", "title": "Ada and Cy", "people": ["Ada", "Cy"], "last": {"from": "Cy", "text": "See you at the quay", "at": at}, "waiting": []}]
        turns = {"1": [{"id": 7, "from": "Ada", "to": ["Bo"], "text": "The lamp is bright again", "line": "The lamp is bright again", "at": at, "event": False}]}
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _page(p, talks, turns, calls)
            await page.evaluate("localStorage.removeItem('osiris.messages.right')")
            await page.locator("#nav-messages").click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"1\"]')")
            names = await page.evaluate("Array.from(document.querySelectorAll('#mb-list .mb-name')).map(e => e.textContent.trim())")
            width = await page.evaluate("document.getElementById('mb-list').getBoundingClientRect().width")
            hidden = await page.evaluate("document.querySelector('.talk-main').classList.contains('det-shut') && getComputedStyle(document.getElementById('det-side')).display === 'none'")
            tab = await page.evaluate("Array.from(document.querySelectorAll('.sd-tab')).map(e => e.textContent.trim())")
            marked = await page.evaluate("document.getElementById('nav-messages').classList.contains('sel') && !document.getElementById('talk-list').offsetParent")
            await page.locator("#mb-list .mb-row[data-id='1']").click()
            await _until(page, "document.querySelector('#mb-flow .mb-turn')")
            chat = await page.evaluate("document.getElementById('mb-flow').innerText")
            who = await page.evaluate("document.querySelector('.mb-who').textContent")
            boxes = await page.evaluate("document.querySelectorAll('#mb-say').length")
            await page.fill("#mb-say", "Thank you")
            await page.keyboard.press("Enter")
            await _until(page, "true")
            await page.wait_for_timeout(400)
            await page.locator("#nav-conversations").click()
            await page.wait_for_timeout(300)
            back = await page.evaluate("!document.querySelector('.talk-main').classList.contains('det-shut')")
            await browser.close()
            return {"tab": tab, "marked": marked, "back": back, "names": names, "width": width, "hidden": hidden, "chat": chat, "who": who, "boxes": boxes, "calls": calls, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert got["names"][0] == "Everything" and "barn" in got["names"] and "Ada and Cy" in got["names"]
    assert 230 <= got["width"] <= 260 and got["hidden"] is True                 # the list is narrow; the right side starts closed
    assert got["back"] is False                                              # Global in Agents has no right side to bring back
    assert not any(t.startswith("Messages") for t in got["tab"]) and got["marked"] is True   # no Messages tab; the rail marks the place and the agents' list is not drawn
    assert "The lamp is bright again" in got["chat"] and got["who"] == "Goes to: everyone in barn" and got["boxes"] == 1
    assert any(m == "POST" and path == "/talks/1/write" and body and body.get("text") == "Thank you" for m, path, body in got["calls"]), got["calls"]


@needs_node
def test_every_message_of_a_made_up_set_stands_in_exactly_one_talk_and_once_in_everything() -> None:
    got = _run("""
      const M=(id,from,at,text)=>({id,from,to:['Bo'],at,text,line:text});
      const talks={a:[M(1,'Ada','2026-12-28T10:00:00Z','one'),M(2,'Bo','2026-12-28T10:01:00Z','two')],b:[M(2,'Bo','2026-12-28T10:01:00Z','two'),M(3,'Cy','2026-12-28T10:02:00Z','three')]};
      const all=[]; Object.keys(talks).forEach(k=>talks[k].forEach(m=>all.push(Object.assign({},m,{talk:k,where:'Talk '+k}))));
      const once=r.msgsOnce(all), html=r.msgsFlowHtml(once,m=>m.where);
      return {ids:once.map(m=>m.id), n:(html.match(/class="mb-turn/g)||[]).length, goto:(html.match(/data-mb="goto"/g)||[]).length, first:html.indexOf('data-id="a" data-m="1"')>=0};""")
    assert got["ids"] == [1, 2, 3] and got["n"] == 3                       # message 2 was read in two talks and stands once
    assert got["goto"] == 6 and got["first"]                                # each line, and the name of its talk, leads to the message in its talk


@needs_node
def test_projects_of_one_lead_stand_under_that_systems_heading_and_a_lone_one_by_itself() -> None:
    got = _run("""
      global.CREW={sys:{system_of:{barn:'ada',harbor:'ada',quay:'ada',hazel:'bo'}}}; global.crewSystemName=n=>n.charAt(0).toUpperCase()+n.slice(1)+'\\u2019s system';
      const talks=['barn','harbor','quay','hazel','basil'].map((p,i)=>T(i+1,'project',p,['Cy'],'2026-12-27T10:00:00Z','words '+p));
      r.MSGB.talks=talks; const html=r.msgsListHtml(); const h=r.msgsSystems(talks);
      return {h:h.map(x=>x.solo?x.solo.project:x.name+':'+x.talks.length), html};""")
    assert got["h"] == ["ada:3", "hazel", "basil"]                         # one project of a lead is just that project
    assert "Ada\u2019s system" in got["html"] and "Bo\u2019s system" not in got["html"]


def test_a_projects_messages_press_opens_the_place_set_to_it_and_back_returns(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        at = "2026-12-23T10:00:00+00:00"
        talks = [{"id": "p:alpha", "kind": "project", "project": "alpha", "title": "alpha", "people": [], "last": {"from": "Ada", "text": "The lamp is bright again", "at": at}, "waiting": []}]
        asked: list[str] = []
        async with async_playwright() as p:
            browser, page, errors = await _page(p, talks, {}, [])
            page.on("request", lambda r: asked.append(r.url) if "/talks" in r.url else None)
            await page.evaluate("talkOpenProject('alpha', false)")
            await _until(page, "document.querySelector('.tb-msgs[data-msgs-open=project]')")
            await page.locator(".tb-msgs[data-msgs-open=project]").first.click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"p:alpha\"]')")
            shut = await page.evaluate("document.querySelector('.talk-main').classList.contains('det-shut')")
            select = await page.evaluate("document.querySelectorAll('#mb-proj').length")
            chip = await page.evaluate("(document.querySelector('.mb-chip b') || {}).textContent || ''")
            await page.locator("[data-mb=back]").click()
            await _until(page, "TALK.project === 'alpha' && !document.getElementById('mb')")
            back = await page.evaluate("!document.querySelector('.talk-main').classList.contains('det-shut')")
            await browser.close()
            return {"shut": shut, "select": select, "chip": chip, "back": back, "asked": asked, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert got["shut"] is True and got["select"] == 0 and got["chip"] == "alpha" and got["back"] is True   # set to the project, no list of projects, the side comes back with the page it was pressed on
    assert any("/talks?" in u and "project=alpha" in u for u in got["asked"]), got["asked"]


def test_an_agents_messages_press_opens_the_place_set_to_it_with_its_own_box_and_only_that_agents_talks(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        at = "2026-12-23T10:00:00+00:00"
        talks = [{"id": "d:ada|bo", "kind": "direct", "project": None, "title": "Ada and Bo", "people": ["Ada", "Bo"], "last": {"from": "Bo", "text": "See you at the quay", "at": at}, "waiting": []}]
        turns = {"d:ada|bo": [{"id": 7, "from": "Bo", "to": ["Ada"], "text": "See you at the quay", "line": "See you at the quay", "at": at, "event": False}]}
        asked: list[str] = []
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _page(p, talks, turns, calls)
            page.on("request", lambda r: asked.append(r.url) if "/talks" in r.url else None)
            await _ada(page)
            tabs = await page.evaluate("[...document.querySelectorAll('#det-host .sd-tab')].map(e => e.textContent.replace(/\\d+$/, ''))")
            await page.locator("[data-msgs-open=agent]").first.click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"d:ada|bo\"]')")
            await page.locator("#mb-list .mb-row[data-id='d:ada|bo']").click()
            await _until(page, "document.querySelector('#talk-box #mb-say') && document.querySelector('#mb-flow .mb-turn')")
            chat_gone = await page.evaluate("!document.getElementById('talk-text')")
            await page.fill("#mb-say", "On my way")
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(500)
            await page.locator("[data-mb=back]").click()
            await _until(page, "document.getElementById('talk-text') && !document.getElementById('mb')")
            await browser.close()
            return {"tabs": tabs, "chat_gone": chat_gone, "asked": asked, "calls": calls, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert got["tabs"] == ["Files", "Work", "Running", "History"]               # Messages are not a tab at the right
    assert got["chat_gone"] is True                                           # the browser takes the middle, with its own box in place of the chat's
    assert any("agent=Ada" in u for u in got["asked"]), got["asked"]
    assert any(m == "POST" and path == "/talks/d%3Aada%7Cbo/write" and body and body.get("text") == "On my way" for m, path, body in got["calls"]), got["calls"]


def test_the_line_saying_what_a_message_answers_does_not_stand_on_the_words_of_the_message(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        at = "2026-12-23T10:00:00+00:00"
        talks = [{"id": "1", "kind": "direct", "project": None, "title": "Ada and Bo", "people": ["Ada", "Bo"], "last": {"from": "Bo", "text": "Yes", "at": at}, "waiting": []}]
        turns = {"1": [{"id": 7, "from": "Ada", "to": ["Bo"], "text": "Is the lamp lit?", "line": "Is the lamp lit?", "at": at, "event": False},
                       {"id": 8, "from": "Bo", "to": ["Ada"], "text": "Yes, it is lit.", "line": "Yes", "at": "2026-12-23T10:09:00+00:00", "event": False, "reply_to": 7}]}
        async with async_playwright() as p:
            browser, page, errors = await _page(p, talks, turns, [])
            await page.locator("#nav-messages").click()
            await _until(page, "document.querySelector('#mb .mb-row[data-id=\"1\"]')")
            await page.locator("#mb-list .mb-row[data-id='1']").click()
            await _until(page, "document.querySelector('#mb-flow .mb-re')")
            gap = await page.evaluate("""(() => { const b = document.querySelector('.mb-re'), r = document.createRange(); r.selectNodeContents(b);
              const words = r.getBoundingClientRect(), next = b.nextElementSibling.getBoundingClientRect(); return next.top - words.bottom; })()""")
            await browser.close()
            return {"gap": gap, "errors": errors}
    got = _go(go())
    assert not got["errors"], got["errors"]
    assert 0 <= got["gap"] <= 8, got["gap"]                                  # close above the message, never on it
