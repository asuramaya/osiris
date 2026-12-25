# ruff: noqa: E501
"""The conversation's header: one band of a fixed height, one group of real buttons, parts with no data left out."""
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
  const h = document.getElementById('talk-head');
  if (!h.offsetParent && typeof talkPicking === 'function') talkPicking(false);   // a phone opens on the list: show the conversation
  const q = (s) => h.querySelector(s);
  return {height: h.getBoundingClientRect().height, text: h.innerText, caps: q('.hd-caps') ? q('.hd-caps').innerText : '',
          parts: {mode: !!q('.hd-mode'), helpers: !!q('.hd-helpers'), mem: !!q('.hd-mem'), model: !!q('.hd-model')},
          wait: !!q('.hd-badge.wait'), badge: (q('.hd-badge') || {}).textContent || null,
          names: [...h.querySelectorAll('.hd-icon')].map(e => [e.getAttribute('aria-label'), e.getAttribute('title')]),
          segs: [...h.querySelectorAll('.hd-seg')].filter(e => e.offsetParent).map(e => [e.tagName, Math.round(e.getBoundingClientRect().height)]),
          words: h.querySelector('.hd-l2') ? h.querySelector('.hd-l2').textContent : null};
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
        assert heights.pop() <= 64                                                # two text lines, no more


def test_a_part_with_no_data_is_left_out_and_amber_means_a_helper_waits(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1280)
    assert got["idle"]["parts"] == {"mode": False, "helpers": False, "mem": True, "model": True}
    assert got["busy"]["parts"] == {"mode": True, "helpers": True, "mem": True, "model": True}
    assert got["busy"]["badge"] == "4" and got["busy"]["wait"] is False       # neutral: nothing waits
    assert got["waits"]["wait"] is True and got["waits"]["badge"] == "2"     # amber only when one does
    assert got["quiet"]["words"] == "Working"                                # no line: the state in words


def test_details_and_more_are_icons_with_names_and_nothing_is_shown_twice(chromium_available: bool) -> None:  # noqa: F811
    got = _look(1280)
    assert sorted(n[0] for n in got["idle"]["names"]) == ["Details", "More"]
    assert all(n[0] == n[1] for n in got["idle"]["names"])                   # name on hover = name for a screen reader
    text = got["busy"]["text"]
    assert text.count("Opus 5.6") == 1 and text.count("92%") == 1
    assert ", " not in text.split("Opus 5.6")[1].split("Plan")[0]            # no loose comma after the model


def test_on_a_phone_every_part_is_a_thumb_wide_button_and_model_and_mode_move_to_more(
        chromium_available: bool) -> None:  # noqa: F811
    got = _look(390)
    assert all(h >= 40 for _, h in got["busy"]["segs"]), got["busy"]["segs"]
    assert "Opus" not in got["busy"]["caps"] and "Plan" not in got["busy"]["caps"]   # they are in More here
    assert "92%" in got["busy"]["caps"]
