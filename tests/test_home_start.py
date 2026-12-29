"""Starting an agent from Home: which seats have nobody running, that starting goes through the
launch path as the operator and says plainly what happened, and that a status line never shows a
command."""
from __future__ import annotations

import json
from pathlib import Path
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


async def _nothing(acts: Actions, **kw: Any) -> dict[str, Any]:
    return {"status": "refused-nothing-to-resume"}


async def test_starting_continues_an_earlier_session_when_there_is_one(actions: Actions) -> None:
    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)
    calls: list[dict[str, Any]] = []

    async def resume(acts: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "mode": "resumed"}

    async def never(acts: Actions, **kw: Any) -> dict[str, Any]:
        raise AssertionError("a session that can be continued is not started over")

    out = await start(actions.pool, seat, "  Please carry on with the report.  ",
                      launch=never, resume=resume)
    assert out == {"ok": True, "status": "launched", "how": "resumed", "detail":
                   "Continued its earlier session, and your message is its next one."}
    assert calls[0]["caller"] == "operator" and calls[0]["operator_authorized"] is True
    assert calls[0]["target"] == "Idle"
    assert calls[0]["message"] == "Please carry on with the report."
    assert (await start(actions.pool, "idle", None, launch=never, resume=resume))["detail"] == (
        "Continued its earlier session.")
    assert (await start(actions.pool, "nobody", None, launch=never, resume=resume))[
        "status"] == "refused-no-seat"
    assert len(calls) == 2


async def test_starting_starts_new_when_nothing_can_be_continued(actions: Actions) -> None:
    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)
    calls: list[dict[str, Any]] = []

    async def launch(acts: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "brief_delivery": {"delivered": True}}

    out = await start(actions.pool, seat, "Begin with the report.", launch=launch, resume=_nothing)
    assert out["ok"] and out["how"] == "new" and out["detail"] == (
        "Started a new session; there was nothing earlier to continue. "
        "Its first message is on its way.")
    assert calls[0]["caller"] == "operator" and calls[0]["operator_authorized"] is True
    assert calls[0]["message"] == "Begin with the report."
    assert (await start(actions.pool, seat, launch=launch, resume=_nothing))["detail"] == (
        "Started a new session; there was nothing earlier to continue.")


async def test_a_refusal_comes_back_in_plain_words(actions: Actions) -> None:
    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)

    async def live(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "already-live", "brief_delivery": {"delivered": True}}

    async def cold(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "manager-cold", "detail": "raw: manager socket"}

    async def odd(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "refused-nothing", "detail": "No folder is set for it."}

    # a seat somebody is running refuses the resume as occupied and goes to launch, which tells it
    async def occupied(acts: Actions, **kw: Any) -> dict[str, Any]:
        return {"status": "refused-occupied"}

    said = await start(actions.pool, seat, "hello", launch=live, resume=occupied)
    assert not said["ok"]
    assert said["detail"] == "That agent is already running; your message was sent to it."
    stopped = await start(actions.pool, seat, launch=cold, resume=_nothing)
    assert "not running" in stopped["detail"]
    # a refusal without words of ours says that nothing was started, never the program's own text
    from src.orchestrator.home_start import NOT_STARTED
    assert (await start(actions.pool, seat, launch=odd, resume=_nothing))["detail"] == NOT_STARTED
    assert not (await start(actions.pool, seat, "x" * 30_000, launch=odd, resume=_nothing))["ok"]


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
    async def get(path: str, host: str = "127.0.0.1", **headers: str) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)),
                base_url="http://127.0.0.1:8011") as c:
            return await c.get(path, headers=headers)

    assert [s["name"] for s in (await get("/home/startable")).json()["seats"]] == ["Idle"]
    assert (await get("/home/startable", host="10.0.0.9")).status_code == 403
    assert (await get("/home/startable", origin="https://evil.example")).status_code == 403
    assert (await get("/home/startable", **{"sec-fetch-site": "cross-site"})).status_code == 403


@pytest.mark.parametrize("raw,plain", [
    ("Running cd ~/.claude/jobs && ls | head -3", "Looking through files"),
    ("Running timeout 60 uv run pytest tests/a.py -n 2", "Running tests"),
    ("Running uv run python scripts/go.py --now", "Running a script"),
    ("Running git commit -m 'a long message about things'…", "Working with git"),
    ("Running FOO=1 make build", "Building"),
    ("Running (cd x && cargo test)", "Running tests"),
    ("Running sleep 30", "Waiting a moment"),
    ("Running zzz --odd", "zzz"),
    ("Running for i in $(seq 1 11); do sleep 10; pytest -q; done", "Running tests"),
    ("Running cd /home/a/b && sleep 60; cat x.out | head -4", "Looking through files"),
    ("Running while true; do sleep 1; done", "Waiting a moment"),
    ("Running # only a note", "Running a script"),
    ("Running cd /tmp", "Running a script"),
    ("Running exec ./node_modules/.bin/wrangler dev --ip 1.2.3.4", "wrangler dev"),
    ("Running zzz run /home/me/bin/tool?key=SECRET API=1", "zzz run"),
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


async def test_a_refusal_by_claude_code_is_said_plainly_and_not_an_error(actions: Actions) -> None:
    from src.orchestrator.trigger import SpawnRefused

    seat = await _seat(actions, "Idle", "agent:aaaa1111", running=False)

    async def refuse(*a: Any, **kw: Any) -> dict[str, Any]:
        raise SpawnRefused("claude --bg exited 1 in /code/yard: Workspace not trusted.")

    async def never(*a: Any, **kw: Any) -> dict[str, Any]:
        raise AssertionError("nothing else is started after a refusal")

    out = await start(actions.pool, seat, resume=refuse, launch=never)
    assert out["ok"] is False and "does not trust /code/yard yet" in out["detail"]


async def test_an_untrusted_folder_is_asked_about_and_only_the_seats_own_can_be_trusted(
    actions: Actions, tmp_path: Path,
) -> None:
    from src.orchestrator.home_start import trust
    from src.orchestrator.trigger import SpawnRefused

    office = tmp_path / "home" / "yard"
    (office / ".claude").mkdir(parents=True)
    (office / ".claude" / "settings.json").write_text('{"hooks": {"Stop": [1]}}')
    (office / ".mcp.json").write_text('{"mcpServers": {"osiris": {}}}')
    config = tmp_path / "home" / ".claude.json"
    config.write_text(json.dumps({"userID": "é", "projects": {"/other": {"x": 1}}}))
    seat = str((await ensure_seat(actions, house="osiris", handle="Idle",
                                  anchor_cwd=str(office), source="test"))["seat_id"])

    async def refuse(*a: Any, **kw: Any) -> dict[str, Any]:
        raise SpawnRefused(f"claude --bg exited 1 in {office}: Workspace not trusted. Run it")

    out = await start(actions.pool, seat, resume=refuse, launch=refuse)
    assert out["trust"] == {"folder": str(office), "brings": [
        "commands that run by themselves", "tool servers: osiris"]}
    assert json.loads(config.read_text())["projects"] == {"/other": {"x": 1}}  # not yet

    for bad in (str(tmp_path), "/", str(office) + "/..", "/other"):
        assert (await trust(actions.pool, seat, bad, home=tmp_path / "home"))["ok"] is False
    assert (await trust(actions.pool, seat, str(office), home=tmp_path / "home"))["ok"] is True
    kept = json.loads(config.read_text())
    assert kept == {"userID": "é", "projects": {
        "/other": {"x": 1}, str(office): {"hasTrustDialogAccepted": True}}}
    assert sorted(p.name for p in (tmp_path / "home").iterdir()) == [".claude.json", "yard"]
    row = await actions.pool.fetchrow(
        "SELECT actor, payload FROM audit_log WHERE action='operator_trust_folder'")
    assert row["actor"] == "operator" and row["payload"]["folder"] == str(office)


def test_a_change_made_by_claude_code_meanwhile_is_kept(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import workspace_trust as wt

    (tmp_path / "yard").mkdir()
    config = tmp_path / ".claude.json"
    config.write_text('{"projects": {}}')
    real, seen = wt.json.dump, []

    def dump(data: Any, fh: Any, **kw: Any) -> None:
        if not seen:  # a running session saves the file between the read and the replace
            seen.append(1)
            config.write_text('{"projects": {}, "new": true}')
        real(data, fh, **kw)

    monkeypatch.setattr(wt.json, "dump", dump)
    wt.grant(str(tmp_path / "yard"), tmp_path)
    kept = json.loads(config.read_text())
    assert kept["new"] is True and kept["projects"][str(tmp_path / "yard")]
    (tmp_path / ".claude.json.lock").mkdir()
    monkeypatch.setattr(wt, "_LOCK_TRIES", 1)
    with pytest.raises(OSError, match="Try again"):
        wt.grant(str(tmp_path / "yard"), tmp_path)
    for bad in (tmp_path, tmp_path.parent):
        with pytest.raises(ValueError):
            wt.grant(str(bad), tmp_path)


def test_a_waiting_agents_question_goes_to_the_operator_whole_not_cut_to_a_line() -> None:
    from datetime import UTC, datetime

    from src.orchestrator.home import needs_you

    whole = "Cy waits for your word. " + "It will build the page and run the checks first. " * 6
    row = {"state": "waiting", "name": "Cy", "line": whole[:100] + "…", "whole": whole,
           "needs": True, "quiet": None, "project": "osiris", "at": "2026-12-26T10:00:00+00:00",
           "url": "u", "command": "c", "id": "ra", "can": []}
    items, _ = needs_you([row], {}, [], datetime(2026, 12, 26, 12, tzinfo=UTC))
    assert [i["text"] for i in items if i["kind"] == "session"] == [whole]
