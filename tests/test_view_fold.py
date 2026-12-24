"""The view-fold rule: only a record that meets ALL FIVE facts is folded, each fold is its own
event with its reason, it is undone by unmerge, a person is never touched, and a dry run writes
nothing."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import view_fold
from src.orchestrator.mailbox import send_message
from src.orchestrator.merge import unmerge

NOW_ISH = "2026-12-24T00:00:00+00:00"


class World:
    def __init__(self, actions: Actions, tmp: Path) -> None:
        self.actions = actions
        self.projects = tmp / "projects"
        self.jobs = tmp / "jobs"
        (self.projects / "folder-a").mkdir(parents=True)
        self.jobs.mkdir()
        self.n = 0

    async def pair(self, *, klass: str = "view-alias", kind: str = "Agent",
                   into_kind: str = "Agent") -> tuple[str, str, int]:
        """A real session beside a record that looks like another view of it."""
        self.n += 1
        real = f"agent:7000{self.n:04d}" if kind == "Agent" else f"person:real-{self.n}"
        dupe = f"agent:8000{self.n:04d}-ii" if kind == "Agent" else f"person:view-{self.n}"
        a = await self.actions.create_or_find_object(into_kind, real, "test")
        b = await self.actions.create_or_find_object(kind, dupe, "test")
        x, y = sorted((a, b), key=str)
        cid = await self.actions.pool.fetchval(
            "INSERT INTO merge_candidates (a_id, b_id, score, reasons) "
            "VALUES ($1,$2,0.9,$3::text::jsonb) RETURNING id", x, y,
            json.dumps({"kind": "agent-fold", "class": klass, "dupe": dupe, "into": real,
                        "signals": []}))
        return dupe, real, int(cid)

    async def plan(self) -> dict[str, Any]:
        return await view_fold.plan(self.actions.pool, projects=self.projects, jobs=self.jobs)

    async def run(self, *, execute: bool) -> dict[str, Any]:
        return await view_fold.apply_rule(
            self.actions.pool, execute=execute, projects=self.projects, jobs=self.jobs)


@pytest.fixture
def w(actions: Actions, tmp_path: Path) -> World:
    return World(actions, tmp_path)


async def _status(actions: Actions, canonical: str) -> str:
    return str(await actions.pool.fetchval(
        "SELECT status FROM objects WHERE canonical=$1", canonical))


async def test_a_record_with_all_five_facts_is_eligible_and_a_dry_run_writes_nothing(
        w: World) -> None:
    dupe, real, cid = await w.pair()
    out = await w.run(execute=False)
    assert out["executed"] is False and out["eligible"] == 1 and out["refused"] == 0
    assert out["list"] == [{"candidate": cid, "dupe": dupe, "into": real}]
    text = "\n".join(view_fold.lines(out))
    assert "Would fold 1; 0 refused" in text and f"{dupe} into {real}" in text
    assert "Dry run: nothing was written" in text
    assert await _status(w.actions, dupe) == "active"
    assert await w.actions.pool.fetchval(
        "SELECT resolved FROM merge_candidates WHERE id=$1", cid) is None
    assert await w.actions.pool.fetchval(
        "SELECT count(*) FROM object_events WHERE event_type='merge'") == 0


async def _break(w: World, fact: str, dupe: str) -> None:
    """Make exactly one of the five facts fail for `dupe`."""
    sid = dupe.split(":")[1].split("-")[0]
    pool = w.actions.pool
    if fact == "conversation":
        (w.projects / "folder-a" / f"{sid}-1111-2222.jsonl").write_text("{}\n")
    elif fact == "job":
        (w.jobs / sid).mkdir()
        (w.jobs / sid / "state.json").write_text("{}")
    elif fact == "mail":
        await send_message(pool, from_agent=dupe, from_project="p", to_project="operator",
                           body="a word", desk_kind="fyi")
    elif fact == "seat":
        oid = await pool.fetchval("SELECT id FROM objects WHERE canonical=$1", dupe)
        seat = await w.actions.create_or_find_object("Seat", f"seat:held-{sid}", "test")
        await w.actions.create_link(oid, seat, "holds", "test", __import__("datetime").datetime(
            2026, 12, 1, tzinfo=__import__("datetime").UTC), 0.9, evidence_class="self_declared")
    elif fact == "links":
        oid = await pool.fetchval("SELECT id FROM objects WHERE canonical=$1", dupe)
        other = await w.actions.create_or_find_object("Thread", f"thread:t-{sid}", "test")
        await w.actions.create_link(oid, other, "cites", "test", __import__("datetime").datetime(
            2026, 12, 1, tzinfo=__import__("datetime").UTC), 0.9, evidence_class="self_declared")


@pytest.mark.parametrize("fact", [f for f, _ in view_fold.FACTS])
async def test_a_record_failing_any_ONE_fact_is_refused_and_never_folded(
        w: World, fact: str) -> None:
    good, good_into, _ = await w.pair()
    bad, bad_into, cid = await w.pair()
    await _break(w, fact, bad)
    got = await w.plan()
    assert [r["dupe"] for r in got["eligible"]] == [good]
    refused = got["refused"][0]
    assert refused["dupe"] == bad and fact in refused["failed"]       # (mail also makes a link)
    out = await w.run(execute=True)
    assert [r["dupe"] for r in out["folded"]] == [good] and out["failed"] == []
    assert await _status(w.actions, good) == "merged"
    assert await _status(w.actions, bad) == "active" and await _status(
        w.actions, bad_into) == "active"
    assert await w.actions.pool.fetchval(
        "SELECT resolved FROM merge_candidates WHERE id=$1", cid) is None   # left to a person


async def test_each_fold_is_its_own_event_with_the_reason_and_unmerge_brings_it_back(
        w: World) -> None:
    pairs = [await w.pair() for _ in range(3)]
    out = await w.run(execute=True)
    assert len(out["folded"]) == 3 and out["failed"] == []
    for dupe, _real, cid in pairs:
        assert await _status(w.actions, dupe) == "merged"
        assert await w.actions.pool.fetchval(
            "SELECT resolved FROM merge_candidates WHERE id=$1", cid) == "merged"
    events = await w.actions.pool.fetch(
        "SELECT payload::text AS p, actor FROM object_events WHERE event_type='merge' "
        "ORDER BY id")
    assert len(events) == 3 and len({e["p"] for e in events}) == 3          # one each, distinct
    for e in events:
        assert "view-fold rule the operator approved on 2026-12-24" in e["p"]
        assert "no conversation, no job, no mail, no seat" in e["p"]
        assert e["actor"] == view_fold.RULE_ACTOR
    dupe = pairs[0][0]
    refused = await unmerge(w.actions, dupe=dupe, because="checked by a person: it is its own",
                            actor="analyst:operator", execute=True)
    assert "operator's word" in str(refused)
    assert await _status(w.actions, dupe) == "merged"   # a blessed fold is not undone quietly
    back = await unmerge(w.actions, dupe=dupe, actor="analyst:operator", execute=True,
                         because="the operator says this one is its own session, checked by hand")
    assert not (isinstance(back, dict) and back.get("error")), back
    assert await _status(w.actions, dupe) == "active"
    assert await _status(w.actions, pairs[1][0]) == "merged"                # the others stay


async def test_a_person_a_merged_record_or_another_class_is_never_touched(w: World) -> None:
    person, _, pcid = await w.pair(kind="Person", into_kind="Person")
    other, _, ocid = await w.pair(klass="charter-match")
    merged_dupe, merged_into, mcid = await w.pair()
    await w.actions.pool.execute(
        "UPDATE objects SET status='merged' WHERE canonical=$1", merged_dupe)
    same, _, scid = await w.pair()
    await w.actions.create_or_find_object("Agent", same.replace("-ii", "-iii"), "test")
    await w.actions.pool.execute(
        "UPDATE merge_candidates SET reasons = jsonb_set(reasons, '{into}', to_jsonb($2::text)) "
        "WHERE id=$1", scid, same.replace("-ii", "-iii"))
    got = await w.plan()
    assert got["eligible"] == [] and got["view_alias_pairs"] == 3        # not the charter-match one
    reasons = {r["dupe"]: r["because"] for r in got["refused"]}
    assert reasons[person] == "not two agents"
    assert reasons[merged_dupe] == "one of them is already folded or retired"
    assert reasons[same] == "they are the same session"
    out = await w.run(execute=True)
    assert out["folded"] == [] and await _status(w.actions, person) == "active"
    assert await _status(w.actions, other) == "active"
    assert pcid and ocid and mcid


async def test_a_fact_that_changes_between_the_list_and_the_fold_is_caught_at_the_fold(
        w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    dupe, _, _ = await w.pair()
    real_check = view_fold.failed_facts
    calls: list[str] = []

    async def flaky(pool: Any, d: str, **kw: Any) -> list[str]:
        calls.append(d)
        return [] if len(calls) == 1 else ["mail"]                         # mail arrived since

    monkeypatch.setattr(view_fold, "failed_facts", flaky)
    out = await w.run(execute=True)
    assert out["folded"] == [] and out["failed"][0]["because"].endswith("mail")
    assert await _status(w.actions, dupe) == "active"
    monkeypatch.setattr(view_fold, "failed_facts", real_check)


async def test_the_command_is_a_dry_run_unless_told_and_says_the_numbers(
        w: World, capsys: pytest.CaptureFixture[str]) -> None:
    from src.cli import cmd_view_fold

    dupe, _real, _ = await w.pair()
    assert await cmd_view_fold(execute=False, pool=w.actions.pool) == 0
    out = capsys.readouterr().out
    assert "Dry run" in out and "Would fold" in out
    assert await _status(w.actions, dupe) == "active"
