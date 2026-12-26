# ruff: noqa: E501
"""The Conversations page: what a session said is readable and safe to show, and the box says what
sending will do. The page's own code runs in node; a real browser covers the rest by hand."""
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


def _js(expression: str) -> Any:
    assert _NODE is not None
    script = (f"const t=require({json.dumps(str(_STATIC / 'conversation.js'))});"
              f"const lib=require({json.dumps(str(_STATIC / 'vendor' / 'marked.min.js'))});"
              "globalThis.marked=lib;"
              f"process.stdout.write(JSON.stringify({expression}))")
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    return json.loads(done.stdout)


def _item(i: str, who: str, text: str = "", **tool: Any) -> dict[str, Any]:
    return {"id": i, "at": "2026-12-23T12:00:00Z", "who": who, "text": text,
            "tool": tool or None}


def test_what_an_agent_quotes_is_shown_and_never_run() -> None:
    text = ("**bold** <img src=x onerror=alert(1)> <script>alert(2)</script>\n\n"
            "[web](https://example.org) [bad](javascript:alert(3)) ![pic](https://example.org/p.png)"
            "\n\n```\n<b>code</b>\n```")
    html = _js(f"t.talkMarkdown({json.dumps(text)})")
    assert "<strong>bold</strong>" in html and 'href="https://example.org"' in html
    assert "<img" not in html and "<script" not in html and "javascript:" not in html
    assert "&lt;b&gt;code&lt;/b&gt;" in html


def test_in_a_table_cell_only_line_breaks_and_small_lists_are_drawn_and_nothing_else_gets_through() -> None:
    text = ("| what | notes |\n|---|---|\n"
            "| a | one<br>two<br/>three |\n"
            "| b | <ul><li>x</li><li>y &amp; z</li></ul> |\n"
            "| c | <ol><li>first</li></ol> |\n"
            "| d | <br class=\"x\"><ul onclick=\"alert(1)\"><li style=\"a\">s</li></ul> <img src=x onerror=alert(2)> <script>alert(3)</script> <a href=\"x\">l</a> <b>b</b> |\n")
    html = _js(f"t.talkMarkdown({json.dumps(text)})")
    assert "one<br>two<br>three" in html
    assert "<ul><li>x</li><li>y &amp; z</li></ul>" in html and "<ol><li>first</li></ol>" in html
    row = html[html.index("<td>d</td>"):]
    assert "&lt;br class=" in row and "&lt;ul onclick=" in row and "&lt;li style=" in row          # with an attribute it is only words
    assert "<img" not in html and "<script" not in html and "<a href" not in row.replace('href="https', "") and "<b>b" not in html
    assert "&lt;img src=x" in row and "&lt;script&gt;" in row


def test_your_words_and_tool_output_are_plain_text() -> None:
    you = _js(f"t.talkBodyHtml({{items:[{json.dumps(_item('1', 'you', '<i>x</i> **y**'))}]}},0)")
    assert "&lt;i&gt;x&lt;/i&gt; **y**" in you
    step = _item("2", "tool", name="Ran", summary="<u>", detail="<a>", ok=False)
    assert "<u>" not in (html := _js(f"t.talkBodyHtml({{items:[{json.dumps(step)}]}},0)"))
    assert "failed" in html and "<a>" not in html       # closed: its text is drawn when it is opened
    body = _js(f"require({json.dumps(str(_STATIC / 'steps.js'))}).stepsBodyHtml({json.dumps(step)})")
    assert "&lt;a&gt;" in body and "<a>" not in body


def test_steps_in_a_row_are_one_line_and_words_stand_alone() -> None:
    items = [_item("1", "agent", "a"), _item("2", "tool", name="Read", ok=True),
             _item("3", "tool", name="Ran", ok=None), _item("4", "note", "mail"),
             _item("5", "agent", "b"), _item("6", "agent", "c")]
    groups = _js(f"t.talkGroups({json.dumps(items)}).map(g=>[g.kind,g.items.length])")
    assert groups == [["agent", 1], ["tool", 2], ["note", 1], ["agent", 1], ["agent", 1]]


def test_a_result_completes_its_step_and_a_new_one_is_added() -> None:
    old = [_item("1", "tool", name="Ran", ok=None, detail="ls"), _item("2", "agent", "x")]
    new = [{"id": "1", "tool": {"ok": True, "detail": "done"}}, _item("3", "agent", "y"),
           {"id": "9", "tool": {"ok": True}}]  # a result for a step not on the page
    got = _js(f"t.talkMerge({json.dumps(old)},{json.dumps(new)})")
    assert [i["id"] for i in got] == ["1", "2", "3"] and got[0]["who"] == "tool"
    assert got[0]["tool"] == {"name": "Ran", "ok": True, "detail": "ls\n\ndone"}


def test_the_box_says_what_sending_will_do() -> None:
    def box(can: list[str]) -> str:
        about = {"id": "a", "name": "Ada", "can": can}
        return str(_js(f"t.talkBoxHtml({json.dumps(about)},{{drafts:{{a:'<kept>'}}}})"))

    assert "Message Ada" in box(["send"]) and "&lt;kept&gt;" in box(["send"])
    assert "is not running. Sending starts it again." in box(["resume"])
    assert "<textarea" not in box([]) and "only be read" in box([])


def test_only_a_claude_address_becomes_the_outside_link() -> None:
    def head(url: str) -> str:
        return str(_js(f"t.talkHeadHtml({json.dumps({'name': 'Ada', 'url': url})})"))

    assert "Open on the web" in head("https://claude.ai/code/session_1")
    assert "href" not in head("javascript:alert(1)") + head("https://claude.ai.example.org/")


def test_the_box_is_all_text_with_nothing_around_it() -> None:
    html = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:['send']},{drafts:{}})"))
    for gone in ("<label", "home-hint", "Enter sends"):
        assert gone not in html
    # the one other thing in it: a phone's round Send button, hidden while there is nothing to send
    # (and not shown at all except on a phone's width: osiris.css)
    assert html.count("<button") == 1 and 'class="talk-send" aria-label="Send" hidden' in html
    typed = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:['send']},{drafts:{a:'hello'}})"))
    assert 'class="talk-send" aria-label="Send">' in typed
    assert 'rows="1"' in html  # one line, taller only as more is typed
    assert 'aria-label="Message Ada"' in html and "enterkeyhint" in html  # still named and sendable


def test_earlier_messages_come_by_themselves_and_the_newest_is_a_quiet_arrow() -> None:
    about = "{id:'a',name:'Ada',can:['send']}"
    item = "{id:'1.0',who:'you',text:'hi',at:null,tool:null}"
    body = str(_js(f"t.talkBodyHtml({{about:{about},items:[{item}],older:'5',drafts:{{}}}},0)"))
    assert "Loading earlier" in body and "<button" not in body
    page = (Path(__file__).resolve().parents[1] / "src/ui/static/conversation.js").read_text()
    assert "Newest ↓" not in page and "Show earlier" not in page
    assert 'aria-label="Go to the newest"' in page


def _arrived(items_after_send: list[dict[str, Any]], mark: str | None) -> Any:
    """talkArrived run in node against a fetch that answers with these items."""
    script = (f"const t=require({json.dumps(str(_STATIC / 'conversation.js'))});"
              "t.TALK_LOOKS.length=0; t.TALK_LOOKS.push(5,5,5); t.TALK.reads=new AbortController();"
              f"globalThis.fetch=async()=>({{ok:true,status:200,json:async()=>({{items:{json.dumps(items_after_send)}}})}});"
              f"t.talkArrived('j1','yes',{json.dumps(mark)}).then(v=>process.stdout.write(JSON.stringify(v)))")
    assert _NODE is not None
    done = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


def test_a_lost_yes_is_not_said_to_have_arrived_because_an_earlier_yes_did() -> None:
    old_yes = {"id": "5", "kind": "operator", "who": "you", "text": "yes", "at": "2026-12-23T12:00:00Z"}
    agent = {"id": "6", "kind": "agent", "who": "agent", "text": "Done.", "at": "2026-12-23T12:00:05Z"}
    new_yes = {"id": "7", "kind": "operator", "who": "you", "text": "yes", "at": "2026-12-23T12:00:10Z"}
    assert _arrived([old_yes, agent], "6") is False          # only the older yes: this one did not arrive
    assert _arrived([old_yes, agent, new_yes], "6") is True  # a yes after what stood last: it did
    assert _arrived([old_yes, agent], None) is True          # nothing stood before: any is this one


def test_a_commands_view_has_no_box_and_a_helpers_has_its_own_so_its_owners_draft_never_shows_there() -> None:
    for kind in ("helper", "shell"):
        html = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:['send']},"
                       f"{{drafts:{{a:'text for Ada'}},sub:{{kind:'{kind}',id:'h1'}}}})"))
        assert "text for Ada" not in html, kind
        assert ("helper-say" in html) is (kind == "helper") and ("<textarea" in html) is (kind == "helper"), kind
    own = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:['send']},{drafts:{a:'text for Ada'}})"))
    assert "text for Ada" in own and "<textarea" in own   # its own view still holds it
