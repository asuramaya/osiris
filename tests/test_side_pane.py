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
  need('thread','t2','Which colour should it be?','osiris',{who:'Ada',label:'Waiting on you',acts:['answer','close','give','keep']}),
  need('session','s1','Ra needs your input','osiris',{label:'Waiting',session:'s1',text:'May I restart the box?',acts:['send']})],
 work:{items:[
  {id:'t1',title:'Nobody was asked this',pile:'yours',project:'osiris',who:null,opened:'2026-12-01T00:00:00Z',can:['close']},
  {id:'t2',title:'Which colour should it be?',pile:'yours',project:'osiris',who:'Ada',opened:'2026-12-01T00:00:00Z',can:['close']},
  {id:'w1',title:'Paint the gate',pile:'working',project:'osiris',who:'Ra',opened:'2026-12-23T00:00:00Z',can:['close','give','keep']},
  {id:'w2',title:'Order <b>paint</b>',pile:'waiting',project:'yard',who:'Bo',opened:'2026-12-23T00:00:00Z',can:['close']}]},
 mail:{waiting:9,items:[{id:7,text:'Hello there',people:['Ada','You'],project:'osiris',at:'2026-12-23T00:00:00Z',waiting:2},{id:8,text:'Older words',people:['Ada'],project:'osiris',at:'2026-12-22T00:00:00Z',waiting:1},{id:9,text:'From Bo',people:['Bo'],project:'yard',at:'2026-12-23T10:00:00Z',waiting:0}]},
 since:{since:'2026-12-23T00:00:00Z',projects:[{project:'osiris',commits:3,decisions:1,closed:0},{project:'yard',commits:0,decisions:0,closed:0}]}};
Object.assign(D,{loaded:true,filter:'work',size:8,sel:null,text:{},drafts:{},scope:{kind:'global'},base:{kind:'agent',id:'s1',name:'Ra',project:'osiris'}});
const ctx={live:{sessions:{s1:{children:[{id:'h1',kind:'helper',name:'Reviewer',running:true},{id:'c1',kind:'shell',name:'npm test',running:false}]}}},sessions:[{id:'s1',name:'Ra',project:'osiris',can:['send']}],startable:[{id:'seat:b',name:'Bo',project:'yard',last_worked:null}]};
const draw=()=>s.sideHtml(D,ctx,NOW);
"""


@needs_node
def test_work_starts_with_what_someone_asked_and_keeps_apart_what_nobody_asked() -> None:
    got = _js("""const w=s.sideWork(D,ctx); const first=draw().body; s.SIDE.part.work='old'; const old=draw().body;
      return {keys:Object.fromEntries(Object.entries(w).map(([k,v])=>[k,v.map(r=>r.key)])), first, old, tabs:s.sideTabsHtml(D,ctx)};""")
    assert got["keys"] == {"yours": ["n:session:s1", "n:thread:t2"], "working": ["w:w1"], "waiting": ["w:w2"], "finished": [], "old": ["w:t1"], "auto": [], "off": []}
    assert "May I restart the box?" in got["first"] and "needs your input" not in got["first"]   # its own words, not the state
    assert "Nobody was asked this" not in got["first"] and "Nobody was asked this" in got["old"]
    assert 'aria-label="2 for you">2<' in got["tabs"] and 'aria-label="9 new">9<' in got["tabs"]
    assert "finished" not in got["first"] and "to check" not in got["first"]                       # an empty part is not drawn


@needs_node
def test_a_page_holds_what_fits_and_the_foot_says_which_of_how_many() -> None:
    got = _js("""D.data.work.items=[...Array(12)].map((_,i)=>({id:'x'+i,title:'Thing '+i,pile:'working',project:'osiris',who:'Ra',opened:'2026-12-23T00:00:00Z',can:[]})); D.data.needs=[]; D.size=5;
      const a=draw(), foot=s.sideFootHtml(D,a,5); s.SIDE.starts=[0,5,10]; const b=draw(), last=s.sideFootHtml(D,b,2); return {a:a.body,foot,b:b.body,last};""")
    assert got["a"].count("<li") == 5 and "1 to 5 of 12" in got["foot"] and 'data-side-turn="-1" aria-label="Before" disabled' in got["foot"]
    assert got["b"].count("<li") == 2 and "11 to 12 of 12" in got["last"] and 'data-side-turn="1" aria-label="Next" disabled' in got["last"]


@needs_node
def test_an_opened_entry_takes_the_place_of_the_list_and_says_nothing_twice() -> None:
    got = _js("""const long='The gate needs a second coat of paint before the frost comes and the wood swells again: it was painted in spring. '+'More words. '.repeat(20);
      D.sel='w:w1'; D.text['w:w1']={text:long}; const work=draw(); D.sel='n:thread:t2'; D.data.needs[1].decide={ok:false,why:'Only you should decide.'}; const ask=draw(); D.sel='w:w2'; const hostile=draw();
      return {work:work.body,foot:work.foot,ask:ask.body,hostile:hostile.body,cut:s.sideSplit(long),short:s.sideSplit('Short.')};""")
    assert got["cut"][0].endswith("swells again") and got["cut"][1].startswith("it was painted") and got["short"] == ["Short.", ""]
    assert got["work"].count("second coat of paint") == 1 and "sd-list" not in got["work"] and "Back to the list" in got["foot"]
    assert 'data-tell="s1"' in got["work"] and "Tell Ra something about this" in got["work"]       # the agent that holds it can be written to
    assert 'data-tell' not in got["ask"] and 'placeholder="Answer Ada"' in got["ask"] and "Only you should decide." in got["ask"]
    for words in ("Done", "Later", "Give to someone else", "It still matters", "You decide"):
        assert got["ask"].count(f">{words}<") == 1, words
    assert "home-act" not in got["ask"] and "&lt;b&gt;paint" in got["hostile"] and "<b>paint" not in got["hostile"]


@needs_node
def test_mail_is_by_person_running_has_three_parts_and_history_reads_as_sentences() -> None:
    got = _js("""D.filter='mail'; const mail=draw().body; s.SIDE.person='Ada'; const ada=draw().body; s.SIDE.person=null; D.filter='running'; const run=draw().body; s.SIDE.part.running='start'; const off=draw().body;
      D.filter='history'; const all=draw().body; D.scope={kind:'agent',id:'s1',name:'Ra'}; D.data.lineage={total:30,rows:[{number:30,since:'2026-12-23T00:00:00Z',holds_now:true},{number:29,since:'2026-12-22T22:18:00Z',until:'2026-12-23T00:00:00Z',handoff:'STATE OF THE BOARD, Ra, 2026-12-25 13:40. Live = local main = a4c8d9db: the gate is painted and dry. More.'}]};
      const mine=draw(), foot=s.sideFootHtml(D,mine,2); return {mail,ada,run,off,all,mine:mine.body,foot,tab:s.sideTabsHtml(D,ctx)};""")
    assert got["mail"].count("data-side-person=") == 2 and got["mail"].index("From Bo") < got["mail"].index("Hello there") and 'aria-label="3 new"' in got["mail"]
    assert "Hello there" in got["ada"] and "Older words" in got["ada"] and "From Bo" not in got["ada"]
    assert "Reviewer" in got["run"] and "npm test" not in got["run"] and "<b>1</b> not running" in got["run"]
    assert ">Bo<" in got["off"] and "has not worked yet" in got["off"]
    assert "3 changes saved, 1 decision" in got["all"] and "yard" not in got["all"]
    assert "The gate is painted and dry" in got["mine"] and "a4c8d9db" not in got["mine"] and "1 h 42" in got["mine"] and "1 to 2 of 30 generations" in got["foot"]
    assert ">Running<" in got["tab"]


@needs_node
def test_the_path_names_the_levels_and_old_addresses_land_on_a_tab() -> None:
    got = _js("""return {path:s.sidePathHtml(D), tabs:['needs','work','happened','lineage','helpers','commands','running','mail','zzz'].map(s.sideTabOf)};""")
    assert [got["path"].index(w) for w in ("Everything", ">osiris<", ">Ra<")] == sorted(got["path"].index(w) for w in ("Everything", ">osiris<", ">Ra<"))
    assert got["path"].count('aria-current="true"') == 1 and 'data-side-level="global" aria-current' in got["path"]
    assert got["tabs"] == ["work", "work", "history", "history", "running", "running", "running", "mail", ""]


@needs_node
def test_a_plain_sentence_is_shown_first_and_what_a_program_wrote_stands_apart() -> None:
    got = _js("""s.SIDE.part={}; D.scope=D.base={kind:'global'}; D.filter='work'; D.sel=null;
      const N=(id,x)=>Object.assign({source:'thread',id,title:'LONG CODES '+id,who:'Ra',project:'osiris',since:'2026-12-24T10:00:00Z',acts:[]},x), W=(id,x)=>Object.assign({id,title:'WORK CODES '+id,who:'Ra',project:'osiris',pile:'working',opened:'2026-12-24T10:00:00Z',touched:'2026-12-24T10:00:00Z',can:[]},x);
      D.data={needs:[N('a',{headline:'Plug in the drive'}),N('b',{automatic:true})],work:{items:[W('c',{headline:'The lists read well'}),W('d',{automatic:true})]}};
      const w=s.sideWork(D,ctx), ids=k=>w[k].map(r=>r.raw.id); s.SIDE.part.work='working'; const body=draw().body;
      D.data={needs:[],work:{items:[W('d',{automatic:true})]}}; s.SIDE.part={}; const only=draw().body;
      return {yours:ids('yours'),working:ids('working'),auto:ids('auto'),ask:s.sideAsk(w.yours[0]).title,body,only};""")
    assert (got["yours"], got["working"], got["auto"]) == (["a"], ["c"], ["b", "d"])
    assert got["ask"] == "Plug in the drive"
    assert "The lists read well" in got["body"] and "WORK CODES" not in got["body"]
    assert "WORK CODES d" in got["only"]          # with nothing else there, it is shown and not an empty list


@needs_node
def test_an_agent_whose_name_is_not_read_yet_is_not_said_to_have_nothing() -> None:
    got = _js("""D.scope=D.base={kind:'agent',id:'s1',name:'s1',project:null}; D.data={needs:[],work:{items:[]}}; const before=[s.sidePathHtml(D),draw().body];
      globalThis.HOME_DATA={sessions:[{id:'s1',name:'Ra',project:'osiris'}]}; globalThis.document={getElementById:()=>null}; const asked=[]; globalThis.netJson=(u)=>{asked.push(u);return Promise.resolve({items:[]})};
      globalThis.HOME_DATA=null; D.base=null; require(process.cwd()+'/src/ui/static/details.js').detScope('agent','s1','s1'); globalThis.HOME_DATA={sessions:[{id:'s1',name:'Ra',project:'osiris'}]};
      await new Promise(r=>setTimeout(r,700)); return {before,after:s.sidePathHtml(D),asked};""")
    assert ">s1<" not in got["before"][0] and "Loading" in got["before"][1] and "Nothing is open" not in got["before"][1]
    assert ">Ra<" in got["after"] and ">osiris<" in got["after"] and any("who=Ra" in u for u in got["asked"])


def test_in_the_page_nothing_scrolls_and_an_entry_is_answered_finished_and_brought_back(chromium_available: bool) -> None:  # noqa: F811
    items = [{"id": f"w{i}", "title": f"Thing number {i} " + "with a few more words " * 6, "pile": "working", "project": "alpha", "who": "Ada", "opened": "2026-12-23T00:00:00Z", "touched": f"2026-12-23T00:00:{59 - i:02d}Z", "can": ["close", "give"]} for i in range(20)]
    asks = [{"source": "thread", "id": "q1", "title": "Which colour?", "project": "alpha", "who": "Ada", "since": "2026-12-23T00:00:00Z", "acts": ["answer", "close"], "label": "Waiting on you"}]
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
            over = "(() => { const b = document.querySelector('.sd-body'); return b.scrollHeight - b.clientHeight; })()"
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
            res["list"] = [await q(over), await q("document.querySelectorAll('.sd-list > li').length"), await q(foot)]
            await page.click("[data-side-turn='1']"); res["next"] = await q(foot); await page.click("[data-side-turn='-1']"); res["back"] = await q(foot)
            first = await page.text_content(".sd-list .sd-t")
            await page.hover(".sd-list > li"); await page.click("[data-side-done] >> nth=0"); await page.wait_for_selector("[data-det-undo]", state="attached", timeout=20000)
            res["done"] = [first != await page.text_content(".sd-list .sd-t"), await q(foot)]
            await page.click("[data-det-undo]"); await page.wait_for_function("!document.querySelector('[data-det-undo]')", timeout=20000)
            res["scope"] = await q("[location.search, DET.scope.kind]"); await page.click("[data-side-level=global]"); await page.wait_for_function("DET.scope.kind === 'global'", timeout=20000)
            res["level"] = await q("[location.search, DET.scope.kind]")
            res["errors"] = errors
            await browser.close(); return res

    got = _browser(go())
    assert got["part"] == "20 going on" and got["kept"] == "Green"
    assert "closed just now" in got["refused"][0] and got["refused"][1] == "Green"        # a refused answer keeps its words
    assert "Thing number 0" in got["after"]
    shown = got["list"][1]
    assert got["list"][0] <= 1 and 1 < shown < 20 and f"1 to {shown} of 20" in got["list"][2]
    assert f"{shown + 1} to " in got["next"] and f"1 to {shown} of 20" in got["back"]
    assert got["done"][0] and "Done." in got["done"][1] and "Undo" in got["done"][1]
    assert [p["act"] for p in posts] == ["answer", "answer", "close", "reopen"] and posts[2]["ids"] == ["w0"] == posts[3]["ids"]
    assert got["scope"][0] == got["level"][0] and [got["scope"][1], got["level"][1]] == ["project", "global"]   # another level, the same place
    assert not got["errors"], got["errors"]


@needs_node
def test_what_was_put_off_stands_under_put_off_only_and_is_not_nobodys() -> None:
    got = _js("""
      D.data.putOff=[{source:'thread',id:'t1',title:'Nobody was asked this',project:'osiris',put_off:{words:'until tomorrow 9:00'}}];
      D.data.needs=D.data.needs.filter(n=>n.id!=='t1');      // put off: it left the questions
      const w=s.sideWork(D,ctx), ids=k=>w[k].map(r=>r.raw.id);
      return {old:ids('old'), off:w.off.map(r=>r.raw.id), yours:ids('yours')};""")
    assert got["old"] == [] and got["off"] == ["t1"]


@needs_node
def test_the_path_marks_the_level_the_pane_is_on_and_only_the_pane_moves() -> None:
    got = _js("""
      const b={kind:'project',id:'osiris',name:'osiris'};
      const at=(kind)=>s.sidePathHtml(Object.assign({},D,{base:b,scope:kind==='project'?b:{kind:'global',id:null,name:'Everything'}}));
      return {project:at('project'), everything:at('global')};""")
    pick = lambda html, level: ('data-side-level="' + level + '" aria-current="true"') in html   # noqa: E731
    assert pick(got["project"], "project") and not pick(got["project"], "global")
    assert pick(got["everything"], "global") and not pick(got["everything"], "project")
