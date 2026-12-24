"""You decide, for real: a real server on a real port, a throwaway agent that asks one harmless
thing in a throwaway database, the click made over HTTP, the real mail path (nothing
faked), the asker closing its own request, and Happened saying what was decided."""
from __future__ import annotations

import asyncio
import functools
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator import decide
from src.orchestrator import home as home_mod
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message


async def _none() -> list[Any]:
    return []


def _free_port() -> int:
    with socket.socket() as s:
        s.settimeout(5)
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_one_real_hand_back_over_a_real_port_then_the_asker_closes_it(
        actions: Actions, tmp_path: Path, monkeypatch: Any) -> None:
    port = _free_port()
    real_home = functools.partial(home_mod.read_home, list_sessions=_none, failures=_none,
                                  jobs_root=tmp_path)
    monkeypatch.setattr(home_mod, "read_home", real_home)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                           lifespan="off"))
    serving = asyncio.create_task(server.serve())     # same loop as the pool, a real socket
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            if server.started:
                break
        assert server.started
        asked = await send_message(
            actions.pool, from_agent="agent:throwaway1", from_project="p",
            to_project=OPERATOR_ADDR, desk_kind="decision",
            body="Which colour should the test banner be, blue or green?")
        rid = int(asked["id"])
        base, json_type = f"http://127.0.0.1:{port}", {"content-type": "application/json"}
        async with httpx.AsyncClient(base_url=base, timeout=20) as c:
            listed = (await c.get("/needs")).json()
            mine = next(i for i in listed["items"] if i["id"] == str(rid))
            assert mine["decide"] == {"ok": True, "why": None}
            body = f'{{"keys":["request:{rid}"]}}'
            assert (await c.post("/needs/decide", content=body, headers={
                **json_type, "origin": "https://evil.example"})).status_code == 403
            got = (await c.post("/needs/decide", content=body, headers=json_type)).json()
            assert got == {"done": [f"request:{rid}"], "left": []}
            after = (await c.get("/needs")).json()
            assert all(i["id"] != str(rid) for i in after["items"])
            assert after["put_off_count"] == 1 and after["needs_you"] == listed["needs_you"] - 1
        # the real mail path: the throwaway agent has the words, with the rule in them
        told = await actions.pool.fetch(
            "SELECT body, to_agent, from_agent FROM fleet_messages WHERE reply_to=$1", rid)
        assert len(told) == 1 and told[0]["body"].endswith(decide.DECIDE_TEXT)
        assert f"About your request #{rid}," in told[0]["body"]
        assert "deleting something for good" in told[0]["body"]
        # the asker closes its own request with what it chose and why
        done = await decide.settle_request(actions.pool, rid, "Green; it is easier to read.",
                                           "agent:throwaway1-ii")
        assert done["settled"] == rid
        async with httpx.AsyncClient(base_url=base, timeout=20) as c:
            since = (await c.get("/needs/since?since=2020-01-01T00:00:00Z")).json()
            assert [d["choice"] for d in since["decided"]] == ["Green; it is easier to read."]
            final = (await c.get("/needs")).json()
            assert all(i["id"] != str(rid) for i in final["items"])
        # a second one is handed back and then taken back: the agent is told, nothing unsent
        second = await send_message(
            actions.pool, from_agent="agent:throwaway2", from_project="p",
            to_project=OPERATOR_ADDR, desk_kind="decision",
            body="Should the test banner say hello or welcome?")
        rid2 = int(second["id"])
        async with httpx.AsyncClient(base_url=base, timeout=20) as c:
            second_got = (await c.post("/needs/decide", content=f'{{"keys":["request:{rid2}"]}}',
                                       headers=json_type)).json()
            assert second_got["done"] == [f"request:{rid2}"], second_got
            held = (await c.get("/needs")).json()["put_off"]
            assert [e["id"] for e in held] == [str(rid2)]          # listed though off the desk
            back = (await c.post("/needs/later/undo", content=f'{{"keys":["request:{rid2}"]}}',
                                 headers=json_type)).json()
            assert back["done"] == [f"request:{rid2}"] and back["told"] == {f"request:{rid2}": True}
            assert "cannot be unsent" in back["words"]
        said = [r["body"] for r in await actions.pool.fetch(
            "SELECT body FROM fleet_messages WHERE reply_to=$1 ORDER BY id", rid2)]
        assert len(said) == 2 and said[0].endswith(decide.DECIDE_TEXT)       # not folded into one
        assert said[1].endswith(decide.TAKE_BACK_TEXT) and f"#{rid2}" in said[1]
        with pytest.raises(ValueError, match="did not hand"):     # it can no longer close it
            await decide.settle_request(actions.pool, rid2, "hello", "agent:throwaway2")
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, timeout=30)
