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


@needs_node
def test_the_pages_own_rounds_go_three_at_a_time_and_what_a_person_opens_never_waits() -> None:
    """A browser has six connections: a round of slow readings used to hold them all, and the
    conversation somebody opened waited until one was free."""
    out = _js("""(async()=>{
const open=new Map(); let most=0;
global.fetch=u=>new Promise(go=>{ open.set(u,()=>{open.delete(u);go(ok({u}))}); most=Math.max(most,open.size); });
const tick=()=>new Promise(d=>setTimeout(d,2));
const own=['/needs','/permissions','/work?limit=500&who=a','/agents/status','/conversations?level=agent'];
const all=own.map(u=>n.netJson(u)); all.push(n.netSide('/home?happened=no')); await tick();
const first=[...open.keys()];
// one that still waits is shared, also after something was written
const again=n.netJson('/agents/status'); n.NET.wrote++; const later=n.netJson('/agents/status');
const words=n.netFetch('/sessions/x/conversation?limit=60'), file=n.netJson('/sessions/x/files/read?path=a');
await tick(); const beside=[...open.keys()].slice(3);
open.get('/sessions/x/conversation?limit=60')(); open.get('/sessions/x/files/read?path=a')();
await words; await file; most=0; let sent=first.length;
while(open.size){ const [u,go]=[...open][0]; go(); await tick(); await tick(); }
const got=await Promise.all([...all.slice(0,5),again,later]);
process.stdout.write(JSON.stringify({first,beside,most,got:got.map(x=>x.u),busy:n.NET.busy,
line:n.NET.line.length}));})()""")
    assert out["first"] == ["/needs", "/permissions", "/work?limit=500&who=a"]
    assert out["beside"] == ["/sessions/x/conversation?limit=60", "/sessions/x/files/read?path=a"]
    assert out["most"] == 3 and out["busy"] == 0 and out["line"] == 0
    assert out["got"] == ["/needs", "/permissions", "/work?limit=500&who=a", "/agents/status",
                          "/conversations?level=agent", "/agents/status", "/agents/status"]


@needs_node
def test_a_reading_that_fails_gives_its_place_to_the_next() -> None:
    out = _js("""(async()=>{
n.NET.retry=[]; global.fetch=async u=>u==='/global'?ok({fine:1}):drop();
const bad=['/needs','/permissions','/agents/status'].map(u=>n.netJson(u).catch(()=>'failed'));
const good=await n.netJson('/global');
process.stdout.write(JSON.stringify({good,bad:await Promise.all(bad),busy:n.NET.busy}));})()""")
    assert out == {"good": {"fine": 1}, "bad": ["failed"] * 3, "busy": 0}


@needs_node
def test_the_page_knows_from_its_address_what_will_stand_in_the_middle() -> None:
    out = _js("""
const at=(search,o={})=>{ global.location={search,hash:o.hash||'',pathname:'/ui/'}; global.window={innerWidth:o.wide||1440,localStorage:{getItem:k=>(o.local||{})[k]||null},sessionStorage:{getItem:k=>(o.session||{})[k]||null}}; return n.netMiddle(); };
process.stdout.write(JSON.stringify([at('?open=agent:j1&v=details'), at('?open=project:a%20b'), at('?open=global'),
 at('?open=global&m=map'), at('?open=global&m=map',{wide:390}), at('?open=global&m=table'),
 at(''), at('',{wide:390}), at('',{session:{'osiris.conversation':'j7'}}), at('',{session:{'osiris.surface':'browse'}}), at('?page=map'), at('?open=who:Ada'), at('?open=agent:j1&sub=helper:h'), at('?open=global&v=list')]));""")
    # Global in Agents has no table: only the Map place (m=map, m=table in the address) asks for what it shows
    assert out == [{"job": "j1"}, {"project": "a b"}, {}, {"map": True}, {}, {"table": True},
                   {}, {}, {"job": "j7"}, {}, {}, {}, {}, {}]


@needs_node
def test_what_stands_in_the_middle_is_asked_for_first_and_a_new_visitor_gets_global() -> None:
    out = _js("""(async()=>{
const run=async(search,answers)=>{ const asked=[]; global.location={search,hash:'',pathname:'/ui/'}; global.window={innerWidth:1440,localStorage:{getItem:()=>null},sessionStorage:{getItem:()=>null}};
  for(const k of Object.keys(n.NET_EARLY)) delete n.NET_EARLY[k];
  global.fetch=async(u,o)=>{ asked.push(u); const d=answers[u]; if(d===undefined) return ok({},404); return ok(d); };
  n.netEarlyStart(); await new Promise(x=>setTimeout(x,20)); return asked; };
const project=await run('?open=project:shed',{});
const plain=await run('',{}), global_=await run('?open=global&m=table',{});
process.stdout.write(JSON.stringify({project,plain,global_,table:n.NET_EARLY.table.body===n.NET_TABLE}));})()""")
    project, plain, everything = out["project"], out["plain"], out["global_"]
    assert project[0] == "/projects/shed/conversation?look=1&said=1"  # type: ignore[index]
    assert "/compositions/run-spec" not in plain and not [u for u in plain if "/sessions/" in u]  # type: ignore[operator]
    assert everything[0] == "/compositions/run-spec" and out["table"] is True  # type: ignore[index]


@needs_node
def test_the_table_asks_the_very_question_that_was_asked_ahead_and_takes_its_answer_once() -> None:
    out = _js("""(async()=>{
let posts=[]; global.fetch=async(u,o)=>{ posts.push(o.body); return ok({items:[],from:'late'}); };
Object.assign(global,{NET_EARLY:n.NET_EARLY,NET:n.NET,TALK:{project:'*'},document:undefined}); const t=require('./table.js');
n.NET_EARLY.table={at:Date.now(),body:n.NET_TABLE,res:Promise.resolve(ok({items:[],from:'early'}))};
const first=await t.tbAsk(null), second=await t.tbAsk(null);
n.NET_EARLY.table={at:Date.now(),body:n.NET_TABLE,res:Promise.resolve(null)}; const failed=await t.tbAsk(null);
n.NET_EARLY.table={at:Date.now(),body:n.NET_TABLE,res:Promise.resolve(ok({from:'early'}))}; TALK.project='shed'; const other=await t.tbAsk(null);
process.stdout.write(JSON.stringify({got:[first,second,failed,other].map(x=>x.from),same:posts[0]===n.NET_TABLE,posts:posts.length}));})()""")
    assert out == {"got": ["early", "late", "late", "late"], "same": True, "posts": 3}


@needs_node
def test_the_agent_list_is_asked_for_with_the_answer_the_page_holds() -> None:
    out = _js("""(async()=>{ const said=[]; let tag='"1"', now={sessions:[1]};
global.fetch=async(u,i)=>{ const has=i.headers['If-None-Match']; said.push(has);
  if(has===tag) return {ok:false,status:304,headers:{get:()=>null}};
  return {ok:true,status:200,headers:{get:k=>k==='etag'?tag:null},text:async()=>JSON.stringify(now)}; };
const u='/home?happened=no', a=await n.netHeld(u), one=await a.json(); one.sessions.push('mine');
const b=await n.netHeld(u), two=await b.json(); tag='"2"'; now={sessions:[]}; const c=await (await n.netHeld(u)).json();
process.stdout.write(JSON.stringify({ok:[a.ok,b.ok,b.status],two,c,said}));})()""")
    assert out == {"ok": [True, True, 200], "two": {"sessions": [1]}, "c": {"sessions": []}, "said": ['""', '"1"', '"1"']}
