"""The permission question on the Conversations page: shown in full where it can be answered, with
two buttons and nothing remembered; where it cannot be, the command to answer it in a terminal.
The page's own code runs in node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(_NODE is None, reason="node is not installed")

ASK = {"id": "aaaa1111-1798079035412442787", "session": "aaaa1111", "agent": "seshat",
       "sentence": "seshat wants to run a command.", "detail": "rm -rf <build> && echo \"x\"",
       "tool": "Bash"}
ELSEWHERE = {"session": "bbbb2222", "agent": "ra", "needs": "approve Write: /x",
             "command": "claude attach bbbb2222"}


def _js(expression: str, ui: dict[str, Any] | None = None) -> Any:
    assert _NODE is not None
    ui = ui if ui is not None else {"perm": {"asking": [ASK], "elsewhere": [ELSEWHERE]},
                                    "busy": {}, "said": {}}
    script = (f"const c=require({json.dumps(str(_STATIC / 'crew.js'))});"
              f"const ui={json.dumps(ui)};"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def test_the_question_is_shown_in_full_with_exactly_two_buttons() -> None:
    html = _js("c.crewPermHtml(ui,'aaaa1111')")
    assert "seshat wants to run a command." in html
    assert "<details" not in html and "Exactly what:" in html           # not folded away here
    assert "rm -rf &lt;build&gt; &amp;&amp; echo &quot;x&quot;" in html  # exact text, escaped
    assert html.count("<button") == 2
    assert "Allow this once" in html and "Do not allow" in html
    assert 'data-crew="allow"' in html and 'data-crew="deny"' in html
    assert "always" not in html.lower() and "remember" not in html.lower()


def test_a_question_belongs_to_its_own_session_only() -> None:
    assert _js("c.crewPermHtml(ui,'cccc3333')") == ""
    assert "aaaa1111-1798079035412442787" not in _js("c.crewPermHtml(ui,'bbbb2222')")


def test_a_session_the_console_cannot_answer_for_gets_a_command_to_copy() -> None:
    html = _js("c.crewPermHtml(ui,'bbbb2222')")
    assert "Answer it in a terminal" in html and "approve Write: /x" in html
    assert 'data-copy="claude attach bbbb2222"' in html
    assert "Allow this once" not in html


def test_while_an_answer_is_going_the_buttons_are_off_and_the_result_is_said() -> None:
    ui = {"perm": {"asking": [ASK], "elsewhere": []},
          "busy": {"perm:" + ASK["id"]: True}, "said": {}}
    assert _js("c.crewPermHtml(ui,'aaaa1111')", ui).count(" disabled") == 2
    ui["busy"] = {}
    ui["said"] = {"perm:" + ASK["id"]: {"ok": False, "detail": "That <question> is gone."}}
    html = _js("c.crewPermHtml(ui,'aaaa1111')", ui)
    assert 'role="alert"' in html and "That &lt;question&gt; is gone." in html


def test_the_row_in_the_list_says_needs_you_and_stays_one_line() -> None:
    session = {"id": "aaaa1111", "name": "seshat", "project": "osiris", "state": "waiting",
               "line": "", "can": []}
    ui = {"perm": {"asking": [ASK], "elsewhere": []}, "busy": {}, "said": {}, "counts": {},
          "live": None}
    html = _js("(c.LIST.loaded=true,c.crewTreeHtml([" + json.dumps(session) + "],[],ui,{}))", ui)
    assert "needs you" in html and "Allow this once" not in html


def test_an_answer_just_given_is_said_after_the_question_has_gone() -> None:
    import time
    now = int(time.time() * 1000)
    ui = {"perm": {"asking": [], "elsewhere": []}, "busy": {}, "said": {},
          "permDone": {"session": "aaaa1111", "ok": True, "at": now,
                       "detail": "Allowed, this once. seshat goes ahead."}}
    assert "Allowed, this once." in _js("c.crewPermHtml(ui,'aaaa1111')", ui)
    assert _js("c.crewPermHtml(ui,'bbbb2222')", ui) == ""
    ui["permDone"]["at"] = now - 60_000
    assert _js("c.crewPermHtml(ui,'aaaa1111')", ui) == ""


def test_the_open_conversation_draws_the_question_and_a_helpers_page_does_not() -> None:
    assert _NODE is not None
    ui = {"perm": {"asking": [ASK], "elsewhere": []}, "busy": {}, "said": {}}
    talk = {"job": "aaaa1111", "items": [], "about": None}
    script = f"""
      global.CREW={json.dumps(ui)};
      const c=require({json.dumps(str(_STATIC / 'conversation.js'))});
      const t={json.dumps(talk)};
      const has=x=>c.talkBodyParts(x,0).join('').includes('Allow this once');
      process.stdout.write(JSON.stringify(
        [has(t),has({{...t,sub:{{kind:'helper',id:'h'}}}})]));"""
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [True, False]
