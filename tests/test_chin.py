"""The status bar along the bottom of every page: what it says, how it fits its width, that a
problem is never moved or hidden, that an unreadable part is said and never read as zero, and what
the sheet offers. The page's own code runs in node; a real browser covers the layout."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")


def iso(offset: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset))


GOOD: dict[str, Any] = {
    "working": 6, "idle": 5, "needs_you": 5, "unread": 3,
    "plan": {"five_hour": 52, "seven_day": 56, "five_hour_resets": iso(7200),
             "seven_day_resets": iso(4 * 86400)},
    "backup": {"last_ok": iso(-7200), "late": False, "detail": ""}, "problems": [],
    "unreadable": []}


def js(expression: str, **given: Any) -> Any:
    assert _NODE is not None
    args = "".join(f"const {k}={json.dumps(v)};" for k, v in given.items())
    script = ("global.HOME_DATA=null;"
              f"const c=require({json.dumps(str(_STATIC / 'chin.js'))});{args}"
              "const meas=t=>t.length*6.5;"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def model(data: dict[str, Any], avail: float, prefs: Any = None, touch: int = 0) -> dict[str, Any]:
    out = js("(()=>{const m=c.chinModel(data,prefs,avail,meas,Date.now(),touch);"
             "return {mode:m.mode,shown:m.shown,more:m.more,stack:m.stack,"
             "problems:m.problems,forms:m.forms}})()", data=data, prefs=prefs, avail=avail,
             touch=touch)
    return dict(out)


def test_the_words_for_each_item() -> None:
    forms = model(GOOD, 2000)["forms"]
    assert forms["agents"]["words"] == "6 working, 5 idle" and forms["agents"]["icons"] == "6"
    assert forms["needs"]["words"] == "5 for you" and forms["unread"]["words"] == "3 unread"
    assert forms["plan"]["words"] == "Plan 5h 52%, 7d 56%" and forms["plan"]["short"] == "Plan 56%"
    assert forms["backup"]["words"] == "Backup 2 hours ago" and forms["backup"]["icons"] == "2h"
    assert "5 things are for you." == forms["needs"]["say"]
    one = model({**GOOD, "needs_you": 1, "working": 1, "unread": 1}, 2000)["forms"]
    assert one["needs"]["words"] == "1 for you" and one["unread"]["say"] == "1 message is unread."
    none = model({**GOOD, "needs_you": 0}, 2000)["forms"]["needs"]
    assert none["words"] == "Nothing for you" and none["icons"] == "0"


def test_words_shrink_first_then_the_least_important_items_go_to_the_sheet() -> None:
    modes = {w: model(GOOD, w) for w in (1300, 700, 400, 260, 160)}
    assert modes[1300]["mode"] == "words" and modes[1300]["more"] == []
    assert modes[700]["mode"] in ("short", "icons") and modes[700]["more"] == []
    assert modes[260]["mode"] == "icons" and modes[260]["more"]
    # the least important leave first: the gear and the backup before what needs you
    assert modes[260]["more"][-1] == "settings"
    assert "needs" in modes[160]["shown"] or modes[160]["shown"] == []
    for m in modes.values():
        assert sorted(m["shown"] + m["more"]) == sorted(
            ["agents", "needs", "unread", "plan", "backup", "settings"])


def test_a_touch_screen_keeps_thumb_sized_items_so_fewer_fit() -> None:
    plain = model(GOOD, 360)
    touch = model(GOOD, 360, touch=60)
    assert plain["more"] == [] and len(touch["shown"]) < len(plain["shown"])
    assert "needs" in touch["shown"] and touch["more"][-1] == "settings"


def test_a_problem_is_never_moved_or_hidden_even_for_an_item_that_is_switched_off() -> None:
    bad = {**GOOD, "plan": {"five_hour": 96, "seven_day": 61, "five_hour_resets": iso(3000),
                            "seven_day_resets": None},
           "backup": {"last_ok": iso(-3 * 86400), "late": True,
                      "detail": "The last good backup was 3 days ago."},
           "problems": [{"key": "service:osiris-worker",
                         "words": "The background worker is not running."}]}
    off = {"order": ["agents", "needs", "unread", "plan", "backup", "settings"],
           "off": ["plan", "backup"], "size": "icons"}
    for width in (1300, 390, 120):
        m = model(bad, width, off)
        words = [p["words"] for p in m["problems"]]
        assert "The background worker is not running." in words
        assert "The last good backup was 3 days ago." in words
        assert any(w.startswith("The Claude plan is 96% used for the last 5 hours.")
                   for w in words)
        assert "plan" not in m["shown"] and "backup" not in m["shown"]   # switched off, yet said
    assert model(bad, 390, off)["stack"] is True


def test_a_plan_below_the_line_and_a_fresh_backup_are_not_problems() -> None:
    assert model(GOOD, 800)["problems"] == []
    edge = {**GOOD, "plan": {"five_hour": 89, "seven_day": 89}}
    assert model(edge, 800)["problems"] == []
    assert model({**GOOD, "plan": {"five_hour": 90, "seven_day": 10}}, 800)["problems"]


def test_a_part_that_could_not_be_read_says_so_and_is_never_a_zero() -> None:
    data = {**GOOD, "unreadable": ["unread", "backup", "plan"]}
    del data["unread"], data["backup"], data["plan"]
    forms = model(data, 2000)["forms"]
    assert forms["unread"]["words"] == "Unread: could not be read"
    assert forms["backup"]["words"] == "Backup: could not be read"
    assert forms["plan"]["icons"] == "?" and "0%" not in forms["plan"]["words"]
    assert forms["agents"]["words"] == "6 working, 5 idle"           # the rest is not emptied
    # nothing at all: every item says it, and there is still a bar to open
    empty = model({"unreadable": ["working", "idle", "needs_you", "unread", "plan", "backup"]},
                  2000)["forms"]
    assert all("could not be read" in empty[k]["words"] for k in
               ("agents", "needs", "unread", "plan", "backup"))


def test_the_saved_choices_are_made_safe_before_use() -> None:
    p = js("c.chinPrefs(x)", x={"order": ["plan", "bogus", "plan", "needs"], "off": ["needs", "x"],
                               "size": "huge"})
    assert p == {"order": ["plan", "needs", "agents", "unread", "backup", "settings"],
                 "off": ["needs"], "size": "auto"}
    assert js("c.chinPrefs(x)", x=None)["order"][0] == "agents"
    assert js("c.chinPrefs(x)", x="oops")["size"] == "auto"


def test_the_order_and_the_off_switch_decide_what_is_shown() -> None:
    prefs = {"order": ["unread", "needs", "agents", "plan", "backup", "settings"],
             "off": ["settings"], "size": "words"}
    m = model(GOOD, 2000, prefs)
    assert m["shown"] == ["unread", "needs", "agents", "plan", "backup"] and m["mode"] == "words"
    assert model(GOOD, 60, {**prefs, "size": "words"})["mode"] == "words"   # a chosen size holds


def test_every_button_has_a_full_label_and_no_item_relies_on_colour() -> None:
    html = js("c.chinBarHtml(c.chinModel(data,null,1500,meas,Date.now(),0))", data=GOOD)
    assert html.count("<button") == 7                      # six items and More
    assert html.count("aria-label=") == 7
    assert 'aria-label="6 agents are working and 5 are idle. Open Agents."' in html
    assert 'aria-label="5 things are for you. Open what is for you."' in html
    assert 'aria-label="3 messages are unread. Open Mail."' in html
    assert 'aria-label="The last good backup was 2 hours ago. Open Backups."' in html
    assert 'aria-label="Settings. Open Settings."' in html
    assert html.count('aria-hidden="true"') >= 7           # the pictures are never the only word
    bad = js("c.chinBarHtml(c.chinModel(d,null,1500,meas,Date.now(),0))",
             d={**GOOD, "problems": [{"key": "a", "words": "A service is not running."}]})
    assert "\u26A0" in bad and "Problem: A service is not running." in bad
    assert bad.index("chin-problem") < bad.index("chin-agents")     # problems come first


def test_words_from_the_server_are_shown_as_text_never_run() -> None:
    nasty = "<img src=x onerror=alert(1)> & \"quoted\""
    evil = {**GOOD, "problems": [{"key": "x", "words": nasty}]}
    html = js("c.chinBarHtml(c.chinModel(d,null,1500,meas,Date.now(),0))", d=evil)
    sheet = js("c.chinSheetHtml(c.chinModel(d,null,1500,meas,Date.now(),0),Date.now(),false,'')",
               d=evil)
    for h in (html, sheet):
        assert "<img" not in h
        assert "onerror=alert" not in h.replace("&lt;img src=x onerror=alert(1)&gt;", "")
    assert "&lt;img src=x onerror=alert(1)&gt; &amp; &quot;quoted&quot;" in html


def test_the_sheet_says_everything_in_full_words_with_the_reset_times() -> None:
    sheet = js("c.chinSheetHtml(c.chinModel(d,null,300,meas,Date.now(),0),Date.now(),false,'')",
               d=GOOD)
    assert '<span class="pct amber">52%</span>' in sheet      # coloured by the one scale
    sheet = re.sub(r"</?span[^>]*>", "", sheet)
    for words in ("6 agents are working and 5 are idle.", "5 things are for you.",
                  "3 messages are unread.", "The last good backup was 2 hours ago.",
                  "5 hours: 52% used, resets", "7 days: 56% used, resets", "(in 2 hours)"):
        assert words in sheet, words
    assert "Open Agents" in sheet and "Open what is for you" in sheet and "Open Mail" in sheet
    assert "Open Backups" in sheet and "Open Settings" in sheet
    stand_in = js("c.chinSheetHtml(c.chinModel(d,null,300,meas,Date.now(),0),Date.now(),true,'')",
                  d={**GOOD, "plan": {"five_hour": 52, "seven_day": 56}})
    assert "reset time not known" in stand_in and "not checked yet" in stand_in


def test_the_sheet_lets_the_keyboard_choose_items_order_and_size() -> None:
    sheet = js("c.chinSheetHtml(c.chinModel(data,null,300,meas,Date.now(),0),Date.now(),false,'')",
               data=GOOD)
    assert sheet.count("data-chin-on=") == 6 and sheet.count("type=\"checkbox\"") == 6
    assert sheet.count("data-chin-move=") == 12            # an Up and a Down for each
    assert 'aria-label="Move What is for you up"' in sheet
    assert ('data-chin-move="agents:up" aria-label="Move Agents working and idle up" disabled'
            in sheet)
    assert 'data-chin-move="settings:down" aria-label="Move Settings down" disabled' in sheet
    assert sheet.count('name="chin-size"') == 3
    assert "Automatic" in sheet and "Icons" in sheet and "Words" in sheet
    assert "A problem always shows, whatever is chosen." in sheet
    broken = js("c.chinSheetHtml(c.chinModel(data,null,300,meas,Date.now(),0),Date.now(),false,s)",
                data=GOOD, s="The choice could not be saved.")
    assert 'role="alert"' in broken


def test_ages_and_times_are_said_in_words() -> None:
    now = int(time.time() * 1000)
    assert js("c.chinAge(i,n)", i=iso(-30), n=now) == "just now"
    assert js("c.chinAge(i,n)", i=iso(-600), n=now) == "10 min ago"
    assert js("c.chinAge(i,n)", i=iso(-3 * 3600), n=now) == "3 hours ago"
    assert js("c.chinAge(i,n)", i=iso(-4 * 86400), n=now) == "4 days ago"
    assert js("c.chinAge(i,n)", i="not a time", n=now) == ""
    assert js("c.chinIn(i,n)", i=iso(1800), n=now) == "in 30 min"
    assert js("c.chinIn(i,n)", i=iso(-5), n=now) == "now"


def test_a_late_copy_off_this_computer_is_a_problem_and_is_said_in_the_sheet() -> None:
    data = {**GOOD, "offload": {"last_ok": iso(-5 * 86400), "late": True,
                                "detail": "The last copy off this computer was 5 days ago."}}
    m = model(data, 1500)
    assert "The last copy off this computer was 5 days ago." in [p["words"] for p in m["problems"]]
    sheet = js("c.chinSheetHtml(c.chinModel(d,null,1500,meas,Date.now(),0),Date.now(),false,'')",
               d={**GOOD, "offload": {"last_ok": iso(-3 * 3600), "late": False}})
    assert "The last copy off this computer was 3 hours ago." in sheet
    fine = model({**GOOD, "offload": {"last_ok": iso(-3600), "late": False}}, 1500)
    assert fine["problems"] == []
    gone = model({**GOOD, "unreadable": ["offload"], "offload": {"late": True}}, 1500)
    assert gone["problems"] == []                        # unreadable is said, not guessed


def test_the_way_to_backups_stays_in_the_sheet_when_nothing_was_ever_backed_up() -> None:
    """On a phone the sheet is the only way to Backups, and that is where a first one is set up."""
    never = {k: v for k, v in GOOD.items() if k not in ("backup", "plan")} | {
        "absent": ["backup", "offload", "plan"]}
    sheet = js("c.chinSheetHtml(c.chinModel(d,null,300,meas,Date.now(),0),Date.now(),false,'')",
               d=never)
    assert "Nothing is backed up yet." in sheet and 'data-chin-go="backups"' in sheet
    assert sheet.index('data-chin-go="backups"') < sheet.index('data-chin-go="settings"')
    assert "could not be read" not in sheet and "Your Claude plan" not in sheet
    # the bar itself still leaves out what was never set up
    m = model(never, 1500)
    assert "backup" not in m["shown"] and m["problems"] == []


def test_the_stand_in_gives_no_smaller_number_that_looks_true_and_a_good_answer_stays() -> None:
    """Right after a deploy /global was not ready and the bar was made from Home: '5 need you'
    where the truth was 14 (Home knows only the live prompts), and 'Backup could not be read'."""
    text = (_STATIC / "chin.js").read_text()
    stand = text[text.index("async function chinStandIn()"):text.index("async function chinRead()")]
    assert "out.needs_you =" not in stand and "out.unreadable.push('needs_you')" in stand
    read = text[text.index("async function chinRead()"):]
    assert "if (CHIN.data && !CHIN.standIn) CHIN.old = true" in read     # the last good one, old
