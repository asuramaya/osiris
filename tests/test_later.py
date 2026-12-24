"""Later: items put off leave the list and the count, and come back by themselves."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator import later, needs

BERLIN = later.zone("Europe/Berlin")
assert BERLIN is not None
NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)        # a Thursday, 11:00 in Berlin


async def _home(_pool: Any) -> dict[str, Any]:
    return {"older_requests": 0, "needs_you": [
        {"kind": "request", "label": "Decide", "id": 5, "from": "a sender",
         "title": "Two quick checks", "text": "only you can do", "project": "asuramaya",
         "at": "2026-12-23T20:00:00+00:00", "can": ["answer"]}]}


def _work_with(touched: str, why: str) -> Any:
    async def work(_pool: Any, **kw: Any) -> dict[str, Any]:
        return {"items": [{"id": "t1", "title": "Pick the colour", "project": "p", "who": "Atlas",
                           "opened": "2026-12-20T00:00:00+00:00", "touched": touched,
                           "why": why, "can": ["answer", "close"]}]}
    return work


def test_the_words_for_a_time_are_worked_out_in_the_operators_own_zone() -> None:
    f = later.when_instant
    assert f("evening", NOW, BERLIN) == (datetime(2026, 12, 24, 17, 0, tzinfo=UTC),
                                         "until this evening 18:00")
    assert f("tomorrow", NOW, BERLIN) == (datetime(2026, 12, 25, 8, 0, tzinfo=UTC),
                                          "until tomorrow 9:00")
    assert f("week", NOW, BERLIN) == (datetime(2026, 12, 28, 8, 0, tzinfo=UTC),
                                      "until next Monday 9:00")
    assert f("change", NOW, BERLIN) == (None, "until it changes")
    # already past six: the late evening, then tomorrow evening
    assert f("evening", datetime(2026, 12, 24, 17, 30, tzinfo=UTC), BERLIN)[0] == \
        datetime(2026, 12, 24, 20, 0, tzinfo=UTC)
    assert f("evening", datetime(2026, 12, 24, 21, 0, tzinfo=UTC), BERLIN)[0] == \
        datetime(2026, 12, 25, 17, 0, tzinfo=UTC)
    # a Monday asks for the next Monday, never today; a chosen day is 9:00 local
    assert f("week", datetime(2026, 12, 28, 10, 0, tzinfo=UTC), BERLIN)[0] == \
        datetime(2027, 1, 4, 8, 0, tzinfo=UTC)
    assert f("date", NOW, BERLIN, "2027-03-30")[0] == datetime(2027, 3, 30, 7, 0, tzinfo=UTC)
    assert f("date", NOW, BERLIN, "2026-12-01") is None and f("date", NOW, BERLIN, "soon") is None
    assert later.zone("Not/AZone") is None and later.zone("") is None


def _item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"source": "thread", "id": "t1", "title": "Pick the colour",
                            "label": "Yours", "since": "2026-12-20", "touched": "a", "text": ""}
    return {**base, **kw}


def _state(item: dict[str, Any], until: str, **kw: Any) -> dict[str, dict[str, Any]]:
    return {"thread:t1": {"state": "put_off", "act": "later", "until": until,
                          "fingerprint": later.fingerprint(item),
                          "blocking_then": "true" if later.is_blocking(item) else "false",
                          "words": "until tomorrow 9:00", **kw}}


def test_an_item_stays_off_until_its_time_then_returns_marked_back_again() -> None:
    item = _item()
    until = (NOW + timedelta(hours=5)).isoformat()
    shown, off = later.apply([item], _state(item, until), NOW)
    assert shown == [] and off[0]["put_off"]["words"] == "until tomorrow 9:00"
    shown, off = later.apply([item], _state(item, until), NOW + timedelta(hours=6))
    assert off == [] and shown[0]["back_again"] == {"why": "its time came",
                                                    "was": "until tomorrow 9:00"}


def test_when_it_changes_means_a_new_note_or_a_new_state_and_nothing_else() -> None:
    item = _item()
    state = _state(item, "change")
    assert later.apply([item], state, NOW) == ([], [{**item, "put_off": {
        "until": "change", "words": "until tomorrow 9:00", "at": None}}])
    noted = _item(touched="b")
    shown, _ = later.apply([noted], state, NOW)
    assert shown[0]["back_again"]["why"] == "it changed"
    stuck = _item(label="Waiting on you")
    assert later.apply([stuck], state, NOW)[0][0]["back_again"]["why"] == "it changed"


def test_a_change_brings_back_a_dated_item_only_if_it_became_blocking() -> None:
    item = _item()
    state = _state(item, (NOW + timedelta(days=3)).isoformat())
    quiet = _item(touched="b")                                   # a note, still nobody stuck
    assert later.apply([quiet], state, NOW)[0] == []
    blocking = _item(touched="b", label="Waiting on you")
    shown, _ = later.apply([blocking], state, NOW)
    assert shown[0]["back_again"]["why"] == "it became blocking"
    already = _item(label="Waiting on you")                      # was blocking when put off
    st2 = _state(already, (NOW + timedelta(days=3)).isoformat())
    assert later.apply([_item(touched="c", label="Waiting on you")], st2, NOW)[0] == []


def test_undone_or_unknown_records_do_not_hide_anything() -> None:
    item = _item()
    st = _state(item, "change")
    st["thread:t1"]["state"] = "undone"
    assert later.apply([item], st, NOW) == ([item], [])
    assert later.apply([item], {}, NOW) == ([item], [])
    joined = {**item, "also": [{"source": "request", "id": "9", "acts": []}]}
    st = {"request:9": _state(item, "change")["thread:t1"]}
    assert later.apply([joined], st, NOW)[0] == []               # any of its names hides it


async def test_put_off_removes_it_from_the_list_and_every_count_and_undo_returns_it(
        actions: Actions) -> None:
    work = _work_with("a", "It says it is waiting on you.")
    before = await needs.read_needs(actions.pool, home=_home, work=work)
    assert before["needs_you"] == 2 and before["put_off_count"] == 0
    thread = next(i for i in before["items"] if i["source"] == "thread")
    got = await later.put_off(actions.pool, [thread], kind="tomorrow", tz_name="Europe/Berlin",
                              now=datetime.now(UTC))
    assert got["done"] == ["thread:t1"] and got["words"] == "until tomorrow 9:00"
    after = await needs.read_needs(actions.pool, home=_home, work=work)
    assert after["needs_you"] == 1 and after["count"] == 1 and after["put_off_count"] == 1
    assert after["put_off"][0]["title"] == "Pick the colour"
    assert after["put_off"][0]["put_off"]["words"] == "until tomorrow 9:00"
    # the record is append-only: undoing adds a new fact, the old ones stay
    back = await later.bring_back(actions.pool, ["thread:t1", "thread:nope"])
    assert back["done"] == ["thread:t1"] and back["failed"][0]["id"] == "thread:nope"
    again = await needs.read_needs(actions.pool, home=_home, work=work)
    assert again["needs_you"] == 2 and again["put_off_count"] == 0
    states = await actions.pool.fetch(
        "SELECT a.value #>> '{}' AS v FROM assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical='postponement:thread:t1' AND a.name='state' ORDER BY a.id")
    assert [r["v"] for r in states] == ["put_off", "undone"]


async def test_a_change_after_putting_off_brings_it_back_through_the_real_read(
        actions: Actions) -> None:
    quiet = _work_with("a", "It is yours.")
    first = await needs.read_needs(actions.pool, home=_home, work=quiet)
    thread = next(i for i in first["items"] if i["source"] == "thread")
    await later.put_off(actions.pool, [thread], kind="change", tz_name="UTC")
    assert (await needs.read_needs(actions.pool, home=_home, work=quiet))["put_off_count"] == 1
    noted = _work_with("b", "It is yours.")
    out = await needs.read_needs(actions.pool, home=_home, work=noted)
    back = next(i for i in out["items"] if i["source"] == "thread")
    assert back["back_again"]["why"] == "it changed" and out["put_off_count"] == 0


async def test_bad_words_are_refused_and_nothing_is_written(actions: Actions) -> None:
    thread = _item()
    for kind, tz, day in (("someday", "UTC", None), ("tomorrow", "Nowhere/Land", None),
                          ("date", "UTC", "2020-01-01")):
        got = await later.put_off(actions.pool, [thread], kind=kind, tz_name=tz, day=day)
        assert got["done"] == [] and got["failed"]
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Postponement'") == 0


async def test_only_the_operators_own_click_may_put_off_or_bring_back(
        actions: Actions, monkeypatch: Any) -> None:
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def fake_read(_pool: Any, **_: Any) -> dict[str, Any]:
        return {"items": [_item()], "put_off": []}

    monkeypatch.setattr(needs, "read_needs", fake_read)
    here, json_type = "http://127.0.0.1:8011", {"content-type": "application/json"}
    body = '{"items":[{"source":"thread","id":"t1"}],"when":"change","tz":"UTC"}'

    async def post(path: str, content: str, host: str = "127.0.0.1", **headers: str) -> Any:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=here) as c:
            return await c.post(path, content=content, headers={**json_type, **headers})

    ok = await post("/needs/later", body)
    assert ok.status_code == 200 and ok.json()["done"] == ["thread:t1"]
    for path, content in (("/needs/later", body), ("/needs/later/undo", '{"keys":["thread:t1"]}')):
        assert (await post(path, content, host="10.0.0.9")).status_code == 403
        assert (await post(path, content, origin="https://evil.example")).status_code == 403
        assert (await post(path, content, **{"content-type": "text/plain"})).status_code in (
            403, 422)
    assert (await post("/needs/later/undo", '{"keys":["thread:t1"]}')).json()["done"] == [
        "thread:t1"]
