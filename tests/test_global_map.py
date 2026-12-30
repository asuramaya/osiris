"""The whole graph as one picture: what is counted, for which span, and what stands apart."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import global_map as gm
from src.orchestrator.global_map import Counted, Series, picture

NOW = datetime(2026, 7, 20, 10, 30, tzinfo=UTC)
HOUR = 3600


def _made(*ago_hours: int) -> Series:
    ats = sorted(int((NOW - timedelta(hours=h)).replace(minute=0).timestamp()) for h in ago_hours)
    return Series.of(ats, [1] * len(ats), float(ats[-1] + 60))


def _many(n: int, ago_hours: int) -> Series:
    at = int((NOW - timedelta(hours=ago_hours)).replace(minute=0).timestamp())
    return Series.of([at], [n], float(at + 60))


def _counted(**over: Any) -> Counted:
    base: dict[str, Any] = dict(
        when=NOW, hourly_since=NOW.replace(hour=0, minute=0) - timedelta(days=14), projects={},
        active=set(), unfiled={}, upkeep={}, lines={}, people={})
    return Counted(**{**base, **over})


def _session(person: str | None, project: str, state: str = "working") -> dict[str, Any]:
    return {"id": f"job-{person}", "person": person, "name": str(person), "project": project,
            "state": state, "object": None}


def test_a_trial_is_quiet_and_a_project_with_work_or_an_agent_is_not() -> None:
    got = _counted(
        projects={
            "real": {"Decision": _many(10, 900), "Message": _many(3, 1)},
            "talk": {"Agent": _many(400, 1), "Message": _many(90, 1), "Decision": _many(9, 1)},
            "closed": {"Commit": _many(50, 900)},
            "begun": {"SoftwareProject": _many(1, 2)}},
        active={"real", "talk", "begun"})
    out = picture(got, [_session("seat:a", "Begun")])
    assert [p["name"] for p in out["projects"]] == ["real", "begun"]
    assert [p["name"] for p in out["quiet"]] == ["talk", "closed"]
    assert out["projects"][0]["kinds"] == {"Decision": 10, "Message": 3}
    assert out["projects"][0]["new"] == 3


def test_a_family_keeps_its_small_projects_and_its_house_is_no_cloud() -> None:
    small = {"SoftwareProject": _many(1, 900), "Decision": _many(1, 900)}
    got = _counted(
        projects={"one": small, "both": small, "two": small, "house": {"Agent": _many(40, 2)},
                  "alone": small, "big": {"Commit": _many(90, 5), "Rarity": _many(1, 5)}},
        active={"one", "both", "two", "house", "alone", "big"},
        people={"seat:b": {"id": "seat:b", "name": "B", "project": "big"}},
        systems=[
            {"lead": "seat:a", "head": "repo:house", "container": True,
             "projects": ["repo:both", "repo:one"], "seats": ["seat:a"], "shared": ["repo:both"]},
            {"lead": "seat:b", "head": "repo:two", "container": False,
             "projects": ["repo:both", "repo:two"], "seats": ["seat:b"], "shared": ["repo:both"]}])
    out = picture(got, [])
    assert [p["name"] for p in out["projects"]] == ["big", "both", "one", "two"]
    assert [p["name"] for p in out["quiet"]] == ["alone"]
    first, second = out["systems"]
    assert (first["name"], first["centre"]["things"]) == ("house", 40)
    assert second["name"] == "B" and "centre" not in second
    assert [f["projects"] for f in out["systems"]] == [["both", "one"], ["both", "two"]]
    # a kind nobody has placed is still in a group
    assert {k for g in out["groups"] for k in g["kinds"]} == {
        "Agent", "Commit", "Decision", "Rarity", "SoftwareProject"}
    assert out["groups"][-1] == {"key": "other", "name": "Other", "kinds": ["Rarity"], "n": 1}
    # every project counts, the quiet ones and a system's house too
    assert sum(g["n"] for g in out["groups"]) == 40 + 91 + 4 * 2


def test_a_span_counts_what_came_within_it_and_the_size_at_its_end() -> None:
    got = _counted(projects={"p": {"Commit": _made(2, 30, 60, *range(400, 420))}}, active={"p"})
    usual = picture(got, [])["projects"][0]
    assert (usual["things"], usual["new"]) == (23, 3)
    past = picture(got, [], NOW - timedelta(hours=61), NOW - timedelta(hours=20))
    assert (past["projects"][0]["things"], past["projects"][0]["new"]) == (22, 2)
    assert past["projects"][0]["last"] == (
        NOW - timedelta(hours=30)).replace(minute=0).isoformat(timespec="seconds")
    # the span is said as it was counted: whole hours lately, whole days before that
    assert past["since"] == (NOW - timedelta(hours=61)).replace(minute=0).isoformat()
    assert past["until"] == (NOW - timedelta(hours=19)).replace(minute=0).isoformat()
    long_ago = picture(got, [], NOW - timedelta(days=30), NOW - timedelta(days=20))
    assert long_ago["since"].endswith("T00:00:00+00:00")
    assert long_ago["until"].endswith("T00:00:00+00:00") and long_ago["projects"] == []


def test_the_whole_time_begins_with_the_first_thing_and_shows_only_what_was_there() -> None:
    got = _counted(projects={"old": {"Commit": _many(20, 24 * 90)}, "new": {"Commit": _many(20, 5)},
                             "trial": {"Commit": _made(5)}}, active={"old", "new", "trial"},
                   lines={("seat:a", "seat:b"): _made(1, 24 * 60, 24 * 80)},
                   people={k: {"id": k, "name": k[-1].upper(), "project": "old"}
                           for k in ("seat:a", "seat:b")})
    whole = picture(got, [], got.back(0))
    assert whole["first"][:10] == whole["since"][:10] == (NOW - timedelta(days=90)).isoformat()[:10]
    assert [p["name"] for p in whole["projects"]] == ["new", "old"]
    assert [q["name"] for q in whole["quiet"]] == ["trial"] and whole["lines"][0][2] == 3
    then = picture(got, [], got.back(0), NOW - timedelta(days=30))
    assert [p["name"] for p in then["projects"]] == ["old"] and then["quiet"] == []
    assert then["lines"][0][2] == 2                 # all of the chosen time, up to the day shown
    assert got.back(30) == NOW - timedelta(days=30) and got.back(365) == got.begins()
    assert _counted().begins() == _counted().when   # nothing yet: it begins now


def test_what_an_agent_does_now_is_not_said_of_an_earlier_time() -> None:
    got = _counted(lines={("seat:a", "seat:b"): _made(1, 50)},
                   people={k: {"id": k, "name": k[-1].upper(), "project": "p"}
                           for k in ("seat:a", "seat:b")})
    here = [_session("seat:a", "p"), _session(None, "q", "waiting")]
    now = picture(got, here)
    assert {p["id"]: p.get("state") for p in now["agents"]} == {
        "seat:a": "working", "seat:b": None, "session:job-None": "waiting"}
    assert now["lines"][0][:3] == ["seat:a", "seat:b", 2]
    before = picture(got, here, NOW - timedelta(hours=60), NOW - timedelta(hours=40))
    assert all("state" not in p for p in before["agents"]) and before["lines"][0][2] == 1


def test_an_ended_session_is_here_only_while_its_window_is_open() -> None:
    got = _counted(projects={"p": {"Decision": _many(2, 5)}, "q": {"Decision": _many(2, 5)}},
                   active={"p", "q"})
    out = picture(got, [{**_session("seat:a", "p", "finished"), "open": True},
                        {**_session("seat:b", "q", "finished"), "open": False}])
    assert [(p["id"], p["state"]) for p in out["agents"]] == [("seat:a", "idle")]
    assert [p["name"] for p in out["projects"]] == ["p"]


def test_a_line_to_somebody_without_a_name_is_counted_and_said_not_drawn() -> None:
    got = _counted(lines={("agent:x", "seat:a"): _made(1, 2), ("operator", "seat:a"): _made(1)},
                   people={"seat:a": {"id": "seat:a", "name": "A", "project": "p"}})
    out = picture(got, [])
    assert [x[:3] for x in out["lines"]] == [["operator", "seat:a", 1]]
    assert out["nameless"] == {"lines": 1, "messages": 2}


async def _mail(a: Actions, frm: str, to: str | None, project: str = "here", **over: Any) -> int:
    row = {"event": False, "multi": False, **over}
    return int(await a.pool.fetchval(
        "INSERT INTO fleet_messages (from_agent, to_agent, to_project, body, event, multi) "
        "VALUES ($1,$2,$3,'words',$4,$5) RETURNING id", frm, to, project, row["event"],
        row["multi"]))


async def test_every_generation_of_a_person_is_one_end_of_one_line(actions: Actions) -> None:
    now = datetime.now(UTC)
    for seat, name, agents in (("seat:s1", "one", ("agent:a1", "agent:a1-ii")),
                               ("seat:s2", "two", ("agent:b1",))):
        s = await actions.create_or_find_object("Seat", seat, "test")
        await actions.assert_property(s, "handle", name, "test", now, 0.9)
        for g in agents:
            o = await actions.create_or_find_object("Agent", g, "test")
            await actions.create_link(o, s, "holds", "test", now, 0.9)
    await _mail(actions, "agent:a1", "agent:b1")
    await _mail(actions, "agent:b1", "agent:a1-ii")
    await _mail(actions, "agent:a1", "agent:a1-ii")            # to itself: no line
    await _mail(actions, "agent:a1", None)                     # to a whole project: no pair
    await _mail(actions, "deploy:notice", "agent:a1")          # a program
    await _mail(actions, "agent:a1", "agent:b1", event=True)   # an automatic notice
    await _mail(actions, "agent:b1", None, "operator")
    several = await _mail(actions, "agent:a1", None, multi=True)
    await actions.pool.execute(
        "INSERT INTO message_addressees VALUES ($1,'seat:s2'),($1,'operator')", several)
    out = picture(await gm.count(actions.pool), [])
    assert [x[:3] for x in out["lines"]] == [
        ["seat:s1", "seat:s2", 3], ["operator", "seat:s1", 1], ["operator", "seat:s2", 1]]
    assert {p["name"] for p in out["agents"]} == {"One", "Two", None}


async def test_a_project_that_grew_out_of_another_is_named_with_it(actions: Actions) -> None:
    now = datetime.now(UTC)
    ids = [await actions.create_or_find_object("SoftwareProject", f"repo:{n}", "test")
           for n in ("later", "earlier", "other")]
    await actions.create_link(ids[0], ids[1], "forked_from", "test", now, 0.9)
    assert picture(await gm.count(actions.pool), [])["forks"] == [["later", "earlier"]]


async def test_readers_share_one_count_and_get_the_kept_one_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts, go = [], asyncio.Event()

    async def count(_pool: Any) -> Counted:
        counts.append(1)
        await go.wait()
        return _counted()

    monkeypatch.setattr(gm, "count", count)
    kept = gm.Kept()
    first = [asyncio.create_task(kept.get(None)) for _ in range(5)]  # type: ignore[arg-type]
    await asyncio.sleep(0.01)
    go.set()
    got = await asyncio.gather(*first)
    assert len(counts) == 1 and all(g is got[0] for g in got)
    go.clear()
    kept._read_at -= 7 * 24 * 3600          # nobody looked for a week
    assert await kept.get(None) is got[0]  # type: ignore[arg-type]
    assert kept.renewing
    await asyncio.sleep(0)
    assert len(counts) == 2, "a minute later a new count is read behind the reader"
    go.set()
    await asyncio.sleep(0.01)
    assert await kept.get(None) is not got[0]  # type: ignore[arg-type]


async def test_the_address_answers_the_console_and_refuses_a_wrong_span(actions: Actions) -> None:
    from src.api.app import create_app

    app = create_app(pool=actions.pool)

    async def home(_pool: Any) -> dict[str, Any]:
        return {"sessions": []}

    app.state.read_home = home
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1:8011") as c:
        ok = await c.get("/map/global")
        assert ok.status_code == 200 and set(ok.json()) == {
            "counted", "first", "since", "until", "projects", "quiet", "unfiled", "upkeep",
            "agents", "lines", "nameless", "systems", "groups", "renewing", "forks"}
        json.dumps(ok.json())
        wrong = await c.get("/map/global", params={"since": "2026-02-02", "until": "2026-01-01"})
        assert wrong.status_code == 400
        for days in (0, 30):
            assert (await c.get("/map/global", params={"days": days})).status_code == 200
        early = await c.get("/map/global", params={"days": 30, "until": "2026-01-01"})
        assert early.status_code == 400
        away = await c.get("/map/global", headers={"origin": "https://elsewhere.example"})
        assert away.status_code == 403
