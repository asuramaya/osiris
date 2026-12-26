# ruff: noqa: E501
"""The one way the console reads (netget.js): a GET that throws is tried again quietly, the last
good answer stays and is never replaced by 'could not be read', a POST is never repeated."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def _js(body: str) -> dict[str, object]:
    script = ("const n=require('./netget.js'); n.NET.retry=[5,5,5]; n.NET.total=2000;"
              "const ok=(d,s=200)=>({ok:s<400,status:s,json:async()=>d});"
              "const drop=()=>{throw new TypeError('Failed to fetch')};" + body)
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True,
                          timeout=60, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@needs_node
def test_a_read_that_throws_is_tried_again_and_the_words_never_appear() -> None:
    out = _js("""(async()=>{
let calls=0; global.fetch=async()=>{ calls++; if(calls<=3) drop(); return ok({a:1}); };
const got=await n.netJson('/x'); process.stdout.write(JSON.stringify({got,calls}));})()""")
    assert out == {"got": {"a": 1}, "calls": 4}   # three drops, the fourth try answers


@needs_node
def test_the_last_good_answer_stays_when_every_try_fails_and_is_marked_old_after_a_minute() -> None:
    out = _js("""(async()=>{
global.fetch=async()=>ok({n:7}); const first=await n.netJson('/y');
global.fetch=async()=>drop(); const kept=await n.netJson('/y'); const fresh=n.netOld('/y');
n.NET.stamp['/y']=Date.now()-61000; const old=n.netOld('/y');
let never=null; try{ await n.netJson('/never'); }catch(e){ never=e.message; }
process.stdout.write(JSON.stringify({first,kept,fresh,old,never}));})()""")
    assert out["first"] == {"n": 7} and out["kept"] == {"n": 7}
    assert out["fresh"] is False and out["old"] is True
    assert "Failed to fetch" in str(out["never"])    # nothing older to show: it says so


@needs_node
def test_a_real_answer_is_not_retried_or_hidden_and_a_post_is_never_repeated() -> None:
    out = _js("""(async()=>{
let gets=0; global.fetch=async()=>{ gets++; return ok({detail:'No such agent.'},404); };
let said=null;
try{ await n.netJson('/z'); }catch(e){ said=e.message; }
let posts=0; global.fetch=async()=>{ posts++; drop(); };
let postFailed=false;
try{ await n.netFetch('/p',{method:'POST',body:'{}'}); }catch(e){ postFailed=true; }
process.stdout.write(JSON.stringify({said,gets,posts,postFailed}));})()""")
    assert out == {"said": "No such agent.", "gets": 1, "posts": 1, "postFailed": True}


@needs_node
def test_the_waiting_never_passes_the_total_limit() -> None:
    out = _js("""(async()=>{
n.NET.total=300; n.NET.retry=[100,100,100]; global.fetch=async()=>drop();
const t=Date.now(); let failed=false; try{ await n.netFetch('/w'); }catch(e){ failed=true; }
process.stdout.write(JSON.stringify({failed,fast:Date.now()-t<1000}));})()""")
    assert out == {"failed": True, "fast": True}


def test_the_page_loads_the_helper_before_the_scripts_that_read() -> None:
    page = (_STATIC / "index.html").read_text()
    assert page.index("/ui/netget.js") < page.index("/ui/osiris.js")
    crew = (_STATIC / "crew.js").read_text()
    assert "return netJson(path)" in crew and "netWake(" in crew


@needs_node
def test_an_early_read_that_never_answers_is_given_up_like_any_read_and_the_page_goes_on() -> None:
    out = _js("""(async()=>{
n.NET.total=300; let aborted=false;
const ctl={abort(){aborted=true}, signal:null};
n.NET_EARLY['/z']={at:Date.now(), ctl, res:new Promise(()=>{})};          // an early read on a choked link
let said=null, t0=Date.now(); try{ await n.netJson('/z'); }catch(e){ said=e.message; }
const took=Date.now()-t0;
// a good one passes through the same bookkeeping as any good answer
n.NET_EARLY['/w']={at:Date.now(), ctl, res:Promise.resolve(ok({k:1}))};
const good=await n.netJson('/w'); const kept=n.NET.good['/w'];
// one that answered badly is read again the usual way
n.NET_EARLY['/v']={at:Date.now(), ctl, res:Promise.resolve(ok({},500))}; let calls=0; global.fetch=async()=>{calls++; return ok({again:1})};
const again=await n.netJson('/v');
process.stdout.write(JSON.stringify({said,aborted,fast:took<1500,good,kept,again,calls}));})()""")
    assert out["aborted"] is True and out["fast"] is True and "did not answer" in str(out["said"])
    assert out["good"] == {"k": 1} and out["kept"] == {"k": 1}
    assert out["again"] == {"again": 1} and out["calls"] == 1


@needs_node
def test_a_phone_clock_an_hour_off_is_corrected_when_two_answers_agree() -> None:
    out = _js("""(async()=>{
const hour=3600000, at=(ms)=>new Date(Date.now()-hour+ms).toUTCString();     // the phone is an hour ahead of the server
const answer=(date,age)=>({ok:true,status:200,headers:{get:(k)=>k==='date'?date:(k==='age'?age:null)},json:async()=>({a:1})});
global.fetch=async()=>answer(at(0)); await n.netJson('/c1');
const after1=n.NET.skew;                                                   // one answer is not enough
global.fetch=async()=>answer(at(3000)); await n.netJson('/c2');
const off=n.netNow()-Date.now();
global.fetch=async()=>answer(new Date().toUTCString()); await n.netJson('/c3');   // a right clock: no correction
process.stdout.write(JSON.stringify({after1, off, right:n.NET.skew}));})()""")
    assert out["after1"] == 0 and abs(float(str(out["off"])) + 3600000) < 6000 and out["right"] == 0


@needs_node
def test_a_cached_answer_never_moves_the_pages_clock() -> None:
    out = _js("""(async()=>{
const day=86400000, old=new Date(Date.now()-3*day).toUTCString();
const answer=(date,age)=>({ok:true,status:200,headers:{get:(k)=>k==='date'?date:(k==='age'?age:null)},json:async()=>({a:1})});
global.fetch=async()=>answer(old); await n.netJson('/k1'); await n.netJson('/k2');          // a stale copy, twice
const stale=n.NET.skew;
const hour=3600000; global.fetch=async()=>answer(new Date(Date.now()-hour).toUTCString(),'7'); await n.netJson('/k3'); await n.netJson('/k4');
const withAge=n.NET.skew;                                                                  // one that says it came from a cache
process.stdout.write(JSON.stringify({stale, withAge}));})()""")
    assert out["stale"] == 0 and out["withAge"] == 0


@needs_node
def test_an_address_that_names_an_agent_asks_for_its_conversation_before_anything_else() -> None:
    def early(search: str) -> list[str]:
        done = subprocess.run(["node", "-e", "const asked=[],on={addEventListener(){}};global.window=on;global.addEventListener=on.addEventListener;global.document=on;"
                               f"global.location={{pathname:'/ui/index.html',search:{json.dumps(search)}}};"
                               "global.localStorage={getItem:()=>null,setItem(){}};global.fetch=async u=>{asked.push(u);return {ok:true}};"
                               "require('./netget.js');process.stdout.write(JSON.stringify(asked));process.exit(0)"],
                              cwd=_STATIC, capture_output=True, text=True, timeout=60, check=True)
        return json.loads(done.stdout)  # type: ignore[no-any-return]

    named = early("?open=agent:ab12cd34&v=details")
    assert named[:2] == ["/sessions/ab12cd34/conversation?limit=60", "/sessions/ab12cd34/looked"]
    assert len(named) == len(set(named)) == 10
    for other in ("", "?open=project:osiris", "?open=agent:ab12cd34&sub=helper:1", "?open=agent:../x"):
        assert not [u for u in early(other) if u.startswith("/sessions/")], other
