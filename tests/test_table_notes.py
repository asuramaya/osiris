# ruff: noqa: E501
"""The table without what nobody reads line by line: closed work and notes of programs come when they are asked for; many alike
are one line; an agent without a name is not called by a sentence it wrote. And the repair of the old agents."""
from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import nameless_agents as na
from src.orchestrator.automatic import PROGRAMS, called, is_program, is_program_sql
from src.orchestrator.capture import open_thread, resolve_thread
from src.orchestrator.compositions import run_spec
from src.orchestrator.filing import maybe_of, projects_of, tally
from src.orchestrator.lineage import link_helpers_to_their_agents, register_spawn
from src.orchestrator.mounts import save_mount
from src.orchestrator.object_kinds import count_new, kind_counts

from tests.test_table_mail import _node, needs_node

NOW = datetime.now(UTC)


async def _notes(a: Actions) -> dict[str, Any]:
    out = {}
    for key, source, closed in (("open", "landing-auditor", False), ("closed", "landing-auditor", True),
                                ("hers", "agent:ada", True), ("taken", "landing-auditor", True)):
        out[key] = await open_thread(a, f"Branch '{key}' has waited too long", repo="shed", kind="obligation", source=source)
        if key == "taken":      # somebody reworded it: from then on it is theirs
            await a.assert_property(out[key], "corrected_summary", "Mend the roof first", "agent:ada", NOW, 0.9, evidence_class="self_declared")
        if closed:
            await resolve_thread(a, str(out[key]), source=source)
    return out


async def test_closed_work_and_notes_of_programs_come_only_when_asked_and_the_counts_stay_whole(actions: Actions) -> None:
    ids, pool = await _notes(actions), actions.pool

    async def rows(**scope: Any) -> dict[str, bool]:
        got = await run_spec(pool, {"op": "select", "scope": {"limit": 50, "types": ["Thread"], "context": True, "lines": True, "quiet": True, "sort": "made", **scope}})
        name = {str(v): k for k, v in ids.items()}
        return {name[r["id"]]: r.get("closed", False) for r in got["items"]}
    everything = {"open": False, "closed": True, "hers": True, "taken": True}
    for sort in ("made", "moved", "kind"):
        assert await rows(sort=sort, closed=False, programs=False) == {"open": False}
        assert await rows(sort=sort, closed=True, programs=False) == {"open": False, "hers": True, "taken": True}
        assert await rows(sort=sort, closed=False, programs=True) == {"open": False, "closed": True}
        assert await rows(sort=sort, closed=True, programs=True) == everything == await rows(sort=sort)
    assert await rows(closed=False, programs=False, q="waited") == everything     # words are looked for in everything
    for project in (None, ["shed"]):
        got = await kind_counts(pool, project=project)
        assert (got["closed"], got["notes"]) == (2, 1)
        assert sum(k["count"] for g in got["groups"] for k in g["kinds"] if k["type"] == "Thread") == 4
    before = await count_new(pool, since=NOW - timedelta(hours=1))
    await open_thread(actions, "The door is open", repo="shed", kind="task", source="agent:ada")
    await resolve_thread(actions, str(await open_thread(actions, "The door is shut", repo="shed", kind="task", source="agent:ada")), source="agent:ada")
    assert await count_new(pool, since=NOW - timedelta(hours=1)) == before + 1      # what the table shows at the start


async def test_what_a_hook_wrote_in_an_agents_name_is_a_note_and_never_what_the_agent_last_did(actions: Actions) -> None:
    pool, scope = actions.pool, {"limit": 50, "context": True, "lines": True, "quiet": True, "sort": "made"}
    seat = await actions.create_or_find_object("Seat", "seat:0000ada0", "agent:ada")
    await actions.assert_property(seat, "name", "Ada", "agent:ada", NOW, 0.9)
    ada = await actions.create_or_find_object("Agent", "agent:ada", "agent:ada")
    await actions.create_link(ada, seat, "holds", "agent:ada", NOW, 0.9)
    before = await count_new(pool, since=NOW - timedelta(hours=1))
    kinds = await kind_counts(pool)
    for n, words in enumerate(("Mend the roof", "MACHINE-MINTED FALLBACK HANDOFF: no complete settle before compaction (session 0000ada0, today)")):
        oid = await actions.create_or_find_object("Decision", f"decision:{n}", "agent:ada")
        await actions.assert_property(oid, "summary", words, "agent:ada", NOW, 0.9)
    for n, words in enumerate(("stopping; assignment 1234abcd (Mend the roof): in progress", "Ada's memory was condensed; it goes on as generation 3.")):
        oid = await actions.create_or_find_object("Message", f"message:{n}", "agent:ada")
        await actions.assert_property(oid, "summary", words, "agent:ada", NOW, 0.9)

    async def rows(**more: Any) -> dict[str, str]:
        got = await run_spec(pool, {"op": "select", "scope": {**scope, "types": ["Agent", "Decision"], **more}})
        return {r["canonical"]: r["title"] for r in got["items"]}
    for sort in ("made", "moved", "kind"):
        for closed in (False, True):
            assert await rows(sort=sort, closed=closed, programs=False) == {"agent:ada": "Mend the roof", "decision:0": "Mend the roof"}
            assert "decision:1" in await rows(sort=sort, closed=closed, programs=True)
    assert "decision:1" in await rows(closed=False, programs=False, q="FALLBACK")       # words are looked for in everything
    got = await kind_counts(pool)
    assert (got["closed"], got["notes"], got["notes_of"]) == (kinds["closed"], 1, {"Decision": 1})
    assert await count_new(pool, since=NOW - timedelta(hours=1)) == before + 3           # the decision and the two messages


async def test_a_helper_seen_later_belongs_to_the_agent_of_its_session(actions: Actions) -> None:
    a, pool = actions, actions.pool
    shed = await a.create_or_find_object("SoftwareProject", "repo:shed", "test")
    await a.create_link(await _agent(a, "agent:aaaa0001"), shed, "works_in", "agent:aaaa0001", NOW, 0.9, evidence_class="self_declared")
    await register_spawn(a, "agent-0new", session="aaaa0001-0000-4000-8000-000000000000")
    old = await _agent(a, "agent:0old", is_sidechain=True, session="aaaa0001")
    lost = await _agent(a, "agent:0lost", is_sidechain=True, session="ffff0001")
    new = await pool.fetchval("SELECT id FROM objects WHERE canonical='agent:0new'")
    assert (await projects_of(pool, [new, old, lost])) == {new: shed}
    assert await link_helpers_to_their_agents(a, dry_run=True) == 1 and old not in await projects_of(pool, [old])
    assert await link_helpers_to_their_agents(a) == 1 and await link_helpers_to_their_agents(a) == 0
    assert (await projects_of(pool, [new, old, lost])) == {new: shed, old: shed}


async def test_where_an_agent_came_from_says_its_project_a_few_steps_up_and_never_when_there_are_two(actions: Actions) -> None:
    a, pool = actions, actions.pool
    shed, barn = [await a.create_or_find_object("SoftwareProject", f"repo:{p}", "test") for p in ("shed", "barn")]
    seat = await a.create_or_find_object("Seat", "seat:0a", "test")
    at = {k: await _agent(a, f"agent:{k}") for k in ("root", "kid", "grand", "far", "both", "ring1", "ring2", "sat", "prop", "none")}
    far = [await _agent(a, f"agent:f{i}") for i in range(8)]

    async def link(frm: Any, to: Any, kind: str) -> None:
        await a.create_link(frm, to, kind, "test", NOW, 0.9, evidence_class="self_declared")
    await link(at["root"], shed, "works_in")
    await link(at["kid"], at["root"], "spawned_by")
    await link(at["grand"], at["kid"], "succeeded_from")
    await link(seat, barn, "governs")
    await link(at["sat"], seat, "holds")
    await link(at["both"], at["root"], "spawned_by")
    await link(at["both"], seat, "holds")
    await link(at["ring1"], at["ring2"], "spawned_by")
    await link(at["ring2"], at["ring1"], "succeeded_from")
    await a.assert_property(at["prop"], "succeeded_from", "agent:kid", "test", NOW, 0.9, evidence_class="self_declared")
    for below, above in zip(far, [*far[1:], at["root"]], strict=True):
        await link(below, above, "spawned_by")
    mail = await a.create_or_find_object("Message", "message:k1", "test")
    await link(mail, at["grand"], "sent_by")

    filed = await projects_of(pool)
    want = {"root": shed, "kid": shed, "grand": shed, "sat": barn, "prop": shed}
    assert {k: filed[v] for k, v in at.items() if v in filed} == want and filed[mail] == shed
    assert [i for i, f in enumerate(far) if f in filed] == [2, 3, 4, 5, 6, 7]       # six steps and no further
    everything = [r["id"] for r in await pool.fetch("SELECT id FROM objects")]
    assert await projects_of(pool, everything) == filed and [await projects_of(pool, [i]) for i in at.values()] == [
        {i: filed[i]} if i in filed else {} for i in at.values()]
    counted: dict[Any, int] = {}
    for r in await tally(pool, NOW - timedelta(days=1)):
        if r["type"] in ("Agent", "Message"):
            counted[r["project_id"]] = counted.get(r["project_id"], 0) + sum(r["n"])
    ours = [*at.values(), *far, mail]
    assert counted == {p: sum(1 for i in ours if filed.get(i) == p) for p in (shed, barn, None)}
    for p in (shed, barn):
        assert {i for i, q in filed.items() if q == p} <= set(await maybe_of(pool, p))


async def test_a_program_is_told_the_same_way_here_and_in_the_database(actions: Actions) -> None:
    some = [*PROGRAMS, "cron:tidy", "x-miner", "a-auditor", "agent:ada", "operator", "", "cronos", "miner"]
    for s in some:
        assert is_program(s) is await actions.pool.fetchval(f"SELECT {is_program_sql('$1::text')}", s), s
    assert called("landing-auditor") == "Landing check" and called("cron:tidy_up") == "Program cron tidy up"


async def test_an_agent_without_a_name_is_not_called_by_what_it_last_wrote(actions: Actions) -> None:
    for who in ("landing-auditor", "agent:5e55e55e"):
        await actions.create_or_find_object("Agent", who, who)
    await actions.create_or_find_object("Agent", "agent:0dd0dd0d", "agent:0dd0dd0d")
    await open_thread(actions, "Branch 'roof' has waited too long", repo="shed", kind="obligation", source="landing-auditor")
    await open_thread(actions, "The door is painted", repo="shed", kind="task", source="agent:5e55e55e")
    got = await run_spec(actions.pool, {"op": "select", "scope": {"limit": 50, "types": ["Agent"], "context": True, "lines": True, "sort": "made"}})
    by = {r["canonical"]: (r["title"], r["says"]) for r in got["items"]}
    assert by["landing-auditor"] == ("Landing check", "last wrote: Branch 'roof' has waited too long")
    assert by["agent:5e55e55e"] == ("An agent without a name", "last wrote: The door is painted")
    assert by["agent:0dd0dd0d"] == ("An agent without a name", "0dd0dd0d")


@needs_node
def test_many_alike_of_one_program_are_one_line_until_it_is_pressed() -> None:
    got = _node("""
      global.gmCount=n=>String(n).replace(/\\B(?=(\\d{3})+$)/g,',');
      const n=(id,b,program='Landing check')=>({id,type:'Thread',program,title:`Branch '${b}' has waited longer than 48 h`,created_at:'2026-12-28T10:00:00Z'});
      const rows=[n('1','a'),{id:'2',type:'Decision',title:'<b>x</b>'},n('3','b'),n('4','c'),n('5','d',undefined)]; rows[4].program=undefined;
      const one=t.tbAlike(rows), html=t.tbRowHtml(one[0]); t.TB.unfold[one[0].key]=true; const all=t.tbAlike(rows).length;
      t.TB.kinds={notes:253,closed:1735,groups:[]}; t.TB.kindsFor=''; const off=t.tbScope(null), said=t.tbNotesHtml(); t.TB.also={closed:true}; const shown=t.tbNotesHtml(), on=t.tbScope(null);
      t.TB.q='roof'; const words=t.tbNotesHtml(); t.TB.q=''; t.TB.kinds={groups:[]};
      process.stdout.write(JSON.stringify({ids:one.map(r=>r.id),alike:one[0].alike,html,all,two:t.tbAlike(rows.slice(0,3)).length,said,shown,none:t.tbNotesHtml(),words,scope:[off.closed,off.programs,on.closed,on.programs],hit:t.tbRowHtml({id:'8',type:'Thread',title:'Done',closed:true}),
        plain:t.tbRowHtml({id:'9',type:'Agent',title:'An agent without a name',says:'<i>'}),
        lesson:[{for_all:true},{project:'shed'},{}].map(x=>/tb-pj"[^>]*>([^<]*)</.exec(t.tbRowHtml({id:'8',type:'Practice',title:'A lesson',...x}))[1])}));""")
    assert got["ids"] == ["1", "2", "5"] and got["alike"] == 3 and got["all"] == 5 and got["two"] == 3
    assert "Landing check: 3 notes alike" in got["html"] and "data-story" not in got["html"] and 'data-tb="alike"' in got["html"]
    assert "1,735 closed work" in got["said"] and "253 notes of programs" in got["said"] and got["said"].count('aria-pressed="false"') == 2
    assert got["shown"].count('aria-pressed="true"') == 1 and got["none"] == got["words"] == "" and got["scope"] == [False, False, True, False]
    assert ">closed</span>" in got["hit"]
    assert got["lesson"] == ["all projects", "shed", ""]
    assert "&lt;i&gt;" in got["plain"] and "tb-says" in got["plain"]


async def _agent(a: Actions, canon: str, **props: Any) -> Any:
    oid = await a.create_or_find_object("Agent", canon, "test")
    for k, v in props.items():
        await a.assert_property(oid, k, v, canon, NOW, 0.6, evidence_class="direct_observation")
    return oid


async def test_old_agents_are_placed_where_that_is_certain_and_passers_by_leave_the_lists(actions: Actions, tmp_path: Path) -> None:
    a, pool = actions, actions.pool
    shed, barn = [await a.create_or_find_object("SoftwareProject", f"repo:{p}", "test") for p in ("shed", "barn")]
    for canon, project in (("agent:aaaa0001", shed), ("agent:aaaa0002", shed), ("agent:aaaa0002-ii", barn)):
        await a.create_link(await _agent(a, canon), project, "works_in", canon, NOW, 0.9, evidence_class="self_declared")
    loose = {
        "agent:h1": await _agent(a, "agent:h1", is_sidechain=True, session="aaaa0001"),        # its session has one project
        "agent:h2": await _agent(a, "agent:h2", is_sidechain=True, session="aaaa0002"),        # this one has two
        "agent:aaaa0001-iii": await _agent(a, "agent:aaaa0001-iii"),                            # a generation of a line with one
        "agent:bbbb0001": await _agent(a, "agent:bbbb0001", context_pct="12"),                  # a trial in the shed's folder
        "agent:bbbb0002": await _agent(a, "agent:bbbb0002"),                                    # worked there
        "agent:bbbb0003": await _agent(a, "agent:bbbb0003"),                                    # worked, nobody knows where
        "agent:bbbb0004": await _agent(a, "agent:bbbb0004"),                                    # its chat was written today
        "landing-auditor": await _agent(a, "landing-auditor"),                                  # a program
    }
    folder, old = tmp_path / "-home-me-code-shed", NOW.timestamp() - 9 * 86400
    folder.mkdir()
    for s in ("bbbb0001", "bbbb0002", "bbbb0004"):
        f = folder / f"{s}-0000-4000-8000-000000000000.jsonl"
        f.write_text('{"type":"user","message":{"content":"<note>"}}\n{"type":"user","message":{"content":[{"type":"text","text":"Is the   roof tight?"}]}}\n')
        if s != "bbbb0004":
            os.utime(f, (old, old))
    for who in ("agent:bbbb0002", "agent:bbbb0003"):
        await open_thread(a, f"{who} found a leak", kind="task", source=who, unlinked_because="a test")

    rows = await na.plan(pool, tmp_path)
    got = {r["canonical"]: (r["verdict"], r["project"]) for r in rows}
    assert got == {
        "agent:h1": ("place", "shed"), "agent:h2": ("pass", None), "agent:aaaa0001-iii": ("place", "shed"),
        "agent:bbbb0001": ("pass", None), "agent:bbbb0002": ("place", "shed"), "agent:bbbb0003": ("keep", None),
        "agent:bbbb0004": ("keep", None)}
    assert na.first_asked(next(r["chat"] for r in rows if r["canonical"] == "agent:bbbb0001")) == "Is the roof tight?"
    left = {r["canonical"]: r["verdict"] for r in await na.plan(pool, tmp_path, keep={"agent:bbbb0001"})}
    assert left["agent:bbbb0001"] == "keep" and left["agent:h1"] == "place"
    assert await na.carry_out(a, rows, "one") == {"helpers": 2, "place": 3, "pass": 2}
    filed = await projects_of(pool, list(loose.values()))
    assert all(filed[loose[k]] == shed for k in ("agent:h1", "agent:aaaa0001-iii", "agent:bbbb0002"))
    status = "SELECT status FROM objects WHERE id=$1"
    assert await pool.fetchval(status, loose["agent:bbbb0001"]) == "retired"
    assert {r["canonical"] for r in await na.plan(pool, tmp_path)} == {"agent:bbbb0003", "agent:bbbb0004"}      # the second time only what is kept
    nothing = {"helpers": 0, "place": 0, "pass": 0, "stay": 0}
    assert await na.undo(a, "another") == nothing
    assert await na.undo(a, "one") == {"helpers": 2, "place": 3, "pass": 2, "stay": 0} and await na.undo(a, "one") == nothing
    # all of it is as it was, also in what the counts say, and it can be done once more
    assert not set(loose.values()) & (await projects_of(pool)).keys()
    again = await na.plan(pool, tmp_path)
    assert {r["canonical"]: (r["verdict"], r["project"]) for r in again} == got
    assert await na.carry_out(a, again, "two") == {"helpers": 2, "place": 3, "pass": 2}
    assert (await projects_of(pool))[loose["agent:bbbb0002"]] == shed
    assert await na.undo(a, "two") == {"helpers": 2, "place": 3, "pass": 2, "stay": 0}
    assert await pool.fetchval(status, loose["agent:bbbb0001"]) == "active"


async def test_a_run_that_stopped_and_was_run_again_is_taken_back_whole_and_says_who_stays(actions: Actions, tmp_path: Path) -> None:
    a, pool = actions, actions.pool
    shed = await a.create_or_find_object("SoftwareProject", "repo:shed", "test")
    await a.create_link(await _agent(a, "agent:aaaa0001"), shed, "works_in", "agent:aaaa0001", NOW, 0.9, evidence_class="self_declared")
    h1, h2, before = [await _agent(a, f"agent:h{i}", is_sidechain=True, session="aaaa0001") for i in (1, 2, 3)]
    await a.create_link(before, shed, "works_in", "fleet-observer", NOW, 0.6, evidence_class="direct_observation")
    # the first run stops when the links stand; the second finds nobody left to place
    assert await link_helpers_to_their_agents(a, source=f"{na.ACTOR}:one") == 3
    assert await na.carry_out(a, await na.plan(pool, tmp_path), "one") == {"helpers": 0, "place": 0, "pass": 0}
    assert (await projects_of(pool, [h1, h2])) == {h1: shed, h2: shed}
    await a.create_link(h2, shed, "works_in", "fleet-observer", datetime.now(UTC), 0.6, evidence_class="direct_observation")
    assert await na.undo(a, "one") == {"helpers": 3, "place": 0, "pass": 0, "stay": 1}
    assert await projects_of(pool, [h1, h2, before]) == {h2: shed, before: shed}


@pytest.mark.parametrize("words", [["list", "--apply"], ["undo"]])
def test_the_script_writes_only_under_a_label(words: list[str]) -> None:
    import sys

    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "scripts/file_nameless_agents.py", *words], cwd=root, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(root)}, check=False)
    assert done.returncode == 2 and "--label" in done.stderr


@pytest.mark.parametrize("how", ["mounts", "is resumed", "writes", "helps again"])
async def test_who_was_taken_out_of_the_lists_is_back_in_them_the_moment_it_is_here(actions: Actions, tmp_path: Path, how: str) -> None:
    a, pool = actions, actions.pool
    here = {c: await _agent(a, c) for c in ("agent:cccc0001", "agent:cccc0002", "agent:cccc0003")}
    rows = [r for r in await na.plan(pool, tmp_path) if r["canonical"] != "agent:cccc0003"]
    assert (await na.carry_out(a, rows, "one"))["pass"] == 2
    await a.set_status(here["agent:cccc0003"], "retired", "it said goodbye", "agent:cccc0003")

    async def status(c: str) -> str:
        return str(await pool.fetchval("SELECT status FROM objects WHERE id=$1", here[c]))
    for c in ("agent:cccc0001", "agent:cccc0003"):
        if how in ("mounts", "is resumed"):
            await save_mount(pool, job_dir=str(tmp_path / "jobs" / c[6:]), agent_id=c, project=None, cwd="/tmp", model=None,
                             session_key=None, alive=how == "mounts")
        elif how == "writes":
            await open_thread(a, f"{c} found a leak", kind="task", source=c, unlinked_because="a test")
        else:
            await register_spawn(a, c.removeprefix("agent:"))
    assert await status("agent:cccc0001") == "active"
    assert await status("agent:cccc0002") == "retired"      # the one that did not come
    assert await status("agent:cccc0003") == "retired"      # and who went for a reason of its own stays gone
    assert (await na.undo(a, "one"))["pass"] == 1 and await status("agent:cccc0001") == "active"


async def test_a_mount_on_a_connection_of_its_own_brings_it_back_too(actions: Actions, tmp_path: Path) -> None:
    oid = await _agent(actions, "agent:cccc0001")
    await na.carry_out(actions, await na.plan(actions.pool, tmp_path), "one")
    async with actions.pool.acquire() as conn:
        await save_mount(conn, job_dir=str(tmp_path / "x"), agent_id="agent:cccc0001", project=None, cwd="/tmp", model=None, session_key=None)  # type: ignore[arg-type]
    assert await actions.pool.fetchval("SELECT status FROM objects WHERE id=$1", oid) == "active"
