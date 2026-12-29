"""The page's open streams (livestream.js): a browser allows six connections to one address for
all its tabs together, so streams of hidden tabs close, all tabs hold at most three, and a paused
stream goes on from its last message."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

# Each tab is the file loaded on its own; the locks and the list of open streams are shared, as
# they are between the tabs of one browser.
_BROWSER = """
const fs=require('fs'),vm=require('vm');const src=fs.readFileSync('./livestream.js','utf8');
const open=[],held=new Map();
class EventSource{constructor(u){this.u=u;this.h={};this.readyState=1;open.push(this);}
 addEventListener(n,f){this.h[n]=f;}
 close(){this.readyState=2;const i=open.indexOf(this);if(i>=0)open.splice(i,1);}
 say(n,id,data){this.h[n]({lastEventId:id,data});}}
EventSource.CLOSED=2;
const locks={request(name,how,fn){return new Promise((ok,no)=>{
  if(held.has(name)){if(!how.steal){Promise.resolve(fn(null)).then(ok,no);return;}
    const old=held.get(name);held.delete(name);old(new Error('AbortError'));}
  const mine=no;held.set(name,mine);
  Promise.resolve(fn({name})).then(v=>{if(held.get(name)===mine)held.delete(name);ok(v);});});}};
function tab(){const on={};const document={hidden:false,addEventListener:(n,f)=>on[n]=f};
 const window={addEventListener:(n,f)=>on[n]=f};const module={exports:{}};
 vm.runInNewContext(src,{document,window,module,EventSource,navigator:{locks},
  setInterval:()=>1,Set,Object,Promise});
 return {document,on,m:module.exports};}
const rest=()=>new Promise(r=>setTimeout(r,5));
"""


def _js(body: str) -> dict[str, object]:
    script = _BROWSER + "(async()=>{" + body + "})();"
    done = subprocess.run(["node", "-e", script], cwd=_STATIC, capture_output=True, text=True,
                          timeout=30, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@needs_node
def test_a_hidden_tab_lets_go_and_goes_on_after_its_last_message() -> None:
    out = _js("""
const t=tab(),got=[];
t.m.liveStream(l=>'/s?after='+(l||'0'),{item:e=>got.push(e.data)});await rest();
const first=open.map(s=>s.u);open[0].say('item','41','a');
t.document.hidden=true;t.on.visibilitychange();
await rest();const hidden=open.length,places=held.size;
t.document.hidden=false;t.on.visibilitychange();await rest();
process.stdout.write(JSON.stringify({first,got,hidden,places,again:open.map(s=>s.u)}));""")
    assert out == {"first": ["/s?after=0"], "got": ["a"], "hidden": 0, "places": 0,
                   "again": ["/s?after=41"]}


@needs_node
def test_many_tabs_never_hold_more_than_three_and_the_one_in_front_gets_its_place() -> None:
    out = _js("""
const tabs=[];for(let i=0;i<7;i++){
 const t=tab();tabs.push(t);t.m.liveStream(()=>'/t'+i,{item(){}});await rest();}
const many=open.map(s=>s.u);
tabs[6].on.focus();await rest();const front=open.map(s=>s.u);
tabs[0].document.hidden=true;tabs[0].on.visibilitychange();await rest();
tabs[3].m.liveTick();await rest();
process.stdout.write(JSON.stringify({many,front,after:open.map(s=>s.u)}));""")
    assert out["many"] == ["/t0", "/t1", "/t2"]
    assert sorted(out["front"]) == ["/t0", "/t1", "/t6"]  # type: ignore[call-overload]
    assert sorted(out["after"]) == ["/t1", "/t3", "/t6"]  # type: ignore[call-overload]


@needs_node
def test_who_finds_no_place_looks_briefly_until_one_is_free() -> None:
    out = _js("""
const tabs=[],got=[];for(let i=0;i<4;i++){const t=tab();tabs.push(t);
 t.m.liveStream(l=>'/t'+i+'?after='+(l||0),{item:e=>got.push(e.data)},{brief:true});await rest();}
const four=open.map(s=>s.u);open[3].say('item','7','a');tabs[3].m.liveTick();await rest();
const same=open.length;tabs[0].document.hidden=true;tabs[0].on.visibilitychange();await rest();
tabs[3].m.liveTick();await rest();const free=open.map(s=>s.u);
tabs[0].document.hidden=false;tabs[0].on.focus();await rest();
process.stdout.write(JSON.stringify({four,got,same,free,front:open.map(s=>s.u),places:held.size}));""")
    assert out["four"] == ["/t0?after=0", "/t1?after=0", "/t2?after=0", "/t3?after=0&brief=1"]
    assert out["got"] == ["a"] and out["same"] == 4 and out["places"] == 3
    assert out["free"] == ["/t1?after=0", "/t2?after=0", "/t3?after=7"]
    front = sorted(out["front"])  # type: ignore[call-overload]
    assert len(front) == 4 and front[0] == "/t0?after=0" and sum("brief" in u for u in front) == 1


@needs_node
def test_a_stream_nobody_looks_at_is_closed_and_a_closed_one_stays_closed() -> None:
    out = _js("""
const t=tab();let look=true;const s=t.m.liveStream(()=>'/map',{message(){}},{wanted:()=>look});
await rest();const seen=open.length;look=false;t.m.liveTick();await rest();const away=open.length;
look=true;t.m.liveTick();await rest();const back=open.length;s.close();t.m.liveTick();await rest();
process.stdout.write(JSON.stringify({seen,away,back,closed:open.length,places:held.size}));""")
    assert out == {"seen": 1, "away": 0, "back": 1, "closed": 0, "places": 0}


@needs_node
def test_a_refusal_ends_it_and_is_told_once() -> None:
    out = _js("""
const t=tab();let told=0;t.m.liveStream(()=>'/x',{item(){}},{refused:()=>told++});await rest();
const s=open[0];s.readyState=2;s.onerror();t.m.liveTick();await rest();
process.stdout.write(JSON.stringify({told,places:held.size,streams:t.m.LIVE.all.size}));""")
    assert out == {"told": 1, "places": 0, "streams": 0}


def test_no_page_script_opens_a_stream_past_this_file() -> None:
    """One more EventSource somewhere would bring the locked-up browser back."""
    for path in sorted(_STATIC.glob("*.js")) + [_STATIC / "index.html"]:
        if path.name != "livestream.js":
            assert not re.search(r"new EventSource\(", path.read_text()), path.name


def test_the_map_is_built_when_it_is_first_opened() -> None:
    html = (_STATIC / "index.html").read_text()
    assert "window.osirisMapStart = () =>" in html
    assert "if (ACTIVE_SURFACE === 'browse' && !mpPicture()) window.osirisMapStart();" in html
    assert "window.osirisMapStart()" in (_STATIC / "console.js").read_text()
