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
