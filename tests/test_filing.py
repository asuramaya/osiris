"""One answer to "which project is this in", and the fold that once emptied a project."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import filing
from src.orchestrator.filing import maybe_of, projects_of, tally
from src.orchestrator.graph_layout import layout_batch
from src.orchestrator.graph_migrations import run_migration
from src.orchestrator.graph_physics import _project_membership
from src.orchestrator.graph_stream import decode_snapshot, fetch_objects, fetch_snapshot
from src.orchestrator.projects import _move_project_estate, fold_project
from src.orchestrator.seats import held_seat, held_seat_handles

NOW = datetime(2026, 7, 1, tzinfo=UTC)


async def _obj(a: Actions, type_: str, canonical: str, **props: Any) -> uuid.UUID:
    oid = await a.create_or_find_object(type_, canonical, "test")
    for name, value in props.items():
        await a.assert_property(oid, name, value, "test", NOW, 0.9)
    return oid


async def _repo(a: Actions, name: str) -> uuid.UUID:
    return await _obj(a, "SoftwareProject", f"repo:{name}", name=name)


async def _link(a: Actions, f: uuid.UUID, t: uuid.UUID, kind: str) -> None:
    await a.create_link(f, t, kind, "test", NOW, 0.9)


async def _alias(a: Actions, old: str, oid: uuid.UUID) -> None:
    await a.pool.execute(
        "INSERT INTO object_aliases (type, alias, object_id, because, actor) "
        "VALUES ('SoftwareProject', $1, $2, 'renamed', 'test')", f"repo:{old}", oid)


async def test_every_stated_way_of_naming_a_project_files_the_object(actions: Actions) -> None:
    here, other = await _repo(actions, "here"), await _repo(actions, "other")
    await _alias(actions, "oldname", here)
    linked = await _obj(actions, "Thread", "thread:f1", project="other")
    await _link(actions, linked, here, "in_repo")
    renamed = await _obj(actions, "Agent", "agent:f2", project="oldname")
    tree = await _obj(actions, "Worktree", "worktree:f3")
    await _link(actions, tree, here, "worktree_of")
    worker = await _obj(actions, "Agent", "agent:f4")
    await _link(actions, worker, here, "works_in")
    await actions.invalidate_link(worker, here, "works_in", "test", NOW)
    broadcast = await _obj(actions, "Message", "message:f5")
    await _link(actions, broadcast, other, "broadcast_to")
    await _link(actions, broadcast, worker, "sent_by")
    mail = await _obj(actions, "Message", "message:f6")
    await _link(actions, mail, worker, "sent_by")
    by_property = await _obj(actions, "Message", "message:f7")
    await _link(actions, by_property, renamed, "sent_by")
    seat = await _obj(actions, "Seat", "seat:f8")
    await _link(actions, seat, here, "governs")

    want = {linked: here, renamed: here, tree: here, worker: here, broadcast: other, mail: here,
            by_property: here, seat: here, here: here, other: other}
    assert await projects_of(actions.pool) == want
    for oid, project in want.items():  # asked one at a time, as a live update does
        assert await projects_of(actions.pool, [oid]) == {oid: project}


async def test_what_names_no_single_project_stays_unfiled(actions: Actions) -> None:
    one, two, closed = [await _repo(actions, n) for n in ("one", "two", "closed")]
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", closed)
    both = await _obj(actions, "Seat", "seat:g1")
    await _link(actions, both, one, "governs")
    await _link(actions, both, two, "governs")
    desk = await _obj(actions, "Message", "message:g2")
    await _link(actions, desk, closed, "broadcast_to")
    loose = await _obj(actions, "Thread", "thread:g3")
    assert await projects_of(actions.pool, [both, desk, loose]) == {}
    assert await projects_of(actions.pool, []) == {}


async def test_mail_is_filed_where_its_sender_worked_when_it_was_sent(actions: Actions) -> None:
    first, later = await _repo(actions, "first"), await _repo(actions, "later")
    sender = await _obj(actions, "Agent", "agent:h1")
    await _link(actions, sender, first, "works_in")
    mail = await _obj(actions, "Message", "message:h2")
    await _link(actions, mail, sender, "sent_by")
    await _link(actions, sender, later, "works_in")
    assert (await projects_of(actions.pool, [mail]))[mail] == first


async def test_canvas_live_updates_and_layout_agree(actions: Actions) -> None:
    here = await _repo(actions, "here")
    worker = await _obj(actions, "Agent", "agent:i1")
    await _link(actions, worker, here, "works_in")
    mail = await _obj(actions, "Message", "message:i2")
    await _link(actions, mail, worker, "sent_by")
    loose = await _obj(actions, "Thread", "thread:i3")
    notice = await actions.create_or_find_object("Message", "message:i4", "cron:housekeeping")
    await layout_batch(actions, limit=1000)
    snap = decode_snapshot(await fetch_snapshot(actions.pool))
    drawn = {i: snap["projects"][c]
             for i, c in zip(snap["object_ids"], snap["project_code"], strict=True)}
    assert drawn[str(mail)] == "repo:here"
    assert drawn[str(notice)] == "system" and drawn[str(loose)] == "unfiled"
    assert (await fetch_objects(actions.pool, [mail], []))["nodes"][0]["project"] == "repo:here"
    membership = await _project_membership(actions)
    assert membership[mail] == here and here not in membership


async def test_folding_a_project_into_its_own_old_name_changes_nothing(actions: Actions) -> None:
    project = await _repo(actions, "newname")
    await _alias(actions, "oldname", project)
    commit = await _obj(actions, "Commit", "commit:j1")
    await _link(actions, commit, project, "in_repo")
    out = await fold_project(actions, dupe="oldname", into="newname", evidence="same",
                             actor="agent:test")
    if "one project" not in out["error"]:  # the old name was not resolvable: refused earlier
        assert "unknown" in out["error"]
    out = await fold_project(actions, dupe="repo:newname", into="newname", evidence="same",
                             actor="agent:test")
    assert "one project under two names" in out["error"]
    with pytest.raises(ValueError, match="into itself"):
        await _move_project_estate(actions, project, project, "repo:newname", "repo:newname",
                                   "agent:test", NOW)
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM links WHERE to_id=$1 AND valid_until IS NULL", project) == 1


async def test_links_lost_to_a_self_fold_come_back_once(actions: Actions) -> None:
    project, other = await _repo(actions, "hurt"), await _repo(actions, "fine")
    commit = await _obj(actions, "Commit", "commit:k1")
    agent = await _obj(actions, "Agent", "agent:k2")
    refiled = await _obj(actions, "Thread", "thread:k3")
    await actions.create_link(commit, project, "in_repo", "git", NOW, 0.7, evidence_class="DERIVED")
    await _link(actions, agent, project, "works_in")
    await _link(actions, refiled, project, "in_repo")
    moved = await _obj(actions, "Commit", "commit:k4")
    await _link(actions, moved, other, "in_repo")
    when = datetime(2026, 7, 2, tzinfo=UTC)
    for f, kind in ((commit, "in_repo"), (agent, "works_in"), (refiled, "in_repo")):
        await actions.invalidate_link(f, project, kind, "test", when)
    await actions.invalidate_link(moved, other, "in_repo", "test", when)  # one kind only
    await _link(actions, refiled, other, "in_repo")

    async def run(**kw: Any) -> dict[str, Any]:
        return await run_migration(actions.pool, "self_fold_links", actor="agent:test", **kw)

    assert (await run())["links"] == 2
    assert "requires because" in (await run(dry_run=False))["error"]
    assert await projects_of(actions.pool, [commit]) == {}
    assert (await run(dry_run=False, because="repair"))["links"] == 2
    back = await actions.pool.fetchrow(
        "SELECT source_id, confidence, evidence_class, first_seen FROM links "
        "WHERE from_id=$1 AND valid_until IS NULL", commit)
    assert (back["source_id"], round(back["confidence"], 2), back["evidence_class"]) == (
        "git", 0.7, "DERIVED")
    assert await projects_of(actions.pool, [commit, refiled]) == {commit: project, refiled: other}
    assert (await run())["links"] == 0


async def test_many_agents_get_the_seat_each_would_get_alone(actions: Actions) -> None:
    seats = [await _obj(actions, "Seat", f"seat:m{i}", handle=f"handle{i}") for i in range(3)]
    ids = ["agent:m1", "agent:m1-ii", "agent:m1-iii", "agent:m2", "agent:m2-ii", "agent:m2-iii",
           "agent:m22", "agent:m3"]
    agents = {i: await _obj(actions, "Agent", i) for i in ids}
    await _link(actions, agents["agent:m1-ii"], seats[0], "holds")
    await _link(actions, agents["agent:m2"], seats[1], "holds")  # one lineage, two seats: only
    await _link(actions, agents["agent:m2-ii"], seats[2], "holds")  # an exact holder is answered
    alone = {i: seat["handle"] for i in ids if (seat := await held_seat(actions.pool, i))}
    assert await held_seat_handles(actions.pool, ids) == alone
    assert alone == {"agent:m1": "handle0", "agent:m1-ii": "handle0", "agent:m1-iii": "handle0",
                     "agent:m2": "handle1", "agent:m2-ii": "handle2"}


async def _tallied(a: Actions) -> dict[tuple[Any, bool, str], int]:
    return {(r["project_id"], r["upkeep"], r["type"]): sum(r["n"])
            for r in await tally(a.pool, NOW)}


async def test_the_count_and_the_filing_give_one_answer(actions: Actions) -> None:
    """The count applies the same rules inside the database: every awkward case, both ways."""
    here, other, old, closed = [
        await _repo(actions, n) for n in ("here", "other", "old", "closed")]
    await _alias(actions, "oldname", here)
    for i, props in enumerate(({"project": "other"}, {"project": "oldname"}, {"project": "old"},
                               {"project": "closed"}, {"project": "nowhere"}, {})):
        await _obj(actions, "Thread", f"thread:k{i}", **props)
    both = await _obj(actions, "Thread", "thread:k9", project="other")
    await _link(actions, both, here, "in_repo")     # the link speaks before the property
    in_old = await _obj(actions, "Commit", "commit:k1")
    await _link(actions, in_old, old, "in_repo")
    in_closed = await _obj(actions, "Commit", "commit:k2")
    await _link(actions, in_closed, closed, "in_repo")
    tree = await _obj(actions, "Worktree", "worktree:k1")
    await _link(actions, tree, old, "worktree_of")
    of_closed = await _obj(actions, "Worktree", "worktree:k2")
    await _link(actions, of_closed, closed, "worktree_of")
    seat = await _obj(actions, "Seat", "seat:k1")
    await _link(actions, seat, here, "governs")
    await _link(actions, seat, other, "governs")
    worker = await _obj(actions, "Agent", "agent:k1")
    await _link(actions, worker, old, "works_in")
    named = await _obj(actions, "Agent", "agent:k2", project="other")
    lost = await _obj(actions, "Agent", "agent:k3")
    for i, sender in enumerate((worker, named, lost)):
        mail = await _obj(actions, "Message", f"message:k{i}")
        await _link(actions, mail, sender, "sent_by")
    cast = await _obj(actions, "Message", "message:k8")
    await _link(actions, cast, closed, "broadcast_to")
    await actions.create_or_find_object("Message", "message:k9", "cron:housekeeping")
    gone = await _obj(actions, "Thread", "thread:k8", project="here")
    await actions.pool.execute("UPDATE objects SET status='archived' WHERE id=$1", gone)
    await actions.pool.execute(
        "UPDATE objects SET status='merged', merged_into=$2 WHERE id=$1", old, here)
    await actions.pool.execute("UPDATE objects SET status='retired' WHERE id=$1", closed)

    filed = await projects_of(actions.pool)
    everything = [r["id"] for r in await actions.pool.fetch("SELECT id FROM objects")]
    assert await projects_of(actions.pool, everything) == filed     # named, or not: one answer
    want: dict[tuple[Any, bool, str], int] = {}
    for r in await actions.pool.fetch(
            "SELECT id, type, canonical FROM objects "
            "WHERE status NOT IN ('archived','merged','retired')"):
        upkeep = r["id"] not in filed and (r["type"] in ("Type", "Proposal")
                                           or r["canonical"] == "message:k9")
        key = (filed.get(r["id"]), upkeep, r["type"])
        want[key] = want.get(key, 0) + 1
    assert await _tallied(actions) == want
    # those of no project are named one by one, and they are the same ones
    apart = {i: r["upkeep"] for r in await tally(actions.pool, NOW) for i in r["ids"] or ()}
    live = {r["id"] for r in await actions.pool.fetch(
        "SELECT id FROM objects WHERE status NOT IN ('archived','merged','retired')")}
    assert apart.keys() == live - filed.keys()
    assert sum(apart.values()) == sum(n for (p, up, _), n in want.items() if p is None and up)
    # and the case means something: all three answers are there, and the fold is followed
    assert want[here, False, "Commit"] == 1 and want[here, False, "Message"] == 1
    assert any(p is None and up for p, up, _ in want)
    assert any(p is None and not up for p, up, _ in want)
    # found from the project's end, nothing that is filed to it is missing
    for project in set(filed.values()):
        mine = {o for o, p in filed.items() if p == project}
        assert mine - set(await maybe_of(actions.pool, project)) == set()


async def test_a_question_about_some_never_reads_all_and_a_placed_one_is_not_asked_again(
    actions: Actions,
) -> None:
    """With "or all of them" in it, the plan the database keeps for a question reads every row."""
    here = await _repo(actions, "here")
    placed = [await _obj(actions, "Thread", f"thread:p{i}") for i in range(3)]
    for t in placed:
        await _link(actions, t, here, "in_repo")
    lost = await _obj(actions, "Thread", "thread:p9")
    asked: list[tuple[str, int]] = []

    class Seen:
        async def fetch(self, sql: str, *args: Any) -> Any:
            asked.append((sql, len(args[0])))
            return await actions.pool.fetch(sql, *args)

    seen: Any = Seen()
    assert await projects_of(seen, [*placed, lost]) == dict.fromkeys(placed, here)
    assert asked[0][1] == 4 and {n for _sql, n in asked[1:]} == {1}
    assert not [sql for sql, _n in asked if "$1::uuid[] IS NULL" in sql]
    assert "$1::uuid[] IS NULL" not in filing._of_these(filing._SENDERS, placed)


def test_the_notice_of_a_new_generation_is_known_in_old_and_new_words() -> None:
    from src.orchestrator.conversation_filing import is_notice
    from src.orchestrator.story import _AUTOMATIC

    for body in ("Ada's memory was condensed; it goes on as generation 3. It is running now.",
                 "Ada's conversation was cleared; it goes on as generation 4. It is running now.",
                 "ada just compaction, new generation agent:x-ii. the daemon's job state is live"):
        assert is_notice("agent:ada", body) and _AUTOMATIC.match(body), body
    plain = "Ada's memory of the roof is good; it goes on as before."
    assert not is_notice("agent:ada", plain) and not _AUTOMATIC.match(plain)


async def test_a_practice_without_a_project_is_for_all_of_them_and_misses_none(
    actions: Actions,
) -> None:
    from src.orchestrator.compositions import run_spec
    from src.orchestrator.global_map import apart, count, picture

    shed = await _repo(actions, "shed")
    at_home, loose = [await _obj(actions, "Practice", f"practice:{i}", statement=f"Lesson {i}")
                      for i in (1, 2)]
    await _link(actions, at_home, shed, "in_repo")
    lost = await _obj(actions, "Decision", "decision:lost", summary="Nobody said where")
    got = await count(actions.pool)
    assert "Practice" not in got.unfiled and len(got.unfiled["Decision"].at) == 1
    assert len(got.for_all["Practice"].at) == len(got.projects["shed"]["Practice"].at) == 1
    kinds = picture(got, [])
    assert "Practice" not in kinds["unfiled"]["kinds"]
    assert sum(g["n"] for g in kinds["groups"] if "Practice" in g["kinds"]) == 2  # counted whole
    assert (missing := await apart(actions.pool, upkeep=False)) and lost in missing
    assert loose not in missing
    rows = (await run_spec(actions.pool, {"op": "select", "scope": {
        "types": ["Practice", "Decision"], "context": True, "sort": "made", "limit": 9}}))["items"]
    said = {r["canonical"]: (r.get("project"), r.get("for_all")) for r in rows}
    assert said == {"practice:1": ("shed", None), "practice:2": (None, True),
                    "decision:lost": (None, None)}
