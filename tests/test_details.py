# ruff: noqa: E501
"""The details view: one component, three scopes, the same filters and rows in each."""
from __future__ import annotations

import json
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
    done = subprocess.run(
        [_NODE, "-e", f"const d=require({json.dumps(str(_STATIC / 'details.js'))});const D=d.DET;"
                      f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_DATA = """
const need=(source,id,title,project,extra)=>Object.assign({source,id,title,project,who:null,since:'2026-12-20T00:00:00Z',acts:['close'],label:'Yours'},extra||{});
D.data={needs:[
  need('thread','t1','An old yours thread','osiris',{default_owner:true}),
  need('thread','t2','Waiting on you thread','osiris',{label:'Waiting on you',since:'2026-12-22T00:00:00Z'}),
  need('request','5','A request to answer','monsterhouse',{since:'2026-12-23T00:00:00Z',acts:['answer']}),
  need('session','s1','Ra needs your input','osiris',{label:'Waiting',session:'s1',since:'2026-12-23T12:00:00Z',acts:['send']}),
  need('failure','f1','A job failed','osiris',{label:'Failed',since:'2026-12-21T00:00:00Z'})],
 work:{items:[{id:'w1',title:'Open thing',pile:'waiting',project:'osiris',who:'Ada',opened:'2026-12-01T00:00:00Z',can:['close']},{id:'w2',title:'Other thing',pile:'old',project:'cdking',who:'Bo',opened:'2026-11-01T00:00:00Z',can:['close']}]},
 mail:{items:[{id:7,text:'Hello there',people:['Ada','You'],project:'osiris',at:'2026-12-23T00:00:00Z',asks:true}]},
 since:{since:'2026-12-23T00:00:00Z',projects:[{project:'osiris',commits:3,decisions:1,closed:0},{project:'cdking',commits:0,decisions:2,closed:1}]}};
D.loaded=true; D.filter='needs'; D.q=''; D.pile=''; D.page=0; D.size=12; D.sort='age'; D.ticked=new Set(); D.text={}; D.drafts={};
const ctx={live:{sessions:{s1:{children:[{id:'h1',kind:'helper',name:'Reviewer',running:true},{id:'c1',kind:'shell',name:'npm test',running:false}]}}},sessions:[{id:'s1',name:'Ra',project:'osiris'}]};
"""


@needs_node
def test_needs_you_puts_who_is_blocked_first_then_questions_then_failures_and_keeps_default_ones_apart() -> None:
    got = _run(_DATA + """
      D.scope={kind:'global'}; const rows=d.detRowsFor(D,ctx).map(r=>r.raw.id);
      D.filed=true; const filed=d.detRowsFor(D,ctx).map(r=>r.raw.id); D.filed=false;
      return {rows,filed,counts:d.detCounts(D,ctx)};""")
    assert got["rows"] == ["s1", "t2", "5", "f1"]  # blocked, then the two questions oldest first, then the failure
    assert got["filed"] == ["t1"] and got["counts"]["needs"] == 4   # a thread that is yours only by default is never in the count


@needs_node
def test_the_same_rows_in_every_scope_narrowed_by_project_or_agent() -> None:
    got = _run(_DATA + """
      const at=(sc)=>{D.scope=sc; return {needs:d.detRowsFor(Object.assign({},D,{filter:'needs'}),ctx).map(r=>r.raw.id),
        helpers:d.detRowsFor(Object.assign({},D,{filter:'helpers'}),ctx).length, commands:d.detRowsFor(Object.assign({},D,{filter:'commands'}),ctx).length,
        happened:d.detRowsFor(Object.assign({},D,{filter:'happened'}),ctx).map(r=>r.title)}};
      return {global:at({kind:'global'}), project:at({kind:'project',id:'monsterhouse'}), agent:at({kind:'agent',id:'s1',name:'Ra'})};""")
    assert got["global"]["helpers"] == 1 and got["global"]["commands"] == 1 and len(got["global"]["happened"]) == 4
    assert got["project"]["needs"] == ["5"] and got["project"]["helpers"] == 0 and got["project"]["happened"] == []
    assert got["agent"]["needs"] == ["s1"] and got["agent"]["helpers"] == 1


@needs_node
def test_a_row_names_its_project_in_global_its_agent_in_a_project_and_neither_in_an_agent() -> None:
    page = _run(_DATA + """
      D.scope={kind:'global'}; D.filter='work'; const g=d.detHtml(D,ctx,Date.now());
      D.scope={kind:'project',id:'osiris'}; const p=d.detHtml(D,ctx,Date.now());
      D.scope={kind:'agent',id:'a',name:'Ada'}; const a=d.detHtml(D,ctx,Date.now());
      return {g,p,a};""")
    who = lambda h: h.split("det-who")[1].split("</span>")[0]  # noqa: E731
    assert "cdking" in who(page["g"]) and "Bo" in who(page["g"])
    assert who(page["p"]).endswith("Bo") and "cdking" not in who(page["p"])
    assert who(page["a"]).strip('">') == ""


@needs_node
def test_the_list_fits_pages_say_where_you_are_and_the_five_piles_are_filters() -> None:
    got = _run(_DATA + """
      D.scope={kind:'project',id:'x'}; D.filter='work'; D.size=1;
      const p1=d.detHtml(D,ctx,Date.now()); D.page=1; const p2=d.detHtml(D,ctx,Date.now());
      D.page=0; D.pile='old'; D.size=12; const old=d.detHtml(D,ctx,Date.now());
      return {p1,p2,old};""")
    assert "1 to 1 of 2" in got["p1"] and "2 to 2 of 2" in got["p2"] and got["p1"].count("det-row") == 1 + got["p1"].count("det-row on")
    assert "Being worked on" in got["p1"] and "Old, nobody owns it" in got["p1"] and "1 to 1 of 1" in got["old"]


@needs_node
def test_filters_carry_counts_and_the_lower_part_shows_the_whole_text_with_its_acts_once() -> None:
    page = _run(_DATA + """
      D.scope={kind:'global'}; D.filter='needs'; D.sel='n:thread:t2'; D.text['n:thread:t2']={text:'The whole of it, all the words.'};
      return d.detHtml(D,ctx,Date.now());""")
    for name in ("Needs you", "Work", "Mail", "Helpers", "Commands", "Happened"):
        assert name in page
    assert "The whole of it, all the words." in page and page.count('data-det-act="close"') == 1
    assert "Merge with yours" in page and "Filed under you" in page and "Team" not in page


def test_the_address_says_what_is_open_and_the_page_never_names_a_harness() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("function talkAddressPush(", "function talkApplyAddress(", "window.addEventListener('popstate'", "?open="[:0] + "q.set('open'"):
        assert part in talk, part
    assert "new URLSearchParams(search || '').get('open')" in (_STATIC / "surfaces.js").read_text()  # the bare address starts at Agents
    for name in ("details.js", "merge.js"):
        src = (_STATIC / name).read_text()
        assert "Claude Code" not in src and "claude" not in src.lower(), name
    head = talk.split("function talkHeadHtml(", 1)[1].split("function talkBoxHtml(", 1)[0]
    assert "Claude Code" not in head and "Open on the web" in head
