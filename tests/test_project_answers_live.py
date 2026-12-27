"""The two answers of a project's page for real: a real server on a real port, a throwaway agent that asks one
harmless thing in a throwaway database (never the live one), the mail path unfaked. The question is found in the
project's conversation under the number the page sends, put off with Later and gone from the list, back when its
time comes; a second one is handed back with You decide and the asker is told."""
# ruff: noqa: E501
from __future__ import annotations

import asyncio
import functools
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator import decide, needs
from src.orchestrator import home as home_mod
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message


async def _none() -> list[Any]:
    return []


def _free_port() -> int:
    with socket.socket() as s:
        s.settimeout(5)
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def test_a_question_found_on_the_project_page_is_put_off_and_comes_back_and_another_is_handed_back(
        actions: Actions, tmp_path: Path, monkeypatch: Any) -> None:
    port = _free_port()
    monkeypatch.setattr(home_mod, "read_home", functools.partial(
        home_mod.read_home, list_sessions=_none, failures=_none, jobs_root=tmp_path))
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    server = _uvicorn(app, port)
    serving = asyncio.create_task(server.serve())
    try:
        for _ in range(100):
            await asyncio.sleep(0.1)
            if server.started:
                break
        assert server.started
        first = await send_message(
            actions.pool, from_agent="agent:throwaway1", from_project="barnyard",
            to_project=OPERATOR_ADDR, desk_kind="decision",
            body="Which colour should the test banner be, blue or green?")
        second = await send_message(
            actions.pool, from_agent="agent:throwaway2", from_project="harbor",
            to_project=OPERATOR_ADDR, desk_kind="decision",
            body="Is the lamp in the yard bright enough at dusk?")
        one, two = int(first["id"]), int(second["id"])
        base, json_type = f"http://127.0.0.1:{port}", {"content-type": "application/json"}
        async with httpx.AsyncClient(base_url=base, timeout=30) as c:
            # the page names a question by the number of the mail in the project's conversation (the two questions
            # are about different things: two about the same thing stand as one story)
            for place, mail in (("barnyard", one), ("harbor", two)):
                there = (await c.get(f"/projects/{place}/conversation?look=1&said=1")).json()
                said = (there.get("said") or {}).get("items") or []
                assert mail in {m["id"] for m in said}, said
            listed = (await c.get("/needs")).json()
            assert {str(one), str(two)} <= {i["id"] for i in listed["items"] if i["source"] == "request"}
            # Later: the same body the page sends
            body = f'{{"items":[{{"source":"request","id":"{one}"}}],"when":"tomorrow","tz":"UTC","date":null}}'
            got = (await c.post("/needs/later", content=body, headers=json_type)).json()
            assert got["done"] == [f"request:{one}"] and got["words"] == "until tomorrow 9:00", got
            off = (await c.get("/needs")).json()
            assert str(one) not in {i["id"] for i in off["items"]}                 # it left the list
            assert off["put_off_count"] == 1 and off["needs_you"] == listed["needs_you"] - 1
            assert [e["id"] for e in off["put_off"]] == [str(one)]                 # and is kept where it can be seen

            class _Later(datetime):                     # two days on: its time has come
                @classmethod
                def now(cls, tz: Any = None) -> datetime:
                    return datetime.now(tz or UTC) + timedelta(days=2)

            monkeypatch.setattr(needs, "datetime", _Later)
            app.state.warm.clear()                      # the list is read again, as it is within seconds of its time
            back = (await c.get("/needs")).json()
            again = next(i for i in back["items"] if i["id"] == str(one))
            assert again["back_again"]["why"] == "its time came" and back["put_off_count"] == 0, again
            monkeypatch.setattr(needs, "datetime", datetime)
            app.state.warm.clear()
            # You decide: the body the page sends; the asker is told and the question leaves the list
            handed = (await c.post("/needs/decide", content=f'{{"keys":["request:{two}"]}}',
                                   headers=json_type)).json()
            assert handed == {"done": [f"request:{two}"], "left": []}, handed
            after = (await c.get("/needs")).json()
            assert str(two) not in {i["id"] for i in after["items"]}
            assert [e["id"] for e in after["put_off"] if e["id"] == str(two)] == [str(two)]
        told = await actions.pool.fetch("SELECT body FROM fleet_messages WHERE reply_to=$1", two)
        assert len(told) == 1 and told[0]["body"].endswith(decide.DECIDE_TEXT)
    finally:
        server.should_exit = True
        await asyncio.wait_for(serving, timeout=30)


def _uvicorn(app: Any, port: int) -> Any:
    import uvicorn
    return uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
