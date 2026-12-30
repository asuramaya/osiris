# ruff: noqa: E501, E702
"""The right side: the same five tabs in the same place at every level, and a Status at the foot at one height.

Everything, a project and an agent show Files, Work, Running and History, in that order. The tab strip
stands at the same y and the Status at the same y and height at each level, so nothing moves when the level changes.
At the top level Files lists the projects, each as a line that opens onto its folders.
"""
from __future__ import annotations

import json
from typing import Any

from tests.test_navigation_ui import _ISO, _console, _run, _until, chromium_available  # noqa: F401

_LEVELS = ["project:alpha", "agent:j1"]   # Global has no right side any more
_TABS = ["Files", "Work", "Running", "History"]
_MEASURE = """(() => {
  const r = e => e && e.getBoundingClientRect();
  const tabs = [...document.querySelectorAll('#det-host .sd-tab')], st = document.querySelector('#det-host .sd-status');
  return { names: tabs.map(t => t.firstChild.textContent.trim()), y: Math.round(r(tabs[0]).top), x: tabs.map(t => Math.round(r(t).left)),
           sy: Math.round(r(st).top), sh: Math.round(r(st).height), bottom: Math.round(r(document.querySelector('#det-host .sd')).bottom) };
})()"""


def test_every_level_has_the_same_tabs_and_a_status_that_stays_put(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            out: dict[str, Any] = {"errors": errors, "at": {}}
            for level in _LEVELS:
                if level == "global":
                    await page.evaluate("mapGlobal().then(() => gmPick(false))")
                await page.evaluate(f"openDetails('{level}', 'work', null)")
                await _until(page, f"!!DET.scope && DET.scope.kind === '{level.split(':')[0]}' && document.querySelectorAll('#det-host .sd-tab').length === 4")
                await _until(page, "!!document.querySelector('#det-host .sd-status')")
                out["at"][level] = await page.evaluate(_MEASURE)
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    first = got["at"][_LEVELS[0]]
    for level, m in got["at"].items():
        assert m["names"] == _TABS, (level, m["names"])
        assert (m["y"], m["x"], m["sh"]) == (first["y"], first["x"], first["sh"]), (level, m, first)
        assert m["sh"] == 128 and m["sy"] + m["sh"] <= m["bottom"], (level, m)


def test_files_at_the_top_level_lists_the_projects(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            await page.evaluate("mapGlobal().then(() => gmPick(false))")
            await page.evaluate("openDetails('global', 'files', null)")
            await _until(page, "!!document.querySelector('#det-host .sd-files .rm-line')")
            out = {"errors": errors, "tab": await page.evaluate("sideTab(DET)"),
                   "projects": await page.evaluate("[...document.querySelectorAll('#det-host .sd-files .rm-line summary')].map(s => s.textContent.trim())")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["tab"] == "files" and "alpha" in got["projects"], got


_ROWS = """(() => {
  const body = document.querySelector('#det-host .sd-body'), files = document.querySelector('#det-host .sd-files');
  const rows = [...document.querySelectorAll('#det-host .sd-body .sd-it .sd-open, #det-host .sd-files .rm-line > summary')];
  const out = rows.filter(r => r.getBoundingClientRect().height > 0).map(r => { const t = r.querySelector('.sd-t, .sd-rn, .rm-t, .sd-mid b, .sd-gn') || r; const b = r.getBoundingClientRect();
    const range = document.createRange(); range.selectNodeContents(t); const w = range.getBoundingClientRect();
    return { left: Math.round(w.left), size: parseFloat(getComputedStyle(t).fontSize), h: Math.round(b.height) }; });
  return { n: out.length, lefts: [...new Set(out.map(o => o.left))], sizes: [...new Set(out.map(o => o.size))], tall: Math.min(...out.map(o => o.h), 999) };
})()"""


def test_one_row_shape_one_left_edge_one_size_in_every_tab_at_every_level(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            out: dict[str, Any] = {"errors": errors, "at": {}}
            for level in ["global", *_LEVELS]:
                for tab in ("files", "work", "running", "history"):
                    if level == "global":
                        await page.evaluate("mapGlobal().then(() => gmPick(false))")
                    await page.evaluate(f"openDetails('{level}', '{tab}', null)")
                    await _until(page, f"!!DET.scope && sideTab(DET) === '{tab}' && !!document.querySelector('#det-host .sd-tab[aria-selected=true]')")
                    await page.wait_for_timeout(700)
                    out["at"][f"{level}/{tab}"] = {"rows": await page.evaluate(_ROWS), "strip": await page.evaluate(_MEASURE)}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    lefts: set[int] = set()
    seen = 0
    strips = {(m["strip"]["y"], tuple(m["strip"]["x"]), m["strip"]["sy"], m["strip"]["sh"]) for m in got["at"].values()}
    assert len(strips) == 1, strips        # the tabs and the Status stand in one place at all three levels and in all four tabs
    for place, m in got["at"].items():
        r = m["rows"]
        seen += r["n"]
        lefts |= set(r["lefts"])
        assert set(r["sizes"]) <= {13.0, 14.0}, (place, r)
        assert r["n"] == 0 or r["tall"] >= 32, (place, r)
    assert seen >= 1, got["at"]            # the stub has a row to measure (the letters of the Messages tab were most of them, and are gone)
    assert len(lefts) == 1, lefts          # one left edge for the words of every row in every tab


def test_on_a_phone_the_tabs_are_40_px_the_status_is_128_and_nothing_runs_off_the_side(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            await page.evaluate("openDetails('agent:j1', 'work', null)")
            await _until(page, "!!document.querySelector('#det-host .sd-tab') && !!document.querySelector('#det-host .sd-status')")
            await page.wait_for_timeout(700)
            out = {"errors": errors, "m": await page.evaluate("""(() => { const r = e => e.getBoundingClientRect(), sd = document.querySelector('#det-host .sd');
              const tabs = [...document.querySelectorAll('#det-host .sd-tab')], st = document.querySelector('#det-host .sd-status');
              return { names: tabs.map(t => t.firstChild.textContent.trim()), h: Math.min(...tabs.map(t => r(t).height)), x: Math.round(r(tabs[0]).left), sh: Math.round(r(st).height),
                       over: sd.scrollWidth - sd.clientWidth, side: Math.round(r(sd).right) <= innerWidth }; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    m = got["m"]
    assert m["names"] == _TABS and m["h"] >= 40 and m["x"] == 20 and m["sh"] == 128 and m["over"] <= 0 and m["side"], m


def test_a_count_and_its_word_have_a_gap_and_a_name_that_opens_has_no_arrow_before_it_on_the_drawn_page(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            await page.evaluate("openDetails('project:alpha', 'work', null)")
            await _until(page, "!!DET.data && !!document.querySelector('#det-host .sd-tab')")
            await page.evaluate("""(() => { const now = new Date().toISOString();
              DET.data.work = { items: [0, 1, 2].map(i => ({ id: 'x' + i, title: 'Piece ' + i, pile: 'working', project: 'alpha', who: 'Cy', opened: now, touched: now, can: [] })) };
              DET.data.needs = []; SIDE.part.work = 'working'; detPaint(true); })()""")
            await _until(page, "!!document.querySelector('#det-host .sd-part b') && !!document.querySelector('#det-host .sd-gn')")
            out = {"errors": errors, "gaps": await page.evaluate("""(() => {
              const left = n => { const r = document.createRange(); r.selectNodeContents(n); return r.getBoundingClientRect().left; };
              const counts = [...document.querySelectorAll('#det-host .sd-part')].map(b => { const n = b.querySelector('b'), t = [...b.childNodes].find(c => c.nodeType === 3 && c.textContent.trim());
                const r = document.createRange(); r.selectNodeContents(n); const e = r.getBoundingClientRect().right; return Math.round((left(t) - e) * 10) / 10; });
              const arrows = [...document.querySelectorAll('#det-host .sd-gn')].map(g => { const t = [...g.childNodes].find(c => c.nodeType === 3 && c.textContent.trim()); return Math.round((left(t) - g.getBoundingClientRect().left) * 10) / 10; });
              return { counts, arrows }; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["gaps"]["counts"] and min(got["gaps"]["counts"]) >= 3, got      # "1 going on", not "1going on"
    assert got["gaps"]["arrows"] and min(got["gaps"]["arrows"]) < 12, got      # no arrow in front of a name that opens: the name stands at the edge


def test_a_change_of_page_asks_for_the_needs_the_open_tab_and_one_number_and_each_only_once(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            await page.evaluate("mapGlobal().then(() => gmPick(false))")
            await page.evaluate("openDetails('global', 'work', null)")
            await _until(page, "!!DET.whole")
            await page.wait_for_timeout(500)
            await page.evaluate("openDetails('project:alpha', 'work', null)")
            await _until(page, "!!DET.whole && DET.scope.kind === 'project'")
            await page.wait_for_timeout(1500)   # the first changes find out what the server has; the next one is the steady case
            mark = len(page.reads)
            await page.evaluate("mapGlobal().then(() => gmPick(false))")
            await page.evaluate("openDetails('global', 'work', null)")
            await _until(page, "!!DET.whole && DET.scope.kind === 'global'")
            await page.wait_for_timeout(1500)
            out = {"errors": errors, "reads": [u.split("?")[0] for u in page.reads[mark:]]}
            mark = len(page.reads)
            await page.evaluate("sideGo('history')")
            await page.wait_for_timeout(1500)
            out["history"] = [u.split("?")[0] for u in page.reads[mark:]]
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    reads = got["reads"]
    assert reads.count("/needs") <= 1 and reads.count("/work") <= 1, reads                 # each thing once per change of page
    assert "/needs/since" not in reads and reads.count("/messages") + reads.count("/conversations") <= 1, reads   # the other tabs' lists are not read: only the open tab's and one number
    assert "/needs/since" in got["history"], got["history"]                                # a tab that is opened is read then


def test_settings_over_the_map_does_not_stand_under_the_maps_count_strip(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            out = {"errors": errors, "shown": await page.evaluate("""(() => { const bar = document.getElementById('entity-taxonomy-bar'), pill = document.getElementById('repo-pill-wrap');
              bar.style.display = 'flex'; const open = getComputedStyle(bar).display;
              document.getElementById('overlay').hidden = false; const over = [getComputedStyle(bar).display, getComputedStyle(pill).display];
              document.getElementById('overlay').hidden = true; return { open, over, after: getComputedStyle(bar).display }; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["shown"] == {"open": "flex", "over": ["none", "none"], "after": "flex"}, got


def test_the_small_buttons_of_the_list_and_the_work_rows_are_32_px_each_way(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            await _until(page, "!!document.querySelector('.crew-tools .crew-pop > summary')")
            out = {"errors": errors, "sizes": await page.evaluate("""[...document.querySelectorAll('.crew-tools .crew-pop > summary, .nav-btn, .sd-tab')].map(e => { const r = e.getBoundingClientRect(); return r.width > 0 ? [e.className.split(' ')[0] || e.tagName, Math.round(r.width), Math.round(r.height)] : null; }).filter(Boolean)""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["sizes"] and all(w >= 32 and h >= 32 for _, w, h in got["sizes"]), [s for s in got["sizes"] if s[1] < 32 or s[2] < 32]


def test_global_stands_on_the_same_left_edge_as_the_project_names_under_it(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            await _until(page, "!!document.querySelector('.crew-everywhere') && !!document.querySelector('.crew-project .crew-name span')")
            out = {"errors": errors, "at": await page.evaluate("""(() => { const l = s => { const r = document.createRange(); r.selectNodeContents(document.querySelector(s)); return Math.round(r.getBoundingClientRect().left); };
              return [l('.crew-everywhere'), l('.crew-project .crew-name span')]; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["at"][0] == got["at"][1], got


def test_later_and_it_is_done_look_like_the_other_quiet_buttons(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            out = {"errors": errors, "look": await page.evaluate("""(() => { const b = document.createElement('button'); b.className = 'ov-word'; b.textContent = 'Later'; document.body.appendChild(b);
              const s = getComputedStyle(b), r = b.getBoundingClientRect(); const out = { ground: s.backgroundColor, radius: s.borderRadius, h: Math.round(r.height), w: Math.round(r.width), border: s.borderTopWidth }; b.remove(); return out; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    look = got["look"]
    assert look["ground"] != "rgba(0, 0, 0, 0)" and look["radius"] == "6px" and look["border"] == "0px" and look["h"] >= 32 and look["w"] >= 32, look


def test_on_a_phone_the_table_of_backup_places_is_a_card_for_each_place_and_nothing_is_cut(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            out = {"errors": errors, "m": await page.evaluate("""(() => {
              OFFLOAD_ROWS = [{ name: 'nas', kind: 'restic', path_or_url: 'sftp:truenas.example:/volume/backups/osiris-long-name', expected_mountpoint: null, schedule: 'daily', enabled: true, presence: null }];
              const host = document.createElement('div'); host.id = 'probe'; host.innerHTML = renderOffloadPanelHtml(); document.body.appendChild(host);
              const r = e => e.getBoundingClientRect(), table = host.querySelector('table'), url = host.querySelector('#off-url-0'), kind = host.querySelector('#off-kind-0');
              const out = { table: Math.round(r(table).right), url: Math.round(r(url).right), vw: innerWidth, urlH: Math.round(r(url).height), kindH: Math.round(r(kind).height), head: getComputedStyle(host.querySelector('thead')).display,
                label: getComputedStyle(url.closest('td'), '::before').content };
              host.remove(); return out; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    m = got["m"]
    assert m["table"] <= m["vw"] and m["url"] <= m["vw"] and m["head"] == "none" and m["urlH"] >= 40 and m["kindH"] >= 40 and "Location" in m["label"], m


def test_on_a_phone_the_status_hint_does_not_take_the_room_of_the_agents_name(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            out = {"errors": errors, "display": await page.evaluate("""(() => { const m = document.createElement('div'); m.className = 'talk-main det-shut'; m.innerHTML = '<button class="hd-statushint">Status</button>';
              document.body.appendChild(m); const d = getComputedStyle(m.firstChild).display; m.remove(); return d; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["display"] == "none", got


def test_on_a_phone_the_last_step_of_the_path_keeps_room_for_its_own_name(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 390, calls)
            out = {"errors": errors, "m": await page.evaluate("""(() => { const host = document.createElement('div'); host.style.cssText = 'position:fixed;top:0;left:40px;width:270px;z-index:99'; const s = (t) => '<button class="hd-step">' + t + '</button>';
              host.innerHTML = '<h2 class="det-name hd-path">' + s('Everything') + '<span class="sd-slash">/</span>' + s('alpha') + '<span class="sd-slash">/</span>' + s('Elderwood') + '<span class="sd-slash">/</span><span class="hd-here">Research biometrics risk versus reward</span></h2>';
              document.body.appendChild(host); const r = e => Math.round(e.getBoundingClientRect().width), here = host.querySelector('.hd-here');
              const out = { here: r(here), first: getComputedStyle(host.querySelector('.hd-step')).display, steps: [...host.querySelectorAll('.hd-step')].map(r) }; host.remove(); return out; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["m"]["here"] >= 80 and got["m"]["first"] == "none", got


def test_the_choosers_and_folds_on_backups_and_settings_are_at_least_32_px_high(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            out = {"errors": errors, "h": await page.evaluate("""(() => { const o = document.getElementById('overlay'); o.hidden = false; const b = document.getElementById('overlay-body');
              b.innerHTML = '<select><option>Local drive</option></select><details><summary>Copy now</summary>x</details><input type="text">';
              const h = [...b.querySelectorAll('select, summary, input')].map(e => Math.round(e.getBoundingClientRect().height)); b.innerHTML = ''; o.hidden = true; return h; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert len(got["h"]) == 3 and min(got["h"]) >= 32, got


def test_a_map_list_that_fails_is_read_again_and_then_says_so_never_zero(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            asked = {"n": 0, "fail": 2}

            async def spec(route: Any) -> None:
                asked["n"] += 1
                if asked["n"] <= asked["fail"]:
                    await route.fulfill(status=500, content_type="application/json", body='{"detail":"busy"}')
                else:
                    await route.fulfill(status=200, content_type="application/json", body='{"items":[{"id":"o1","type":"Decision","canonical":"decision:1","status":"active","created_at":"2026-12-26T10:00:00Z","props":{}}]}')

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("OBJECTS_RETRY_MS = 20")
            await page.evaluate("loadObjectSet()")
            await _until(page, "SET.length === 1")
            out = {"errors": errors, "after": await page.evaluate("[OBJECTS_FAILED, OBJECTS_REFETCHING]"), "asked": asked["n"]}
            asked.update(n=0, fail=99)
            await page.evaluate("loadObjectSet()")
            await _until(page, "OBJECTS_FAILED === true")
            out["failed"] = await page.evaluate("[SET.length, OBJECTS_REFETCHING]")
            out["tries"] = asked["n"]
            await browser.close()
            return out

    got = _run(go())
    assert got["after"] == [False, False] and got["asked"] == 3, got      # two failures waited out, then the rows
    assert got["failed"] == [0, False] and got["tries"] == 5, got         # five tries, then it says it could not read (OBJECTS_FAILED) and the table offers a button


def test_the_maps_table_says_a_summary_once_shows_the_local_day_and_leaves_active_unsaid(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            out = {"errors": errors, "m": await page.evaluate("""(() => {
              const row = (o) => renderTableRow(Object.assign({ id: 'o1', type: 'Decision', canonical: 'decision:1', created_at: '2026-12-27T02:20:00Z', props: {} }, o));
              const d = new Date('2026-12-27T02:20:00Z'), local = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
              const cut = row({ display_label: 'Export files are named by the UTC da\\u2026', props: { summary: 'Export files are named by the UTC day, in one place' }, status: 'active' });
              const more = row({ display_label: 'Export files', props: { summary: 'A quite different second thought about it' }, status: 'retired' });
              return { day: tableDay('2026-12-27T02:20:00Z') === local, again: [tableSaysAgain('Export files are named by the UTC da\\u2026', 'Export files are named by the UTC day, in one place'), tableSaysAgain('Short', 'Other words'), tableSaysAgain('A title that stands', 'A title that stands')],
                previewCut: cut.includes('ee-summary-preview'), previewMore: more.includes('ee-summary-preview'), activeCell: cut.includes('status-active'), retiredCell: more.includes('status-retired') }; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["m"] == {"day": True, "again": [True, False, True], "previewCut": False, "previewMore": True, "activeCell": False, "retiredCell": True}, got


def test_the_maps_table_draws_the_first_rows_at_once_and_the_rest_as_it_is_scrolled_to(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse'")
            out = {"errors": errors, "m": await page.evaluate("""(() => {
              const items = Array.from({ length: 5000 }, (_, i) => ({ id: 'id' + i, type: ['Decision', 'Message', 'Commit', 'Thread'][i % 4], canonical: 'x:' + i, status: 'active', created_at: new Date(Date.now() - i * 60000).toISOString(), props: { summary: 'Row ' + i + ' words' }, display_label: 'Row ' + i }));
              const c = document.getElementById('browse-table'); let ms = Infinity;
              // the best of five: whatever else the computer does can only make one of them slower
              for (let i = 0; i < 5; i++) { const t0 = performance.now(); renderTableProjection(c, items); ms = Math.min(ms, performance.now() - t0); }
              const first = c.querySelectorAll('tr.ee-row').length, nodes = c.querySelectorAll('*').length, sentinel = !!c.querySelector('[data-auto-more][onclick="tableMore()"]');
              let steps = 0; while (c.querySelector('[onclick="tableMore()"]') && steps < 100) { tableMore(); steps++; }
              const all = c.querySelectorAll('tr.ee-row').length, last = c.querySelector('tr.ee-row:last-of-type .ee-name').textContent;
              toggleTableSort('name'); renderTableProjection(c, items); const again = c.querySelectorAll('tr.ee-row').length;
              return { fast: ms < 80, first, nodes: nodes < 2500, sentinel, all, last, steps, again }; })()""")}
            await browser.close()
            return out

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["m"] == {"fast": True, "first": 120, "nodes": True, "sentinel": True, "all": 5000, "last": "Row 4999", "steps": 21, "again": 120}, got


def test_pressing_date_or_name_asks_the_server_to_sort_and_the_next_page_continues_from_the_last_key(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            specs: list[Any] = []

            async def spec(route: Any) -> None:
                specs.append(json.loads(route.request.post_data)["spec"]["scope"])
                await route.fulfill(status=200, content_type="application/json", body='{"items":[{"id":"o1","type":"Decision","canonical":"decision:b","status":"active","created_at":"2026-12-26T10:00:00Z","props":{}}]}')

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse'")
            await page.evaluate("toggleTableSort('name')"); await _until(page, "SET.length === 1 && !OBJECTS_REFETCHING")
            await page.evaluate("OBJECTS_HAS_MORE = true; loadMoreObjects()"); await _until(page, "SET.length === 2")
            await browser.close()
            return {"errors": errors, "last": specs[-2:], "first_sorted": [s.get("sort") for s in specs]}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["last"][0]["sort"] == "name" and got["last"][0]["direction"] == "asc", got
    assert got["last"][1]["cursor"]["before_name"] == "decision:b" and got["last"][1]["sort"] == "name", got


def test_the_date_column_offers_last_moved_beside_made_and_shows_what_it_sorts_by(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, calls)
            specs: list[Any] = []

            async def spec(route: Any) -> None:
                specs.append(json.loads(route.request.post_data)["spec"]["scope"])
                await route.fulfill(status=200, content_type="application/json", body='{"items":[{"id":"o1","type":"Decision","canonical":"decision:b","status":"active","created_at":"2026-12-20T10:00:00Z","last_moved":"2026-12-25T10:00:00Z","props":{}}]}')

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse'")
            await page.evaluate("if (!TABLE_DRAWER_OPEN) toggleTableDrawer()")
            await page.evaluate("setDateKind('moved')"); await _until(page, "SET.length === 1 && !OBJECTS_REFETCHING")
            heads = await page.evaluate("[...document.querySelectorAll('#browse-table th')].map(t => t.textContent.trim())")
            day = await page.evaluate("document.querySelector('#browse-table tr.ee-row').textContent")
            size = await page.evaluate("(() => { const b = document.querySelector('#browse-table .tbl-kind'); return [b.getBoundingClientRect().height >= 32, getComputedStyle(b).fontSize]; })()")
            await page.evaluate("OBJECTS_HAS_MORE = true; loadMoreObjects()"); await _until(page, "SET.length === 2")
            await page.evaluate("toggleTableSort('date')")      # newest first is the only order here: no second request
            n_after = len(specs)
            await page.evaluate("setDateKind('made')"); await _until(page, "!OBJECTS_REFETCHING && TABLE_DATE_KIND === 'made'")
            await browser.close()
            return {"errors": errors, "specs": specs, "heads": heads, "day": day, "size": size, "n_after": n_after}

    got = _run(go())
    assert not got["errors"], got["errors"]
    sorted_specs = [x for x in got["specs"] if x.get("sort")]
    first, nxt = sorted_specs[0], sorted_specs[1]
    assert first["sort"] == "moved" and first["direction"] == "desc", got
    assert nxt["cursor"]["before_moved"] == "2026-12-25T10:00:00Z" and nxt["sort"] == "moved", got
    assert any("Made" in h and "Last moved" in h for h in got["heads"]) and "2026-12-25" in got["day"], got
    assert got["size"] == [True, "12px"], got
    assert got["n_after"] == len(got["specs"]) - 1 and got["specs"][-1]["sort"] == "made", got


def test_a_group_in_the_maps_bar_opens_its_kinds_beside_it_and_filters_table_and_picture(chromium_available: bool) -> None:  # noqa: F811
    async def go(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, calls)
            specs: list[Any] = []

            async def spec(route: Any) -> None:
                specs.append(json.loads(route.request.post_data)["spec"]["scope"])
                await route.fulfill(status=200, content_type="application/json", body='{"items":[]}')

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse' && KINDS_DATA")
            bar = "document.getElementById('entity-taxonomy-bar').getBoundingClientRect().height"
            h0 = await page.evaluate(bar)
            await page.evaluate("document.querySelector('.tax-group').click()"); await _until(page, "!!document.querySelector('.tax-kinds') && !OBJECTS_REFETCHING")
            opened = await page.evaluate("""(() => { const g = document.querySelector('.tax-group'), k = [...document.querySelectorAll('.tax-kind')];
                return { sel: [...SELECTED_ENTITY_TYPES].sort(), kinds: k.map(x => x.textContent.replace(/\\s+/g, ' ').trim()), sameRow: k.every(x => Math.abs(x.getBoundingClientRect().top - g.getBoundingClientRect().top) < 12),
                  tall: k.every(x => x.getBoundingClientRect().height >= 32), small: [...document.querySelectorAll('#entity-taxonomy-bar *')].filter(e => e.children.length === 0 && e.textContent.trim() && parseFloat(getComputedStyle(e).fontSize) < 11).length,
                  total: document.querySelector('.taxonomy-total').textContent.replace(/\\s+/g, ' ').trim(), onScreen: k.every(x => x.getBoundingClientRect().right <= innerWidth + 1 || document.getElementById('entity-type-pills').scrollWidth > innerWidth) }; })()""")
            h1 = await page.evaluate(bar)
            await page.evaluate("document.querySelector('.tax-kind').click()"); await _until(page, "SELECTED_ENTITY_TYPES.size === 1 && !OBJECTS_REFETCHING")
            narrowed = await page.evaluate("[[...SELECTED_ENTITY_TYPES], document.querySelector('.taxonomy-total').textContent.replace(/\\s+/g, ' ').trim()]")
            await page.evaluate("document.querySelector('.tax-kind.on').click()"); await _until(page, "SELECTED_ENTITY_TYPES.size === 2 && !OBJECTS_REFETCHING")
            await page.evaluate("document.querySelector('.tax-group').click()")           # closes the kinds, keeps the choice
            closed = await page.evaluate("[!!document.querySelector('.tax-kinds'), SELECTED_ENTITY_TYPES.size]")
            await page.evaluate("document.querySelector('#entity-type-pills .tax-tab').click()"); await _until(page, "SELECTED_ENTITY_TYPES.size === 0 && !OBJECTS_REFETCHING")
            await browser.close()
            return {"errors": errors, "specs": specs, "opened": opened, "h": [h0, h1], "narrowed": narrowed, "closed": closed}

    for width in (1440, 760):   # a phone has no dots
        got = _run(go(width))
        assert not got["errors"], got["errors"]
        assert got["opened"]["sel"] == ["Decision", "Thread"] and got["opened"]["kinds"] == ["Decisions10", "Threads3"], got
        assert got["opened"]["sameRow"] and got["opened"]["tall"] and got["opened"]["small"] == 0 and got["opened"]["onScreen"], got
        assert got["opened"]["total"] == "13 of 43" and got["h"][0] == got["h"][1], got      # beside the group, the bar does not grow
        assert got["narrowed"] == [["Decision"], "10 of 43"] and got["closed"] == [False, 2], got
        assert any(sorted(s.get("types") or []) == ["Decision", "Thread"] for s in got["specs"]), got["specs"]
        assert got["specs"][-1].get("types") is None, got["specs"][-1]


def test_global_table_draws_120_lines_reads_on_by_itself_filters_by_group_and_sorts_by_the_server(chromium_available: bool) -> None:  # noqa: F811
    async def go(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, calls)
            specs: list[Any] = []
            kinds = {"total": 9, "systems": [], "groups": [
                {"key": "work", "name": "Work", "count": 6, "kinds": [{"type": "Decision", "name": "Decisions", "count": 4}, {"type": "Thread", "name": "Threads", "count": 2}]},
                {"key": "changes", "name": "Changes", "count": 3, "kinds": [{"type": "Commit", "name": "Commits", "count": 3}]}]}

            async def kinds_route(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(kinds))

            async def spec(route: Any) -> None:
                scope = json.loads(route.request.post_data)["spec"]["scope"]
                specs.append(scope)
                rows = [{"id": f"id{len(specs)}-{i}", "type": "Thread", "canonical": f"thread:{i}", "title": f"Title {len(specs)}-{i}", "who": "seat:s1", "who_name": "ada", "project": "demo", "created_at": f"2026-12-2{len(specs) % 9}T10:{i % 60:02d}:00Z", "status": "active"} for i in range(240)]
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": rows}))

            await page.route("**/objects/kinds*", kinds_route)
            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("window.__opened = []; window.inspect = function(id) { window.__opened.push(id); }")
            await page.evaluate("switchSurface('conversations')")
            await page.evaluate("localStorage.setItem('osiris.global.view', 'table'); TB.kept = {}; TB.key = ''; TB.rows = []; TB.ready = false; mapGlobal().then(() => gmPick(false))")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length === 120 && TB.ready")
            first = await page.evaluate("""(() => { const r = document.querySelector('#tb .tb-row'), s = [...document.querySelectorAll('#tb .tb-sort')];
                return { n: document.querySelectorAll('#tb .tb-row').length, title: r.querySelector('.tb-t').textContent, who: r.querySelector('.tb-who').textContent, kind: r.querySelector('.tb-kind').textContent, pj: !!r.querySelector('.tb-pj'),
                  sortHigh: s.filter(b => b.offsetWidth).every(b => b.getBoundingClientRect().height >= 32), small: [...document.querySelectorAll('#tb *')].filter(e => e.children.length === 0 && e.textContent.trim() && parseFloat(getComputedStyle(e).fontSize) < 11).length,
                  chips: [...document.querySelectorAll('#tb .tb-chips .gm-chip, #gm-bar .gm-chip')].map(c => c.textContent), you: (document.getElementById('tb-you') || {}).textContent }; })()""")
            await page.evaluate("tbMore()"); await _until(page, "document.querySelectorAll('#tb .tb-row').length === 240")
            await page.evaluate("tbMore()"); await _until(page, "TB.rows.length === 480")       # the 240 read are drawn, the next page is read
            await page.evaluate("document.querySelector('[data-gm=group][data-id=work]').click()"); await _until(page, "TB.ready && !TB.loading && TB.rows.length === 240 && TB.shown === 120")
            await page.evaluate("document.querySelector('#tb [data-col=kind]').click()"); await _until(page, "TB.sort === 'kind' && TB.ready && !TB.loading")
            await page.evaluate("document.querySelector('#tb [data-col=made]').click()"); await _until(page, "TB.sort === 'made' && TB.ready && !TB.loading")
            opened = await page.evaluate("document.querySelector('#tb .tb-row').dataset.story")
            await browser.close()
            return {"errors": errors, "specs": specs, "first": first, "opened": opened}

    for width in (1440, 390):
        got = _run(go(width))
        assert not got["errors"], got["errors"]
        f = got["first"]
        assert f["n"] == 120 and f["title"].startswith("Title") and f["who"] == "Ada" and f["kind"] == "Thread" and f["pj"] is True, got
        assert f["sortHigh"] and f["small"] == 0 and f["chips"][0].startswith("Work") and f["chips"][1].startswith("Changes") and not f["you"], got
        s = got["specs"]
        assert s[0]["sort"] == "made" and s[0]["direction"] == "desc" and s[0]["context"] is True and s[0]["exclude_types"] == ["Type", "File"] and "types" not in s[0], s[0]
        assert s[1]["cursor"]["before_created_at"] and s[1]["cursor"]["before_id"], s[1]
        assert sorted(s[2]["types"]) == ["Decision", "Thread"] and "cursor" not in s[2], s[2]
        assert s[3]["sort"] == "kind" and s[3]["direction"] == "asc" and s[4]["sort"] == "made", s
        assert str(got["opened"]).startswith("id"), got      # the line carries what story.js opens


def test_a_project_page_switches_between_its_conversation_and_a_table_of_its_things(chromium_available: bool) -> None:  # noqa: F811
    async def go(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, calls)
            specs: list[Any] = []

            async def spec(route: Any) -> None:
                specs.append(json.loads(route.request.post_data)["spec"]["scope"])
                rows = [{"id": f"p{i}", "type": "Decision", "canonical": f"decision:{i}", "title": f"Decided {i}", "who": "seat:s1", "who_name": "ada", "project": "alpha", "created_at": "2026-12-26T10:00:00Z", "status": "active"} for i in range(30)]
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": rows}))

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("localStorage.setItem('osiris.project.view.alpha', 'table'); switchSurface('conversations'); talkOpenProject('alpha', false)")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length === 30")
            table = await page.evaluate("""(() => ({ you: (document.getElementById('tb-you') || {}).textContent, noProjectColumn: !document.querySelector('#tb .tb-pj'), views: [...document.querySelectorAll('#gm-bar .tb-switch button')].map(b => b.getAttribute('aria-pressed')), box: !!document.getElementById('ov-answer'), pp: !!document.getElementById('pp') }))()""")
            await page.evaluate("document.querySelector('#gm-bar .tb-switch [data-v=chat]').click()")
            await _until(page, "!document.getElementById('tb')")
            chat = await page.evaluate("localStorage.getItem('osiris.project.view.alpha')")
            await browser.close()
            return {"errors": errors, "specs": specs, "chat": chat, "table": table}

    for width in (1440, 390):
        got = _run(go(width))
        assert not got["errors"], got["errors"]
        assert got["chat"] == "chat" and not got["table"]["you"] and got["table"]["noProjectColumn"], got
        assert got["table"]["views"] == ["false", "true", "false"] and got["table"]["box"] and not got["table"]["pp"], got
        assert got["specs"][0]["project"] == ["alpha"] and got["specs"][0]["context"] is True, got["specs"]


def test_the_maps_bar_shows_no_total_and_no_numbers_until_the_counts_are_read(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            import asyncio
            gate = asyncio.Event()

            async def slow_kinds(route: Any) -> None:
                await gate.wait()
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"total": 43, "systems": [], "groups": [{"key": "work", "name": "Work", "count": 43, "kinds": [{"type": "Decision", "name": "Decisions", "count": 43}]}]}))

            async def rows(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [{"id": f"x{i}", "type": "Decision", "canonical": f"decision:{i}", "status": "active", "created_at": "2026-12-26T10:00:00Z", "props": {}} for i in range(5)]}))

            await page.route("**/objects/kinds*", slow_kinds)
            await page.route("**/compositions/run-spec", rows)
            await page.evaluate("MP.dots = true, switchSurface('browse')"); await _until(page, "ACTIVE_SURFACE === 'browse' && SET.length === 5 && !OBJECTS_REFETCHING")
            waiting = await page.evaluate("({ total: document.querySelector('.taxonomy-total').textContent.replace(/\\s+/g, ' ').trim(), groups: [...document.querySelectorAll('#entity-type-pills .tax-group')].map(b => [b.textContent.trim(), b.disabled]), all: document.querySelector('#entity-type-pills .tax-tab .tax-count').textContent })")
            gate.set()
            await _until(page, "KINDS_DATA && document.querySelector('.taxonomy-total').textContent.includes('43')")
            await browser.close()
            return {"errors": errors, "waiting": waiting}

    got = _run(go())
    assert not got["errors"], got["errors"]
    w = got["waiting"]
    assert "5" not in w["total"] and w["all"] == "\u2026" and w["total"].startswith("\u2026"), got
    assert [g[0] for g in w["groups"]] == ["Work", "Changes", "Messages", "Agents and people", "Knowledge", "Suggestions"] and all(g[1] for g in w["groups"]), got


def test_a_resting_projects_table_says_when_it_was_last_worked_on_and_commits_are_shown_by_their_own_date(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)

            async def spec(route: Any) -> None:
                rows = [{"id": "c1", "type": "Commit", "canonical": "commit:aaa", "title": "Old work", "who": "seat:s1", "who_name": "ada", "project": "alpha", "created_at": "2026-12-27T08:00:00Z", "made_at": "2026-11-18T10:00:00Z", "status": "active"},
                        {"id": "c2", "type": "Commit", "canonical": "commit:bbb", "title": "Older work", "who": "seat:s1", "who_name": "ada", "project": "alpha", "created_at": "2026-12-27T08:00:00Z", "made_at": "2026-11-10T10:00:00Z", "status": "active"}]
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": rows}))

            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("localStorage.setItem('osiris.project.view.alpha', 'table'); switchSurface('conversations'); talkOpenProject('alpha', false)")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length === 2")
            top = await page.evaluate("document.getElementById('tb').getBoundingClientRect().top - document.getElementById('talk-body').getBoundingClientRect().top")
            got = await page.evaluate("({ rest: (document.querySelector('.tb-rest') || {}).textContent, titles: [...document.querySelectorAll('#tb .tb-t')].map(e => e.textContent), when: document.querySelector('#tb .tb-when').textContent })")
            await browser.close()
            return {"errors": errors, "got": got, "top": top}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["top"] < 120, got      # a table with two lines stands at the top, not at the foot
    assert got["got"]["rest"] == "Last worked on November 18" and got["got"]["titles"] == ["Old work", "Older work"], got
    assert got["got"]["when"].endswith(" d"), got      # by its own date, not "3 min"


def test_the_table_says_how_many_are_new_since_the_last_look_marks_them_and_finds_by_words(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from datetime import UTC, datetime, timedelta

        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        looked = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        fresh = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            specs: list[Any] = []

            async def new_route(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body='{"n": 23}')

            async def spec(route: Any) -> None:
                specs.append(json.loads(route.request.post_data)["spec"]["scope"])
                rows = [{"id": "n1", "type": "Decision", "canonical": "decision:1", "title": "Fresh one", "created_at": fresh, "status": "active"},
                        {"id": "n2", "type": "Decision", "canonical": "decision:2", "title": "Old one", "created_at": "2026-12-01T10:00:00Z", "status": "active"}]
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": rows}))

            await page.route("**/objects/new*", new_route)
            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("switchSurface('conversations')")
            await page.evaluate(f"localStorage.setItem('osiris.table.looked.*', '{looked}'); localStorage.setItem('osiris.global.view', 'table'); TB.kept = {{}}; TB.key = ''; TB.rows = []; TB.ready = false; TB.loading = false; TB.newN = null; TB.sinceFor = null; mapGlobal().then(() => gmPick(false))")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length === 2 && !!document.querySelector('.tb-newline')")
            line = await page.evaluate("document.querySelector('.tb-newline').textContent")
            dots = await page.evaluate("[...document.querySelectorAll('#tb .tb-row')].map(r => !!r.querySelector('.tb-dot'))")
            await page.evaluate("document.querySelector('.tb-newline button').click()"); await _until(page, "TB.newOnly && TB.ready && !TB.loading")
            await page.fill("#tb-q", "fresh"); await _until(page, "TB.q === 'fresh' && TB.ready && !TB.loading")
            await page.evaluate("window.dispatchEvent(new Event('pagehide'))")
            stored = await page.evaluate("localStorage.getItem('osiris.table.looked.*')")
            await browser.close()
            return {"errors": errors, "line": line, "dots": dots, "specs": specs, "stored": stored, "looked": looked}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["line"].startswith("23 new since you last looked, 2 hours ago") and got["dots"] == [True, False], got
    assert "since" not in got["specs"][0] and got["specs"][1]["since"] == got["looked"], got["specs"]
    assert got["specs"][-1]["q"] == "fresh" and got["stored"] > got["looked"], got


def test_the_messages_tab_and_the_bottom_bar_say_the_same_unread_number(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            got = await page.evaluate("(() => { CONVOS.on = true; CHIN.data = { unread: 67 }; return [sideConvos(), sideUnread({ scope: { kind: 'global' } }), CONVO_PARTS.filter(p => p[0] === 'you')[0][1]]; })()")
            await browser.close()
            return {"errors": errors, "got": got}

    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["got"] == [True, 67, "asking you"], got


def test_on_an_agents_page_the_list_has_no_heading_with_its_name_and_the_commands_chip_opens_running(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, calls)
            got = await page.evaluate("""(() => {
              const rows = [{ key: 'a', kind: 'row', who: 'Ada', raw: { who: 'Ada' } }, { key: 'b', kind: 'row', who: 'Ada', raw: { who: 'Ada' } }];
              const one = sideGroup('working', rows, true), many = sideGroup('working', rows, false);
              return { one: one.map(r => r.kind), many: many.map(r => r.kind), words: [sideNWords('work', 1), sideNWords('work', 3), sideNWords('mail', 7), sideNWords('running', 2)], tab: sideTabOf('helpers') };
            })()""")
            await browser.close()
            return {"errors": errors, "got": got}

    got = _run(go())
    assert not got["errors"], got["errors"]
    g = got["got"]
    assert "group" not in g["one"] and "group" in g["many"], g
    assert g["words"] == ["1 for you", "3 for you", "7 unread", "2 running"] and g["tab"] == "running", g


def test_an_agents_row_says_when_it_last_did_something_never_now(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1440, [])
            got = await page.evaluate("""(() => { const at = new Date(Date.now() - 5000).toISOString(), row = t => ({ id: 'x', type: t, title: 'T', last_work: at, created_at: at });
              return { agent: tbRowHtml(row('Agent')), message: tbRowHtml(row('Message')) }; })()""")
            await browser.close()
            return got
    got = _run(go())
    assert ">1 min<" in got["agent"] and ">now<" not in got["agent"] and ">now<" in got["message"]


def test_a_browser_with_nothing_stored_opens_global_and_status_leaves_the_numbers_to_the_bar(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])
            await page.evaluate("sessionStorage.clear(); localStorage.clear(); switchSurface('conversations')")
            await _until(page, "TALK.project === '*'")      # nothing kept, no address: Global, not somebody's conversation
            await page.evaluate("window.CHIN = window.CHIN || {}; CHIN.data = Object.assign(CHIN.data || {}, { working: 8, idle: 4 })")
            line = await page.evaluate("(() => { const d = document.createElement('div'); d.innerHTML = sideStatusHtml({ scope: { kind: 'global' } }); return d.textContent; })()")
            proj = await page.evaluate("(() => { const d = document.createElement('div'); d.innerHTML = sideStatusHtml({ scope: { kind: 'project', id: 'demo' } }); return d.textContent; })()")
            await page.evaluate("CHIN.data.working = 0; CHIN.data.idle = 0")
            empty = await page.evaluate("(() => { const d = document.createElement('div'); d.innerHTML = sideStatusHtml({ scope: { kind: 'global' } }); return d.textContent; })()")
            await browser.close()
            return {"line": line, "proj": proj, "empty": empty, "errors": errors}
    got = _run(go())
    assert got["line"] == ""                    # the numbers are the foot bar's own: they stand once, there
    assert got["proj"].startswith("Status") and not got["errors"]
    assert got["empty"] == "StatusNobody is running here."          # an install nobody has used says that, not "0 agents work, 0 rest"


def test_the_status_of_a_project_leaves_what_waits_for_you_to_the_work_tabs_own_count(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [])

            def ask(i: str, who: str, text: str) -> dict[str, Any]:
                return {"source": "request", "id": i, "title": text, "text": text, "project": "alpha", "who": who, "since": _ISO, "headline": None, "automatic": False,
                        "label": "To decide", "acts": [], "via": "/home/answer", "session": None, "command": None, "decide": {"ok": True}}

            async def needs(route: Any) -> None:
                body = {"items": [ask("11", "Ada", "Is the lamp in the yard bright enough?"), ask("12", "Bo", "Can I delete the old logs?")], "count": 2, "needs_you": 2,
                        "made_of": {}, "older_requests": 0, "flags": {}, "put_off": [], "put_off_count": 0}
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            await page.route("**/needs", needs)
            await page.reload()
            await _until(page, "!!document.querySelector('#nav-items .lens-item') && !!HOME_DATA")
            await page.evaluate("talkOpenProject('alpha', false)")
            await _until(page, "(document.querySelector('[data-side-tab=work] .sd-n') || {}).textContent === '2'")
            status = await page.evaluate("(document.querySelector('.sd-status') || {}).textContent || ''")
            tab = await page.evaluate("(document.querySelector('[data-side-tab=work] .sd-n') || {}).textContent")
            await browser.close()
            return {"status": status, "tab": tab, "errors": errors}
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["status"] == "" and got["tab"] == "2", got      # the number stands once: on the tab, not again in a sentence


def test_the_tables_title_gets_what_the_other_columns_leave_the_same_in_the_head_and_the_rows(chromium_available: bool) -> None:  # noqa: F811
    async def go(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            kinds = {"total": 9, "systems": [], "groups": [{"key": "work", "name": "Work", "count": 9, "kinds": [{"type": "Thread", "name": "Threads", "count": 9}]}]}

            async def kinds_route(route: Any) -> None:
                await route.fulfill(status=200, content_type="application/json", body=json.dumps(kinds))

            async def spec(route: Any) -> None:
                rows = [{"id": f"id{i}", "type": "Thread", "canonical": f"thread:{i}", "title": "A long plain title that a person reads to the end " * 2, "who_name": "ada", "project": "demo", "created_at": "2026-12-20T10:00:00Z"} for i in range(30)]
                await route.fulfill(status=200, content_type="application/json", body=json.dumps({"items": rows}))

            await page.route("**/objects/kinds*", kinds_route)
            await page.route("**/compositions/run-spec", spec)
            await page.evaluate("switchSurface('conversations')")
            await page.evaluate("localStorage.setItem('osiris.global.view', 'table'); TB.kept = {}; TB.key = ''; TB.rows = []; TB.ready = false; mapGlobal().then(() => gmPick(false))")
            await _until(page, "document.querySelectorAll('#tb .tb-row').length >= 10 && TB.ready")
            got = await page.evaluate("""(() => { const row = document.querySelector('#tb .tb-row'), head = document.querySelector('#tb .tb-head'), list = document.getElementById('tb-list');
              const t = row.querySelector('.tb-t'), c = document.createElement('canvas').getContext('2d'), cs = getComputedStyle(t); c.font = cs.fontSize + ' ' + cs.fontFamily;
              const abc = 'abcdefghijklmnopqrstuvwxyz ', per = c.measureText(abc).width / abc.length;
              const cols = e => [...e.children].filter(x => x.offsetWidth).map(x => Math.round(x.getBoundingClientRect().width));
              return { letters: Math.floor(t.getBoundingClientRect().width / per), head: cols(head), row: cols(row), over: list.scrollWidth > list.clientWidth + 1,
                small: Math.min(...[...document.querySelectorAll('#tb *')].filter(e => !e.children.length && e.textContent.trim() && e.offsetWidth).map(e => parseFloat(getComputedStyle(e).fontSize))) }; })()""")
            await browser.close()
            return {"errors": errors, **got}
    for width in (1440, 1280, 1024):
        got = _run(go(width))
        assert not got["errors"] and got["head"] == got["row"] and not got["over"] and got["small"] >= 11, (width, got)
        if width == 1440:
            assert got["letters"] >= 45 and len(got["row"]) == 4, got   # at 1440 with the panel open: the project stays beside the title, which keeps 45 letters or more
