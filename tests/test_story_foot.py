# ruff: noqa: E501, E702
"""What leads to a story and what stands under it: a found thing opens its story, a finished work item is reopened from it, its
technical details are read only when they are opened; and "On the map" shows an agent in its project seen from the inside."""
from __future__ import annotations

import json
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401

_AT = "2026-12-23T12:00:00+00:00"
_ID = "11111111-1111-4111-8111-111111111111"
_AGENT = "22222222-2222-4222-8222-222222222222"


def _story(state: str) -> dict[str, Any]:
    ask = {"kind": "work item", "ref": "thread:w1", "who": "agent:a", "name": "Ada", "at": _AT, "text": "Paint the mast."}
    end = {"kind": "closed", "ref": "thread:w1", "who": "agent:b", "name": "Bo", "at": _AT, "text": "Painted."}
    return {"ref": "thread:w1", "id": _ID, "state": state, "kind": "work item", "project": "alpha", "asked": ask,
            "answered": None if state == "open" else end, "changed": [], "took": {}, "around": None, "exchange": None}


def _inside(days: int) -> dict[str, Any]:
    made = [["decision:d1", 0, 1798000000, 1, "Use the felt"]] + ([["decision:d0", 0, 1797000000, 0, "Oil the hinge"]] if days in (0, 14, 30) else [])
    return {"project": "alpha", "days": days, "since": "2026-12-01T12:00:00+00:00", "until": _AT, "ended": None, "all": 2, "people": {}, "left_out": 0,
            "agents": [{"id": "seat:a", "name": "Ada", "state": "working", "session": "j9", "sessions": ["j1", "j9"], "project": "alpha"},
                       {"id": "seat:b", "name": "Bo", "state": None, "session": None, "sessions": [], "project": "alpha"}][0 if len(made) > 1 else 1:],
            "kinds": [{"type": "Decision", "name": "Decisions", "group": "work", "story": True}], "groups": [{"key": "work", "name": "Work"}],
            "things": [[t[0], t[1], t[2], t[3] if len(made) > 1 else 0, t[4]] for t in made], "lines": [], "joined": [], "links": []}


async def _open(p: Any, width: int, answers: dict[str, Any]) -> tuple[Any, Any, list[str], list[str]]:
    browser, page, errors = await _console(p, width, [])
    asked: list[str] = []

    async def give(route: Any) -> None:
        path = route.request.url.replace("http://osiris.test", ""); asked.append(route.request.method + " " + path)
        body = next(v for k, v in answers.items() if path.startswith(k))
        code, body = body(route.request) if callable(body) else (200, body)
        await route.fulfill(status=code, content_type="application/json", body=json.dumps(body))
    for start in answers:
        await page.route("http://osiris.test" + start + "*", give)
    return browser, page, errors, asked


def test_a_found_thing_opens_its_story_a_project_its_page_and_an_agent_at_work_the_map(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, 1440, {"/story": _story("closed")})
            await page.evaluate("window.WENT = []; window.focusThing = id => WENT.push(id); window.SHOWN = switchSurface; switchSurface = window.switchSurface = s => { WENT.push(s); }")
            out = await page.evaluate(f"""async () => {{ const got = {{}};
              const [address, onmap, there] = [openAddress, homeOnMap, talkSessions];
              openAddress = async a => WENT.push(a.open); homeOnMap = async (o, s) => WENT.push(o + ' ' + s.id); talkSessions = () => [{{ id: 'j1', object: 'x' }}];
              await searchOpenThing({{ id: 'p', type: 'SoftwareProject', canonical: 'repo:alpha' }}); await searchOpenThing({{ id: 'x', type: 'Agent' }});
              got.places = WENT.splice(0).filter(Boolean); got.none = !document.getElementById('story-page'); [openAddress, homeOnMap, talkSessions] = [address, onmap, there];
              const found = {{ decisions: [{{ id: '{_ID}', title: 'Use the felt' }}], threads: [{{ id: '{_ID}', title: 'Paint', state: 'closed' }}, {{ id: 'o', title: 'Oil', state: 'open' }}], messages: [{{ id: 7, text: 'Is the mast dry?', people: ['Ada'] }}] }};
              got.stories = []; for (const r of searchEverything(found, []).filter(r => !/open/.test(r.hint))) {{ await r.run(); got.stories.push([r.label, STORY.ref]); storyClose(); }}
              for (const r of searchMail(['mast'], found)) {{ await r.run(); got.stories.push(['in mail', STORY.ref]); storyClose(); }}
              for (const t of ['Commit', 'File', 'Agent']) {{ await searchOpenThing({{ id: '{_ID}', type: t }}); got.stories.push([t, STORY.ref]); storyClose(); }}
              got.went = WENT.splice(0); window.switchSurface = switchSurface = SHOWN; return got; }}""")
            seen = "(e => !!e && e.getBoundingClientRect().width > 200 && e.contains(document.elementFromPoint(e.getBoundingClientRect().left + 90, e.getBoundingClientRect().top + 90)))(document.getElementById('story-page'))"
            hit = f"searchOpenThing({{ id: '{_ID}', type: 'Decision' }})"
            shown: dict[str, bool] = {}
            await page.evaluate("switchSurface('browse')"); await page.evaluate(hit); shown["map"] = await page.evaluate(seen)
            await page.evaluate("switchSurface('conversations')"); shown["gone"] = await page.evaluate("!document.getElementById('story-page')")
            await page.evaluate(hit); shown["talk"] = await page.evaluate(seen + " && !!document.querySelector('.talk-main > #story-page')")
            await page.evaluate("storyClose(); document.querySelector('.talk-main').style.display = 'none'"); await page.evaluate(hit); shown["list"] = await page.evaluate(seen)
            out["shown"] = shown
            await browser.close(); return out, errors, asked
    out, errors, asked = _run(go())
    assert not errors and out["places"] == ["project:alpha", "x j1"] and out["none"]
    assert out["stories"] == [["Paint", _ID], ["Use the felt", _ID], ["Is the mast dry?", "message:7"], ["in mail", "message:7"], *([w, _ID] for w in ("Commit", "File", "Agent"))] and out["went"] == []
    assert out["shown"] == {"map": True, "gone": True, "list": True, "talk": True}      # in sight wherever it is opened from
    assert asked and all(a.startswith(("GET /story?ref=" + _ID, "GET /story?ref=message%3A7")) for a in asked)


@pytest.mark.parametrize("width", [1440, 390])
def test_a_finished_work_item_is_reopened_from_its_story_and_the_details_are_read_when_opened(chromium_available: bool, width: int) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        state = {"now": "resolved", "refuse": True}

        def act(req: Any) -> tuple[int, Any]:
            if state["refuse"]:
                state["refuse"] = False; return 200, {"done": [], "failed": [{"id": _ID, "why": "Nothing matched."}]}
            state["now"] = "open"; return 200, {"done": json.loads(req.post_data)["ids"], "failed": []}
        whole = {"id": _ID, "canonical": "thread:w1", "status": "active", "merged_into": None, "properties": [
            {"name": "summary", "value": "Paint the <b>mast</b>. " + "long " * 60, "source_id": "agent:a", "source_label": "An agent", "how": "said by it", "confidence": 0.9, "observed": _AT, "agreement": "single"},
            {"name": "status", "value": "resolved", "source_id": "x", "source_label": "x", "how": None, "confidence": None, "observed": None, "agreement": "contradicting"}]}
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, width, {"/story": lambda r: (200, _story(str(state["now"]))), "/work/act": act, "/objects/": whole})
            await page.evaluate("document.querySelector('.talk')?.classList.remove('picking'); storyOpen('thread:w1')"); await _until(page, "document.querySelector('[data-story-reopen]')")
            out: dict[str, Any] = {"early": [a for a in asked if "/objects/" in a], "folded": await page.evaluate("!document.querySelector('[data-story-tech]').open")}
            await page.click("[data-story-tech] > summary"); await _until(page, "document.querySelector('.sty-facts')")
            out["facts"] = await page.evaluate("document.querySelector('.sty-facts').textContent")
            await page.evaluate("document.getElementById('story-page').innerHTML = storyHtml(STORY.data)")          # drawn again, as when the moment comes: still open, not read again
            out["kept"] = await page.evaluate("document.querySelector('[data-story-tech]').open && !!document.querySelector('.sty-facts')")
            out["reads"] = len([a for a in asked if "/objects/" in a])
            out["wide"] = await page.evaluate("(e => e.scrollWidth - e.clientWidth)(document.getElementById('story-page'))")
            out["small"] = await page.evaluate("[...document.querySelectorAll('.sty-tech *, .sty-reopen *')].filter(e => parseFloat(getComputedStyle(e).fontSize) < 11 || (/^(BUTTON|SUMMARY)$/.test(e.tagName) && e.getBoundingClientRect().height < 32)).length")
            await page.click("[data-story-reopen]"); await _until(page, "document.querySelector('.sty-reopen [role=alert]')")
            out["refused"] = await page.evaluate("document.querySelector('.sty-reopen').innerText")
            await page.click("[data-story-reopen]"); await _until(page, "document.querySelector('.sty-reopen [role=status]')"); await _until(page, "STORY.data.state === 'open' && !document.querySelector('[data-story-reopen]')")
            out["said"] = await page.evaluate("document.querySelector('.sty-reopen').innerText"); out["back"] = await page.evaluate("STORY.history.length")
            await browser.close(); return out, errors
    out, errors = _run(go())
    assert not errors and out["early"] == [] and out["folded"] and out["kept"] and out["reads"] == 1
    assert "thread:w1" in out["facts"] and "Paint the <b>mast</b>." in out["facts"] and "90% sure" in out["facts"] and "the sources do not agree" in out["facts"]
    assert out["wide"] <= 0 and out["small"] == 0
    assert "Reopen" in out["refused"] and "Nothing matched." in out["refused"] and out["said"].strip() == "It is open again." and out["back"] == 0


@pytest.mark.parametrize("width", [1440, 390])
def test_linked_with_is_folded_under_a_work_item_and_a_group_is_read_whole_on_a_press(chromium_available: bool, width: int) -> None:  # noqa: F811
    def ex(i: int) -> dict[str, Any]:
        return {"ref": f"thread:e{i}", "kind": "Thread", "text": f"Item <{i}>", "at": _AT}

    async def go() -> Any:
        from playwright.async_api import async_playwright
        group = {"direction": "in", "type": "owned_by", "n": 1200, "kinds": [{"kind": "Thread", "n": 1200}], "sampled": False, "words": "owns: 1,200 threads", "last": _AT, "examples": [ex(i) for i in range(3)]}
        few = group | {"type": "answers", "n": 2, "kinds": [{"kind": "Thread", "n": 2}], "examples": [ex(8), ex(9)]}
        down = {"now": True}

        def links(req: Any) -> tuple[int, Any]:
            if "type=" not in req.url:
                return 200, {"links": [group, few], "links_total": 1202}
            if down["now"]:
                down["now"] = False; return 404, {"detail": "no"}
            return 200, {"n": 1200, "most": 500, "examples": [ex(i) for i in range(500)]}
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, width, {"/story?": _story("open"), "/story/links": links})
            await page.evaluate("storyOpen('thread:w1')"); await _until(page, "document.querySelector('[data-story-linked]')")
            out: dict[str, Any] = {"early": [a for a in asked if "/links" in a]}
            await page.click("[data-story-linked] > summary"); await _until(page, "document.querySelectorAll('[data-story-linked] .sty-group').length === 2")
            out["buttons"] = await page.evaluate("[...document.querySelectorAll('[data-story-every]')].map(b => b.textContent + '|' + (b.getBoundingClientRect().height >= 32))")
            await page.click("[data-story-every]"); await _until(page, "document.querySelector('.sty-group [role=alert]')")
            await page.click("[data-story-every]"); await _until(page, "document.querySelectorAll('.sty-group .sty-lnk').length > 400")
            out["said"] = await page.evaluate("document.querySelector('.sty-group').innerText.slice(0, 160)")
            await page.evaluate("document.getElementById('story-page').innerHTML = storyHtml(STORY.data)")
            out["kept"] = await page.evaluate("[document.querySelectorAll('.sty-group .sty-lnk').length, document.querySelector('[data-story-linked]').open, document.querySelector('.sty-lnk').textContent.startsWith('Item <0>')]")
            out["wide"] = await page.evaluate("(e => e.scrollWidth - e.clientWidth)(document.getElementById('story-page'))")
            await page.click("[data-story='thread:e1']"); await _until(page, "STORY.ref === 'thread:e1'"); out["asked"] = [a for a in asked if "/links" in a]
            thing = await page.evaluate("g => storyHtml({ ref: 'seat:a', id: 'x', kind: 'seat', thing: { title: 'A', fields: [], text: '' }, links: [g], links_total: 1200 })", group)
            await browser.close(); return out, errors, thing
    out, errors, thing = _run(go())
    assert not [e for e in errors if e] and out["early"] == [] and out["buttons"] == ["Show all 1,200|true"]     # a small group has no button
    assert "There are 1,200. These are the newest 500." in out["said"] and out["kept"] == [502, True, True] and out["wide"] <= 0
    assert len(out["asked"]) == 3 and "type=owned_by&dir=in" in out["asked"][1]
    assert "Show all 1,200" in thing and "data-story-linked" not in thing                                       # it stands beside such a story already


def test_an_agent_on_the_map_is_chosen_in_its_project_further_back_if_need_be_and_else_the_old_map(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright

        def inside(req: Any) -> tuple[int, Any]:
            return (200, _inside(int(req.url.split("days=")[1]))) if "/alpha" in req.url else (404, {"detail": "no project of that name"})
        world = {"projects": [], "systems": [], "forks": [], "quiet": [], "agents": [], "lines": [], "groups": [], "until": _AT}
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, 1440, {"/map/project/": inside, "/map/global": world})
            await page.evaluate("window.OLD = []; imOld = switchSurface; switchSurface = window.switchSurface = async s => { OLD.push(s); return s === 'browse' ? null : imOld(s); }; window.OsirisSpace = { showAgent: o => OLD.push(o), pause() {}, resume() {} }")
            show = "async s => { await homeOnMap(s.object, s); return { who: GM.who, name: IM.name, days: IM.days, note: IM.note, card: (document.getElementById('gm-card') || {}).innerText || '', old: OLD.splice(0) }; }"
            s = {"id": "j1", "object": _AGENT, "name": "Ada", "project": "alpha"}
            out = {"found": await page.evaluate(show, s)}
            await page.evaluate("IM.days = 4"); out["never"] = await page.evaluate(show, s | {"id": "j7", "name": "Cy"})
            out["nowhere"] = await page.evaluate(show, s | {"project": "elsewhere"})
            await browser.close()
            browser, page, errors2, _ = await _open(p, 390, {"/map/project/": inside, "/map/global": world})
            await page.evaluate("window.OLD = []; switchSurface = window.switchSurface = async s => { OLD.push(s); }; window.OsirisSpace = { showAgent: o => OLD.push(o), pause() {}, resume() {} }")
            out["phone"] = await page.evaluate(show, s); await browser.close()
            return out, errors + errors2
    out, errors = _run(go())
    assert not errors, errors
    assert (out["found"]["who"], out["found"]["name"], out["found"]["days"], out["found"]["old"]) == ("seat:a", "alpha", 14, [])    # nothing in 4 days: found in 14
    assert out["never"]["who"] == "" and out["never"]["days"] == 4 and "Cy has made nothing here yet." in out["never"]["card"] and out["never"]["old"] == []
    assert out["nowhere"]["name"] == "" and out["nowhere"]["old"] == ["browse", _AGENT] and (out["phone"]["who"], out["phone"]["old"]) == ("seat:a", [])   # a phone has the same map
