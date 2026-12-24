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


def test_work_is_no_page_any_more_but_its_list_code_is_kept_and_uses_no_browser_dialog_or_em_dash() -> None:
    html = (_STATIC / "index.html").read_text()
    assert '<script src="/ui/work.js"></script>' in html      # kept until its removal, which is the last commit
    src = (_STATIC / "work.js").read_text()
    assert not re.search(r"\b(confirm|alert|prompt)\(", src) and "—" not in src
    assert "async function workEmbed(" in src and "async function renderWork(" not in src
    assert "DEAD since the two tabs" in src                   # said in the file, so nobody uses it by mistake
    console = (_STATIC / "console.js").read_text()
    assert "renderWork(" not in console and "'work'" not in console.split("function renderNav", 1)[1].split("function firstSurface", 1)[0]


@needs_node
def test_an_unreadable_list_is_an_error_line_with_try_again_and_never_made_up_work() -> None:
    page = _run("""
      W.data=null; W.items=[]; W.error='The list could not be read (error 404).';
      return w.workHtml(W, Date.now());""")
    assert "could not be read (error 404)" in page and "Try again" in page and "<li" not in page
    src = (_STATIC / "work.js").read_text()
    assert "canned" not in src and "sample" not in src.lower()


def test_the_count_code_is_for_the_pile_that_is_yours_and_stays_quiet_without_a_menu_count() -> None:
    src = (_STATIC / "work.js").read_text()
    body = src.split("function workBadge(body)", 1)[1].split("async function workBadgeTick", 1)[0]
    assert "x.key === 'yours'" in body and "el.hidden = !n" in body
    tick = src.split("async function workBadgeTick", 1)[1][:200]
    assert "getElementById('work-count')" in tick            # the menu has no Work count now: nothing is read


_DECIDE = """
const props=[{ref:'proposal:r1',title:'A note about ramstein',type:'Decision',target:'ramstein',signal:'dominance',days_left:0},
             {ref:'proposal:r2',title:'Another note',type:'Decision',target:'phanspeed',signal:'author_tiebreak',days_left:2}];
const merges=[{id:687,score:.9,reasons:{signals:['github handle matches identity: ada']},a_id:'x',a_label:'ada',a_type:'Person',b_id:'y',b_label:'69973947+ada',b_type:'Person'}];
W.items=w.workDecideRows(props,merges); W.pile='decide'; W.decideN=W.items.length;
W.data={piles:[{key:'yours',name:'Needs you',count:3}],projects:[]};
"""


@needs_node
def test_to_decide_is_first_in_the_row_hidden_at_zero_and_says_things_plainly() -> None:
    page = _run(_DECIDE + "return w.workHtml(W, Date.now());")
    assert page.index("To decide") < page.index("Needs you")
    assert "File this note under ramstein?" in page and "Lapses today" in page and "2 days left" in page
    assert "Most of what it mentions belongs to this project." in page and "dominance" not in page
    assert "Its author works in this project." in page
    assert "Are these two the same person?" in page and "ada and ada" in page  # the names read plainly
    assert "Merge them…" in page and "Not the same" in page and "Copy merge command" not in page
    none = _run(_DECIDE + "W.pile='yours'; W.decideN=0; return w.workHtml(W, Date.now());")
    assert "To decide" not in none


@needs_node
def test_yes_and_no_go_by_ref_a_no_can_be_put_back_and_a_merge_is_only_ever_rejected() -> None:
    got = _run(_DECIDE + """
      const calls=[]; const post=async(u,b)=>{calls.push([u,b]);
        if(u==='/proposals/judge') return {results:b.refs.map(r=>({ref:r,ok:true}))};
        if(u==='/proposals/reopen') return {ok:true};
        return {resolved:'rejected'}};
      const no=await w.workRun('no',['p:proposal:r1','p:proposal:r2'],null,post);
      const back=await w.workRun('unno',no.undo,null,post);
      const same=await w.workRun('notsame',['m:687'],null,post);
      return {calls,no,back,same};""")
    urls = [c[0] for c in got["calls"]]
    assert urls == ["/proposals/judge", "/proposals/reopen", "/proposals/reopen", "/merge-candidates/687/resolve"]
    assert got["calls"][0][1] == {"decision": "reject", "refs": ["proposal:r1", "proposal:r2"]}
    assert got["calls"][3][1] == {"decision": "rejected"}
    assert got["no"]["undo"] == ["p:proposal:r1", "p:proposal:r2"] and got["no"]["undoAct"] == "unno"
    assert got["same"]["ok"] is True
    src = (_STATIC / "work.js").read_text()
    assert "'accepted'" not in src and "decision: 'merge" not in src   # no merge write exists on this page


@needs_node
def test_a_note_the_server_returns_for_a_done_item_is_shown() -> None:
    got = _run(_ITEMS + """
      const said=await w.workRun('close',['a'],null,async()=>({done:['a'],failed:[],notes:{a:'Its owner was told.'}}));
      W.said=said; return w.workHtml(W, Date.now());""")
    assert "Item a: Its owner was told." in got


def test_the_piles_are_named_the_same_before_the_data_arrives_as_after() -> None:
    from src.orchestrator.work import PILES
    src = (_STATIC / "work.js").read_text()
    for key, name in PILES:
        assert f"{key}: '{name}'" in src, key


@needs_node
def test_plain_words_on_work_titles_kinds_and_times() -> None:
    got = _run("""
      W.items=[{id:'a',title:'HALF-HEALED: agent:d5c671c1-xxxv was flagged (decision 3c7b7f03) and seat:abcdef12 too',pile:'yours',
        kind:'obligation',project:'osiris',who:'You',opened:new Date(Date.now()-92*864e5).toISOString(),can:['close']}];
      W.data={piles:[{key:'yours',name:'Needs you',count:1}],projects:[]}; W.pile='yours';
      return w.workHtml(W, Date.now());""")
    assert "an agent was flagged and a seat too" in got
    assert "Something owed" in got and "obligation" not in got.split("work-meta")[1]
    assert "92 days ago" in got and "92 d ago" not in got


@needs_node
def test_a_project_filter_is_said_on_the_page_and_the_menu_count_ignores_it() -> None:
    page = _run(_ITEMS + "W.project='osiris'; return w.workHtml(W, Date.now());")
    assert "Showing only the project osiris" in page and "Show all projects" in page
    src = (_STATIC / "work.js").read_text()
    assert "if (!WORK.project) workBadge(b)" in src and "across all projects" in src


@needs_node
def test_after_an_undo_the_page_says_which_pile_the_reopened_item_went_to() -> None:
    got = _run(_ITEMS + """
      global.fetch=async()=>({ok:true,json:async()=>({piles:[{key:'waiting',name:'Waiting for someone',count:1}],
        items:[{id:'a',pile:'waiting'},{id:'b',pile:'old'}]})});
      return await w.workWhere(['a','b']);""")
    assert got["pile"] == "waiting" and "1 item now is under Waiting for someone" in got["text"]
    assert "touching it" in got["text"]
