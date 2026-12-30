# ruff: noqa: E501
"""What the page has read is held in its memory (held.js): a page seen before stands at once and is read again quietly,
leaving a page ends its requests, one address asked twice is one request, and nothing that waited for the person is shown
from before."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def _js(body: str) -> Any:
    script = ("const h=require('./held.js'),n=require('./netget.js'); global.NET=n.NET; const wait=t=>new Promise(r=>setTimeout(r,t));"
              "const say=o=>process.stdout.write(JSON.stringify(o)); let asked=[], ended=[], answer={};"
              "global.fetch=(u,i)=>{asked.push(u); return new Promise((ok,no)=>{const t=setTimeout(()=>ok({ok:true,status:200,text:async()=>JSON.stringify(answer[u]),json:async()=>answer[u]}),30);"
              "if(i&&i.signal)i.signal.addEventListener('abort',()=>{clearTimeout(t);ended.push(u);no(Object.assign(new Error('ended'),{name:'AbortError'}))})})};"
              "(async()=>{" + body + "})().catch(e=>{console.error(e);process.exit(1)});")
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_a_page_seen_before_stands_in_the_same_moment_and_is_drawn_again_only_when_it_changed() -> None:
    out = _js("""answer['/a']={items:[1]}; let drawn=[]; const draw=(d,old)=>drawn.push([d.items,old]);
await h.heldRead('/a',draw); h.heldLeave();
const p=h.heldRead('/a',draw), atonce=drawn.length; await p; const same=drawn.length;
answer['/a']={items:[1,2]}; await h.heldRead('/a',draw); say({drawn,atonce,same,asked});""")
    assert out["atonce"] == 2 and out["same"] == 2      # the held one at once, the same answer moves nothing
    assert out["drawn"] == [[[1], False], [[1], True], [[1], True], [[1, 2], False]]
    assert out["asked"] == ["/a"] * 3                   # and it is always asked again


@needs_node
def test_the_page_says_which_answer_it_holds_and_gets_no_words_when_it_still_is_the_answer() -> None:
    out = _js("""const said=[]; let words=0, tag='"1"', rows={items:[1]};
global.fetch=async(u,i)=>{ const has=i&&i.headers&&i.headers['If-None-Match']; said.push([u,has||null]);
  if(has===tag) return {ok:false,status:304,headers:{get:()=>tag},text:async()=>''};
  words++; return {ok:true,status:200,headers:{get:k=>k==='etag'?tag:null},text:async()=>JSON.stringify(rows)}; };
const a=await h.heldRead('/a'), b=await h.heldRead('/a'); tag='"2"'; rows={items:[1,2]}; const c=await h.heldRead('/a'), d=await h.heldRead('/a');
await h.heldRead('/needs'); say({got:[a,b,c,d],said,words});""")
    assert out["got"] == [{"items": [1]}, {"items": [1]}, {"items": [1, 2]}, {"items": [1, 2]}] and out["words"] == 3
    assert out["said"] == [["/a", '""'], ["/a", '"1"'], ["/a", '"1"'], ["/a", '"2"'], ["/needs", None]]


@needs_node
def test_leaving_a_page_ends_its_requests_and_draws_nothing_of_it() -> None:
    out = _js("""answer['/a']={n:1}; answer['/b']={n:2}; let drawn=[];
const a=h.heldRead('/a',d=>drawn.push(d)), a2=h.heldRead('/a',d=>drawn.push(d)); h.heldLeave(); const b=h.heldRead('/b',d=>drawn.push(d));
say({got:[await a===undefined,await a2===undefined,await b],drawn,asked,ended,going:h.HELD.going.size});""")
    assert out == {"got": [True, True, {"n": 2}], "drawn": [{"n": 2}], "asked": ["/a", "/b"], "ended": ["/a"], "going": 0}


@needs_node
def test_nothing_that_waited_for_the_person_is_shown_from_before() -> None:
    out = _js("""const never=['/needs','/needs/item?id=1','/permissions','/home?since=1','/global'].map(h.heldNever), may=['/conversations?level=all','/needsother'].map(h.heldNever);
answer['/needs']={items:[1]}; let drawn=0; await h.heldRead('/needs',()=>drawn++); await h.heldRead('/needs',()=>drawn++);
h.heldPut('/c',{waiting:[{person:'You'}],unread_for_you:2,items:[{id:1,ask:true,open_for:['You'],text:'Yes or no?'},{id:2,kind:'question',who:'tool',tool:{ok:null}},{id:3,kind:'question',who:'tool',tool:{ok:true}},{id:4,pile:'yours'},{id:5,pile:'old'}]});
say({never,may,drawn,c:h.heldGet('/c')});""")
    assert out["never"] == [True] * 5 and out["may"] == [False] * 2 and out["drawn"] == 2
    assert out["c"] == {"items": [{"id": 1, "ask": True, "text": "Yes or no?"}, {"id": 3, "kind": "question", "who": "tool", "tool": {"ok": True}}, {"id": 5, "pile": "old"}]}


@needs_node
def test_the_memory_has_a_limit_and_the_one_used_last_stays() -> None:
    out = _js("""for(let i=0;i<60;i++) h.heldPut('/k'+i,{i}); h.heldGet('/k0'); h.heldPut('/k60',{i:60});
const some=[h.heldGet('/k0'),h.heldGet('/k1'),h.HELD.got.size]; h.HELD.letters=100; h.heldPut('/long',{t:'x'.repeat(50)}); const long=h.heldGet('/long'); h.heldPut('/k61',{t:'x'.repeat(10)});
let sum=0; h.HELD.got.forEach(v=>sum+=v.size); h.heldPut('/work?a',{}); h.heldForget('/work'); say({some,long,sum:sum<=100&&h.HELD.size<=100,work:h.heldGet('/work?a')});""")
    assert out == {"some": [{"i": 0}, None, 60], "long": None, "sum": True, "work": None}


@needs_node
def test_a_page_is_read_ahead_after_a_rest_and_ended_when_the_pointer_goes_on() -> None:
    out = _js("""answer['/a']={n:1}; answer['/b']={n:2}; const el=x=>({matches:s=>s==='.row',x});
h.heldAhead('.row',(e,ask)=>ask(e.x)); h.HELD.rest=20;
h.heldOver(el('/passing')); await wait(5); h.heldOver(el('/a')); await wait(35); h.heldOver(null); await wait(10); const first=[asked.slice(),ended.slice()];
h.heldOver(el('/b')); await wait(30); const p=h.heldRead('/b'); h.heldOver(null); await p; say({first,asked,ended});""")
    assert out["first"] == [["/a"], ["/a"]]             # passing over a row asks for nothing
    assert out["asked"] == ["/a", "/b"] and out["ended"] == ["/a"]      # a press shares the request that is on its way


@needs_node
def test_a_chat_joins_what_is_new_and_never_hides_a_gap() -> None:
    out = _js("""const l=(a,b)=>Array.from({length:b-a},(_,i)=>({id:'i'+(a+i)})), ids=r=>[r.items.length,r.items[0].id,r.items[r.items.length-1].id,r.older];
say([ids(h.heldChatJoin({items:l(0,100),older:'o0'},true,{items:l(50,110),older:'o50'})),
ids(h.heldChatJoin({items:l(0,100),older:'o0'},true,{items:l(150,210),older:'o150'})),
ids(h.heldChatJoin({items:l(0,100),older:'o0'},false,{items:l(50,110),older:'o50'}))]);""")
    assert out == [[110, "i0", "i109", "o0"], [60, "i150", "i209", "o150"], [60, "i50", "i109", "o50"]]


@needs_node
def test_two_who_ask_at_the_same_moment_share_a_request_unless_something_was_written() -> None:
    out = _js("""answer['/needs']={items:[1]}; const [a,b]=await Promise.all([n.netJson('/needs'),n.netJson('/needs')]); a.items.push(2); const shared=asked.length;
const c=n.netJson('/needs'); n.NET.wrote++; const d=n.netJson('/needs'); await Promise.all([c,d]); const wrote=asked.length;
n.NET.join=0; await Promise.all([n.netJson('/needs'),wait(5).then(()=>n.netJson('/needs'))]);
n.NET.most=3; for(const u of ['/1','/2','/3','/4']){answer[u]={};await n.netJson(u);} say({b,shared,wrote,later:asked.filter(u=>u==='/needs').length,kept:Object.keys(n.NET.good).length});""")
    assert out == {"b": {"items": [1]}, "shared": 1, "wrote": 3, "later": 5, "kept": 3}


@pytest.mark.parametrize("width", [1500, 390])
def test_coming_back_to_a_chat_it_stands_at_once_where_it_was_left(chromium_available: bool, width: int) -> None:  # noqa: F811
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, [], "?open=agent%3Ajob1&v=chat")
            page.set_default_timeout(15000)
            state: dict[str, Any] = {"n": 40, "slow": 0.0, "asked": 0}

            async def talk(r: Any) -> None:
                state["asked"] += 1
                items = [{"id": f"i{n}", "kind": "answer", "who": "agent", "at": f"2026-12-24T10:{n:02d}:00Z", "text": f"Line {n}. " + "Words of the work. " * 30, "tool": None} for n in range(state["n"])]
                items.append({"id": "q", "kind": "question", "who": "tool", "at": "2026-12-24T11:00:00Z", "text": "May I?", "tool": {"ok": state["answered"] if "answered" in state else None, "view": {}}})
                await asyncio.sleep(state["slow"])
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": items, "older": None, "latest": "0", "name": "Ada", "state": "idle", "can": ["send"]}))
            await page.route("**/sessions/job1/conversation?**", talk)
            await page.evaluate("talkOpen('job1', false)")
            await page.wait_for_function("document.querySelector('#talk-body [data-item=i39]') && !TALK.holding")
            out: dict[str, Any] = {"question": await page.evaluate("!!document.querySelector('#talk-body .talk-turn.question')")}
            await page.evaluate("() => { const t = document.getElementById('talk-text') || document.querySelector('#talk-box textarea'); t.value = 'half a sentence'; t.dispatchEvent(new Event('input', { bubbles: true })); }")
            await page.evaluate("() => { const b = document.getElementById('talk-body'); TALK.follow = false; b.scrollTop = document.querySelector('[data-item=i20]').offsetTop; b.dispatchEvent(new Event('scroll')); }")
            await page.wait_for_timeout(300)
            top = "(() => { const e = document.querySelector('#talk-body [data-item=i20]'); return e ? Math.round(e.getBoundingClientRect().top - document.getElementById('talk-body').getBoundingClientRect().top) : null; })()"
            out["left"] = await page.evaluate(top)
            await page.evaluate("talkOpenProject('alpha', false)")
            await page.wait_for_timeout(100)
            state.update(n=42, slow=0.6)
            out["back"] = await page.evaluate("""() => { const t0 = performance.now(); talkOpen('job1', false); const ms = performance.now() - t0;
              return { ms, last: !!document.querySelector('#talk-body [data-item=i39]'), question: !!document.querySelector('#talk-body .talk-turn.question') }; }""")
            await page.wait_for_timeout(200)
            out["at"] = await page.evaluate(top)
            out["words"] = await page.evaluate("(document.getElementById('talk-text') || document.querySelector('#talk-box textarea')).value")
            await page.wait_for_function("!!document.querySelector('#talk-body [data-item=i41]')")
            await page.wait_for_timeout(200)
            out["after"], out["asked_again"] = await page.evaluate(top), await page.evaluate("!!document.querySelector('#talk-body .talk-turn.question')")
            out["twice"] = await page.evaluate("TALK.items.length - new Set(TALK.items.map(i => i.id)).size")
            out["errors"] = errors
            await browser.close()
            return out
    if not chromium_available:
        pytest.skip("no browser")
    got = _run(go())
    assert not got["errors"], got["errors"]
    assert got["question"] is True, got
    assert got["back"]["last"] is True and got["back"]["question"] is False and got["asked_again"] is True, got
    assert got["back"]["ms"] < 300      # long before the answer (600 ms), also with four test runs at once
    assert abs(got["at"] - got["left"]) <= 2 and abs(got["after"] - got["left"]) <= 2 and got["twice"] == 0
    assert got["words"] == "half a sentence"
