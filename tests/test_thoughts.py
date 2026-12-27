# ruff: noqa: E501
"""What an agent reasoned, where the transcript really holds its words: one quiet folded line for a run of
thoughts ("Thought for 12 s"), closed until pressed, never a message, never part of a title or of what a stretch
says it did. A sealed or empty block makes no line."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import conversation as conv
from src.orchestrator import talk_search

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _line(kind: str, content: Any, at: str = "2026-12-23T10:00:00.000Z", **extra: Any) -> str:
    return json.dumps({"type": kind, "timestamp": at,
                       "message": {"role": kind, "content": content}, **extra})


def _talk(path: Path) -> Path:
    path.write_text("\n".join([
        _line("user", "please make the lamp bright", "2026-12-23T10:00:00.000Z"),
        _line("assistant", [{"type": "thinking", "thinking": "The lamp is dim; look at the setting first."}],
              "2026-12-23T10:00:12.000Z"),
        _line("assistant", [{"type": "thinking", "thinking": "", "signature": "sealed"}], "2026-12-23T10:00:13.000Z"),
        _line("assistant", [{"type": "redacted_thinking", "data": "xx"}], "2026-12-23T10:00:14.000Z"),
        _line("assistant", [{"type": "text", "text": "The lamp is bright again."}], "2026-12-23T10:00:20.000Z"),
    ]) + "\n")
    return path


def test_a_thought_with_words_is_a_line_of_its_own_and_a_sealed_one_is_none(tmp_path: Path) -> None:
    items = conv.read_page(_talk(tmp_path / "t.jsonl"))["items"]
    assert [(i["who"], i["kind"]) for i in items] == [("you", "operator"), ("thought", "thought"), ("agent", "answer")]
    thought = items[1]
    assert thought["text"].startswith("The lamp is dim") and thought["seconds"] == 12     # since the line before it
    assert "thought" not in {i["kind"] for i in items if i["kind"] == "answer"}


def test_a_thought_is_not_counted_as_a_message_nor_as_part_of_a_turn(tmp_path: Path) -> None:
    path = _talk(tmp_path / "t.jsonl")
    page = conv.read_page(path, limit=2)                     # two messages: the answer and the question; the thought stands between
    assert [i["who"] for i in page["items"]] == ["you", "thought", "agent"] and page["older"] is None
    turn = [i for i in conv.read_page(path)["items"] if i["who"] == "turn"]
    assert not any("thought" in json.dumps(t) for t in turn)


def test_a_thought_is_not_searched_and_not_a_title() -> None:
    assert "thought" not in talk_search._WHO
    from src.orchestrator import line_kinds
    assert line_kinds.BLOCKS["thinking"][0] == "shown" and line_kinds.BLOCKS["redacted_thinking"][0] == "left out"


def _run(script: str) -> Any:
    assert _NODE is not None
    pre = ("global.homeText=s=>String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;');"
           "global.homeAgo=()=>'now'; const s=require(" + json.dumps(str(_STATIC / "steps.js")) + ");")
    done = subprocess.run([_NODE, "-e", f"{pre}process.stdout.write(JSON.stringify((()=>{{{script}}})()))"],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr[-600:]
    return json.loads(done.stdout)


@needs_node
def test_a_run_of_thoughts_is_one_closed_quiet_line_with_how_long_and_no_part_in_the_facts() -> None:
    got = _run("""
      const th=(id,sec,text)=>({id,kind:'thought',who:'thought',text,seconds:sec,at:'2026-12-23T10:00:12Z'});
      const step={id:'t1',kind:'step',who:'tool',at:'2026-12-23T10:00:15Z',tool:{name:'Edit',summary:'src/a.py',ok:true,view:{kind:'edit',diffs:[]},files:['src/a.py']}};
      const items=[th('1.0',5,'First <idea>'),th('2.0',7,'Second idea'),step];
      return {html:s.talkPartsHtml(items), facts:s.talkFacts(items), one:s.talkThoughtHtml([th('9.0',0,'x')]), long:s.talkThoughtLabel(200), none:s.talkThoughtLabel(0)};""")
    html = got["html"]
    assert html.count('class="talk-thought"') == 1 and "Thought for 12 s" in html and "open" not in html.split("<summary>")[0]
    assert "First &lt;idea&gt;" in html and "Second idea" in html
    assert got["facts"]["steps"] == 1 and got["facts"]["from"] == "2026-12-23T10:00:15Z"           # the thoughts add nothing to what was done
    assert got["long"] == "Thought for 3 min" and got["none"] == "Thought" and "<summary>Thought</summary>" in got["one"]


def test_the_look_of_a_thought_is_quiet_and_can_be_pressed() -> None:
    css = (_STATIC / "osiris.css").read_text()
    block = css[css.index(".talk-thought {"):css.index(".talk-thought p")]
    assert "min-height: 32px" in block and "var(--muted)" in block and "border-left" not in block
