"""One list of everything that needs the operator, once each, and what it is made of."""
from __future__ import annotations

from typing import Any

from src.orchestrator import needs


async def _home(_pool: Any) -> dict[str, Any]:
    return {"older_requests": 1, "needs_you": [
        {"kind": "session", "label": "Waiting", "id": "j1", "session": "j1",
         "title": "Dustin needs your input",
         "text": "", "project": "monsterhouse", "at": "2026-12-24T01:00:00+00:00", "can": ["send"]},
        {"kind": "request", "label": "Decide", "id": 5, "from": "agent:ab-xx",
         "title": "Two quick checks", "text": "Two quick checks only you can do",
         "project": "asuramaya", "at": "2026-12-23T20:00:00+00:00", "can": ["answer"]}]}


async def _work(_pool: Any, **kw: Any) -> dict[str, Any]:
    assert kw["pile"] == "yours"
    return {"items": [
        {"id": "t1", "title": "OPERATOR DECISION: two quick checks", "project": "asuramaya",
         "who": "Atlas", "opened": "2026-12-20T00:00:00+00:00", "touched": "x",
         "why": "It says it is waiting on you.", "can": ["answer", "close", "give", "keep"]},
        {"id": "t2", "title": "Old thing nobody owns", "project": None, "who": "You",
         "opened": "2026-10-01T00:00:00+00:00", "touched": "x", "why": "It is yours.",
         "can": ["close", "keep"]}]}


async def test_one_list_once_each_with_duplicates_joined_and_the_count_explained() -> None:
    out = await needs.read_needs(None, home=_home, work=_work)  # type: ignore[arg-type]
    assert out["count"] == 3
    titles = [i["title"] for i in out["items"]]
    assert titles[0] == "Dustin needs your input"  # newest first
    joined = next(i for i in out["items"] if i["title"] == "Two quick checks")
    assert joined["source"] == "request" and joined["also"][0]["source"] == "thread"
    assert set(joined["acts"]) == {"answer", "close", "give", "keep"}
    assert joined["via"] == "/home/answer" and joined["also"][0]["id"] == "t1"
    assert out["made_of"] == {
        "live prompts": 2, "failures and seats": 0, "open threads waiting on you": 0,
        "open threads yours by default": 1, "joined as duplicates": 1}


def test_a_title_loses_its_shouting_prefix_and_is_cut_short() -> None:
    assert needs.plain_title("OPERATOR DECISION: do we want GPU promotion?") == \
        "do we want GPU promotion?"
    assert len(needs.plain_title("word " * 80)) <= 141
