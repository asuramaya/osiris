"""Starting an agent from Home: which seats have nobody running, that starting goes through the
launch path as the operator and says plainly what happened, and that a status line never shows a
command."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator.home import plain_status
from src.orchestrator.home_start import start, startable
from src.orchestrator.mounts import save_mount
from src.orchestrator.seats import bind_holder, ensure_seat


async def _seat(actions: Actions, handle: str, agent: str, *, running: bool) -> str:
    seat = (await ensure_seat(actions, house="osiris", handle=handle, source="test"))["seat_id"]
    await actions.create_or_find_object("Agent", agent, "test")
    await bind_holder(actions, seat_id=seat, agent_id=agent)
    await save_mount(actions.pool, job_dir=f"/tmp/jobs/{handle}", agent_id=agent,
                     project="osiris", cwd=f"/tmp/{handle}", model=None, session_key=None)
    if not running:
        await actions.pool.execute(
            "UPDATE agent_mounts SET last_seen = now() - interval '3 days' WHERE agent_id=$1",
            agent)
    return str(seat)


async def test_only_seats_nobody_is_running_are_offered(actions: Actions) -> None:
    idle = await _seat(actions, "Idle", "agent:aaaa1111", running=False)
    await _seat(actions, "Busy", "agent:bbbb2222", running=True)
    await ensure_seat(actions, house="osiris", handle="Fresh", source="test")
    got = {s["name"]: s for s in await startable(actions.pool)}
    assert set(got) == {"Idle", "Fresh"}
    assert got["Idle"]["id"] == idle and got["Idle"]["last_worked"] is not None
    assert got["Fresh"]["last_worked"] is None
    assert [s["name"] for s in await startable(actions.pool)][0] == "Idle"


async def test_starting_goes_through_launch_as_the_operator(actions: Actions) -> None:
    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)
    calls: list[dict[str, Any]] = []

    async def launch(acts: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "brief_delivery": {"delivered": True}}

    out = await start(actions.pool, seat, "  Please carry on with the report.  ", launch=launch)
    assert out == {"ok": True, "status": "launched",
                   "detail": "Started, and its first message is on its way."}
    assert calls[0]["caller"] == "operator" and calls[0]["operator_authorized"] is True
    assert calls[0]["target"] == "Idle"
    assert calls[0]["message"] == "Please carry on with the report."
    assert (await start(actions.pool, "idle", None, launch=launch))["detail"] == "Started."
    assert (await start(actions.pool, "nobody", None, launch=launch))["status"] == "refused-no-seat"
    assert len(calls) == 2


async def test_a_refusal_comes_back_in_plain_words(actions: Actions) -> None:
    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)

    async def live(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "already-live", "brief_delivery": {"delivered": True}}

    async def cold(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "manager-cold", "detail": "raw: manager socket"}

    async def odd(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "refused-nothing", "detail": "No folder is set for it."}

    said = await start(actions.pool, seat, "hello", launch=live)
    assert not said["ok"]
    assert said["detail"] == "That agent is already running; your message was sent to it."
    assert "not running" in (await start(actions.pool, seat, launch=cold))["detail"]
    assert (await start(actions.pool, seat, launch=odd))["detail"] == "No folder is set for it."
    assert not (await start(actions.pool, seat, "x" * 30_000, launch=odd))["ok"]


async def test_only_this_console_may_start_an_agent(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool

    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    started: list[str] = []

    async def fake(pool: Any, seat: str, text: str | None = None) -> dict[str, Any]:
        started.append(seat)
        return {"ok": True, "status": "launched", "detail": "Started."}

    monkeypatch.setattr("src.orchestrator.home_start.start", fake)
    body = json.dumps({"seat": seat})
    typed = {"content-type": "application/json"}

    async def post(host: str = "127.0.0.1", **headers: str) -> int:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)),
                base_url="http://127.0.0.1:8011") as c:
            return (await c.post("/home/start", content=body,
                                 headers={**typed, **headers})).status_code

    assert await post() == 200
    assert await post(host="10.0.0.9") == 403
    assert await post(origin="https://evil.example") == 403
    assert await post(**{"content-type": "text/plain"}) in (403, 422)
    assert started == [seat]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        listed = (await c.get("/home/startable")).json()
    assert [s["name"] for s in listed["seats"]] == ["Idle"]


@pytest.mark.parametrize("raw,plain", [
    ("Running cd ~/.claude/jobs && ls | head -3", "Looking through files"),
    ("Running timeout 60 uv run pytest tests/a.py -n 2", "Running tests"),
    ("Running uv run python scripts/go.py --now", "Running a script"),
    ("Running git commit -m 'a long message about things'…", "Working with git"),
    ("Running FOO=1 make build", "Building"),
    ("Running (cd x && cargo test)", "Running tests"),
    ("Running sleep 30", "Waiting a moment"),
    ("Running zzz --odd", "Running a command"),
    ("Writing mh-core/src/mp4.rs", "Writing a file"),
    ("Reading composition branches", "Reading composition branches"),
    ("fixing misplaced test assertions", "fixing misplaced test assertions"),
])
def test_a_status_line_says_what_is_done_not_the_command(raw: str, plain: str) -> None:
    assert plain_status(raw) == plain


def test_home_shows_the_plain_line() -> None:
    from src.orchestrator.home import _line_of

    job = {"detail": "Running uv run pytest tests/test_x.py -n 2"}
    assert _line_of("working", job) == "Running tests"
    assert _line_of("working", {"detail": "committing the fix", "state": "working"}) == (
        "committing the fix")
