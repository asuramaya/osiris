"""The kinds of things in six groups, and the systems of projects, worked out from the graph."""
# ruff: noqa: E501
from __future__ import annotations

import datetime as dt
from typing import Any

from src.actions.core import Actions
from src.ontology import schema
from src.orchestrator import object_kinds as kinds

NOW = dt.datetime(2026, 12, 20, tzinfo=dt.UTC)


def test_every_kind_the_schema_declares_has_a_place_and_an_unknown_one_lands_in_other() -> None:
    missing = sorted(t for t in schema.OBJECT_TYPES if not kinds.placed(t))
    assert not missing, f"kinds with no group in src/orchestrator/object_kinds.py: {missing}"
    assert kinds.kind_of("Decision").group == "work" and kinds.kind_of("Proposal").group == "suggestions"
    other = kinds.kind_of("BrandNewKind")
    assert other.group == "other" and other.plural == "Brand new kinds"
    assert {g.key for g in kinds.GROUPS} >= {k.group for k in kinds.KINDS.values()}


async def _seat(actions: Actions, name: str, house: str | None = None) -> Any:
    seat = await actions.create_or_find_object("Seat", f"seat:{name}", "test")
    if house:
        await actions.assert_property(seat, "house", house, "test", NOW, 0.9)
    return seat


async def _project(actions: Actions, name: str) -> Any:
    return await actions.create_or_find_object("SoftwareProject", f"repo:{name}", "test")


async def test_counts_add_up_for_everything_and_for_one_project_and_leave_definitions_out(
    actions: Actions,
) -> None:
    pool = actions.pool
    proj = await _project(actions, "kindsdemo")
    inside = [await actions.create_or_find_object("Decision", "decision:in1", "test"),
              await actions.create_or_find_object("Proposal", "proposal:in1", "test"),
              await actions.create_or_find_object("Tension", "tension:in1", "test"),
              await actions.create_or_find_object("Message", "message:in1", "test")]
    for o in inside:
        await actions.create_link(o, proj, "in_repo", "test", NOW, 0.9)
    outside = await actions.create_or_find_object("Thread", "thread:out1", "test")
    kinds_total = await kinds.kind_counts(pool)
    one = await kinds.kind_counts(pool, project=["kindsdemo"])
    for got in (kinds_total, one):
        assert got["total"] == sum(g["count"] for g in got["groups"])
        assert all(g["count"] == sum(k["count"] for k in g["kinds"]) for g in got["groups"])
        assert "Type" not in [k["type"] for g in got["groups"] for k in g["kinds"]]
    by = {k["type"]: k["count"] for g in one["groups"] for k in g["kinds"]}
    assert by == {"Decision": 1, "Proposal": 1, "Tension": 1, "Message": 1, "SoftwareProject": 1}, by
    assert {g["key"] for g in one["groups"]} == {"work", "suggestions", "knowledge", "messages"}
    assert outside is not None
    # the number that is counted is the number a listing would show
    listed = await pool.fetchval(
        "SELECT count(*) FROM objects WHERE status NOT IN ('archived','merged','retired') "
        "AND type <> 'Type'")
    assert kinds_total["total"] == listed


async def test_systems_come_from_who_governs_and_who_manages_whom(actions: Actions) -> None:
    pool = actions.pool
    # a lead whose own house is a container, with two workers under it: a system of four
    lead = await _seat(actions, "lead1", house="hub")
    w1, w2 = await _seat(actions, "worker1"), await _seat(actions, "worker2")
    await _project(actions, "hub")
    pa, pb, pc, pd = [await _project(actions, n) for n in ("pa", "pb", "pc", "pd")]
    await actions.create_link(lead, pa, "governs", "test", NOW, 0.9)
    await actions.create_link(lead, pb, "governs", "test", NOW, 0.9)
    await actions.create_link(w1, pc, "governs", "test", NOW, 0.9)
    await actions.create_link(w2, pd, "governs", "test", NOW, 0.9)
    await actions.create_link(w1, lead, "managed_by", "test", NOW, 0.9)
    await actions.create_link(w2, lead, "managed_by", "test", NOW, 0.9)
    # a pair with no lead over one project, and a manager over workers on one project
    p_solo = await _project(actions, "solo")
    for n in ("pair1", "pair2"):
        await actions.create_link(await _seat(actions, n), p_solo, "governs", "test", NOW, 0.9)
    boss = await _seat(actions, "boss1")
    p_one = await _project(actions, "one")
    await actions.create_link(boss, p_one, "governs", "test", NOW, 0.9)
    helper = await _seat(actions, "helper1")
    await actions.create_link(helper, p_one, "governs", "test", NOW, 0.9)
    await actions.create_link(helper, boss, "managed_by", "test", NOW, 0.9)
    # two leads that both govern one project: it stays in both and is marked shared
    la, lb = await _seat(actions, "leadA", house="pe"), await _seat(actions, "leadB", house="pf")
    pe, pf, pg = [await _project(actions, n) for n in ("pe", "pf", "pg")]
    for s, ps in ((la, (pe, pg)), (lb, (pf, pg))):
        for p in ps:
            await actions.create_link(s, p, "governs", "test", NOW, 0.9)
    fams = {f["lead"]: f for f in await kinds.project_systems(pool)}
    assert set(fams) == {"seat:lead1", "seat:leadA", "seat:leadB"}, set(fams)
    f = fams["seat:lead1"]
    assert f["projects"] == ["repo:pa", "repo:pb", "repo:pc", "repo:pd"]
    assert f["head"] == "repo:hub" and f["container"] is True
    assert f["seats"] == ["seat:lead1", "seat:worker1", "seat:worker2"] or sorted(f["seats"]) == [
        "seat:lead1", "seat:worker1", "seat:worker2"]
    assert fams["seat:leadA"]["head"] == "repo:pe" and fams["seat:leadA"]["container"] is False
    assert fams["seat:leadA"]["shared"] == ["repo:pg"] == fams["seat:leadB"]["shared"]
    await actions.assert_property(lead, "name", "Leadname", "test", NOW, 0.9)
    allv = await kinds.systems_and_counts(pool)
    fam = next(x for x in allv["systems"] if x["lead"] == "seat:lead1")
    assert fam["name"] == "Leadname"
    assert allv["system_of"]["pa"] == allv["system_of"]["hub"] == "Leadname" and "solo" not in allv["system_of"]
    # one read for all scopes gives the same numbers as asking for each scope alone
    assert allv["projects"]["repo:pa"]["total"] == (await kinds.map_overview(pool, project=["pa"]))["total"]
    assert fam["total"] == (await kinds.map_overview(pool, project=["hub"]))["total"]
    assert all(g["count"] == sum(k["count"] for k in g["kinds"]) for g in fam["groups"])
    # asking by the container's name stands for the whole system: its projects and itself
    got = await kinds.map_overview(pool, project=["hub"])
    assert got["scope"] == ["repo:hub", "repo:pa", "repo:pb", "repo:pc", "repo:pd"]
    # and by a plain project's name for that project only
    assert (await kinds.map_overview(pool, project=["solo"]))["scope"] == ["solo"]
    # a system's own name is a place: it stands for its projects and its container, a project's name for that project
    assert await kinds.expand_systems(pool, ["Leadname"]) == ["repo:hub", "repo:pa", "repo:pb", "repo:pc", "repo:pd"]
    assert await kinds.expand_systems(pool, ["pa"]) == ["pa"] and await kinds.expand_systems(pool, None) is None
    assert (await kinds.kind_counts(pool, project=["Leadname"]))["total"] == got["total"]

