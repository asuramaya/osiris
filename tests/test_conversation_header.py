# ruff: noqa: E501
"""The conversation's header is one quiet line; model, mode, helpers and memory stand at the foot of the message box. Nothing is said twice."""
from __future__ import annotations

from typing import Any

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

SHOW = """([sc]) => {
  const a = {id: 'job1', name: 'Thoth', project: 'osiris', state: sc.state, open: true, line: sc.line, can: ['send'], object: 'x'};
  const line = {model: 'claude-opus-5-6', context: sc.ctx, generation: {number: 3}};
  HARN.by.job1 = sc.mode ? {mode: {now: 'plan', name: sc.mode, can_change: true, choices: []}} : {};
  TALK.about = a; TALK.project = null; TALK.job = 'job1'; TALK.sub = null;
  const kids = []; for (let i = 0; i < sc.kids; i++) kids.push({id: 'h' + i, name: 'helper', kind: 'helper', running: true, waiting: !!sc.wait && i === 0});
  CREW.live = {sessions: {job1: {children: kids, status: line}}};
  document.getElementById('talk-head').innerHTML = talkHeadHtml(a, line, Date.now(), CREW);
  const f = document.getElementById('talk-tools'), box = document.getElementById('talk-box'), bar = document.getElementById('talk-ctx');
  f.innerHTML = talkToolsHtml(a, line, CREW); bar.hidden = false;
  const h = document.getElementById('talk-head');
  if (!h.offsetParent && typeof talkPicking === 'function') talkPicking(false);   // a phone opens on the list: show the conversation
  const q = (s) => f.querySelector(s), y = (e) => Math.round(e.getBoundingClientRect().top);
  return {height: h.getBoundingClientRect().height, text: h.innerText + ' | ' + f.innerText, head: h.innerText, order: [y(box), y(f), y(bar)], foot: f.getBoundingClientRect().height, wide: f.scrollWidth <= f.clientWidth, caps: q('.hd-caps') ? q('.hd-caps').innerText : '',
          parts: {mode: !!q('.hd-mode'), helpers: !!q('.hd-helpers'), mem: !!q('.hd-mem'), model: !!q('.hd-model')},
          wait: !!q('.hd-badge.wait'), badge: (q('.hd-badge') || {}).textContent || null,
          names: [...h.querySelectorAll('.hd-icon')].map(e => [e.getAttribute('aria-label'), e.getAttribute('title')]),
          segs: [...f.querySelectorAll('.hd-seg')].filter(e => e.offsetParent).map(e => [e.tagName, Math.round(e.getBoundingClientRect().height)]),
          first: q('.hd-caps').lastElementChild.className};
}"""

CASES = {
    "idle": {"state": "idle", "line": "Finished the report", "ctx": 48, "mode": None, "kids": 0},
    "quiet": {"state": "working", "line": "", "ctx": 48, "mode": None, "kids": 0},
    "busy": {"state": "working", "line": "Running the tests for the export command, step 14 of 16 in the plan, long enough to be cut",
             "ctx": 92, "mode": "Plan", "kids": 4},
    "waits": {"state": "working", "line": "Waiting for an answer", "ctx": 67, "mode": "Asks first", "kids": 2, "wait": True},
}


def _look(width: int) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [])
            await page.click("text=Agents")
            await page.wait_for_timeout(500)
            out: dict[str, Any] = {"errors": errors}
            for name, sc in CASES.items():
                out[name] = await page.evaluate(SHOW, [sc])
            await browser.close()
            return out
    return _run(go())


def test_the_header_keeps_its_height_whatever_comes_and_goes(chromium_available: bool) -> None:  # noqa: F811
    for width in (1280, 390):
        got = _look(width)
        assert not got["errors"], got["errors"]
        heights = {round(got[k]["height"]) for k in CASES}
        assert len(heights) == 1, (width, {k: got[k]["height"] for k in CASES})   # a second line or helpers: same height
        assert heights.pop() <= 54                                                # one line
        assert len({round(got[k]["foot"]) for k in CASES}) == 1 and all(got[k]["wide"] for k in CASES)
        for k in CASES:
            top, foot, bar = got[k]["order"]
            assert top < foot < bar                                                   # the box, its foot, the bar as its bottom edge


def test_a_part_with_no_data_is_left_out_and_amber_means_a_helper_waits(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1280)
    assert got["idle"]["parts"] == {"mode": False, "helpers": False, "mem": True, "model": True}
    assert got["busy"]["parts"] == {"mode": True, "helpers": True, "mem": True, "model": True}
    assert got["busy"]["badge"] == "4" and got["busy"]["wait"] is False       # neutral: nothing waits
    assert got["waits"]["wait"] is True and got["waits"]["badge"] == "2"     # amber only when one does
    assert "hd-mem" in got["busy"]["first"]                                  # the memory is last, at the right


def test_details_and_more_are_icons_with_names_and_nothing_is_shown_twice(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1280)
    assert sorted(n[0] for n in got["idle"]["names"]) == ["Details", "More"]
    assert all(n[0] == n[1] for n in got["idle"]["names"])                   # name on hover = name for a screen reader
    text = got["busy"]["text"]
    assert text.count("Opus 5.6") == 1 and text.count("92%") == 1
    assert "Opus" not in got["busy"]["head"] and "%" not in got["busy"]["head"]
    assert "Running the tests" not in text                                   # what it does stands in the conversation


def test_a_change_at_the_foot_of_the_box_leaves_what_is_being_typed_alone(chromium_available: bool) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1280, [])
            await page.click("text=Agents")
            await page.wait_for_timeout(500)
            await page.evaluate(SHOW, [CASES["busy"]])
            got: dict[str, Any] = await page.evaluate("""() => {
              CREW.who = null; talkPaintBox(); const t = document.getElementById('talk-text'); t.focus(); t.value = 'half a sent'; t.setSelectionRange(4, 4);
              CREW.live.sessions.job1.status = {model: 'claude-opus-5-6', context: 55}; talkPaintFrame();
              const n = document.getElementById('talk-text');
              return {same: n === t && document.activeElement === t, value: n.value, at: n.selectionStart, foot: document.getElementById('talk-tools').innerText};
            }""")
            await browser.close()
            return got
    got = _run(go())
    assert got["same"] and got["value"] == "half a sent" and got["at"] == 4 and "55%" in got["foot"]


def test_on_a_phone_every_part_of_the_foot_is_a_thumb_high_and_none_is_hidden(
        chromium_available: bool) -> None:  # noqa: F811
    got = _look(390)
    assert all(h >= 40 for _, h in got["busy"]["segs"]), got["busy"]["segs"]
    for word in ("Opus 5.6", "Plan", "Helpers", "92%"):
        assert word in got["busy"]["caps"]


def test_the_words_drawn_beside_a_picture_lie_where_the_box_has_its_own(chromium_available: bool) -> None:  # noqa: F811
    """The caret belongs to the box, the letters to a layer behind it: every line must break at the same word."""
    async def go(width: int) -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, width, [])
            await page.click("text=Agents")
            await page.wait_for_timeout(500)
            await page.evaluate(SHOW, [CASES["idle"]])
            got: dict[str, Any] = await page.evaluate("""() => {
              talkPaintBox(); const t = document.getElementById('talk-text');
              pasteAdd([new File([new Uint8Array(9)], 'a.png', {type: 'image/png'})], 'job1');
              t.value += 'the same words go on for long enough to break over some lines, '.repeat(9); t.dispatchEvent(new Event('input', {bubbles: true}));
              const m = t.parentNode.querySelector('.talk-mirror'), a = getComputedStyle(t), b = getComputedStyle(m), out = {};
              for (const k of ['fontFamily', 'fontSize', 'fontWeight', 'letterSpacing', 'wordSpacing', 'lineHeight', 'textIndent', 'textTransform', 'whiteSpace', 'overflowWrap', 'wordBreak', 'tabSize', 'paddingLeft', 'paddingRight', 'width'])
                if (a[k] !== b[k]) out[k] = [a[k], b[k]];
              return {on: t.parentNode.classList.contains('has-marks'), differ: out, heights: [t.scrollHeight, m.scrollHeight]};
            }""")
            await browser.close()
            return got
    for width in (1280, 390):
        got = _run(go(width))
        assert got["on"] and got["differ"] == {} and got["heights"][0] == got["heights"][1] > 60, (width, got)
