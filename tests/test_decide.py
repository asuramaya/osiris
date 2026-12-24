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
    assert decide.refusal(item(source="thread", label="Waiting on you")) is None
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

    async def fake_answer(_pool: Any, request: int, text: str) -> tuple[bool, str]:
        told.append((f"request:{request}", text))
        return True, "Answered."

    async def fake_send(session: str, text: str, **_: Any) -> tuple[bool, str]:
        told.append((f"session:{session}", text))
        return False, "That session is not running. Resume it first."

    monkeypatch.setattr(home_actions, "answer", fake_answer)
    monkeypatch.setattr(home_actions, "send", fake_send)
    ok = item()
    risky = item(id="6", text="Delete the backups for good")
    gone = item(source="session", id="j9", session="j9")
    got = await decide.decide(actions.pool, [ok, risky, gone])
    assert got["done"] == ["request:5"]
    assert told == [("request:5", decide.DECIDE_TEXT), ("session:j9", decide.DECIDE_TEXT)]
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
        return {"items": [item()]}

    async def fake_answer(_pool: Any, request: int, text: str) -> tuple[bool, str]:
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
