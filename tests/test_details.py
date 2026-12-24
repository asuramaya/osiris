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
    assert got["global"]["helpers"] == 1 and got["global"]["commands"] == 1 and got["global"]["happened"] == []
    assert got["project"]["needs"] == ["5"] and got["project"]["helpers"] == 0 and got["project"]["happened"] == []
    assert got["agent"]["needs"] == ["s1"] and got["agent"]["helpers"] == 1


@needs_node
def test_a_row_names_its_project_in_global_its_agent_in_a_project_and_neither_in_an_agent() -> None:
    page = _run(_DATA + """
      D.scope={kind:'global'}; D.filter='work'; const g=d.detHtml(D,ctx,Date.now());
      D.scope={kind:'project',id:'osiris'}; const p=d.detHtml(D,ctx,Date.now());
      D.scope={kind:'agent',id:'a',name:'Ada'}; const a=d.detHtml(D,ctx,Date.now());
      return {g,p,a};""")
    who = lambda h: h.split("dr-who")[1].split("</span>")[0]  # noqa: E731
    assert "cdking" in who(page["g"]) or "osiris" in who(page["g"])
    assert "cdking" not in who(page["p"]) and "Ada" in who(page["p"]) + who(page["p"].split("dr-who", 1)[1])
    assert who(page["a"]).strip('">') == ""


@needs_node
def test_a_group_alone_has_the_pages_that_fit_the_height_and_the_piles_as_subheadings() -> None:
    got = _run(_DATA + """
      D.scope={kind:'project',id:'x'}; D.filter='work'; D.size=1;
      const p1=d.detHtml(D,ctx,Date.now()); D.page=1; const p2=d.detHtml(D,ctx,Date.now());
      D.page=0; D.size=12; const all=d.detHtml(D,ctx,Date.now());
      return {p1,p2,all};""")
    assert got["p1"].count('<li class="dr') == 1 and "1 more" in got["p1"] and "newer" not in got["p1"]
    assert "newer" in got["p2"] and " more</button>" not in got["p2"] and "data-det-back" in got["p1"]
    assert "Waiting for someone" in got["all"] and "Old, nobody owns it" in got["all"] and "dg-sub" in got["all"]
    assert "data-det-filter" not in got["all"] and "data-det-find" not in got["all"] and "data-det-sort" not in got["all"]


@needs_node
def test_the_overview_is_groups_with_three_rows_a_number_and_n_more_and_an_empty_group_is_not_drawn() -> None:
    got = _run(_DATA + """
      D.scope={kind:'global'}; D.filter='';
      const page=d.detHtml(D,ctx,Date.now());
      D.scope={kind:'agent',id:'s1',name:'Ra'}; const agent=d.detHtml(D,ctx,Date.now());
      D.data.needs=[]; D.data.work={items:[]}; D.data.mail={items:[]}; D.data.since={projects:[]}; ctx.live={sessions:{}};
      D.scope={kind:'global'}; const none=d.detHtml(D,ctx,Date.now());
      return {page,agent,none};""")
    order = [got["page"].index(f'data-group="{g}"') for g in ("needs", "work", "mail", "running")]
    assert order == sorted(order) and 'data-group="lineage"' not in got["page"]
    assert "1 more" in got["page"] and got["page"].count('data-det-open="n:') == 3   # four need you: three shown, one more
    assert "Lineage" not in got["page"].split("dg-n")[0] and "For you" in got["page"] and "Between agents" in got["page"] and "Automatic" in got["page"]
    assert 'data-group="running"' not in got["none"] and "nothing else is going on" in got["none"]


@needs_node
def test_an_open_item_shows_its_whole_text_and_its_acts_once_with_later_and_you_decide_refused_by_the_server() -> None:
    page = _run(_DATA + """
      D.scope={kind:'global'}; D.filter='needs'; D.sel='n:thread:t2'; D.text['n:thread:t2']={text:'The whole of it, all the words.'};
      D.data.needs[1].decide={ok:false,why:'Its words suggest deleting, so only you should decide.'};
      D.data.needs[1].back_again={why:'its time came',was:'until this evening'};
      D.laterFor='n:thread:t2';
      return d.detHtml(D,ctx,Date.now());""")
    assert "The whole of it, all the words." in page and page.count('data-det-act="close"') == 1
    assert 'data-det-act="later"' in page and 'data-det-act="decide"' in page and 'data-det-act="answer"' not in page.split("dr-in")[0]
    assert "only you should decide" in page and 'aria-disabled="true"' in page
    assert "back again" in page and "Back again: its time came" in page
    for w in ("This evening", "Tomorrow morning", "Next week", "When it changes"):
        assert w in page
    assert "Merge with yours" in page and "Team" not in page and "Filed under you" not in page
    assert page.count("data-det-open=") == 4   # one item is open in place; the rest stay as rows


@needs_node
def test_old_addresses_still_land_and_the_short_age_is_the_shortest_true_one() -> None:
    got = _run(_DATA + """
      const now=Date.parse('2026-12-24T00:00:00Z');
      return {a:[d.detGroupOf('helpers'),d.detGroupOf('commands'),d.detGroupOf('mail'),d.detGroupOf('zzz')],
        ages:['2026-11-16T00:00:00Z','2026-12-23T23:56:00Z','2026-12-23T21:00:00Z','2026-12-23T23:59:50Z'].map(t=>d.detShortAgo(t,now))};""")
    assert got["a"] == ["running", "running", "mail", ""] and got["ages"] == ["38d", "4m", "3h", "now"]


@needs_node
def test_an_item_opened_from_the_overview_is_found_again_so_its_acts_work() -> None:
    got = _run(_DATA + """
      D.scope={kind:'global'}; D.filter=''; D.sel='n:thread:t2';
      const here=d.detRowsFor(Object.assign({},D,{filter:'needs'}),ctx).map(r=>r.key);
      return {here, group:d.detGroupOfKey('w:w1'), cur:(typeof d.detCurrent==='function')?d.detCurrent().key:null};""")
    assert "n:thread:t2" in got["here"] and got["group"] == "work" and got["cur"] == "n:thread:t2"


@needs_node
def test_a_file_opens_in_place_of_the_groups_text_with_the_line_picture_or_folder() -> None:
    got = _run(_DATA + """
      const f=(data,extra)=>d.detHtml(Object.assign({},D,{file:Object.assign({path:'/home/a/b/x.py',line:42,data},extra||{})}),ctx,Date.now());
      return {text:f({kind:'text',name:'x.py',path:'/home/a/b/x.py',size:2048,text:'a\\nb\\n<c>\\n',page:1,pages:3,first_line:40,line:42}), p1:f({kind:'text',name:'x.py',path:'/p/x.py',text:'one\\ntwo',page:0,pages:1,first_line:1}),
        late:f({kind:'text',name:'x.py',path:'/p/x.py',text:'one',page:1,pages:2}), big:f({kind:'text',name:'x.py',path:'/p/x.py',text:'one',page:0,pages:9,first_line:null}), image:f({kind:'image',name:'a.png',path:'/p/a.png',image_url:'/sessions/j/file?raw=1&path=1'}),
        folder:f({kind:'folder',name:'b',path:'/home/a/b',hidden:2,entries:[{name:'x.py',kind:'file',size:2048},{name:'sub',kind:'folder'},{name:'l',kind:'broken'}]}),
        missing:f({kind:'missing',name:'x'}), refused:f({kind:'not_shown',name:'.env',why:'It holds a password.'}), loading:f(null), failed:f(null,{error:'The console did not answer'})};""")
    assert 'data-n="42"' in got["text"] and "df-line hit" in got["text"] and "&lt;c&gt;" in got["text"] and "Part 2 of 3" in got["text"] and "Earlier part" in got["text"] and "Later part" in got["text"]
    assert "Copy path" in got["text"] and "2 KB" in got["text"] and "data-det-fileback" in got["text"] and "Open in the editor" not in got["text"]
    assert 'data-n="1"' in got["p1"] and "Part" not in got["p1"] and 'data-n=' not in got["late"] and "plain" in got["late"] and 'data-n=' not in got["big"]
    assert 'data-talk-img="/sessions/j/file?raw=1&amp;path=1"' in got["image"]
    assert got["folder"].count("data-det-file=") == 3 and 'data-det-file="/home/a/b/sub"' in got["folder"] and "sub/" in got["folder"] and "Up one folder" in got["folder"] and "2 left out on purpose" in got["folder"]
    assert "not there any more" in got["missing"] and "holds a password" in got["refused"] and "Loading" in got["loading"] and "Try again" in got["failed"]


@needs_node
def test_a_head_number_agrees_with_its_rows_and_more_and_a_slow_answer_does_not_hold_the_rest_back() -> None:
    got = _run(_DATA + """
      const kids=[]; for(let i=0;i<5;i++) kids.push({id:'h'+i,kind:'helper',name:'Helper '+i,running:i<4});
      const c2={live:{sessions:{s1:{children:kids}}},sessions:[{id:'s1',name:'Ra',project:'osiris'}]};
      D.scope={kind:'global'}; D.filter='';
      const over=d.detHtml(D,c2,Date.now());
      D.filter='running'; const alone=d.detHtml(D,c2,Date.now());
      D.filter=''; D.data={work:D.data.work}; D.loaded=true; D.pending=3; const part=d.detHtml(D,c2,Date.now());
      return {over,alone,part};""")
    run = got["over"].split('data-group="running"')[1].split("</section>")[0]
    assert '<span class="dg-n">4</span>' in run and "1 more" in run and "Helper 4" not in run     # 4 run: three shown, one more
    assert '<span class="dg-n">5</span>' in got["alone"] and "Finished" in got["alone"]            # alone: all that is listed
    assert 'data-group="work"' in got["part"] and 'data-group="needs"' not in got["part"] and "Loading more" in got["part"]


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


@needs_node
def test_an_overtaken_reading_is_not_waited_for_and_a_refresh_says_nothing() -> None:
    """'Loading more' once stayed for ever: a refresh overtook the first reading, whose requests
    were counted and never counted back."""
    got = _run("""
const waiting=[];globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.netJson=()=>new Promise(ok=>waiting.push(ok));
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false});
const a=d.detLoad(),b=d.detLoad();const both=D.pending;
waiting.slice(0,4).forEach(ok=>ok({items:[]}));await a;const overtaken=D.pending;
waiting.slice(4).forEach(ok=>ok({items:[]}));await b;const done=D.pending;
d.detLoad();return {both,overtaken,done,refresh:D.pending,whole:D.whole};""")
    assert got == {"both": 4, "overtaken": 4, "done": 0, "refresh": 0, "whole": True}


@needs_node
def test_work_stands_newest_activity_first_and_its_head_counts_the_quiet_ones() -> None:
    got = _run(_DATA + """
      const iso=(d)=>new Date(Date.now()-d*86400000).toISOString();
      D.data.work={items:[{id:'a',title:'Quiet yours',pile:'yours',project:'p',who:'A',opened:iso(160),touched:iso(100),can:['close']},
        {id:'b',title:'Recent working',pile:'working',project:'p',who:'B',opened:iso(50),touched:iso(1),can:['close']},
        {id:'c',title:'Middle waiting',pile:'waiting',project:'p',who:'C',opened:iso(60),touched:iso(5),can:['close']}]};
      D.scope={kind:'global'}; D.filter='';
      const over=d.detHtml(D,ctx,Date.now()); D.filter='work'; const alone=d.detHtml(D,ctx,Date.now());
      return {over,alone};""")
    work = got["over"].split('data-group="work"')[1].split("</section>")[0]
    assert work.index("Recent working") < work.index("Middle waiting") < work.index("Quiet yours")   # newest activity first
    assert "1 quiet for over 30 days" in work and '<span class="dg-n">3</span>' in work
    assert "dg-sub" in got["alone"] and got["alone"].index("Quiet yours") < got["alone"].index("Recent working")   # alone, the piles stay: yours first


@needs_node
def test_the_folded_rows_of_needs_you_are_on_every_page_and_the_pager_counts_what_is_left() -> None:
    got = _run(_DATA + """
      D.data.needs=D.data.needs.concat([{source:'note',id:'n1',title:'Filing suggestions',project:'osiris',since:'2026-12-01T00:00:00Z',folded:true,acts:[]}]);
      D.scope={kind:'global'}; D.filter='needs'; D.size=2; D.page=0; const p0=d.detHtml(D,ctx,Date.now()); D.page=1; const p1=d.detHtml(D,ctx,Date.now());
      D.filter=''; const over=d.detHtml(D,ctx,Date.now());
      return {p0,p1,over};""")
    assert "Filing suggestions" in got["p0"] and "Filing suggestions" in got["p1"] and "Filing suggestions" in got["over"]
    assert "2 more</button>" in got["p0"] and "newer" in got["p1"]       # four need you, folded one apart: two shown, two to come


@needs_node
def test_running_leaves_unnamed_commands_out_of_the_overview_and_counts_honestly_and_other_cuts() -> None:
    got = _run(_DATA + """
      const kids=[{id:'a',kind:'shell',name:'Running tests',running:true,command:'pytest -q'},{id:'b',kind:'shell',name:'Running a script',running:true,generic:true,command:'J=/tmp/x; nice -n 10 python3 -m pytest   -q'},
        {id:'c',kind:'helper',name:'Reviewer',running:true},{id:'d',kind:'shell',name:'Running a script',running:true,generic:true,command:'bash wait.sh 1'},{id:'e',kind:'shell',name:'Waiting a moment',running:true}];
      const c2={live:{sessions:{s1:{children:kids}}},sessions:[{id:'s1',name:'Ra',project:'osiris'}]};
      D.scope={kind:'global'}; D.filter=''; const over=d.detHtml(D,c2,Date.now()); D.filter='running'; const alone=d.detHtml(D,c2,Date.now());
      D.data.needs.forEach(n=>{n.who='cron:at_home'}); D.scope={kind:'project',id:'osiris'}; D.filter='needs'; const needs=d.detHtml(D,c2,Date.now());
      D.scope={kind:'agent',id:'s1',name:'Ra'}; D.filter='happened'; const happened=d.detRowsFor(D,c2).length;
      D.scope={kind:'global'}; D.filter='mail';
      D.data.mail={items:[{id:1,text:'Same words',people:['Jenny'],at:'2026-12-20T00:05:00Z',count:1},{id:2,text:'Same words',people:['Jenny'],at:'2026-12-20T00:00:00Z',count:13},{id:3,text:'Other',people:['Jenny'],at:'2026-12-22T00:00:00Z',count:1}]};
      return {over,alone,needs,happened,mail:d.detRowsFor(D,c2).map(r=>r.raw.id)};""")
    run = got["over"].split('data-group="running"')[1].split("</section>")[0]
    assert '<span class="dg-n">5</span>' in run and "Running a script" not in run and "dr-cmd" not in run and "2 more</button>" in run
    assert "Running tests" in run and "Reviewer" in run and "Waiting a moment" in run
    assert got["alone"].count("Running a script") == 2 and "J=/tmp/x; nice -n 10 python3 -m pytest -q" in got["alone"]
    assert "cron:at_home" not in got["needs"] and "Automatic check" in got["needs"]
    assert got["happened"] == 0 and sorted(got["mail"]) == [2, 3]


@needs_node
def test_one_conversation_is_one_row_everywhere_and_the_mail_number_is_the_servers() -> None:
    got = _run(_DATA + """
      D.data.mail={waiting:21,items:[{id:1,text:'Same words',people:['Jenny'],at:'2026-12-24T05:59:00Z',count:1,waiting:1,project:null},{id:2,text:'Same words',people:['Jenny'],at:'2026-12-24T05:58:00Z',count:13,waiting:12,project:'monsterhouse'}]};
      D.scope={kind:'global'}; D.filter='';
      const rows=d.detRowsFor(Object.assign({},D,{filter:'mail'}),ctx).map(r=>r.raw.id);
      const html=d.detHtml(D,ctx,Date.now());
      return {rows, one:d.detOneRowEach(D.data.mail.items).map(m=>m.id), html};""")
    assert got["rows"] == [2] and got["one"] == [2]                      # the exchange stays, the single letter of the same words goes
    head = got["html"].split('data-group="mail"')[1].split("</h3>")[0]
    assert '<span class="dg-n">21</span>' in head                         # the server's number, not the rows' (a deduped row holds many unread)


@needs_node
def test_a_letter_is_folded_only_when_nothing_is_lost() -> None:
    got = _run(_DATA + """
      const at='2026-12-24T05:58:00Z', long={id:2,text:'Same words',people:['Jenny'],at,count:13,waiting:12};
      const one=(o)=>d.detOneRowEach([Object.assign({id:1,text:'Same words',people:['Jenny'],at,count:1,waiting:1},o),long]);
      return {folded:one({}), asks:one({asks:true}).length, later:one({at:'2026-12-24T09:00:00Z'}).length,
        other:one({text:'Same words, and more'}).length, thread:one({count:2}).length};""")
    assert [r["id"] for r in got["folded"]] == [2]
    assert got["folded"][0]["also"] == [1] and got["folded"][0]["waiting"] == 13
    assert (got["asks"], got["later"], got["other"], got["thread"]) == (2, 2, 2, 2)
