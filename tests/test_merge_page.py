# ruff: noqa: E501
"""The merge panel: the plan is read before anything happens, one click merges one pair once, Undo
puts it back, and no browser dialog or bulk form exists."""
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

_PLAN = """
const side=(id,label,state)=>({id,type:'Thread',kind:'thread',label,text:'text of '+label,state,links:3,facts:2});
const plan={ok:true,winner:side('a','Fix the gate','open'),loser:side('b','Gate is broken','open'),refused:null,needs_reason:false,
  result:['“Fix the gate” stays. “Gate is broken” is folded into it.','Nothing is deleted.'],undo:'Right after, press Undo.'};
"""


def _run(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const m=require({json.dumps(str(_STATIC / 'merge.js'))});const M=m.MERGE;"
                      f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@needs_node
def test_the_plan_names_both_says_the_result_and_how_to_undo_before_any_button_merges() -> None:
    page = _run(_PLAN + "M.host='h'; M.w='a'; M.l='b'; M.plan=plan; return m.mergeHtml(M);")
    assert "Merge these two?" in page and "Stays" in page and "Folded in" in page
    assert "Fix the gate" in page and "Gate is broken" in page and "Nothing is deleted" in page and "press Undo" in page
    assert "Keep the other one instead" in page and "Merge these two</button>" in page
    refused = _run(_PLAN + "plan.refused='Only two of the same kind are ever merged.'; M.host='h'; M.w='a'; M.l='b'; M.plan=plan; return m.mergeHtml(M);")
    assert "Only two of the same kind" in refused and 'data-merge="go"' not in refused


@needs_node
def test_one_click_merges_once_needs_a_reason_for_agents_and_shows_undo() -> None:
    got = _run(_PLAN + """
      const calls=[]; const post=async(u,b)=>{calls.push([u,b]); await new Promise(r=>setTimeout(r,20)); return {ok:true,detail:'Done.',loser:'b'}};
      M.host='h'; M.w='a'; M.l='b'; M.plan=plan; M.opts={candidate:7};
      const p1=m.mergeGo(post), p2=m.mergeGo(post); await p1; await p2;
      const html=m.mergeHtml(M);
      M.plan.needs_reason=true; M.done=null; M.reason=''; await m.mergeGo(post);
      return {calls,html,needs:M.said};""")
    assert got["calls"] == [["/merge/do", {"winner": "a", "loser": "b", "because": "", "candidate": 7}]]
    assert "Merged" in got["html"] and "Undo" in got["html"]
    assert "Say why these are the same first." == got["needs"]


@needs_node
def test_a_refusal_is_shown_and_nothing_is_assumed_and_undo_calls_the_undo_route() -> None:
    got = _run(_PLAN + """
      M.host='h'; M.w='a'; M.l='b'; M.plan=plan;
      await m.mergeGo(async()=>({ok:false,detail:'One of them was already merged.'}));
      const refused={said:M.said,done:M.done};
      const calls=[]; M.said=null;
      await m.mergeGo(async()=>({ok:true,detail:'Merged.',loser:'b'}));
      await m.mergeUndo(async(u,b)=>{calls.push([u,b]);return {ok:true,detail:'Back.'}});
      return {refused,calls,undone:M.done.undone};""")
    assert got["refused"] == {"said": "One of them was already merged.", "done": None}
    assert got["calls"] == [["/merge/undo", {"loser": "b", "because": ""}]] and got["undone"] is True


def test_the_buttons_sit_where_duplicates_show_up_and_there_is_no_dialog_or_bulk_merge() -> None:
    work = (_STATIC / "work.js").read_text()
    assert "Merge these two…" in work and "Merge them…" in work and "mergeOpen('work-merge'" in work
    crew = (_STATIC / "crew.js").read_text()
    assert "Merge with another" in crew and "mergeOpen('crew-merge'" in crew
    src = (_STATIC / "merge.js").read_text()
    assert not re.search(r"\b(confirm|alert|prompt)\(", src) and "—" not in src
    assert '<script src="/ui/merge.js"></script>' in (_STATIC / "index.html").read_text()
    # one pair per click: the page sends exactly one winner and one loser, never a list
    assert "ids" not in src.split("async function mergeGo")[1].split("async function mergeUndo")[0]
