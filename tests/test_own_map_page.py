# ruff: noqa: E501, E702
"""The map on a project's own page: the third choice beside Conversation and Table. It shows that project from the inside, stays on its
page, and one step back leads to what stood there before."""
from __future__ import annotations

from typing import Any

from tests.test_navigation_ui import _run, _until, chromium_available  # noqa: F401
from tests.test_story_foot import _inside, _open

_KEY = "osiris.project.view."
_SEEN = """(() => { const on = e => !!(e && e.offsetParent), sw = [...document.querySelectorAll('.tb-switch')].filter(on);
  return { page: TALK.project, map: on(document.getElementById('gm-stage')), inside: IM.name, drawn: IM.shown.length, talk: on(document.getElementById('talk-body')), switches: sw.length,
    pressed: sw.map(s => s.querySelector('[aria-pressed=true]').dataset.v), card: (document.getElementById('gm-card') || {}).textContent || '', steps: document.querySelectorAll('#gm-card [data-gm=out], #gm-card [data-gm=open]').length,
    chips: [...document.querySelectorAll('#gm-bar .gm-chip')].map(c => c.textContent), kept: localStorage.getItem('osiris.project.view.' + TALK.project) }; })()"""


def _press(view: str) -> str:
    return f"[...document.querySelectorAll('.tb-switch [data-v={view}]')].find(e => e.offsetParent).click()"


def _answers() -> dict[str, Any]:
    talk = {"id": 7, "items": [{"id": 1, "from": "Ada", "to": [], "at": "2026-12-23T12:00:00+00:00", "text": "The mast is painted.", "body": "The mast is painted."}], "older": None, "total": 1}
    return {"/projects/alpha/conversation": {"id": 7}, "/conversations/7": talk, "/map/project/alpha": _inside(4), "/map/project/beta": {**_inside(30), "project": "beta"},
            "/map/global": {"projects": [], "systems": [], "agents": [], "groups": [], "lines": [], "forks": []}}


def test_the_map_of_a_project_stands_on_its_own_page_and_one_step_back_leads_to_what_was_there(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, 1440, _answers())
            out: dict[str, Any] = {}
            await page.evaluate(f"localStorage.setItem('{_KEY}alpha', 'table'); switchSurface('conversations'); talkOpenProject('alpha', false)")
            await _until(page, "document.querySelector('.tb-switch')")
            await page.evaluate(_press("map")); await _until(page, "GM.inside && IM.data")
            out["map"] = await page.evaluate(_SEEN)
            await page.evaluate("document.querySelector('#gm-bar [data-gm=group]').click()")
            await page.keyboard.press("Escape"); out["group_off"] = await page.evaluate(_SEEN)     # first what is pressed
            await page.keyboard.press("Escape"); await _until(page, "!document.getElementById('gm-stage')")
            out["back"] = await page.evaluate(_SEEN)
            await page.evaluate(_press("chat")); await _until(page, "document.querySelector('#gm-bar .tb-switch')"); await page.evaluate(_press("map")); await _until(page, "GM.inside")
            await page.keyboard.press("Escape"); await _until(page, "!document.getElementById('gm-stage')")
            out["chat"] = await page.evaluate(_SEEN)
            out["global_asked"] = [a for a in asked if a.startswith("GET /map/global")]
            await browser.close()
            return {**out, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    m = got["map"]
    assert m["page"] == "alpha" and m["map"] and m["inside"] == "alpha" and m["drawn"] == 1 and not m["talk"], m
    assert m["switches"] == 1 and m["pressed"] == ["map"] and m["kept"] == "map" and m["chips"] == ["Work1"], m
    assert m["steps"] == 0 and "The project holds 2 in all" in m["card"], m      # nothing in it leads to where one already is
    assert got["group_off"]["map"], got
    assert not got["back"]["map"] and got["back"]["pressed"] == ["table"] and got["back"]["kept"] == "table", got["back"]
    assert got["chat"]["pressed"] == ["chat"] and got["chat"]["page"] == "alpha", got["chat"]
    assert got["global_asked"] == [], got                                          # the picture of everything is not read for it


def test_every_page_has_its_own_picture_and_global_keeps_its_choice(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, _ = await _open(p, 1440, _answers())
            out: dict[str, Any] = {}
            await page.evaluate(f"localStorage.setItem('{_KEY}alpha', 'map'); localStorage.setItem('{_KEY}beta', 'map'); switchSurface('conversations'); talkOpenProject('alpha', false)")
            await _until(page, "GM.inside && IM.data.project === 'alpha'"); out["alpha"] = await page.evaluate(_SEEN)
            await page.evaluate("talkOpenProject('beta', false)")
            await _until(page, "GM.inside && IM.data.project === 'beta'"); out["beta"] = await page.evaluate(_SEEN)
            await page.evaluate("talkOpenProject('*', false)"); await _until(page, "TALK.project === '*' && !document.getElementById('gm-stage')")
            out["global"] = await page.evaluate(_SEEN)
            await page.evaluate("gmPick(true)"); await _until(page, "document.getElementById('gm-stage') && GM.data")
            out["global_map"] = await page.evaluate(_SEEN)
            await page.evaluate("talkOpenProject('alpha', false)"); await _until(page, "GM.inside && IM.data.project === 'alpha'")
            await page.set_viewport_size({"width": 390, "height": 800})                 # no room for it: what stood before is shown
            await _until(page, "!document.getElementById('gm-stage') && document.getElementById('pp')")
            out["narrow"] = await page.evaluate("({ hidden: [...document.querySelectorAll('.gm-shown, #gm')].length, talk: getComputedStyle(document.getElementById('talk-body')).display, kept: localStorage.getItem('osiris.project.view.alpha') })")
            await page.set_viewport_size({"width": 1440, "height": 800}); await _until(page, "GM.inside && IM.data.project === 'alpha'")
            await browser.close()
            return {**out, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["alpha"]["inside"] == "alpha" and got["alpha"]["drawn"] == 1 and got["beta"]["inside"] == "beta" and got["beta"]["drawn"] == 2, got
    assert not got["global"]["map"] and got["global"]["inside"] == "" and got["global_map"]["map"] and got["global_map"]["inside"] == "", got
    assert got["narrow"] == {"hidden": 0, "talk": "block", "kept": "map"}, got


def test_one_kind_of_a_group_is_chosen_beside_it_on_the_map_and_in_the_table(chromium_available: bool) -> None:  # noqa: F811
    inside = _inside(30)
    inside["kinds"] = [{"type": "Decision", "name": "Decisions", "group": "work", "story": True}, {"type": "Thread", "name": "Threads", "group": "work", "story": True}]
    inside["things"][0][1] = 1
    kinds = {"total": 3, "systems": [], "groups": [{"key": "work", "name": "Work", "count": 3, "kinds": [{"type": "Decision", "name": "Decisions", "count": 1}, {"type": "Thread", "name": "Threads", "count": 2}, {"type": "Rare", "name": "Rares", "count": 0}]},
                                                    {"key": "messages", "name": "Messages", "count": 1, "kinds": [{"type": "Message", "name": "Messages", "count": 1}]}]}

    async def go() -> dict[str, Any]:
        import json

        from playwright.async_api import async_playwright
        scopes: list[dict[str, Any]] = []
        made = [{"id": "r1", "type": "Thread", "title": "Oil the hinge", "created_at": "2026-12-23T12:00:00Z", "status": "active"}]

        async def rows(route: Any) -> None:
            scopes.append(json.loads(route.request.post_data)["spec"]["scope"])
            await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": made}))
        async with async_playwright() as p:
            browser, page, errors, _ = await _open(p, 1440, {**_answers(), "/map/project/alpha": inside, "/objects/kinds": kinds})
            await page.route("**/compositions/run-spec", rows)
            chips = "[...document.querySelectorAll('#gm-bar .gm-kinds .gm-chip')].map(c => c.textContent)"
            out: dict[str, Any] = {}
            await page.evaluate(f"localStorage.setItem('{_KEY}alpha', 'map'); switchSurface('conversations'); talkOpenProject('alpha', false)")
            await _until(page, "GM.inside && IM.data")
            out["none"] = await page.evaluate(chips)
            await page.click("#gm-bar [data-gm=group][data-id=work]"); out["map"] = await page.evaluate(chips)
            await page.click("#gm-bar [data-gm=kind][data-id=Thread]")
            out["lit"] = await page.evaluate("IM.shown.map(t => [t.kind.type, imLit(t, gmFilter())]).sort()")
            await page.keyboard.press("Escape"); out["one_back"] = await page.evaluate("[GM.kind, GM.group]")
            await page.evaluate(_press("table")); await _until(page, "document.querySelectorAll('#tb .tb-row').length === 1 && document.querySelector('#gm-bar .gm-kinds')")
            out["table"] = await page.evaluate(chips)
            await page.click("#gm-bar [data-gm=kind][data-id=Thread]"); await _until(page, "TB.ready && !TB.loading && TB.key.includes('Thread')")
            out["asked"] = scopes[-1]["types"]
            await page.click("#gm-bar [data-gm=group][data-id=messages]"); await _until(page, "TB.ready && !TB.loading && TB.key.includes('messages')")
            out["other"] = [scopes[-1]["types"], await page.evaluate(chips)]
            # what was made meanwhile comes in after a minute, at the top and never while a line is held by the keys
            made.insert(0, {**made[0], "id": "r2", "title": "Paint the mast", "created_at": "2026-12-24T12:00:00Z"})
            await page.evaluate("TB.at -= 61000; document.querySelector('#tb .tb-row').focus(); tbFresh()"); out["held"] = await page.evaluate("TB.rows.length")
            await page.evaluate("document.activeElement.blur(); tbFresh()"); await _until(page, "document.querySelectorAll('#tb .tb-row').length === 2")
            out["first"] = await page.evaluate("document.querySelector('#tb .tb-row').dataset.story")
            n = len(scopes); await page.evaluate("tbFresh()"); out["again"] = len(scopes) - n
            # more of the same list leaves the lines that stand as they are
            out["stays"] = await page.evaluate("(() => { const first = document.querySelector('#tb .tb-row'); TB.rows = TB.rows.concat([{ ...TB.rows[0], id: 'r9', title: 'Older' }]); tablePaint(); return [first === document.querySelector('#tb .tb-row'), document.querySelectorAll('#tb .tb-row').length]; })()")
            out["apart"] = await page.evaluate("[gmApart({ unfiled: { things: 520 }, upkeep: { things: 1 } }), gmApart({ unfiled: { things: 0 }, upkeep: { things: 0 } }), gmApart({})]")
            await browser.close()
            return {**out, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["none"] == [] and got["map"] == ["Decisions1", "Threads1"] and got["lit"] == [["Decision", False], ["Thread", True]], got
    assert got["one_back"] == ["", "work"], got
    assert got["table"] == ["Decisions1", "Threads2"] and got["asked"] == ["Thread"] and got["other"] == [["Message"], []], got
    assert got["held"] == 1 and got["first"] == "r2" and got["again"] == 0 and got["stays"] == [True, 3], got
    assert got["apart"] == ["Not drawn: 520 things in no project and 1 thing from background jobs.", "", ""], got


def test_a_phone_goes_between_a_projects_conversation_and_its_table_with_one_word_in_the_head(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, _ = await _open(p, 390, _answers())
            word = """(() => { const b = [...document.querySelectorAll('.tb-switch button')].filter(e => e.offsetParent), h = document.querySelector('.talk-head');
              return { words: b.map(e => e.textContent), high: b.map(e => e.getBoundingClientRect().height), head: h.getBoundingClientRect().height, out: h.scrollWidth - h.clientWidth, table: !!document.getElementById('tb'), page: TALK.project }; })()"""
            out: dict[str, Any] = {}
            await page.evaluate("switchSurface('conversations'); talkOpenProject('alpha', false)"); await _until(page, "document.getElementById('pp')")
            out["chat"] = await page.evaluate(word)
            await page.tap(".tb-phone button"); await _until(page, "document.getElementById('tb')"); out["table"] = await page.evaluate(word)
            await page.tap(".tb-phone button"); await _until(page, "document.getElementById('pp')"); out["back"] = await page.evaluate(word)
            await page.evaluate("talkOpenProject('*', false)"); out["global"] = await page.evaluate(word)
            await page.set_viewport_size({"width": 1440, "height": 800}); await page.evaluate("talkOpenProject('alpha', false)"); await _until(page, "document.getElementById('pp')")
            out["wide"] = await page.evaluate(word)
            await browser.close()
            return {**out, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["chat"]["words"] == ["Table", "Messages"] and got["table"]["words"] == ["With you", "Messages"] and got["table"]["table"] and got["back"]["words"] == ["Table", "Messages"] and not got["back"]["table"], got
    assert got["chat"]["high"] == [40, 40] and got["chat"]["head"] == got["global"]["head"] and got["table"]["out"] <= 0, got      # no height is taken for it
    assert got["global"]["words"] == [] and got["wide"]["words"] == ["With you", "Table", "Map", "Messages"], got


def test_the_map_is_read_ahead_for_who_stays_on_a_project_and_once(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked = await _open(p, 1440, _answers())
            maps = lambda: [a for a in asked if a.startswith("GET /map/project/")]  # noqa: E731
            await page.evaluate("switchSurface('conversations'); talkOpenProject('beta', false)"); await _until(page, "document.querySelector('.tb-switch')")
            await page.evaluate("talkOpenProject('alpha', false)"); at_once = maps()       # who only passes through asks nothing
            await _until(page, "IM.kept.get('alpha|' + IM.days) && IM.kept.get('alpha|' + IM.days).got"); ahead = maps()
            await page.evaluate("gmBar(); gmBar()"); await page.wait_for_timeout(1000)
            await page.evaluate(_press("map")); await _until(page, "GM.inside && IM.data"); pressed = maps()
            await browser.close()
            return {"at_once": at_once, "ahead": ahead, "pressed": pressed, "errors": errors}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["at_once"] == [] and len(got["ahead"]) == 1 and "/alpha" in got["ahead"][0], got
    assert got["pressed"] == got["ahead"], got             # the press takes what was read
