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
  need('thread','t2','Needs you thread','osiris',{label:'Needs you',since:'2026-12-22T00:00:00Z'}),
  need('request','5','A request to answer','alpha',{since:'2026-12-23T00:00:00Z',acts:['answer']}),
  need('session','s1','Cy needs your input','osiris',{label:'Waiting',session:'s1',since:'2026-12-23T12:00:00Z',acts:['send']}),
  need('failure','f1','A job failed','osiris',{label:'Failed',since:'2026-12-21T00:00:00Z'})],
 work:{items:[{id:'w1',title:'Open thing',pile:'waiting',project:'osiris',who:'Ada',opened:'2026-12-01T00:00:00Z',can:['close']},{id:'w2',title:'Other thing',pile:'old',project:'cdking',who:'Bo',opened:'2026-11-01T00:00:00Z',can:['close']}]},
 mail:{items:[{id:7,text:'Hello there',people:['Ada','You'],project:'osiris',at:'2026-12-23T00:00:00Z',asks:true}]},
 since:{since:'2026-12-23T00:00:00Z',projects:[{project:'osiris',commits:3,decisions:1,closed:0},{project:'cdking',commits:0,decisions:2,closed:1}]}};
D.loaded=true; D.filter='needs'; D.size=12; D.text={}; D.drafts={};
const ctx={live:{sessions:{s1:{children:[{id:'h1',kind:'helper',name:'Reviewer',running:true},{id:'c1',kind:'shell',name:'npm test',running:false}]}}},sessions:[{id:'s1',name:'Cy',project:'osiris'}]};
"""


@needs_node
def test_needs_you_puts_who_is_blocked_first_then_questions_then_failures_and_keeps_default_ones_apart() -> None:
    got = _run(_DATA + """
      D.scope={kind:'global'}; const rows=d.detRowsFor(D,ctx).map(r=>r.raw.id);
      D.filed=true; const filed=d.detRowsFor(D,ctx).map(r=>r.raw.id); D.filed=false;
      return {rows,filed};""")
    assert got["rows"] == ["s1", "t2", "5", "f1"]  # blocked, then the two questions oldest first, then the failure
    assert got["filed"] == ["t1"]   # a thread that is yours only by default is never in the count


@needs_node
def test_the_same_rows_in_every_scope_narrowed_by_project_or_agent() -> None:
    got = _run(_DATA + """
      const at=(sc)=>{D.scope=sc; return {needs:d.detRowsFor(Object.assign({},D,{filter:'needs'}),ctx).map(r=>r.raw.id),
        helpers:d.detRowsFor(Object.assign({},D,{filter:'helpers'}),ctx).length, commands:d.detRowsFor(Object.assign({},D,{filter:'commands'}),ctx).length,
        happened:d.detRowsFor(Object.assign({},D,{filter:'happened'}),ctx).map(r=>r.title)}};
      return {global:at({kind:'global'}), project:at({kind:'project',id:'alpha'}), agent:at({kind:'agent',id:'s1',name:'Cy'})};""")
    assert got["global"]["helpers"] == 1 and got["global"]["commands"] == 1 and got["global"]["happened"] == []
    assert got["project"]["needs"] == ["5"] and got["project"]["helpers"] == 0 and got["project"]["happened"] == []
    assert got["agent"]["needs"] == ["s1"] and got["agent"]["helpers"] == 1


@needs_node
def test_the_short_age_is_the_shortest_true_one() -> None:
    got = _run(_DATA + """
      const now=Date.parse('2026-12-24T00:00:00Z');
      return {ages:['2026-11-16T00:00:00Z','2026-12-23T23:56:00Z','2026-12-23T21:00:00Z','2026-12-23T23:59:50Z'].map(t=>d.detShortAgo(t,now))};""")
    assert got["ages"] == ["38d", "4m", "3h", "now"]


@needs_node
def test_an_item_opened_from_the_overview_is_found_again_so_its_acts_work() -> None:
    got = _run(_DATA + """
      D.scope={kind:'global'}; D.filter=''; D.sel='n:thread:t2';
      const here=d.detRowsFor(Object.assign({},D,{filter:'needs'}),ctx).map(r=>r.key);
      return {here, group:d.detGroupOfKey('w:w1'), cur:(typeof d.detCurrent==='function')?d.detCurrent().key:null};""")
    assert "n:thread:t2" in got["here"] and got["group"] == "work" and got["cur"] == "n:thread:t2"


@needs_node
def test_a_file_is_drawn_as_text_with_the_line_a_picture_or_a_folder() -> None:
    got = _run("""const F=require(process.cwd()+'/src/ui/static/files.js');const f=(data,extra)=>F.filesFileHtml(Object.assign({path:'/home/a/b/x.py',job:'j',line:42,data},extra||{}));
      return {text:f({kind:'text',name:'x.py',path:'/home/a/b/x.py',size:2048,text:'a\\nb\\n<c>\\n',page:1,pages:3,first_line:40,line:42}), p1:f({kind:'text',path:'/p/x.py',text:'one\\ntwo',page:0,pages:1,first_line:1}),
        late:f({kind:'text',path:'/p/x.py',text:'one',page:1,pages:2}), big:f({kind:'text',path:'/p/x.py',text:'one',page:0,pages:9,first_line:null}), image:f({kind:'image',path:'/p/a.png',image_url:'/sessions/j/file?raw=1&path=1'}),
        folder:f({kind:'folder',name:'b',path:'/home/a/b',hidden:2,entries:[{name:'x.py',kind:'file',size:2048},{name:'sub',kind:'folder'},{name:'l',kind:'broken'}]}), pdf:f({kind:'pdf',path:'/p/a.pdf'}),
        missing:f({kind:'missing',name:'x'}), refused:f({kind:'not_shown',name:'.env',why:'It holds a password.'}), loading:f(null), failed:f(null,{error:'The console did not answer'})};""")
    assert 'data-n="42"' in got["text"] and "df-line hit" in got["text"] and "&lt;c&gt;" in got["text"] and "Part 2 of 3" in got["text"] and "Earlier part" in got["text"] and "Next part" in got["text"]
    assert 'data-n="1"' in got["p1"] and "Part" not in got["p1"] and 'data-n=' not in got["late"] and "plain" in got["late"] and 'data-n="1"' in got["big"]
    assert 'data-talk-img="/sessions/j/file?raw=1&amp;path=1"' in got["image"] and "download=1" in got["pdf"]
    assert got["folder"].count("data-fv-go=") == 2 and 'data-fv-go="/home/a/b/sub"' in got["folder"] and "sub/" in got["folder"] and "2 left out on purpose" in got["folder"]
    assert "not there any more" in got["missing"] and "holds a password" in got["refused"] and "Loading" in got["loading"] and "Try again" in got["failed"]


@needs_node
def test_a_tab_that_was_clicked_stays_when_the_address_asked_for_another_one() -> None:
    """The tab of the address is taken up when the first reading ends, which on a busy computer is seconds later."""
    got = _run("""globalThis.DET=D;globalThis.detPaint=()=>{};const S=require(process.cwd()+'/src/ui/static/side.js');
      D.want={f:null};S.sideGo('files');return {want:D.want,filter:D.filter};""")
    assert got == {"want": None, "filter": "files"}


def test_the_address_says_what_is_open_and_the_page_never_names_a_harness() -> None:
    talk = (_STATIC / "conversation.js").read_text()
    for part in ("function talkAddressPush(", "function talkApplyAddress(", "window.addEventListener('popstate'", "?open="[:0] + "q.set('open'"):
        assert part in talk, part
    assert "q.get('open')" in (_STATIC / "surfaces.js").read_text()  # the bare address starts at Agents
    for name in ("details.js", "side.js", "merge.js"):
        src = (_STATIC / name).read_text()
        assert "Claude Code" not in src and "claude" not in src.lower(), name
    head = talk.split("function talkHeadHtml(", 1)[1].split("function talkBoxHtml(", 1)[0]
    assert "Claude Code" not in head and "Open on the web" in head


@needs_node
def test_a_second_reading_shares_the_requests_of_the_first_and_a_refresh_says_nothing() -> None:
    """'Loading more' once stayed for ever: a refresh overtook the first reading, whose requests were counted and
    never counted back. Now the second asker takes the answers of the first: each thing is asked once."""
    got = _run("""
const waiting=[];globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.netJson=()=>new Promise(ok=>waiting.push(ok));
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false});
d.detForget();
const a=d.detLoad(),b=d.detLoad();const both=D.pending, asked=waiting.length;
waiting.forEach(ok=>ok({items:[]}));await a;await b;const done=D.pending;
d.detLoad();return {both,asked,done,refresh:D.pending,whole:D.whole};""")
    assert got == {"both": 3, "asked": 3, "done": 0, "refresh": 0, "whole": True}      # three reads for two askers: the needs, the open tab's list, the Messages number


@needs_node
def test_one_conversation_is_one_row_everywhere() -> None:
    got = _run(_DATA + """
      D.data.mail={waiting:21,items:[{id:1,text:'Same words',people:['Dee'],at:'2026-12-24T05:59:00Z',count:1,waiting:1,project:null},{id:2,text:'Same words',people:['Dee'],at:'2026-12-24T05:58:00Z',count:13,waiting:12,project:'alpha'}]};
      D.scope={kind:'global'}; D.filter='';
      const rows=d.detRowsFor(Object.assign({},D,{filter:'mail'}),ctx).map(r=>r.raw.id);
      return {rows, one:d.detOneRowEach(D.data.mail.items).map(m=>m.id)};""")
    assert got["rows"] == [2] and got["one"] == [2]                      # the exchange stays, the single letter of the same words goes


@needs_node
def test_a_letter_is_folded_only_when_nothing_is_lost() -> None:
    got = _run(_DATA + """
      const at='2026-12-24T05:58:00Z', long={id:2,text:'Same words',people:['Dee'],at,count:13,waiting:12};
      const one=(o)=>d.detOneRowEach([Object.assign({id:1,text:'Same words',people:['Dee'],at,count:1,waiting:1},o),long]);
      return {folded:one({}), asks:one({asks:true}).length, later:one({at:'2026-12-24T09:00:00Z'}).length,
        other:one({text:'Same words, and more'}).length, thread:one({count:2}).length};""")
    assert [r["id"] for r in got["folded"]] == [2]
    assert got["folded"][0]["also"] == [1] and got["folded"][0]["waiting"] == 13
    assert (got["asks"], got["later"], got["other"], got["thread"]) == (2, 2, 2, 2)


@needs_node
def test_a_quiet_refresh_reads_what_the_open_tab_shows_and_the_messages_number_every_fourth_time() -> None:
    got = _run("""
let asked=[];globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.sideTab=()=>'work';
globalThis.netJson=async u=>{asked.push(u.split('?')[0]);return {items:[]};};
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false,due:false,beat:0});
d.detForget();const rounds=[];await d.detLoad(true);rounds.push(asked);
for(let i=0;i<4;i++){asked=[];d.detForget();await d.detLoad(true);rounds.push(asked);}
asked=[];d.detForget();const whole=d.detLoad();const started=asked.slice();asked=[];await d.detLoad(true);await whole;rounds.push(started,asked);
return rounds;""")
    whole = ["/needs", "/work", "/messages"]
    assert got[0] == whole                                 # nothing was read yet: the needs, the open tab, the number of the Messages tab (never the History)
    assert got[1:5] == [["/work"], ["/work"], ["/work"], whole]
    assert got[5] == ["/needs", "/work"] and got[6] == []   # the number was read already (it is read again every fourth time)               # a quiet one that overtakes a whole reading asks for nothing again: it takes the answers of the first


@needs_node
def test_an_agent_whose_name_is_not_read_yet_is_not_asked_about_by_its_number() -> None:
    got = _run("""
const asked=[];globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.homeLoad=()=>{};globalThis.HOME_DATA=null;
globalThis.netJson=async u=>{asked.push(u);return {items:[]};};
Object.assign(D,{scope:{kind:'agent',id:'ab12',name:'ab12'},data:{},whole:false,loaded:false});
await d.detLoad();const before=asked.length;
globalThis.HOME_DATA={sessions:[]};D.scope.name='Ada';await d.detLoad();
return {before,after:asked.filter(u=>u.includes('ab12')).length,asked:asked.length};""")
    assert got == {"before": 0, "after": 0, "asked": 3}


@needs_node
def test_a_project_page_pile_counts_the_rows_it_shows_and_points_nowhere() -> None:
    got = _run("""
const c=require(CREW);
const item=(id)=>({id,title:'Piece '+id,pile:'working',project:'osiris',who:'Cy',opened:'2026-12-23T00:00:00Z',touched:'2026-12-23T00:00:00Z',can:[]});
const work={piles:[{key:'working',name:'Going on',count:9}],items:[item('a'),item('b')]};
const html=c.crewWorkHtml(work,{undo:null,busy:{},said:{},open:{}},Date.parse('2026-12-24T00:00:00Z'));
return {more:/more are|under Needs you/.test(html),rows:(html.match(/<li/g)||[]).length,head:/Going on <span class="talk-when">(\\d+)</.exec(html)};""".replace("CREW", json.dumps(str(_STATIC / "crew.js"))))
    assert got["more"] is False and got["rows"] == 2 and got["head"][1] == "2", got


@needs_node
def test_another_place_starts_with_nothing_of_the_one_before_and_what_was_read_there_comes_from_the_page_keeper() -> None:
    got = _run("""
globalThis.document={querySelector:()=>null,getElementById:()=>null};
Object.assign(D,{scope:{kind:'project',id:'osiris'},data:{work:{items:[{id:'w1'}]},counted:true},whole:true});
d.detReset({kind:'global'});const away={work:D.data.work||null,loaded:D.loaded,whole:D.whole};
d.detReset({kind:'project',id:'osiris'});const back={work:D.data.work||null,loaded:D.loaded,whole:D.whole};
return {away,back};""")
    assert got["away"] == got["back"] == {"work": None, "loaded": False, "whole": False}     # nothing is copied by the panel itself


@needs_node
def test_a_held_list_shown_at_once_never_shows_what_waits_for_the_person_as_still_open() -> None:
    got = _run("""
globalThis.document={querySelector:()=>null,getElementById:()=>null,addEventListener(){}};
const h=require(HELD);globalThis.heldRead=h.heldRead;globalThis.netJson=async()=>({items:[]});
const item=(id,pile)=>({id,pile});
const url='/work?limit=500';
h.heldPut(url,{items:[item('a','working'),item('b','yours'),item('c','waiting')]});
const waiting={};globalThis.netFetch=(u)=>new Promise(ok=>{waiting[u]=()=>ok({ok:true,text:async()=>JSON.stringify(/^\\/work/.test(u)?{items:[item('a','working'),item('d','working')]}:{items:[]})});});
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false});d.detForget();
const a=d.detLoad();await new Promise(r=>setImmediate(r));
const held=D.data.work.items.map(i=>i.id);
Object.values(waiting).forEach(f=>f());await a;
return {held,after:D.data.work.items.map(i=>i.id)};""".replace("HELD", json.dumps(str(_STATIC / "held.js"))))
    assert got == {"held": ["a", "c"], "after": ["a", "d"]}          # what waits for the person (b) is not shown from memory


@needs_node
def test_the_status_never_shows_only_the_beginning_of_the_words_shown_a_moment_ago() -> None:
    got = _run("""
const h=require(HARNESS);
const row=(line)=>({state:'working',says:{before:'',words:line,at:null,kind:'works'},at:'2026-12-26T10:00:00Z'});
const first=h.harnessSays('j1','',row('Osiris mail from Ada, answering the walk'));
const cut=h.harnessSays('j1','',row('Osiri'));
const next=h.harnessSays('j1','',row('Running a script'));
const lone=h.harnessSays('j2','',row('O'));
return {first:first.text,cut:cut.text,next:next.text,lone:lone.text};""".replace("HARNESS", json.dumps(str(_STATIC / "harness.js"))))
    assert got == {"first": "Osiris mail from Ada, answering the walk", "cut": "Osiris mail from Ada, answering the walk",
                   "next": "Running a script", "lone": ""}


@needs_node
def test_the_right_panels_list_stands_at_once_from_the_page_keeper_and_is_then_replaced_by_the_fresh_one() -> None:
    got = _run("""
const keep=[];globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.netJson=async()=>({items:[]});
let fresh;globalThis.heldRead=(url,draw)=>{if(/^\\/work/.test(url)){draw({items:['held']},true);return new Promise(ok=>{fresh=()=>{draw({items:['fresh']},false);ok({items:['fresh']});};});}return Promise.resolve({items:[]});};
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false});
d.detForget();
const a=d.detLoad();await new Promise(r=>setImmediate(r));
const at={work:D.data.work&&D.data.work.items.slice(),loaded:D.loaded};
fresh();await a;
return {at, after:D.data.work.items};""")
    assert got["at"] == {"work": ["held"], "loaded": True} and got["after"] == ["fresh"]


@needs_node
def test_an_answer_that_was_overtaken_never_paints_over_a_newer_one() -> None:
    got = _run("""
globalThis.document={querySelector:()=>null,getElementById:()=>null};
globalThis.netJson=async()=>({items:[]});
const slow=[];globalThis.heldRead=(url,draw)=>{if(!/^\\/work/.test(url))return Promise.resolve({items:[]});
  const n=slow.length;return new Promise(ok=>{slow.push(()=>{const v={items:[n?'new':'old']};draw(v,false);ok(v);});});};
Object.assign(D,{scope:{kind:'global'},data:{},pending:0,whole:false,loaded:false});
d.detForget();
const first=d.detLoad();await new Promise(r=>setImmediate(r));
const second=d.detLoad(true);await new Promise(r=>setImmediate(r));
slow[1]();await second;const mid=D.data.work.items.slice();
slow[0]();await first;
return {mid, last:D.data.work.items};""")
    assert got == {"mid": ["new"], "last": ["new"]}                 # the slow first answer arrived last and was not drawn
