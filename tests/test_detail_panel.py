# ruff: noqa: E501
"""The detail panel: what an object is linked to (one read, newest first) and how the panel draws."""
from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available in this environment")


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_links_come_grouped_with_counts_newest_first_and_can_be_asked_in_full(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    hub = await actions.create_or_find_object("Decision", "decision:hub", "t")
    made = [await actions.create_or_find_object("Commit", f"commit:{i:04d}", "t") for i in range(7)]
    for c in made:
        await actions.create_link(hub, c, "closed_by", "test", datetime.now(UTC), 1.0)
    other = await actions.create_or_find_object("Person", "person:ada", "t")
    await actions.create_link(other, hub, "cites", "test", datetime.now(UTC), 1.0)

    got = (await client.get(f"/objects/{hub}/links")).json()
    by = {(g["link"], g["dir"]): g for g in got["groups"]}
    closed = by[("closed_by", "out")]
    assert closed["count"] == 7 and len(closed["items"]) == 5
    assert [i["id"] for i in closed["items"]] == [str(c) for c in reversed(made)][:5]  # newest first
    assert by[("cites", "in")]["count"] == 1 and got["self"]["at"]
    assert got["groups"][0]["link"] == "closed_by"  # the biggest group first

    full = (await client.get(f"/objects/{hub}/links?link=closed_by&dir=out&limit=0")).json()
    assert len(full["groups"]) == 1 and len(full["groups"][0]["items"]) == 7

    # a link that was withdrawn is history, not a connection
    await actions.invalidate_link(hub, made[0], "closed_by", "test", datetime.now(UTC))
    now = (await client.get(f"/objects/{hub}/links?link=closed_by&dir=out&limit=0")).json()
    assert now["groups"][0]["count"] == 6
    assert str(made[0]) not in [i["id"] for i in now["groups"][0]["items"]]


async def test_links_of_nothing_is_a_404_not_an_empty_panel(client: httpx.AsyncClient) -> None:
    r = await client.get("/objects/00000000-0000-0000-0000-000000000000/links")
    assert r.status_code == 404


def _run(script: str) -> Any:
    assert _NODE is not None
    prelude = (
        "global.document={addEventListener(){},getElementById(){return null}};global.window=global;"
        f"require('vm').runInThisContext(require('fs').readFileSync({json.dumps(str(_STATIC / 'osiris.js'))},'utf8')"
        "+';globalThis.O=Osiris');const O=globalThis.O;"
        "const box=()=>({innerHTML:'',scrollTop:0,querySelector(){return {}},querySelectorAll(){return []}});")
    done = subprocess.run(
        [_NODE, "-e", prelude + f"(async()=>{{{script}}})().then(r=>process.stdout.write(JSON.stringify(r)))"],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


_STUB = """
const objs={d1:{id:'d1',type:'Commit',canonical:'commit:aef79709d87a',name:'commit:aef79709d87a',status:'active',
  properties:[{name:'subject',value:'Merge branch x',confidence:.85,source_id:'git',evidence_class:'authoritative_api'}]}};
global.fetch=async(u)=>{ if(u.includes('/links')) return {ok:true,status:200,json:async()=>({self:{at:new Date().toISOString()},
  groups:[{link:'authored_by',dir:'out',count:1,items:[{id:'p',type:'Person',label:'69973947+ada',at:''}]}]})};
  const id=u.split('/')[2].split('?')[0];
  return objs[id]?{ok:true,status:200,json:async()=>objs[id]}:{ok:false,status:404,json:async()=>({})};};
"""


@needs_node
def test_the_panel_says_loading_at_once_then_leads_with_the_subject_not_the_id() -> None:
    got = _run(_STUB + """
      const b=box(); const p=O.showObject(b,'d1',{}); const loading=b.innerHTML; await p;
      return {loading, shown:b.innerHTML};""")
    assert "Loading" in got["loading"]
    top = got["shown"].split("Technical details")[0]
    assert top.index("Merge branch x") < top.index("Written by")
    assert "commit:aef79709d87a" not in top and "person:" not in top   # ids and internal names stay folded
    assert "Written by" in got["shown"] and "authored_by" not in top and "Evidence" not in top


@needs_node
def test_a_failure_says_what_failed_with_a_retry_and_the_newest_click_wins() -> None:
    got = _run(_STUB + """
      const b=box(); await O.showObject(b,'nope',{}); const failed=b.innerHTML;
      const slow=global.fetch; let release;
      global.fetch=(u)=>u.includes('d1')&&!u.includes('/links')?new Promise(r=>{release=()=>r(slow(u))}):slow(u);
      const first=O.showObject(b,'d1',{}); await new Promise(r=>setTimeout(r,10));
      global.fetch=slow; await O.showObject(b,'nope',{}); release(); await first;
      return {failed, last:b.innerHTML};""")
    assert "could not be read" in got["failed"] and "error 404" in got["failed"] and "Try again" in got["failed"]
    assert "Merge branch x" not in got["last"] and "Try again" in got["last"]  # the older answer never drew


def test_the_one_panel_replaces_the_console_inspector() -> None:
    console = (_STATIC / "console.js").read_text()
    body = console.split("async function inspect(id) {", 1)[1].split("// \"Who else read", 1)[0]
    assert "Osiris.showObject(right, id," in body and "objectDetail" not in body


@needs_node
def test_names_lose_gits_number_a_seat_shows_no_age_and_a_time_has_its_exact_tooltip() -> None:
    got = _run(_STUB + """
      objs.s1={id:'s1',type:'Seat',canonical:'seat:1',name:'dustin',status:'active',properties:[
        {name:'stopped_reason',value:'Wedged months ago',source_id:'x',confidence:.9}]};
      const b=box(); await O.showObject(b,'s1',{}); const seat=b.innerHTML;
      await O.showObject(b,'d1',{}); return {seat, commit:b.innerHTML};""")
    assert "69973947+" not in got["commit"] and "ada" in got["commit"]
    assert " ago" not in got["seat"].split("dp-live")[0].split("dp-quiet")[1]   # no age on a seat
    assert 'data-stopped hidden' in got["seat"]  # shown only once it is known not to be running
    assert 'title="' in got["commit"].split("dp-quiet")[1].split("</div>")[0]    # exact time on hover


def test_a_commit_in_a_list_of_links_is_named_by_its_subject() -> None:
    assert "name='subject'" in (Path(__file__).parent.parent / "src/api/object_links.py").read_text()


@needs_node
def test_an_agent_names_its_own_project_and_a_project_shows_no_age() -> None:
    got = _run(_STUB + """
      objs.a1={id:'a1',type:'Agent',canonical:'agent:x',name:'Khnum',status:'active',properties:[
        {name:'project',value:'osiris',source_id:'x',confidence:.9}]};
      objs.r1={id:'r1',type:'SoftwareProject',canonical:'repo:lso',name:'lso',status:'active',properties:[]};
      const lk=global.fetch; global.fetch=async(u)=>u.includes('/links')?{ok:true,status:200,json:async()=>({
        self:{at:new Date().toISOString()},groups:[{link:'works_in',dir:'out',count:3,
        items:[{id:'c',type:'SoftwareProject',label:'repo:cdking',at:''}]}]})}:lk(u);
      const b=box(); await O.showObject(b,'a1',{}); const agent=b.innerHTML;
      await O.showObject(b,'r1',{}); return {agent, project:b.innerHTML};""")
    quiet = lambda h: h.split("dp-quiet")[1].split("</div>")[0]  # noqa: E731
    assert "osiris" in quiet(got["agent"]) and "cdking" not in quiet(got["agent"])
    assert " ago" not in quiet(got["project"])
