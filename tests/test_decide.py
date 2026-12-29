"""You decide: handed back by the same path Answer uses, refused where it must be the operator."""
from __future__ import annotations

from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import decide, home_actions, later, needs


def item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"source": "request", "id": "5", "title": "Which colour for the bar",
                            "text": "Blue or green?", "label": "Decide", "since": "2026-12-23",
                            "touched": "a"}
    return {**base, **kw}


def test_an_ordinary_question_may_go_back_and_each_exclusion_is_refused_in_words() -> None:
    assert decide.refusal(item()) is None
    assert decide.refusal(item(source="thread", label="Needs you")) is None
    for words, area in (
            ("May I run the migration? I need your permission", "a permission"),
            ("Rotate the API key and the database password", "security"),
            ("Are these two the same person?", "merging people"),
            ("Delete the old backups permanently", "deleting for good"),
            ("Buy the $20 plan", "spending money"),
            ("Shall I publish the post and announce it", "publishing or sending outside")):
        why = decide.refusal(item(text=words))
        assert why is not None and area in why, (words, why)
    assert "permission question" in (decide.refusal(item(label="Permission needed")) or "")
    assert "No agent asked" in (decide.refusal(item(source="thread", default_owner=True)) or "")
    assert decide.refusal(item(source="failure")) is not None
    assert decide.refusal(item(source="seat")) is not None


def test_the_words_the_agent_reads_name_what_they_do_not_cover() -> None:
    for words in ("deleting something for good", "spending money", "publishing or sending",
                  "permissions and security", "merging people", "that exact question"):
        assert words in decide.DECIDE_TEXT


async def test_handed_back_by_the_route_answer_uses_then_off_the_list_until_it_reports(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[tuple[str, str]] = []

    async def fake_answer(_pool: Any, request: int, text: str, **_: Any) -> tuple[bool, str]:
        told.append((f"request:{request}", text))
        return True, "Answered."

    async def fake_send(session: str, text: str, **_: Any) -> tuple[bool, str]:
        told.append((f"session:{session}", text))
        return False, "It is not running, so nothing was sent. Start it first."

    monkeypatch.setattr(home_actions, "answer", fake_answer)
    monkeypatch.setattr(home_actions, "send", fake_send)
    ok = item()
    risky = item(id="6", text="Delete the backups for good")
    gone = item(source="session", id="j9", session="j9")
    got = await decide.decide(actions.pool, [ok, risky, gone])
    assert got["done"] == ["request:5"]
    assert told == [
        ("request:5", 'About your request #5, "Which colour for the bar". ' + decide.DECIDE_TEXT),
        ("session:j9", decide.DECIDE_TEXT)]
    assert {x["key"] for x in got["left"]} == {"request:6", "session:j9"}
    assert "deleting for good" in next(x["why"] for x in got["left"] if x["key"] == "request:6")
    assert "not running" in next(x["why"] for x in got["left"] if x["key"] == "session:j9")
    # nothing was recorded for the ones left
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Postponement'") == 1
    state = await later.read_state(actions.pool)
    shown, off = later.apply([ok], state, later.datetime.now(later.UTC))
    assert shown == [] and off[0]["put_off"]["until"] == "report"
    reported = item(touched="b")                     # a new message on it: the agent answered
    shown, _ = later.apply([reported], state, later.datetime.now(later.UTC))
    assert shown[0]["back_again"]["why"] == "the agent reported back"


async def test_every_listed_item_says_whether_you_decide_is_offered(
        actions: Actions) -> None:
    async def home(_p: Any) -> dict[str, Any]:
        return {"older_requests": 0, "needs_you": [
            {"kind": "request", "label": "Decide", "id": 5, "from": "agent:x", "title": "Colour?",
             "text": "Blue or green", "project": "p", "at": "2026-12-23T20:00:00+00:00",
             "can": ["answer"]},
            {"kind": "request", "label": "Decide", "id": 6, "from": "agent:x",
             "title": "Delete the logs?", "text": "for good", "project": "p",
             "at": "2026-12-23T21:00:00+00:00", "can": ["answer"]}]}

    async def work(_p: Any, **_: Any) -> dict[str, Any]:
        return {"items": []}

    out = await needs.read_needs(actions.pool, home=home, work=work)
    by = {i["id"]: i["decide"] for i in out["items"]}
    assert by["5"] == {"ok": True, "why": None}
    assert by["6"]["ok"] is False and "deleting for good" in by["6"]["why"]


async def test_only_the_operators_own_click_may_hand_a_choice_back(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    async def fake_read(_pool: Any, **_: Any) -> dict[str, Any]:
        return {"items": [item()], "put_off": []}

    async def fake_answer(_pool: Any, request: int, text: str, **_: Any) -> tuple[bool, str]:
        return True, "Answered."

    monkeypatch.setattr(needs, "read_needs", fake_read)
    monkeypatch.setattr(home_actions, "answer", fake_answer)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    body = '{"keys":["request:5","request:77"]}'

    async def post(host: str = "127.0.0.1", **headers: str) -> Any:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)),
                base_url="http://127.0.0.1:8011") as c:
            return await c.post("/needs/decide", content=body,
                                headers={"content-type": "application/json", **headers})

    ok = await post()
    assert ok.status_code == 200 and ok.json()["done"] == ["request:5"]
    assert ok.json()["left"] == [{"key": "request:77", "why": "That is not on the list any more."}]
    assert (await post(host="10.0.0.9")).status_code == 403
    assert (await post(origin="https://evil.example")).status_code == 403


def test_more_ways_of_saying_remove_are_refused() -> None:
    for words in ("Retire the seat khnumtrial", "Archive the old repo", "Shut down the box",
                  "rm the build folder", "Prune the branches", "Take it offline",
                  "Clean up the old worktrees", "Decommission the old server"):
        assert "deleting for good" in (decide.refusal(item(text=words)) or ""), words
    assert "dismiss_brief" in decide.DECIDE_TEXT and "resolve the thread" in decide.DECIDE_TEXT


async def test_the_asker_closes_its_own_request_and_happened_says_what_was_decided(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime, timedelta

    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    sent = await send_message(actions.pool, from_agent="agent:asker1", from_project="p",
                              to_project=OPERATOR_ADDR, body="Blue or green for the bar?",
                              desk_kind="decision")
    rid = int(sent["id"])

    async def fake_answer(_pool: Any, request: int, text: str, **_: Any) -> tuple[bool, str]:
        return True, "Answered."

    monkeypatch.setattr(home_actions, "answer", fake_answer)
    start = datetime.now(UTC) - timedelta(minutes=1)
    with pytest.raises(ValueError, match="did not hand"):
        await decide.settle_request(actions.pool, rid, "green", "agent:asker1")
    await decide.decide(actions.pool, [item(id=str(rid))])
    with pytest.raises(ValueError, match="Only the agent that asked"):
        await decide.settle_request(actions.pool, rid, "green", "agent:stranger")
    with pytest.raises(ValueError, match="Say what you chose"):
        await decide.settle_request(actions.pool, rid, " ", "agent:asker1")
    done = await decide.settle_request(actions.pool, rid, "Green: it reads better in dark.",
                                       "agent:asker1-ii")          # a later generation may
    assert done["settled"] == rid
    lines = await decide.decided_lines(actions.pool, start)
    assert [x["choice"] for x in lines] == ["Green: it reads better in dark."]
    assert lines[0]["source"] == "request"
    assert await decide.decided_lines(actions.pool, datetime.now(UTC) + timedelta(hours=1)) == []
    out = await needs.since_looked(actions.pool, start)
    assert out["decided"][0]["title"] == "Which colour for the bar"


async def test_taking_back_a_handed_item_tells_the_agent_and_never_claims_to_unsend(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []

    async def fake_answer(_pool: Any, request: int, text: str, **_: Any) -> tuple[bool, str]:
        told.append(text)
        return True, "Answered."

    monkeypatch.setattr(home_actions, "answer", fake_answer)
    await decide.decide(actions.pool, [item()])
    got = await decide.take_back(actions.pool, [item()])
    assert got["done"] == ["request:5"] and got["told"] == {"request:5": True}
    assert told[-1].endswith(decide.TAKE_BACK_TEXT) and told[-1].startswith("About your request #5")
    assert "stop if you have not acted" in told[-1].lower()
    assert (await later.read_state(actions.pool))["request:5"]["state"] == "undone"

    async def refuse(_pool: Any, request: int, text: str, **_: Any) -> tuple[bool, str]:
        return False, "There is no such request."

    monkeypatch.setattr(home_actions, "answer", refuse)
    await decide.decide(actions.pool, [item()])        # handed again, then taken back unheard
    again = await decide.take_back(actions.pool, [item()])
    assert again["done"] == ["request:5"] and "could not be told" in again["failed"][0]["why"]


async def test_the_bookkeeping_never_appears_in_search(actions: Actions) -> None:
    from src.orchestrator.time_machine_browse import search_objects

    await later.put_off(actions.pool, [item(source="thread", id="t9")], kind="change",
                        tz_name="UTC")
    async with actions.pool.acquire() as conn:
        for q in ("postponement", "Which colour"):
            rows = (await search_objects(conn, q))["rows"]
            assert not [r for r in rows if r["type"] == "Postponement"], q
