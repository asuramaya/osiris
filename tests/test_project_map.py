"""The inside of one project: what is in it, who made it, and what is said when not all fits."""
from __future__ import annotations

import asyncio
import gc
import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import global_map as gm
from src.orchestrator import project_map as pm
from src.orchestrator.story import read_story

NOW = datetime.now(UTC)


async def _thing(
    a: Actions, kind: str, ref: str, words: str, by: str, project: Any = None, **facts: str,
) -> Any:
    o = await a.create_or_find_object(kind, ref, by)
    for name, value in {("subject" if kind == "Commit" else "summary"): words, **facts}.items():
        await a.assert_property(o, name, value, by, NOW, 0.9)
    if project is not None:
        await a.create_link(o, project, "in_repo", by, NOW, 0.9)
    return o


async def _world(a: Actions) -> dict[str, Any]:
    here = await a.create_or_find_object("SoftwareProject", "repo:here", "test")
    away = await a.create_or_find_object("SoftwareProject", "repo:away", "test")
    seat = await a.create_or_find_object("Seat", "seat:s1", "test")
    await a.assert_property(seat, "handle", "one", "test", NOW, 0.9)
    for g in ("agent:a1", "agent:a1-ii", "agent:lost"):
        o = await a.create_or_find_object("Agent", g, "test")
        await a.create_link(o, here, "works_in", "test", NOW, 0.9)
        if g != "agent:lost":
            await a.create_link(o, seat, "holds", "test", NOW, 0.9)
    return {"here": here, "away": away}


async def _read(a: Actions, name: str = "here", days: int = 4, sessions: Any = ()) -> Any:
    return await pm.inside(a.pool, await gm.count(a.pool), list(sessions), name, days)


def _by(out: dict[str, Any]) -> dict[str, str]:
    return {t[0]: out["agents"][t[3]]["id"] for t in out["things"]}


async def test_each_thing_stands_with_who_made_it_and_a_program_is_nobody(
    actions: Actions,
) -> None:
    w = await _world(actions)
    here = w["here"]
    await _thing(actions, "Decision", "decision:one", "Paint it\nand more", "agent:a1", here)
    await _thing(actions, "Thread", "thread:two", "Is it dry?", "agent:a1-ii", here)
    await _thing(actions, "Decision", "decision:three", "By a visitor", "agent:lost", here)
    await _thing(actions, "File", "file:four", "shed.py", "cron:gitlog", here)
    await _thing(actions, "Decision", "decision:other", "Elsewhere", "agent:a1", w["away"])
    commit = await _thing(actions, "Commit", "commit:five", "Paint", "cron:gitlog", here)
    agent = await actions.create_or_find_object("Agent", "agent:a1", "test")
    await actions.create_link(commit, agent, "committed_by", "test", NOW, 0.9)
    mail = await actions.pool.fetchval(
        "INSERT INTO fleet_messages (from_agent, to_project, body) "
        "VALUES ('operator','here','x') RETURNING id")
    notice = await actions.pool.fetchval(
        "INSERT INTO fleet_messages (from_agent, to_project, body, event) "
        "VALUES ('agent:a1','here','x',true) RETURNING id")
    await _thing(actions, "Message", f"message:{notice}", "Restarted", "agent:a1", here)
    await _thing(actions, "Message", f"message:{mail}", "Is it blue?", "cron:mail", here)

    out = await _read(actions)
    assert _by(out) == {
        "decision:one": "seat:s1", "thread:two": "seat:s1", "commit:five": "seat:s1",
        "decision:three": pm.NAMELESS, "file:four": pm.NOBODY, f"message:{mail}": "operator",
        f"message:{notice}": pm.NOBODY}
    assert {a["id"]: a["name"] for a in out["agents"]}["seat:s1"] == "One"
    assert out["people"] == {"Agent": 3} and out["left_out"] == 0
    assert out["all"] == 7 + 3 + 1          # with its agents and the project itself
    words = {t[0]: t[4] for t in out["things"]}
    assert words["decision:one"] == "Paint it" and words["commit:five"] == "Paint"
    assert {k["type"]: k["group"] for k in out["kinds"]}["Commit"] == "changes"
    assert {k["type"] for k in out["kinds"] if k["story"]} == {
        "Decision", "Thread", "Commit", "File", "Message"}
    for t in out["things"]:                 # what is offered is there when it is pressed
        assert await read_story(actions.pool, t[0]) is not None, t


async def test_only_links_made_on_purpose_and_only_between_what_is_shown(
    actions: Actions,
) -> None:
    w = await _world(actions)
    a, b = [await _thing(actions, "Decision", f"decision:{n}", n, "agent:a1", w["here"])
            for n in ("a", "b")]
    far = await _thing(actions, "Decision", "decision:far", "far", "agent:a1", w["away"])
    for to, kind in ((b, "cites"), (b, "possible_upstream"), (far, "cites")):
        await actions.create_link(a, to, kind, "test", NOW, 0.9)
    out = await _read(actions)
    order = [t[0] for t in out["things"]]
    assert out["links"] == [[order.index("decision:a"), order.index("decision:b"), "cites"]]


async def test_a_commit_stands_where_it_was_made_not_where_it_was_brought_in(
    actions: Actions,
) -> None:
    w = await _world(actions)
    for ref, ago in (("commit:new", 1), ("commit:old", 40)):
        await _thing(actions, "Commit", ref, ref, "agent:a1", w["here"],
                     authored_date=(NOW - timedelta(days=ago)).isoformat())
    out = await _read(actions)
    assert [t[0] for t in out["things"]] == ["commit:new"]
    assert out["things"][0][2] == int((NOW - timedelta(days=1)).timestamp())
    assert len((await _read(actions, days=60))["things"]) == 2


async def test_a_project_that_rests_is_shown_as_it_was_when_somebody_last_worked_there(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pm, "FEW", 2)
    w = await _world(actions)
    here = w["here"]
    for ref, ago in (("commit:last", 40), ("commit:before", 42), ("commit:long", 90)):
        await _thing(actions, "Commit", ref, ref, "agent:a1", here,
                     authored_date=(NOW - timedelta(days=ago)).isoformat())
    # its folder was read in ten days ago: that is not work
    file = await _thing(actions, "File", "file:one", "shed.py", "cron:gitlog", here)
    await actions.pool.execute("UPDATE objects SET created_at = $2 WHERE id = $1",
                               file, NOW - timedelta(days=10))
    out = await _read(actions)
    assert [t[0] for t in out["things"]] == ["commit:last", "commit:before"]
    assert datetime.fromisoformat(out["ended"]) == (NOW - timedelta(days=40)).replace(microsecond=0)
    monkeypatch.setattr(pm, "FEW", 12)      # so few that all of them are shown, the file apart
    wide = await _read(actions)
    assert [t[0] for t in wide["things"]] == ["commit:last", "commit:before", "commit:long"]
    assert wide["since"] < out["since"]
    ever = await _read(actions, days=pm.ALL_DAYS)
    assert [t[0] for t in ever["things"]] == ["file:one", "commit:last", "commit:before",
                                              "commit:long"]
    assert ever["ended"] == out["ended"] and ever["people"] == {"Agent": 3}
    await _thing(actions, "Decision", "decision:now", "now", "agent:a1", here)
    out = await _read(actions)
    assert [t[0] for t in out["things"]] == ["decision:now"] and out["ended"] is None
    assert (await _read(actions, days=pm.ALL_DAYS))["ended"] is None
    empty = await _read(actions, "away")
    assert empty["things"] == [] and empty["ended"] is None


async def test_more_than_can_be_carried_is_said(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(actions)
    for i in range(5):
        await _thing(actions, "Decision", f"decision:n{i}", str(i), "agent:a1", w["here"])
    monkeypatch.setattr(pm, "MOST", 3)
    out = await _read(actions)
    assert (len(out["things"]), out["left_out"]) == (3, 2)
    out = await _read(actions, days=pm.ALL_DAYS)
    assert (len(out["things"]), out["left_out"]) == (3, 2)


async def test_who_is_at_work_here_is_shown_with_nothing_made_yet(actions: Actions) -> None:
    await _world(actions)
    s = {"id": "job", "person": "seat:s1", "name": "One", "project": "Here", "state": "working"}
    out = await _read(actions, sessions=[s, {**s, "person": "seat:s2", "project": "away"}])
    assert out["agents"] == [{"id": "seat:s1", "name": "One", "state": "working",
                              "session": "job", "sessions": ["job"], "project": "Here"}]
    assert out["things"] == [] and await _read(actions, "nowhere") is None


async def test_the_address_answers_once_for_several_readers(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app

    await _world(actions)
    reads = []
    real = pm.inside

    async def counted(*a: Any) -> Any:
        reads.append(a[3:5])
        return await real(*a)

    monkeypatch.setattr(pm, "inside", counted)
    app = create_app(pool=actions.pool)

    async def home(_pool: Any) -> dict[str, Any]:
        return {"sessions": []}

    app.state.read_home = home
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1:8011") as c:
        first, again = [await c.get("/map/project/here") for _ in range(2)]
        assert first.status_code == 200 and first.content == again.content
        assert set(json.loads(first.content)) == {
            "project", "days", "since", "until", "ended", "all", "people", "left_out", "agents",
            "kinds", "groups", "things", "lines", "links", "joined"}
        assert reads == [("here", 4)]
        assert (await c.get("/map/project/nowhere")).status_code == 404
        assert (await c.get("/map/project/here", params={"days": 0})).status_code == 200
        assert (await c.get("/map/project/here", params={"days": 91})).status_code == 422
        away = await c.get("/map/project/here", headers={"origin": "https://elsewhere.example"})
        assert away.status_code == 403


async def test_a_kept_picture_is_given_at_once_and_read_anew_behind_the_reader(
    actions: Actions,
) -> None:
    w = await _world(actions)
    kept, got = pm.Insides(), await gm.count(actions.pool)

    async def read() -> int:
        text = await kept.get(actions.pool, got, [], "here", 4)
        assert text is not None
        return len(json.loads(text)["things"])

    assert await read() == 0
    await _thing(actions, "Decision", "decision:new", "new", "agent:a1", w["here"])
    assert await read() == 0
    at, text = kept._kept["here", 4]
    kept._kept["here", 4] = (at - pm.FRESH_SECS, text)
    assert await read() == 0
    await asyncio.gather(*kept._reading.values())
    assert await read() == 1


async def test_a_thing_is_filed_once_and_a_new_one_when_it_comes(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(actions)
    asked: list[int] = []
    real = pm.projects_of

    async def filing(pool: Any, ids: Any) -> Any:
        asked.append(len(ids))
        return await real(pool, ids)

    monkeypatch.setattr(pm, "projects_of", filing)
    filed, since = pm.Filed(), NOW - timedelta(days=1)
    await _thing(actions, "Decision", "decision:a", "a", "agent:a1", w["here"])
    filed.warm(actions.pool)
    assert filed._task is not None
    await filed._task
    assert len((await filed.mine(actions.pool, w["here"], since))[0]) == 1
    await _thing(actions, "Decision", "decision:b", "b", "agent:a1", w["here"])
    assert len((await filed.mine(actions.pool, w["here"], since))[0]) == 2
    assert asked[1:] == [1]


async def test_old_filing_is_given_once_more_while_it_is_asked_again_behind_the_reader(
    actions: Actions,
) -> None:
    w = await _world(actions)
    moved = await _thing(actions, "Decision", "decision:m", "m", "agent:a1", w["here"])
    filed, since = pm.Filed(), NOW - timedelta(days=1)

    async def here() -> int:
        return len((await filed.mine(actions.pool, w["here"], since))[0])

    assert await here() == 1
    await actions.invalidate_link(moved, w["here"], "in_repo", "test", NOW)
    await actions.create_link(moved, w["away"], "in_repo", "test", NOW, 0.9)
    assert await here() == 1 and filed._again is None       # taken as it is
    filed._since -= pm.FILED_SECS + 1
    assert await here() == 1 and filed._again is not None   # nobody waits for the new answer
    await filed._again
    assert await here() == 0
    await actions.invalidate_link(moved, w["away"], "in_repo", "test", NOW)
    await actions.create_link(moved, w["here"], "in_repo", "test", NOW, 0.9)
    filed._since -= pm.FILED_OLD_SECS + 1
    assert await here() == 1                                # too old to be given at all


async def test_the_busiest_projects_are_read_before_anybody_presses_them(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(actions)
    for i in range(3):
        await _thing(actions, "Decision", f"decision:h{i}", str(i), "agent:a1", w["here"])
    await _thing(actions, "Decision", "decision:w", "w", "agent:a1", w["away"])
    monkeypatch.setattr(pm, "AHEAD", 1)
    read: list[str] = []
    real = pm.inside

    async def inside(*a: Any) -> Any:
        read.append(a[3])
        return await real(*a)

    monkeypatch.setattr(pm, "inside", inside)
    kept, got = pm.Insides(), await gm.count(actions.pool)
    for _ in range(2):                  # all projects are looked at every few seconds
        kept.warm(actions.pool, got, [])
        assert kept._ahead is not None
        await kept._ahead
    assert read == ["here"]
    text = await kept.get(actions.pool, got, [], "here", 4)
    assert text is not None and len(json.loads(text)["things"]) == 3 and read == ["here"]


def test_the_text_that_is_sent_is_the_same_whether_written_in_pieces_or_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = {"project": 'a "b" ü', "ended": None, "people": {"Person": 2}, "none": [],
           "things": [[f"x{i}", i, ["é", "]["]] for i in range(7)], "links": [[1, 2, "c"]] * 4}
    monkeypatch.setattr(pm, "AT_ONCE", 3)
    assert pm._text(out) == json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()


async def test_the_clean_up_of_memory_waits_for_a_picture_and_goes_on_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    on, gate = [], asyncio.Event()

    async def inside(*a: Any) -> Any:
        on.append(gc.isenabled())
        await gate.wait()
        raise OSError("no answer")

    monkeypatch.setattr(pm, "inside", inside)
    kept, none = pm.Insides(), cast(Any, None)
    reads = [asyncio.create_task(kept._read(none, none, [], (n, 4))) for n in ("a", "b", "c")]
    await asyncio.sleep(0)
    reads[0].cancel()                       # one gives up, the others still read
    await asyncio.wait(reads[:1], timeout=10)
    assert on[0] is False and not gc.isenabled()
    gate.set()
    assert all(isinstance(e, OSError) for e in (
        await asyncio.gather(*reads[1:], return_exceptions=True)))
    assert gc.isenabled()
