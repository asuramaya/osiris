"""The agent list: a time is never followed by a second 'ago'."""
# ruff: noqa: E501
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"


def test_a_time_is_never_followed_by_a_second_ago() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const c=require('./crew.js'); const now=Date.parse('2026-12-24T12:00:00Z');
const status=c.crewStatusHtml({context:40,at:(now-8*3600e3)/1000},'Ada',now);
const work=c.crewWorkHtml({piles:[{key:'yours',name:'Yours',count:1}],items:[{id:'a',pile:'yours',
  title:'t',why:'w',touched:new Date(now-8*3600e3).toISOString(),can:[]}]},
  {busy:{},said:{},drafts:{},who:false,undo:null},now);
process.stdout.write(JSON.stringify({status,work}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert "ago ago" not in out["status"] and "ago ago" not in out["work"]
    assert "8 hours ago" in out["status"] and "Last touched 8 hours ago." in out["work"]


def test_the_list_bar_filters_sorts_pins_and_moves_in_plain_node() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const L=require('./agentlist.js');
const v=()=>({states:[],roles:[],sort:'activity',pins:{projects:[],agents:[]}});
const S=[
 {id:'a',name:'Ada',project:'p',state:'idle',at:'2026-12-24T01:00:00Z',line:'reading mail'},
 {id:'b',name:'Bo',project:'p',state:'working',at:'2026-12-24T00:00:00Z',line:'tests'},
 {id:'c',name:'Cy',project:'q',state:'waiting',at:'2026-12-23T00:00:00Z',line:''},
 {id:'d',name:'Di',project:'q',state:'finished',at:'2026-12-22T00:00:00Z',line:'done'}];
const roles={a:{role:'leader'},b:{role:'worker',leader:'a'}};
const hide=L.listFilter(S,v(),'',roles).map(s=>s.id);
const stopped=Object.assign(v(),{states:['stopped']});
const onlyStopped=L.listFilter(S,stopped,'',roles).map(s=>s.id);
const find=L.listFilter(S,v(),'mail',roles).map(s=>s.id);
const workers=L.listFilter(S,Object.assign(v(),{roles:['worker']}),'',roles).map(s=>s.id);
const act=L.listAgentOrder(L.listFilter(S,v(),'',roles),v(),null).map(s=>s.id);
const pinned=Object.assign(v(),{pins:{projects:['q'],agents:['bo']}});
const pa=L.listAgentOrder(L.listFilter(S,pinned,'',roles),pinned,null).map(s=>s.id);
const pp=L.listProjectOrder(['p','q'],{p:'2',q:'1'},pinned);
const mv=L.listMove(['x','y','z'],'z',-1), tg=L.listTogglePin(['x'],'x');
const bar=L.listBarHtml(Object.assign(v(),{states:['working']}),'');
process.stdout.write(JSON.stringify({hide,onlyStopped,find,workers,act,pa,pp,mv,tg,
  chip:bar.includes('Clear the filter Working'),plus:bar.includes('New project'),
  pops:bar.split('<details').length-1}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out["hide"] == ["a", "b", "c"]  # a finished one never shows unless Stopped is asked for
    assert out["onlyStopped"] == ["d"] and out["find"] == ["a"] and out["workers"] == ["b"]
    assert out["act"] == ["c", "b", "a"]  # waiting for you first, then working, then idle
    assert out["pa"] == ["b", "c", "a"]  # the pinned agent first, then the rest by activity
    assert out["pp"] == ["q", "p"] and out["mv"] == ["x", "z", "y"] and out["tg"] == []
    assert out["chip"] and out["plus"] and out["pops"] == 2      # View and +


def test_rows_hold_still_while_the_pointer_is_in_the_list_and_settle_after() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const L=require('./agentlist.js'); const id=(x)=>x;
const first=L.listStable(['a','b','c'],'k',id);
L.LIST.hold=true;
const held=L.listStable(['c','a','b','d'],'k',id);   // activity reordered them, and d is new
L.LIST.hold=false;
const settled=L.listStable(['c','a','b','d'],'k',id);
process.stdout.write(JSON.stringify({first,held,settled}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out["first"] == ["a", "b", "c"]
    assert out["held"] == ["a", "b", "c", "d"]  # the old order kept, the new one last
    assert out["settled"] == ["c", "a", "b", "d"]  # the real order once nothing is held


async def test_roles_say_leader_worker_or_on_its_own_from_the_managed_by_links(
        actions: Any) -> None:
    from datetime import UTC, datetime

    from src.orchestrator.agent_roles import read_roles
    from src.orchestrator.seats import bind_holder, ensure_seat

    seats: dict[str, str] = {}
    people = (("lead", "agent:aaaa1111", "jobL"), ("work", "agent:bbbb2222", "jobW"),
              ("solo", "agent:cccc3333", "jobS"))
    for handle, agent, job in people:
        seats[handle] = (await ensure_seat(actions, house="osiris", handle=handle,
                                           source="test"))["seat_id"]
        await actions.create_or_find_object("Agent", agent, "test")
        await bind_holder(actions, seat_id=seats[handle], agent_id=agent)
        await actions.pool.execute(
            "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
            "VALUES ($1, $2, 'osiris', '/w')", f"/h/.claude/jobs/{job}", agent)
    worker = await actions.create_or_find_object("Seat", seats["work"], "test")
    leader = await actions.create_or_find_object("Seat", seats["lead"], "test")
    await actions.create_link(worker, leader, "managed_by", "test", datetime.now(UTC), 0.9)
    roles = await read_roles(actions.pool)
    assert roles["jobL"]["role"] == "leader"
    assert roles["jobW"] == {"role": "worker", "leader": "jobL"}
    assert "jobS" not in roles  # on its own: no mark


def test_strip_letters_tell_clashing_names_apart_and_a_drop_places_a_pin() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const L=require('./agentlist.js');
const ini=L.listInitials(['Sera','Seko','Ada','Bo']);
const same=L.listInitials(['Sera','Sera']);
process.stdout.write(JSON.stringify({ini,same,
  above:L.listPlace(['a','b','c'],'c','a'), end:L.listPlace(['a','b'],'x','nobody'),
  moved:L.listPlace(['a','b','c'],'a','c')}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out["ini"] == {"Sera": "Sr", "Seko": "Sk", "Ada": "A", "Bo": "B"}
    assert out["same"] == {"Sera": "S"}  # one agent twice is still one agent
    assert out["above"] == ["c", "a", "b"] and out["end"] == ["a", "b", "x"]
    assert out["moved"] == ["b", "a", "c"]


def test_the_list_is_drawn_again_when_the_roles_arrive_even_before_the_surface_is_named() -> None:
    # opened straight on Global (?open=global) the surface name is not set when the first read
    # returns: the tick must still redraw the list, or the role marks and order come late
    crew = (_STATIC / "crew.js").read_text()
    tick = crew[crew.index("async function crewTick()"):crew.index("async function crewWork(")]
    assert "talkOpenNow() || document.getElementById('talk-list')" in tick


def test_a_finished_agent_whose_session_still_runs_stands_in_the_list_dimmed() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const c=require('./crew.js'); c.LIST.loaded=true;
const mk=(id,name,state,open)=>({id,name,project:'p',state,open,at:'2026-12-24T01:00Z',line:'x'});
const S=[mk('a','Ada','finished',true),
 mk('b','Bo','finished',false),
 mk('c','Cy','working',true)];
const html=c.crewTreeHtml(S,[],{live:null,counts:{},said:{},busy:{},roles:{},needs:{}},{});
process.stdout.write(JSON.stringify({ada:html.includes('data-key="ada" data-state="finished"'),
  bo:html.includes('data-key="bo"'),cy:html.includes('data-key="cy"'),
  words:html.includes('Idle, ')}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert out == {"ada": True, "bo": False, "cy": True, "words": True}


def test_before_the_first_answer_the_list_says_nothing_it_could_get_wrong() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = """
const c=require('./crew.js'); c.LIST.loaded=true;
const ui={live:null,counts:{},said:{},busy:{},roles:{},needs:{}};
const before=c.crewTreeHtml(null,[],ui,{}), after=c.crewTreeHtml([],[],ui,{});
process.stdout.write(JSON.stringify({before,after}));
"""
    out = json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True,
                                    text=True, timeout=30, check=True).stdout)
    assert "crew-skel" in out["before"] and "No agent is running" not in out["before"]
    assert "No agent is running" in out["after"]      # only after an answer that says so


def test_the_start_of_the_page_asks_for_the_first_screen_not_for_the_map() -> None:
    boot = (_STATIC / "console.js").read_text()
    start = boot[boot.index("// The first screen first."):]
    # nothing before homeStart() waits for the map's reads, and the map's reads are one lazy call
    assert "await Promise.all([loadProjects(), loadObjectSet()" not in boot
    assert start.index("homeStart();") < start.index("function ensureMapData") + 2000
    assert "await ensureMapData();" in boot[boot.index("if (page === 'browse')"):]
    page = (_STATIC / "conversation.js").read_text()
    assert "homeReady = homeLoad()" in page and "try { await homeLoad(); }" not in page


def test_the_page_starts_after_its_last_script() -> None:
    """homeStart lives in home.js, read after console.js: starting inside console.js threw
    'homeStart is not defined' on every load."""
    page = (_STATIC / "index.html").read_text()
    call = page.index("<script>osirisBoot();</script>")
    assert page.count("osirisBoot()") == 1 and call > page.rindex('<script src="/ui/')
    boot = (_STATIC / "console.js").read_text()
    body = boot[boot.index("function osirisBoot() {"):]
    assert "\n  homeStart();" in body and "\nhomeStart();" not in boot


def test_the_maps_table_is_drawn_when_its_drawer_is_open_not_with_the_first_draw() -> None:
    page = (_STATIC / "console.js").read_text()
    assert "if (TABLE_DRAWER_OPEN) renderTableProjection($('browse-table'), filtered);" in page
    toggle = page[page.index("TABLE_DRAWER_OPEN = !TABLE_DRAWER_OPEN;"):]
    assert "if (TABLE_DRAWER_OPEN) renderEntityExplorerStage();" in toggle[:400]  # opening draws it


def test_an_agent_that_is_not_running_follows_the_filters_too() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available in this environment")
    lib = Path(__file__).parent.parent / "src" / "ui" / "static"
    script = (f"const L=require({json.dumps(str(lib / 'agentlist.js'))});"
              f"const h=require({json.dumps(str(lib / 'home.js'))});"
              "const v=(s,r)=>({states:s,roles:r}),a={name:'Bo',project:'yard'};"
              "process.stdout.write(JSON.stringify([L.listOff(a,v([],[]),''),L.listOff(a,v(['stopped'],[]),''),"
              "L.listOff(a,v(['working'],[]),''),L.listOff(a,v([],['leader']),''),[0,49,50,69,70,100].map(h.pctLevel)]))")
    got = json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    assert got[:4] == [True, True, False, False]
    assert got[4] == ["green", "green", "amber", "amber", "red", "red"]     # one scale everywhere


def _tree(extra: str, sessions: str, seats: str, at: str = "{}") -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not available")
    script = f"""
const c=require('./crew.js'); c.LIST.loaded=true;
const mk=(id,name,project,state)=>({{id,name,project,state,open:true,at:'2026-12-24T01:00Z',line:'x'}});
c.CREW.sys={{systems:[{{name:'ada',lead:'seat:ada',head:'repo:hub',container:true,projects:['repo:alpha','repo:beta','repo:gamma']}}]}};
{extra}
const html=c.crewTreeHtml({sessions},{seats},{{live:null,counts:{{}},said:{{}},busy:{{}},roles:{{}},needs:{{}}}},{at});
const names=(h)=>(h.match(/crew-nm"[^>]*>([^<]*)</g)||[]).map(x=>x.replace(/^[^>]*>/,'').replace('<',''));
process.stdout.write(JSON.stringify({{html, heading:(html.match(/class="crew-sname"[^>]*>([^<]*)</g)||[]).map(x=>x.replace(/^[^>]*>/,'').replace('<','')),
  atRest:html.includes('3 at rest'), count:html.includes('3 projects'), restLines:(html.match(/data-crew-rest="([^"]*)"/g)||[]), names:names(html), solo:html.includes('data-id="solo"')}}));"""
    return json.loads(subprocess.run([node, "-e", script], cwd=_STATIC, capture_output=True, text=True, timeout=30, check=True).stdout)  # type: ignore[no-any-return]


def test_a_system_at_rest_is_one_line_that_counts_all_its_projects_and_nothing_stands_under_it() -> None:
    out = _tree("", "[mk('z','Zed','solo','working')]", "[{name:'Bea',project:'beta'}]")
    assert out["heading"] == ["Ada\u2019s system"] and out["atRest"], out      # says it is a system, names its lead, counts the project nobody has a line for
    assert out["restLines"] == ['data-crew-rest="system:ada"'] and out["names"] == ["Zed"], out   # one line: the three projects and the lead are not under it
    assert out["solo"], out                                                    # a project of no system stays as it was
    page = _tree("global.TALK={system:true,project:'ada'};", "[]", "[]", "{project:'ada'}")
    assert page["atRest"] and page["names"] == [], page                         # with its page open the projects do not stand twice


def test_a_system_at_work_opens_with_its_lead_first_and_once() -> None:
    out = _tree("c.CREW.rest={};", "[mk('l','Ada','hub','working'), mk('a','Ann','alpha','working')]", "[{name:'Gus',project:'gamma'}]")
    assert out["count"] and not out["atRest"], out
    assert out["names"][:2] == ["Ada", "Ann"] and out["names"].count("Ada") == 1, out    # the lead first, and not again in the house it works in
    assert out["restLines"] == ['data-crew-rest="beta"'], out                  # beta has nobody: one closed line; gamma has a seat that can be started
    unfolded = _tree("c.CREW.rest={'system:ada':true};", "[]", "[{name:'Ada',project:'hub'},{name:'Gus',project:'gamma'}]")
    assert unfolded["names"][:1] == ["Ada"] and "Start" in unfolded["html"], unfolded   # not running: its mark and Start, first
