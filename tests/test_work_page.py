# ruff: noqa: E501
"""The Work page: piles, ticking, bulk acts said before they happen, undo, and no browser dialogs."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _run(script: str) -> Any:
    assert _NODE is not None
    prelude = f"const w=require({json.dumps(str(_STATIC / 'work.js'))});const W=w.WORK;"
    done = subprocess.run(
        [_NODE, "-e", prelude + f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_ITEMS = """
const mk=(id,can)=>({id,title:'Item '+id,pile:'old',why:'why '+id,project:'osiris',kind:'Thread',who:'agent:ab12',opened:'2026-12-01T00:00:00Z',touched:'2026-12-02T00:00:00Z',can});
W.items=[mk('a',['close','keep']),mk('b',['close','give']),mk('c',['close','keep','give'])];
W.data={piles:[{key:'yours',name:'Yours',count:3},{key:'old',name:'Old',count:3}],projects:[{name:'osiris',count:3}]};
W.pile='old';
"""


@needs_node
def test_a_bulk_button_shows_only_when_every_ticked_item_allows_it() -> None:
    got = _run(_ITEMS + """
      W.picked=new Set(['a']); const one=w.workAllowed(W.items,W.picked).map(x=>x[0]);
      W.picked=new Set(['a','b']); const two=w.workAllowed(W.items,W.picked).map(x=>x[0]);
      W.picked=new Set(); const none=w.workAllowed(W.items,W.picked).map(x=>x[0]);
      return {one,two,none};""")
    assert got == {"one": ["close", "keep"], "two": ["close"], "none": []}


@needs_node
def test_a_bulk_act_says_how_many_and_which_pile_before_it_happens() -> None:
    got = _run("""return {a:w.workSentence('close',100,'Old'), b:w.workSentence('give',2,'Yours','Ada'), c:w.workSentence('close',1,'Old')};""")
    assert got["a"] == "Close 100 items from Old?" and got["b"] == "Give 2 items from Yours to Ada?"
    assert got["c"] == "Close 1 item from Old?"
    page = _run(_ITEMS + """
      W.picked=new Set(['a','b','c']); W.confirm={act:'close',ids:['a','b','c'],pile:'old',to:''};
      return w.workHtml(W, Date.now());""")
    assert "Close 3 items from Old?" in page and "Close 3" in page and "Select all 3 shown" in page
    assert "agent:" not in page and "by ab12" in page  # a name, not its internal form


@needs_node
def test_close_reports_what_failed_and_offers_undo_only_for_what_was_closed() -> None:
    got = _run(_ITEMS + """
      const calls=[]; const post=async(u,b)=>{calls.push([u,b]);return {done:['a','c'],failed:[{id:'b',why:'Already closed by someone else'}]}};
      W.picked=new Set(['a','b','c']);
      const said=await w.workRun('close',['a','b','c'],null,post);
      return {said,calls,left:Array.from(W.picked),busy:W.busy};""")
    assert got["calls"] == [["/work/act", {"ids": ["a", "b", "c"], "act": "close"}]]
    assert got["said"]["undo"] == ["a", "c"] and got["said"]["ok"] is False
    assert got["said"]["failed"] == [{"id": "b", "why": "Already closed by someone else", "title": "Item b"}]
    assert got["left"] == ["b"] and got["busy"] is False


@needs_node
def test_an_unreadable_answer_is_never_taken_as_done_and_a_second_click_waits() -> None:
    got = _run(_ITEMS + """
      const bad=await w.workRun('close',['a'],null,async()=>({ok:false,detail:'Could not reach the console: refused.'}));
      let n=0; const slow=async()=>{n++;await new Promise(r=>setTimeout(r,20));return {done:['a'],failed:[]}};
      const p1=w.workRun('close',['a'],null,slow), p2=w.workRun('close',['a'],null,slow); await p1; await p2;
      return {bad,n};""")
    assert got["bad"]["ok"] is False and "refused" in got["bad"]["text"] and not got["bad"].get("undo")
    assert got["n"] == 1


def test_the_page_is_wired_in_after_home_and_uses_no_browser_dialog_or_em_dash() -> None:
    html = (_STATIC / "index.html").read_text()
    assert html.index('id="nav-home"') < html.index('id="nav-work"') < html.index('id="nav-browse"')
    assert '<script src="/ui/work.js"></script>' in html
    src = (_STATIC / "work.js").read_text()
    assert not re.search(r"\b(confirm|alert|prompt)\(", src) and "—" not in src
    console = (_STATIC / "console.js").read_text()
    assert "if (surface === 'work') renderWork();" in console and "'work', 'browse'" in console


@needs_node
def test_an_unreadable_list_is_an_error_line_with_try_again_and_never_made_up_work() -> None:
    page = _run("""
      W.data=null; W.items=[]; W.error='The list could not be read (error 404).';
      return w.workHtml(W, Date.now());""")
    assert "could not be read (error 404)" in page and "Try again" in page and "<li" not in page
    src = (_STATIC / "work.js").read_text()
    assert "canned" not in src and "sample" not in src.lower()


def test_the_menu_count_is_for_the_pile_that_is_yours_and_hidden_at_zero() -> None:
    assert 'id="work-count" hidden' in (_STATIC / "index.html").read_text()
    src = (_STATIC / "work.js").read_text()
    body = src.split("function workBadge(body)", 1)[1].split("async function workBadgeTick", 1)[0]
    assert "x.key === 'yours'" in body and "el.hidden = !n" in body
