# ruff: noqa: E501, E702
"""The right side: tabs at three levels, one page of entries at a time, an entry opened in place of the list."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _console, chromium_available  # noqa: F401
from tests.test_navigation_ui import _run as _browser

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


def _js(script: str) -> Any:
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", f"const s=require({json.dumps(str(_STATIC / 'side.js'))});const D=globalThis.DET;const NOW=Date.parse('2026-12-24T00:00:00Z');"
                      f"(async()=>{{{_DATA}{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_DATA = """
const need=(source,id,title,project,extra)=>Object.assign({source,id,title,project,who:null,since:'2026-12-20T00:00:00Z',acts:['close'],label:'Yours'},extra||{});
D.data={needs:[
  need('thread','t1','Nobody was asked this','osiris',{default_owner:true}),
  need('thread','t2','Which colour should it be?','osiris',{who:'Ada',label:'Needs you',acts:['answer','close','give','keep']}),
  need('session','s1','Cy needs your input','osiris',{label:'Waiting',session:'s1',text:'May I restart the box?',acts:['send']})],
 work:{items:[
  {id:'t1',title:'Nobody was asked this',pile:'yours',project:'osiris',who:null,opened:'2026-12-20T00:00:00Z',can:['close']},
  {id:'t2',title:'Which colour should it be?',pile:'yours',project:'osiris',who:'Ada',opened:'2026-12-01T00:00:00Z',can:['close']},
  {id:'w1',title:'Paint the gate',pile:'working',project:'osiris',who:'Cy',opened:'2026-12-23T00:00:00Z',can:['close','give','keep']},
  {id:'w2',title:'Order <b>paint</b>',pile:'waiting',project:'yard',who:'Bo',opened:'2026-12-23T00:00:00Z',can:['close']}]},
 mail:{waiting:9,items:[{id:7,text:'Hello there',people:['Ada','You'],project:'osiris',at:'2026-12-23T00:00:00Z',waiting:2},{id:8,text:'Older words',people:['Ada'],project:'osiris',at:'2026-12-22T00:00:00Z',waiting:1},{id:9,text:'From Bo',people:['Bo'],project:'yard',at:'2026-12-23T10:00:00Z',waiting:0}]},
 since:{since:'2026-12-23T00:00:00Z',projects:[{project:'osiris',commits:3,decisions:1,closed:0},{project:'yard',commits:0,decisions:0,closed:0}]}};
Object.assign(D,{loaded:true,filter:'work',size:8,sel:null,text:{},drafts:{},scope:{kind:'global'},base:{kind:'agent',id:'s1',name:'Cy',project:'osiris'}});
const ctx={live:{sessions:{s1:{children:[{id:'h1',kind:'helper',name:'Reviewer',running:true},{id:'c1',kind:'shell',name:'npm test',running:false}]}}},sessions:[{id:'s1',name:'Cy',project:'osiris',can:['send']}],startable:[{id:'seat:b',name:'Bo',project:'yard',last_worked:null}]};
const draw=()=>s.sideHtml(D,ctx,NOW);
"""


@needs_node
def test_work_starts_with_what_someone_asked_and_keeps_apart_what_nobody_asked() -> None:
    got = _js("""const w=s.sideWork(D,ctx); const first=draw().body; s.SIDE.part.work='waiting'; const old=draw().body;
      return {keys:Object.fromEntries(Object.entries(w).map(([k,v])=>[k,v.map(r=>r.key)])), first, old, tabs:s.sideTabsHtml(D,ctx)};""")
    assert got["keys"] == {"yours": ["n:session:s1", "n:thread:t2"], "working": ["w:w1"], "waiting": ["w:t1", "w:w2"], "finished": [], "off": []}
    assert "May I restart the box?" in got["first"] and "needs your input" not in got["first"]   # its own words, not the state
    assert "Nobody was asked this" not in got["first"] and "Nobody was asked this" in got["old"] and "nobody yet" in got["old"]   # it waits, and says nobody has it
    assert 'aria-label="2 for you" title="2 for you">2<' in got["tabs"] and "9 unread" not in got["tabs"]   # Messages are not a tab: their number stands at the Messages button
    assert "finished" not in got["first"] and "maybe done" not in got["first"]                       # an empty part is not drawn


@needs_node
def test_a_long_list_is_drawn_in_steps_as_its_end_comes_into_view_with_no_pager() -> None:
    got = _js("""D.data.work.items=[...Array(12)].map((_,i)=>({id:'x'+i,title:'Thing '+i,pile:'working',project:'osiris',who:'Cy',opened:'2026-12-23T00:00:00Z',can:[]})); D.data.needs=[]; s.SIDE.open['g:working:Cy']=true;
      s.SIDE.limit=5; const a=draw(), foot=s.sideFootHtml(D,a); s.SIDE.limit=100; const b=draw(); return {a:a.body,foot,more:a.more,b:b.body,bmore:b.more};""")
    assert got["a"].count("<li") == 5 and 'class="sd-end"' in got["a"] and got["more"] is True
    assert "data-side-turn" not in got["foot"] and " of 13" not in got["foot"] and " more" not in got["a"]
    assert got["b"].count("<li") == 13 and "sd-end" not in got["b"] and got["bmore"] is False


@needs_node
def test_an_opened_entry_takes_the_place_of_the_list_and_says_nothing_twice() -> None:
    got = _js("""const long='The gate needs a second coat of paint before the frost comes and the wood swells again: it was painted in spring. '+'More words. '.repeat(20);
      D.sel='w:w1'; D.text['w:w1']={text:long}; const work=draw(); D.sel='n:thread:t2'; D.data.needs[1].decide={ok:false,why:'Only you should decide.'}; const ask=draw(); D.sel='w:w2'; const hostile=draw();
      return {work:work.body,foot:work.foot,ask:ask.body,hostile:hostile.body,cut:s.sideSplit(long),short:s.sideSplit('Short.')};""")
    assert got["cut"][0].endswith("swells again") and got["cut"][1].startswith("it was painted") and got["short"] == ["Short.", ""]
    assert got["work"].count("second coat of paint") == 1 and "sd-list" not in got["work"] and "Back to the list" in got["foot"]
    assert 'data-tell="s1"' in got["work"] and "Tell Cy something about this" in got["work"]       # the agent that holds it can be written to
    assert 'data-tell' not in got["ask"] and 'placeholder="Answer Ada"' in got["ask"] and "Only you should decide." in got["ask"]
    for words in ("Done", "Later", "Give to someone else", "It still matters", "You decide"):
        assert got["ask"].count(f">{words}<") == 1, words
    assert "home-act" not in got["ask"] and "&lt;b&gt;paint" in got["hostile"] and "<b>paint" not in got["hostile"]


@needs_node
def test_mail_is_by_person_running_has_three_parts_and_history_reads_as_sentences() -> None:
    got = _js("""D.filter='mail'; const mail=draw().body; s.SIDE.person='Ada'; const ada=draw().body; s.SIDE.person=null; D.filter='running'; const run=draw().body; s.SIDE.part.running='start'; const off=draw().body;
      D.filter='history'; const all=draw().body; D.scope={kind:'agent',id:'s1',name:'Cy'}; D.data.lineage={total:30,rows:[{number:30,since:'2026-12-23T00:00:00Z',holds_now:true},{number:29,since:'2026-12-22T22:18:00Z',until:'2026-12-23T00:00:00Z',handoff:'STATE OF THE BOARD, Cy, 2026-12-25 13:40. Live = local main = a4c8d9db: the gate is painted and dry. More.'}]};
      const mine=draw(), foot=s.sideFootHtml(D,mine); return {mail,ada,run,off,all,mine:mine.body,foot,tab:s.sideTabsHtml(D,ctx)};""")
    assert got["mail"].count("data-side-person=") == 2 and got["mail"].index("From Bo") < got["mail"].index("Hello there") and 'aria-label="3 new"' in got["mail"]
    assert "Hello there" in got["ada"] and "Older words" in got["ada"] and "From Bo" not in got["ada"]
    # helpers and commands in one list: the running first, a heading for the finished, one row each, a press opens it in the middle
    assert "Reviewer" in got["run"] and 'data-crew="helper" data-of="s1" data-id="h1"' in got["run"]
    assert "npm test" in got["run"] and 'data-crew="shell"' in got["run"] and "Clear finished" in got["run"] and 'data-side-clear="c1" data-side-of="s1"' in got["run"]
    assert got["run"].index("Reviewer") < got["run"].index("Finished") < got["run"].index("npm test")
    assert ">Bo<" not in got["off"] and "has not worked yet" not in got["off"]   # an agent that does not run has its row in the list, with Start there and nowhere else
    assert "3 changes saved, 1 decision" in got["all"] and "yard" not in got["all"]
    assert "The gate is painted and dry" in got["mine"] and "a4c8d9db" not in got["mine"] and "1 h 42" in got["mine"] and "of 30" not in got["foot"]
    assert "<i>Generation 29</i>" in got["mine"] and "<b>29</b>" not in got["mine"] and "<b>Now</b>" in got["mine"]   # when first, the number small at the end
    assert ">Running<" in got["tab"]


@needs_node
def test_old_addresses_land_on_a_tab() -> None:
    got = _js("""return {tabs:['needs','work','happened','lineage','helpers','commands','running','mail','zzz'].map(s.sideTabOf)};""")
    assert got["tabs"] == ["work", "work", "history", "history", "running", "running", "running", "mail", ""]


@needs_node
def test_a_plain_sentence_is_shown_first_and_what_a_program_wrote_is_left_out() -> None:
    got = _js("""s.SIDE.part={}; D.scope=D.base={kind:'global'}; D.filter='work'; D.sel=null;
      const N=(id,x)=>Object.assign({source:'thread',id,title:'LONG CODES '+id,who:'Cy',project:'osiris',since:'2026-12-24T10:00:00Z',acts:[]},x), W=(id,x)=>Object.assign({id,title:'WORK CODES '+id,who:'Cy',project:'osiris',pile:'working',opened:'2026-12-24T10:00:00Z',touched:'2026-12-24T10:00:00Z',can:[]},x);
      D.data={needs:[N('a',{headline:'Plug in the drive'}),N('b',{automatic:true})],work:{items:[W('c',{headline:'The lists read well'}),W('d',{automatic:true})]}};
      const w=s.sideWork(D,ctx), ids=k=>w[k].map(r=>r.raw.id); s.SIDE.part.work='working'; const body=draw().body;
      D.data={needs:[],work:{items:[W('d',{automatic:true})]}}; s.SIDE.part={}; const only=draw().body;
      return {yours:ids('yours'),working:ids('working'),ask:s.sideAsk(w.yours[0]).title,body,only};""")
    assert (got["yours"], got["working"]) == (["a"], ["c"])        # what programs wrote (b, d) is no work of the operator's: it is left out
    assert got["ask"] == "Plug in the drive"
    assert "The lists read well" in got["body"] and "WORK CODES" not in got["body"]
    assert "WORK CODES d" not in got["only"] and "Nothing is open here." in got["only"]   # not even when it is all there is


@needs_node
def test_an_agent_whose_name_is_not_read_yet_is_not_said_to_have_nothing() -> None:
    got = _js("""D.scope=D.base={kind:'agent',id:'s1',name:'s1',project:null}; D.data={needs:[],work:{items:[]}}; const before=[JSON.stringify([D.base.name, D.base.project]),draw().body];
      globalThis.HOME_DATA={sessions:[{id:'s1',name:'Cy',project:'osiris'}]}; globalThis.document={getElementById:()=>null}; const asked=[]; globalThis.netJson=(u)=>{asked.push(u);return Promise.resolve({items:[]})};
      globalThis.HOME_DATA=null; D.base=null; require(process.cwd()+'/src/ui/static/details.js').detScope('agent','s1','s1'); globalThis.HOME_DATA={sessions:[{id:'s1',name:'Cy',project:'osiris'}]};
      await new Promise(r=>setTimeout(r,700)); return {before,after:JSON.stringify([D.base.name, D.base.project]),asked};""")
    assert '"s1"' in got["before"][0] and "Loading" in got["before"][1] and "Nothing is open" not in got["before"][1]
    assert '"Cy"' in got["after"] and '"osiris"' in got["after"] and any("who=Cy" in u for u in got["asked"])


def test_in_the_page_nothing_scrolls_and_an_entry_is_answered_finished_and_brought_back(chromium_available: bool) -> None:  # noqa: F811
    items = [{"id": f"w{i}", "title": f"Thing number {i} " + "with a few more words " * 6, "pile": "working", "project": "alpha", "who": "Ada", "opened": "2026-12-23T00:00:00Z", "touched": f"2026-12-23T00:00:{59 - i:02d}Z", "can": ["close", "give"]} for i in range(20)]
    asks = [{"source": "thread", "id": "q1", "title": "Which colour?", "project": "alpha", "who": "Ada", "since": "2026-12-23T00:00:00Z", "acts": ["answer", "close"], "label": "Needs you"}]
    posts: list[Any] = []

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright

        async def route(r: Any) -> None:
            url, method = r.request.url.replace("http://osiris.test", ""), r.request.method
            if method == "POST" and url == "/work/act":
                body = r.request.post_data_json; posts.append(body)
                if body["act"] == "answer" and len(posts) == 1:
                    out: Any = {"ok": False, "done": [], "failed": [{"id": "q1", "why": "It was closed just now."}]}
                else:
                    out = {"ok": True, "done": body["ids"], "failed": []}
                    if body["act"] in ("close", "answer"):
                        items[:] = [i for i in items if i["id"] not in body["ids"]]; asks[:] = [a for a in asks if a["id"] not in body["ids"]]
            elif url.startswith("/work?"):
                out = {"items": items}
            elif url == "/needs":
                out = {"items": asks, "put_off": []}
            elif url.startswith("/needs/item"):
                out = {"text": "The whole text."}
            else:
                await r.fallback(); return
            await r.fulfill(status=200, content_type="application/json", body=json.dumps(out))

        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1440, [], "?open=project%3Aalpha&v=details&f=work")
            await page.route("**/work**", route); await page.route("**/needs**", route)
            q = page.evaluate
            foot = "document.querySelector('.sd-foot').innerText"
            await q("detLoad()"); await page.wait_for_selector(".sd-part[aria-pressed=true]", state="attached", timeout=20000)
            res: dict[str, Any] = {"part": await q("document.querySelector('.sd-part[aria-pressed=true]').textContent")}
            await page.click("[data-side-part=yours]")        # the page itself asks these in its middle, so they are not what comes first here
            await page.click(".sd-list .sd-open"); await page.wait_for_selector("#det-answer", state="attached", timeout=20000)
            await page.fill("#det-answer", "Green"); await q("detPaint()"); res["kept"] = await page.input_value("#det-answer")
            await page.press("#det-answer", "Enter"); await page.wait_for_selector(".sd-said", state="attached", timeout=20000)
            res["refused"] = [await page.text_content(".sd-said"), await page.input_value("#det-answer")]
            await page.press("#det-answer", "Enter"); await page.wait_for_function("document.querySelector('.sd-body').textContent.includes('Thing number 0')", timeout=20000)
            res["after"] = await page.text_content(".sd-body")
            await page.click("[data-side-back]") if await page.query_selector("[data-side-back]") else None
            await q("SIDE.limit = 6; SIDE.drawn['.sd-body'] = null; detPaint(true)")      # drawn as far as asked: the end is in view, so the rest is read in by itself
            await page.wait_for_function("document.querySelectorAll('.sd-list > li').length === 21 && !document.querySelector('.sd-end')", timeout=20000)
            res["list"] = [await q("document.querySelectorAll('.sd-list > li').length"), await q("document.querySelector('.sd-foot').innerText")]
            first = await page.text_content(".sd-list .sd-t")
            await page.hover(".sd-list > li >> nth=1"); await page.click("[data-side-done] >> nth=0"); await page.wait_for_selector("[data-det-undo]", state="attached", timeout=20000)
            res["done"] = [first != await page.text_content(".sd-list .sd-t"), await q(foot)]
            await page.click("[data-det-undo]"); await page.wait_for_function("!document.querySelector('[data-det-undo]')", timeout=20000)
            res["scope"] = await q("[location.search, DET.scope.kind]")
            res["errors"] = errors
            await browser.close(); return res

    got = _browser(go())
    assert got["part"] == "20 going on" and got["kept"] == "Green"
    assert "closed just now" in got["refused"][0] and got["refused"][1] == "Green"        # a refused answer keeps its words
    assert "Thing number 0" in got["after"]
    assert got["list"][0] == 21 and " of " not in got["list"][1]       # the whole group is there without a press, and no pager says which of how many
    assert got["done"][0]
    assert [p["act"] for p in posts] == ["answer", "answer", "close", "reopen"] and posts[2]["ids"] == ["w0"] == posts[3]["ids"]
    assert not got["errors"], got["errors"]


@needs_node
def test_what_was_put_off_stands_under_put_off_only() -> None:
    got = _js("""
      D.data.putOff=[{source:'thread',id:'t1',title:'Nobody was asked this',project:'osiris',put_off:{words:'until tomorrow 9:00'}}];
      D.data.needs=D.data.needs.filter(n=>n.id!=='t1');      // put off: it left the questions
      const w=s.sideWork(D,ctx), ids=k=>w[k].map(r=>r.raw.id);
      return {old:ids('waiting').filter(i=>i==='t1'), off:w.off.map(r=>r.raw.id), yours:ids('yours')};""")
    assert got["old"] == [] and got["off"] == ["t1"]


@needs_node
def test_a_generation_row_begins_with_when_then_the_work_and_ends_with_its_small_number() -> None:
    got = _js("""const now=Date.parse('2026-12-26T00:30:00');
      const note=(t)=>s.sideNote(t,'Cy');
      return {when:[s.sideWhen(new Date(2026,11,26,0,10).toISOString(),now), s.sideWhen(new Date(2026,11,25,17,39).toISOString(),now), s.sideWhen(new Date(2026,11,20,8,5).toISOString(),now)],
        a:note("G185, 25 Dec 2026: 9132352b (no speaker labels in the judge's prompt, off) is read and waits for gate 56 to land, the next."),
        b:note("G182, 25 Dec 2026: the judge's own lines are built and tipped (617f4912, mail 25766), waiting for a reader."),
        c:note('G180, 25 Dec 2026, evening: all four asks answered in 25692, waiting for the owner'), d:note('MACHINE-MINTED FALLBACK HANDOFF: no complete settle before compaction (session 86cdfb53)'), e:s.sideNote('LXXIII: pg_repack work for Ada, DM 16785','Bo')};""")
    assert got["when"][0].startswith("Today ") and got["when"][1].startswith("Yesterday ") and got["when"][2].startswith("20 Dec, ")
    assert got["a"].startswith("No speaker labels in the judge's prompt") and "9132352b" not in got["a"] and "G185" not in got["a"] and "Dec" not in got["a"]
    assert got["b"] == "The judge's own lines are built and tipped, waiting for a reader"
    assert "25692" not in got["c"] and got["c"].startswith("All four asks answered") and got["d"] == ""
    assert got["e"] == "Pg_repack work for Ada"
    css = (_STATIC / "osiris.css").read_text()
    assert ".sd-gen small.sd-gentext { display: flex;" in css   # else the clamp of `.sd-gen small` wins and the number sticks to the words


@needs_node
def test_each_count_has_the_colour_of_its_part_of_the_bar_and_a_zero_is_not_shown() -> None:
    got = _js("""const L={yours:[1,2],working:[1],waiting:[],finished:[1,2,3],old:[],auto:[],off:[]};
      return {html:s.sidePartsHtml('work','working',L)};""")
    h = got["html"]
    for part in ("yours", "working", "finished"):
        assert f'<i class="{part}' in h and f'<b class="{part}">' in h   # the segment and its count share the part's name, and so its colour
    assert "waiting" not in h and "<b>0</b>" not in h and "<b class=\"old\"" not in h   # nothing is shown for a part that holds nothing
    css = (_STATIC / "osiris.css").read_text()
    assert ".sd-part b.yours { color: var(--amber)" in css and ".sd-bar i.yours { background: var(--amber)" in css


@needs_node
def test_the_work_words_are_the_same_everywhere_and_what_programs_wrote_is_not_counted() -> None:
    from src.orchestrator.work import PILES
    got = _js("""const L={yours:[1],working:[1,2],waiting:[1],finished:[1],old:[1],auto:[1,2,3],off:[1]};
      return {html:s.sidePartsHtml('work','yours',L), parts:s.SIDE_PARTS.work.map(p=>p[1]), piles:require(@@).DET_PILES.map(p=>p[1])};""".replace("@@", json.dumps(str(_STATIC / "details.js"))))
    assert got["parts"] == ["for you", "going on", "waiting", "maybe done", "put off"]          # no "unassigned", no "written by programs"
    assert [p[1].lower() for p in PILES][:4] == got["parts"][:4] and [p.lower() for p in got["piles"]][:4] == got["parts"][:4]   # page, lists and server say the same
    assert [p[1] for p in PILES][4] == "Waiting"         # the server's old pile (nobody owns it) reads as waiting
    h = got["html"]
    assert h.count('<i class="') == 5 and "auto" not in h and "old" not in h and "sd-quiet" not in h   # the bar holds only the four states and put off
    assert ">3<" not in h and "written by programs" not in h and "unassigned" not in h
    assert "nobody's" not in h and "to check" not in h and "automatic" not in h


@needs_node
def test_what_was_left_to_the_operator_only_because_nobody_was_named_waits_and_is_not_for_you() -> None:
    got = _js("""s.SIDE.part={}; D.scope=D.base={kind:'global'}; D.filter='work'; D.sel=null;
      const N=(id,x)=>Object.assign({source:'thread',id,title:'Q '+id,who:'Cy',project:'osiris',since:'2026-12-24T10:00:00Z',acts:['close','give']},x);
      const W=(id,x)=>Object.assign({id,title:'Work '+id,who:'operator',project:'osiris',pile:'waiting',opened:'2026-12-20T00:00:00Z',can:['close','give']},x);
      D.data={needs:[N('asked')],work:{items:[W('left',{pile:'yours',default_owner:true}),W('stale',{pile:'old'}),W('prog',{pile:'old',automatic:true}),W('mine',{pile:'waiting'})]}};
      const w=s.sideWork(D,ctx), ids=k=>w[k].map(r=>r.raw.id);
      return {yours:ids('yours'),waiting:ids('waiting'),nobody:w.waiting.map(r=>!!r.nobody),tab:s.sideTabsHtml(D,ctx)};""")
    assert got["yours"] == ["asked"] and got["waiting"] == ["left", "mine", "stale"] and got["nobody"] == [True, False, True]   # the program's one is in none
    assert 'aria-label="1 for you"' in got["tab"]                                                 # the number on the tab is what is asked of the operator


@needs_node
def test_waiting_and_going_on_are_grouped_by_whom_and_every_group_stands_open_and_whole() -> None:
    got = _js("""D.scope=D.base={kind:'global'}; D.filter='work'; D.sel=null; s.SIDE.part={}; s.SIDE.open={}; s.SIDE.older={};
      global.netNow=()=>Date.parse('2026-12-24T00:00:00Z');
      const W=(id,who,day,x)=>Object.assign({id,title:'Piece '+id,pile:'waiting',project:'osiris',who,opened:'2026-12-'+day+'T00:00:00Z',touched:'2026-12-'+day+'T00:00:00Z',can:[]},x);
      const items=[...Array(7)].map((_,i)=>W('b'+i,'Bo','2'+(i%4+0))).concat([W('c0','Cy','20'),W('n0','operator','21',{pile:'yours',default_owner:true}),W('o0','Bo','01'),W('o1','Cy','02')]);
      D.data={needs:[],work:{items}}; s.SIDE.part.work='waiting';
      const w=s.sideWork(D,ctx), rows=s.sideList(D,ctx).map(r=>r.kind+':'+(r.title||r.raw.id||'')+(r.count?'#'+r.count:''));
      s.SIDE.open['g:waiting:Bo']=false; const folded=s.sideList(D,ctx).filter(r=>r.kind==='work').length;
      return {rows,total:w.waiting.length,folded,html:s.sideEntryHtml({key:'g:waiting:Bo',kind:'group',title:'Bo',count:7,open:true,raw:{}},D,0)};""")
    assert got["total"] == 11 and got["rows"][0] == "group:Bo#8"                 # eleven pieces wait; Bo's eight stand under one line with the number
    assert not [r for r in got["rows"] if r.startswith(("more:", "older:"))]      # no "more", no "older": every group is open and whole
    assert [r for r in got["rows"] if r.startswith("group:")] == ["group:Bo#8", "group:Cy#2", "group:nobody yet#1"]
    assert got["folded"] == 2 + 1 and 'data-side-open="g:waiting:Bo"' in got["html"] and "<b>7</b>" in got["html"]   # a press folds a group, its line stays




def test_the_work_bar_uses_the_colour_of_each_state_word_as_the_list_does() -> None:
    css = (Path(__file__).parent.parent / "src" / "ui" / "static" / "osiris.css").read_text()
    assert ".sd-bar i.working { background: var(--green)" in css and ".sd-part b.working { color: var(--green)" in css   # works: green
    assert ".sd-part b.waiting { color: var(--amber)" in css and ".sd-part b.finished { color: var(--muted)" in css
