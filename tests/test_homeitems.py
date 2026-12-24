# ruff: noqa: E501
"""What the old Home page showed that now lives in Details and the agent list (homeitems.js):
the digest since the last look, "Resume all", the agents that are not running with an optional first
message, and the quiet line about states that may be out of date. The helpers run under node; the
buttons are tried in a browser in test_navigation_ui.py."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _js(expression: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const h=require({json.dumps(str(_STATIC / 'homeitems.js'))});"
                      f"process.stdout.write(JSON.stringify({expression}))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_SINCE = "2026-12-23T14:05:00+00:00"
_D: dict[str, Any] = {
    "since": _SINCE, "unsure": False,
    "happened": [{"project": "alpha", "commits": 3, "decisions": 2, "closed": 1},
                 {"project": "beta", "commits": 0, "decisions": 1, "closed": 0}],
    "sessions": [{"id": "j1", "name": "Ada", "state": "stopped", "can": ["resume"]},
                 {"id": "j2", "name": "Bo", "state": "stopped", "can": ["resume"]},
                 {"id": "j3", "name": "Cy", "state": "working", "can": ["send"]}],
    "startable": [{"id": "seat:a", "name": "Dee", "project": "alpha",
                   "last_worked": "2026-12-20T10:00:00+00:00"},
                  {"id": "seat:b", "name": "Eve", "project": None, "last_worked": None}],
}
_GLOBAL = {"scope": {"kind": "global"}}


@needs_node
def test_the_digest_counts_on_its_first_line() -> None:
    html = str(_js(f"h.homeitemsDigestHtml({json.dumps(_D)}, Date.parse({json.dumps(_SINCE)}) + 3600e3)"))
    first = re.search(r'<p class="hi-first">(.*?)</p>', html)
    assert first is not None
    assert first.group(1).startswith("Since ")
    assert "4 more" not in first.group(1)
    assert "3 commits, 3 decisions, 1 thread closed" in first.group(1)
    assert "alpha" in html and "beta" in html


@needs_node
def test_a_quiet_digest_says_so_and_has_no_name_of_a_tool() -> None:
    quiet = {**_D, "happened": []}
    html = str(_js(f"h.homeitemsDigestHtml({json.dumps(quiet)}, Date.now())"))
    assert "nothing was committed, decided or closed" in html
    assert "Claude" not in html


@needs_node
def test_resume_all_shows_only_when_sessions_stopped_and_asks_first() -> None:
    page = str(_js(f"h.homeitemsHtml({json.dumps(_GLOBAL)}, {json.dumps(_D)}, Date.now())"))
    assert "Resume all 2 stopped sessions…" in page and "costs money" not in page
    none = {**_D, "sessions": [_D["sessions"][2]]}
    assert "Resume" not in str(_js(f"h.homeitemsHtml({json.dumps(_GLOBAL)}, {json.dumps(none)}, Date.now())"))
    one = {**_D, "sessions": [_D["sessions"][0]]}
    assert "Resume the stopped session…" in str(_js(f"h.homeitemsHtml({json.dumps(_GLOBAL)}, {json.dumps(one)}, Date.now())"))
    asking = str(_js(f"(h.HI.confirm = true, h.homeitemsResumeHtml({json.dumps(_D)}))"))
    assert "Ada, Bo" in asking and "costs money" in asking and "Cancel" in asking and "Resume 2" in asking


@needs_node
def test_other_scopes_do_not_show_the_global_strip() -> None:
    for scope in ({"kind": "project", "id": "alpha"}, {"kind": "agent", "id": "j1", "name": "Ada"}):
        assert _js(f"h.homeitemsHtml({json.dumps({'scope': scope})}, {json.dumps(_D)}, Date.now())") == ""


@needs_node
def test_the_start_box_has_an_optional_first_message_and_when_it_last_worked() -> None:
    html = str(_js(f"h.homeitemsStartHtml({json.dumps(_D)}, Date.parse('2026-12-23T10:00:00+00:00'))"))
    assert "2 agents not running" in html
    assert "First message (optional)" in html and "Start Dee" in html and "Start Eve" in html
    assert "Last worked" in html and "3 days ago" in html and "Has not worked yet" in html
    assert "Starting uses your usage." in html
    down = str(_js(f"h.homeitemsStartHtml({json.dumps({**_D, 'startable': None})}, Date.now())"))
    assert "could not be listed" in down


@needs_node
def test_the_quiet_line_shows_only_when_the_list_could_not_be_read() -> None:
    line = str(_js(f"h.homeitemsUnsureHtml({json.dumps({**_D, 'unsure': True})})"))
    assert "These states are from the last saved report and may be out of date." in line
    assert "Claude" not in line
    assert _js(f"h.homeitemsUnsureHtml({json.dumps(_D)})") == ""


@needs_node
def test_hostile_names_are_shown_never_run() -> None:
    bad = "<img src=x onerror=alert(1)>"
    d = {**_D, "sessions": [{"id": "j9", "name": bad, "state": "stopped", "can": ["resume"]}],
         "startable": [{"id": "s", "name": bad, "project": bad, "last_worked": None}]}
    page = str(_js(f"(h.HI.confirm = true, h.homeitemsHtml({json.dumps(_GLOBAL)}, {json.dumps(d)}, Date.now()))"))
    assert "<img" not in page


def test_details_asks_for_the_strip_and_the_backup_request_has_its_button() -> None:
    details = (_STATIC / "details.js").read_text()
    assert "homeitemsGroupExtra(key, st, now)" in details
    assert "cron:at_home" in details and "data-hi-backups" in details
    assert "bk-sec-waiting" in (_STATIC / "homeitems.js").read_text()
    assert "homeitemsUnsureHtml" in (_STATIC / "conversation.js").read_text()


@needs_node
def test_each_group_gets_its_piece_in_global_scope_only() -> None:
    g = f"(global.HOME_DATA={json.dumps(_D)}, "
    needs = str(_js(f"{g}h.homeitemsGroupExtra('needs', {json.dumps(_GLOBAL)}, Date.now()))"))
    assert "Resume all 2 stopped sessions…" in needs
    happened = str(_js(f"{g}h.homeitemsGroupExtra('happened', {json.dumps(_GLOBAL)}, Date.now()))"))
    assert happened.index("hi-first") < happened.index("By project") and "Since " in happened
    running = str(_js(f"{g}h.homeitemsGroupExtra('running', {json.dumps(_GLOBAL)}, Date.now()))"))
    assert "First message (optional)" in running and "Last worked" in running
    assert _js(f"{g}h.homeitemsGroupExtra('work', {json.dumps(_GLOBAL)}, Date.now()))") == ""
    agent = {"scope": {"kind": "agent", "id": "j1", "name": "Ada"}}
    assert _js(f"{g}h.homeitemsGroupExtra('needs', {json.dumps(agent)}, Date.now()))") == ""


@needs_node
def test_a_first_message_waiting_for_trust_is_offered_once_the_agent_runs() -> None:
    d = {**_D, "startable": [], "sessions": [*_D["sessions"], {"id": "j7", "name": "Dee", "state": "idle", "can": ["send"]}]}
    store = "global.sessionStorage={s:{},getItem(k){return this.s[k]===undefined?null:this.s[k]},setItem(k,v){this.s[k]=v}},"
    out = str(_js(f"({store}sessionStorage.setItem('osiris.start.first', JSON.stringify({{'seat:a': {{name: 'Dee', text: 'carry on'}}}})),"
                  f"h.homeitemsFirstHtml({json.dumps(d)}))"))
    assert "carry on" in out and "Send it" in out and "Dee is running" in out
    still = {**d, "startable": [_D["startable"][0]], "sessions": _D["sessions"]}
    assert _js(f"({store}sessionStorage.setItem('osiris.start.first', JSON.stringify({{'seat:a': {{name: 'Dee', text: 'x'}}}})),"
               f"h.homeitemsFirstHtml({json.dumps(still)}))") == ""     # still not running: the start box holds it
