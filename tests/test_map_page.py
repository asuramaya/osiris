# ruff: noqa: E501, E702
"""Global's Map (mappage.js, tiesmap.js): one picture of everything, a press goes one step in and Back leads out, its filters are the
table's own in both directions, a story or a conversation opens at its side, and every thing as a dot is read only when asked for."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _run, _until, chromium_available  # noqa: F401
from tests.test_story_foot import _inside, _open, _story

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")
_AT = "2026-12-23T12:00:00+00:00"
_WHERE = "document.getElementById('mp-path').innerText.replace(/\\s*\\/\\s*/g, '/').trim()"
_OTHER = "33333333-3333-4333-8333-333333333333"


def _cloud(name: str, things: int) -> dict[str, Any]:
    return {"name": name, "things": things, "new": 1, "last": _AT, "kinds": {"Decision": things - 1, "Thread": 1}}


def _everything() -> dict[str, Any]:
    return {"until": _AT, "since": "2026-12-09T12:00:00+00:00", "projects": [_cloud(n, 900 - 200 * i) for i, n in enumerate(("alpha", "beta", "gamma", "delta"))],
            "quiet": [_cloud("trial", 3), _cloud("sketch", 2)], "systems": [{"lead": "seat:c", "name": "cleo", "projects": ["beta", "gamma"]}],
            "forks": [], "lines": [], "groups": [{"key": "work", "name": "Work", "kinds": ["Decision", "Thread"]}],
            "agents": [{"id": "seat:a", "name": "Ada", "project": "alpha", "state": "working", "session": "j9"}, {"id": "seat:c", "name": "Cleo", "project": "beta", "state": "waiting", "session": "j1"},
                       {"id": "operator", "name": None, "project": None}],
            "unfiled": {"things": 7, "kinds": {}}, "upkeep": {"things": 5, "kinds": {}}}


def _ties(n: int = 2) -> dict[str, Any]:
    one = [{"ref": f"thread:t{i}", "kind": "Thread", "text": f"Oil the hinge {i}", "at": _AT} for i in range(min(n, 3))]
    return {"links_total": n + 1, "links": [{"direction": "in", "type": "cites", "n": n, "kinds": [{"kind": "Thread", "n": n}], "words": f"cited by {n} threads", "last": _AT, "examples": one},
                                            {"direction": "out", "type": "in_repo", "n": 1, "kinds": [{"kind": "SoftwareProject", "n": 1}], "words": "belongs to 1 project", "last": _AT, "examples": [{"ref": "repo:alpha", "kind": "SoftwareProject", "text": "alpha", "at": _AT}]}]}


def _answers() -> dict[str, Any]:
    def story(request: Any) -> tuple[int, dict[str, Any]]:
        other = "thread%3At" in request.url
        return 200, {**_story("open"), **({"ref": "thread:t0", "id": _OTHER} if other else {"ref": "decision:d1"})}
    talk = {"items": [{"id": "1", "kind": "said", "who": "agent", "text": "The mast is painted.", "at": _AT}], "older": None, "latest": "1", "name": "Ada"}
    return {"/map/project/alpha": _inside(4), "/map/global": _everything(), "/story/links": lambda r: (200, _ties(1 if _OTHER in r.url else 2)), "/story?": story, "/sessions/j9/conversation": talk}


async def _tab(p: Any, width: int = 1440) -> tuple[Any, Any, list[str], list[str], list[dict[str, Any]]]:
    browser, page, errors, asked = await _open(p, width, _answers())
    scopes: list[dict[str, Any]] = []

    async def rows(route: Any) -> None:
        scopes.append(json.loads(route.request.post_data)["spec"]["scope"])
        items = [{"id": f"r{i}", "type": "Thread", "canonical": f"thread:r{i}", "title": "Oil the hinge", "project": "beta", "created_at": _AT, "status": "active"} for i in range(2)]
        await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": items}))
    await page.route("**/compositions/run-spec", rows)
    await page.evaluate("switchSurface('browse')")
    if width > 720:
        await _until(page, "GM.data && GM.view && GM.nodes.length && MP.kinds")
    return browser, page, errors, asked, scopes


def test_it_opens_as_a_picture_with_names_and_every_step_in_has_a_way_out(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked, _ = await _tab(p)
            q, out = page.evaluate, {}
            out["first"] = await q(f"[{_WHERE}, document.getElementById('mp-back').disabled, GM.nodes.filter(n => n.t === 'f').map(n => n.name), GM.nodes.filter(n => n.t === 'q').length, !!document.querySelector('#gm-stage canvas')]")
            out["dots"] = [a for a in asked if "/graph/stream" in a]
            out["under"] = await q("[...document.querySelectorAll('#gm-apart button')].map(b => b.textContent).concat(document.querySelector('#mp-dots').textContent)")
            await page.click("#gm-apart [data-gm=quiet]"); out["quiet"] = await q("[GM.nodes.filter(n => n.t === 'q').map(n => n.name).sort(), document.querySelector('#gm-apart [data-gm=quiet]').getAttribute('aria-expanded')]")
            await page.click("#gm-apart [data-gm=quiet]")
            await q("gmPress(GM.nodes.find(n => n.t === 'f'))"); out["system"] = await q(_WHERE); out["counts"] = await q("gmGroups().map(g => [g.key, g.n])")
            await q("gmPress(GM.nodes.find(n => n.id === 'p:alpha'))"); await _until(page, "GM.inside && IM.data"); out["project"] = await q(_WHERE)
            await q("gmPress(IM.shown[0])"); await _until(page, "STORY.data && STORY.data.id && document.querySelector('#det-side > .story-page')"); out["story"] = await q(f"[{_WHERE}, GM.inside]")
            await page.click("[data-mp=ties]"); await _until(page, "TIE.ref === 'decision:d1'")
            out["ties"] = await q(f"[{_WHERE}, TIE.nodes.map(n => n.name), TIE.heads.map(h => h.words + h.more), document.getElementById('gm-time').hidden]")
            await q("tiePress(TIE.nodes.find(n => n.ref === 'thread:t0'))"); await _until(page, "TIE.ref === 'thread:t0'"); out["next"] = await q("[TIE.nodes[0].name, STORY.ref, TIE.trail.length]")
            steps = []
            for _ in range(4):
                await page.click("#mp-back"); await page.wait_for_timeout(500)
                steps.append(await q(f"[{_WHERE}, TIE.ref, !!document.getElementById('story-page')]"))
            out["back"], out["end"] = steps, await q("document.getElementById('mp-back').disabled")
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["first"] == ["Everything", True, ["Cleo\u2019s system"], 0, True] and got["dots"] == []
    assert got["counts"] == [["work", 700 + 500]]                                  # what the system holds, not everything
    assert got["quiet"] == [["sketch", "trial"], "true"]
    assert got["under"] == ["2 projects with little or no work", "7 things in no project", "5 things from background jobs", "Show all as dots"]
    assert got["system"] == "Everything/Cleo\u2019s system" and got["project"] == "Everything/alpha" and got["story"] == ["Everything/alpha", True]
    assert got["ties"][0].startswith("Everything/alpha/") and got["ties"][1][1:] == ["Oil the hinge 0", "Oil the hinge 1", "alpha"] and got["ties"][3]
    assert got["ties"][2] == ["Cited by 2 threads", "Belongs to 1 project"]
    assert got["next"] == ["Oil the hinge 0", "thread:t0", 1]                 # what was pressed is the middle now, its story at the side
    assert [s[1] for s in got["back"]] == ["decision:d1", "", "", ""]
    assert [s[2] for s in got["back"]] == [True, True, False, False] and got["back"][3][0] == "Everything" and got["end"]


def test_what_is_chosen_goes_from_the_map_to_the_table_and_back(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, _, scopes = await _tab(p)
            q, out = page.evaluate, {}
            await q("PROJECTS = ['alpha', 'beta', 'gamma', 'delta'].map(n => ({ name: n })); selectRepos(['alpha', 'beta'])")
            await page.click("#gm-bar [data-gm=group][data-id=work]"); await page.fill("#mp-q", "hinge"); await _until(page, "MP.found && MP.found.n === 2 && MP.found.key === mpFindKey()")
            out["map"] = await q("[GM.nodes.filter(n => n.t === 'p').map(n => n.name).sort(), document.getElementById('gm-apart').innerText.trim()]"); out["asked"] = scopes[-1]
            await page.click("#gm-bar [data-gm=table]"); await _until(page, "document.querySelectorAll('#tb .tb-row').length === 2 && document.querySelector('#tb [data-mp=noprojects]')")
            out["table"] = await q("[document.getElementById('tb-q').value, document.querySelector('#gm-bar [data-gm=group][aria-pressed=true]').dataset.id]"); out["scope"] = scopes[-1]
            await q("document.getElementById('tb-q').value = 'mast'; document.getElementById('tb-q').dispatchEvent(new Event('input', { bubbles: true }))"); await _until(page, "TB.q === 'mast'")
            await page.click("#gm-bar [data-gm=group][data-id=messages]"); await page.click("#tb [data-mp=noprojects]")
            await q("switchSurface('browse')"); await _until(page, "MP.open && GM.nodes.length")
            out["again"] = await q("[document.getElementById('mp-q').value, GM.group, GM.nodes.filter(n => n.t === 'p').length, document.querySelectorAll('#gm-stage, #gm-bar').length]")
            await page.click("#mp-clear"); out["clear"] = await q("[TB.q, GM.group, SELECTED_REPOS.length, document.getElementById('mp-clear').hidden]")
            await page.click("#gm-apart [data-id=upkeep]"); await _until(page, "document.querySelector('#tb [data-tb=allapart]') && document.querySelectorAll('#tb .tb-row').length")
            out["apart"] = scopes[-1]; await page.click("#tb [data-tb=allapart]"); await _until(page, "TB.ready && !TB.loading && !TB.key.includes('upkeep')"); out["whole"] = scopes[-1]
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["map"] == [["alpha", "beta"], "2 things with \u201chinge\u201d, in 1 project."]
    for scope in (got["asked"], got["scope"]):
        assert (scope["q"], scope["project"], scope["types"]) == ("hinge", ["alpha", "beta"], ["Decision", "Thread"]), scope
    assert got["table"] == ["hinge", "work"] and got["again"] == ["mast", "messages", 4, 2]
    assert got["clear"] == ["", "", 0, True]
    assert got["apart"]["apart"] == "upkeep" and got["apart"]["quiet"] is False and "project" not in got["apart"] and "apart" not in got["whole"]


def test_an_agent_talks_at_the_side_the_search_lights_the_map(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked, scopes = await _tab(p)
            q, out = page.evaluate, {}
            view = await q("JSON.stringify(GM.view)"); await q("gmPress(GM.nodes.find(n => n.name === 'Ada'))"); await _until(page, "document.querySelector('#mp-chat-body .sty-turn')")
            out["talk"] = await q("[document.getElementById('mp-chat').innerText.includes('The mast is painted.'), ACTIVE_SURFACE, TIE.ref]"); out["still"] = view == await q("JSON.stringify(GM.view)")
            await page.keyboard.press("Escape"); out["closed"] = await q("!document.getElementById('mp-chat')")
            await q("switchSurface('conversations')"); await q("mapFind('hinge')"); await _until(page, "MP.open && MP.found && MP.found.n"); out["found"] = [await q("[document.getElementById('mp-q').value, mpHits('beta'), MP.dots]"), scopes[-1]["q"]]
            assert not [a for a in asked if "/graph/stream" in a]
            await browser.close()
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["talk"] == [True, "conversations", ""] and got["still"] and got["closed"]
    assert got["found"] == [["hinge", 2, False], "hinge"]


def test_table_and_map_are_one_page_and_the_map_has_the_whole_width(chromium_available: bool) -> None:  # noqa: F811
    seen = "[MP.open, ACTIVE_SURFACE, document.getElementById('page-title').textContent, new URLSearchParams(location.search).get('open')]"
    wide = "[!!document.querySelector('.talk-list').offsetWidth, !!document.getElementById('det-side').offsetWidth, document.querySelectorAll('[data-gm=map]').length]"

    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, _, _ = await _tab(p)
            q, out = page.evaluate, {}
            out["map"], out["wide"] = await q(seen), await q(wide)
            await q("gmInto(GM.nodes.find(n => n.t === 'f').id)"); view = ""
            while view != (view := await q("JSON.stringify(GM.view)")):     # until it stands still
                await page.wait_for_timeout(300)
            await page.click("#mp-head [data-det-toggle]"); await page.wait_for_timeout(300)
            out["side"] = [await q("!!document.getElementById('det-side').offsetWidth"), view == await q("JSON.stringify(GM.view)")]
            await page.click("#gm-bar [data-gm=table]"); await _until(page, "!MP.open && !document.getElementById('gm-stage')"); out["table"], out["list"] = await q(seen), await q(wide)
            await page.click("#gm-bar [data-gm=map]"); await _until(page, "MP.open && GM.nodes.length"); out["place"] = await q("GM.into")
            await page.click("#nav-conversations"); await _until(page, "!MP.open"); await page.click("#nav-browse"); await _until(page, "MP.open"); out["icon"] = await q(seen)
            await q("switchSurface('conversations').then(() => { history.pushState({}, '', '?page=map'); history.pushState({}, '', '?open=global'); history.back(); })")
            await _until(page, "MP.open && ACTIVE_SURFACE === 'conversations'"); out["old"] = await q("MP.dots")
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["map"] == got["icon"] == [True, "conversations", "Map", "global"] and got["wide"] == [False, False, 1]
    assert got["side"] == [True, True]                                   # it opens on a press, and the picture stays
    assert got["table"] == [False, "conversations", "Agents", "global"] and got["list"][0] and got["list"][2] == 1
    assert got["place"] == "f:seat:c" or got["place"].startswith("f"), got["place"]
    assert got["old"] is False


@needs_node
def test_the_ties_say_how_many_there_are_and_none_lies_on_another() -> None:
    assert _NODE is not None
    links = [{"direction": "in" if i % 2 else "out", "type": f"t{i}", "n": 9 - i, "words": f"kind {i}", "examples": [
        {"ref": f"thread:{i}{k}" if k else f"agent:0a1b2c3d{i}", "kind": "Thread", "text": f"**One** {i} {k}" if k else f"agent:0a1b2c3d{i}", "at": _AT} for k in range(3)]} for i in range(5)]
    script = f"""const g=require({json.dumps(str(_STATIC / 'tiesmap.js'))}), b=g.tieBuild({json.dumps(links)}, {{ref:'decision:m',title:'Middle',kind:'Decision'}});
      const side=s=>b.nodes.concat(b.heads).filter(n=>n.side===s).map(n=>n.y).sort((x,y)=>x-y), gap=a=>Math.min(...a.slice(1).map((y,i)=>y-a[i]));
      process.stdout.write(JSON.stringify({{n:b.nodes.length,lines:b.lines.length,more:b.heads.map(h=>h.words+h.more).sort(),gap:Math.min(gap(side('left')),gap(side('right'))),names:b.nodes.slice(1,3).map(n=>n.name),ids:new Set(b.nodes.map(n=>n.id)).size,both:side('left').length>5&&side('right').length>5}}))"""
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=False); assert done.returncode == 0, done.stderr[-600:]
    got = json.loads(done.stdout)
    assert got["n"] == 16 and got["lines"] == 15 and got["ids"] == 16 and got["both"] and got["gap"] >= 15
    assert got["more"][0] == "Kind 0, newest 3 here" and got["names"][0] == "An agent without a name" and got["names"][1].startswith("One ")


@needs_node
def test_a_thing_tied_in_two_ways_stands_once_under_both_words() -> None:
    assert _NODE is not None
    ex = [{"ref": f"thread:{i}", "kind": "Thread", "text": f"Oil {i}", "at": _AT} for i in range(3)]
    links = [{"direction": "out", "type": "a", "words": "answers 4 threads", "n": 4, "kinds": [{"kind": "Thread", "n": 4}], "examples": ex},
             {"direction": "out", "type": "b", "words": "settles 1 thread", "n": 1, "kinds": [{"kind": "Thread", "n": 1}], "examples": ex[:1]},
             {"direction": "in", "type": "c", "words": "cited by 1 thread", "n": 1, "kinds": [{"kind": "Thread", "n": 1}], "examples": [{**ex[0], "ref": "thread:9"}]}]
    script = f"""const g=require({json.dumps(str(_STATIC / 'tiesmap.js'))}), b=g.tieBuild({json.dumps(links)}, {{ref:'decision:m',title:'Middle',kind:'Decision'}});
      process.stdout.write(JSON.stringify([b.nodes.map(n=>n.ref).sort(), b.heads.map(h=>h.words+h.more).sort()]))"""
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=False); assert done.returncode == 0, done.stderr[-600:]
    refs, heads = json.loads(done.stdout)
    assert refs == ["decision:m", "thread:0", "thread:1", "thread:2", "thread:9"]
    assert heads == ["Answers 3, newest 2 here", "Answers and settles 1", "Cited by 1 thread"]


def test_no_file_of_the_map_takes_a_name_another_file_has() -> None:
    import re
    names: dict[str, list[str]] = {}
    for f in _STATIC.glob("*.js"):
        for name in set(re.findall(r"^(?:async )?function (\w+)", f.read_text(), re.M)):
            names.setdefault(name, []).append(f.name)
    mine = {"mappage.js", "tiesmap.js", "globalmap.js", "insidemap.js"}
    assert {n: fs for n, fs in names.items() if len(fs) > 1 and mine & set(fs)} == {}      # all are one script in the browser


def test_beside_an_open_story_in_a_narrow_window_the_place_the_thing_and_its_ties_are_whole(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, _, _ = await _tab(p, 1024)
            q, out = page.evaluate, {}
            out["row"] = await q("(() => { const a = document.querySelector('#gm-bar .gm-chip').getBoundingClientRect(), b = document.querySelector('#gm-bar .gm-seg').getBoundingClientRect(); return a.top < b.bottom && b.top < a.bottom })()")
            await q("gmInto('p:alpha')"); await _until(page, "GM.inside && IM.data"); await page.wait_for_timeout(600)
            await q("(() => { const n = IM.shown[0], s = document.getElementById('gm-stage'); GM.view = { z: 1, x: s.clientWidth - 60 - n.x, y: 10 - n.y }; gmPress(n) })()")   # at the right edge, under the card
            await _until(page, "STORY.data && STORY.data.id && document.querySelector('#det-side > .story-page')"); await page.wait_for_timeout(700)
            out["thing"] = await q("(() => { const n = GM.nodes.find(n => n.id === GM.chosen), s = document.getElementById('gm-stage'), c = document.getElementById('gm-card'), x = n.x * GM.view.z + GM.view.x, y = n.y * GM.view.z + GM.view.y; return [x > 60 && x < s.clientWidth - 48, y > c.offsetTop + c.offsetHeight && y < s.clientHeight] })()")
            out["here"] = await q("(() => { const b = document.querySelector('#mp-path b'); return [b.innerText, b.scrollWidth <= b.clientWidth, b.getBoundingClientRect().right <= document.getElementById('mp-q').getBoundingClientRect().left] })()")
            await page.click("[data-mp=ties]"); await _until(page, "TIE.ref === 'decision:d1'"); await page.wait_for_timeout(600)
            out["ties"] = await q("TIE.nodes.concat(TIE.heads).filter(n => !n.mid).every(n => { const w = document.getElementById('gm-stage').clientWidth, z = GM.view.z, x = n.x * z + GM.view.x, far = (14 + TIE.space.wide) * z; return n.side === 'left' ? x - far >= 0 : x + far <= w })")
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["row"] is True and got["thing"] == [True, True] and got["here"] == ["alpha", True, True] and got["ties"] is True


_TOUCH = """(() => { const c = document.getElementById('gm-canvas'), b = c.getBoundingClientRect(), z = GM.view.z; c.setPointerCapture = () => {};
  const f = (k, id, x, y) => c.dispatchEvent(new PointerEvent(k, { bubbles: true, pointerType: 'touch', pointerId: id, button: 0, clientX: b.x + x, clientY: b.y + y }));
  f('pointerdown', 1, 150, 200); f('pointerdown', 2, 200, 200); f('pointermove', 1, 100, 200); f('pointermove', 2, 250, 200); f('pointerup', 1, 100, 200); f('pointerup', 2, 250, 200);
  const near = GM.view.z / z, n = GM.nodes.find(n => n.name === 'Ada'); f('pointerdown', 3, n.x * GM.view.z + GM.view.x + 15, n.y * GM.view.z + GM.view.y + 9); f('pointerup', 3, n.x * GM.view.z + GM.view.x + 15, n.y * GM.view.z + GM.view.y + 9);
  return [near, MP.chat && MP.chat.name]; })()"""


def test_a_phone_has_the_same_map_upright_and_what_opens_lies_over_it(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> Any:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors, asked, _ = await _tab(p, 390)
            q, out = page.evaluate, {}
            out["start"] = await q("document.querySelector('.talk.crew').classList.contains('picking')")
            await _until(page, "MP.open && GM.data && GM.view && GM.nodes.length && MP.kinds"); await page.wait_for_timeout(500)
            out["map"] = await q("[!!document.getElementById('gm-stage'), document.documentElement.scrollWidth <= innerWidth, document.querySelector('.chin-tab[aria-current]').innerText, document.getElementById('mp-dots').offsetWidth, document.getElementById('browse-drawer').offsetWidth]")
            out["whole"] = await q("GM.nodes.filter(n => n.t === 'p').every(n => { const s = document.getElementById('gm-stage'), x = n.x * GM.view.z + GM.view.x, y = n.y * GM.view.z + GM.view.y; return x > 0 && y > 0 && x < s.clientWidth && y < s.clientHeight })")
            out["row"] = await q("(() => { const a = document.querySelector('#gm-bar .gm-chips'), b = document.querySelector('#gm-bar .gm-seg').getBoundingClientRect(); return [getComputedStyle(a).overflowX, getComputedStyle(a).flexWrap, [...document.querySelectorAll('#gm-bar .gm-seg button')].map(x => x.innerText), b.right <= innerWidth] })()")
            out["touch"] = await q(_TOUCH); await _until(page, "document.querySelector('#mp-chat-body .sty-turn')")
            over = "(() => { const s = document.getElementById('det-side').getBoundingClientRect(), h = document.getElementById('mp-back').getBoundingClientRect(); return [s.width >= innerWidth - 1, s.top >= h.bottom] })()"
            out["over"] = await q(over); await page.click("#mp-back"); out["shut"] = await q("[!!document.getElementById('mp-chat'), document.getElementById('det-side').offsetWidth]")
            await page.click("#mp-head [data-det-toggle]"); out["details"] = await q(over); await page.click("#mp-back"); out["details_shut"] = await q("[MP.side, document.getElementById('mp-back').disabled]")
            await q("gmInto('p:alpha')"); await _until(page, "GM.inside && IM.data"); await q("gmPress(IM.shown[0])"); await _until(page, "STORY.data && STORY.data.id")
            await page.click("[data-mp=ties]"); await _until(page, "TIE.ref === 'decision:d1'")
            out["ties"] = await q("[!!document.getElementById('story-page'), TIE.space.one, TIE.nodes.filter(n => !n.mid).every(n => n.x * GM.view.z + GM.view.x + (14 + TIE.space.wide) * GM.view.z <= innerWidth)]")
            await q("tiePress(TIE.nodes.find(n => n.ref === 'thread:t0'))"); await _until(page, "TIE.ref === 'thread:t0'"); out["next"] = await q("!!document.getElementById('story-page')")
            await page.click("#gm-bar [data-gm=table]"); await _until(page, "!MP.open && document.querySelector('#tb .tb-row')")
            out["table"] = await q("[[...document.querySelectorAll('#gm-bar .gm-seg button')].map(x => x.innerText), document.querySelectorAll('.tb-chips').length === 0 || !document.querySelector('.tb-chips').offsetWidth]")
            await q("talkPicking(true)"); await page.click(".chin-tab[data-tab=browse]"); await _until(page, "MP.open"); await page.click(".chin-tab[data-tab=conversations]")
            out["list"] = await q("[MP.open, document.querySelector('.talk.crew').classList.contains('picking')]"); out["dots"] = [a for a in asked if "/graph/stream" in a]
            await browser.close(); return {**out, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["map"] == [True, True, "Map", 0, 0] and got["whole"] is True
    assert got["row"] == ["auto", "nowrap", ["Table", "Map", "Messages"], True]
    assert got["touch"][0] == pytest.approx(3) and got["touch"][1] == "Ada"                       # two fingers apart come nearer; a thumb beside a mark meets it
    assert got["over"] == [True, True] and got["shut"] == [False, 0] and got["details"] == [True, True] and got["details_shut"] == ["", True]
    assert got["ties"] == [False, True, True] and got["next"] is False
    assert got["table"] == [["Table", "Map", "Messages"], True]
    assert got["list"] == [False, True] and got["dots"] == []                                        # the list it came from is there again
