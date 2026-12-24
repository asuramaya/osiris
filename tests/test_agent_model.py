"""Changing an agent's model from the console: only a model this computer has used, refused while
a turn runs, `next` remembered by the seat, `now` by stopping and continuing the same conversation.
Everything that touches Claude Code is a fake here."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import agent_model
from src.orchestrator.seats import ensure_seat

SID = "daa23ae0"


def _settings(tmp_path: Path) -> Path:
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"model": "opus", "modelSettings": {
        "claude-haiku-5-5": {}, "claude-sonnet-5-5": {}}}))
    return f


class Claude:
    """Claude Code as the route sees it: one session, and what was done to it."""

    def __init__(self, status: str = "idle", state: str = "blocked") -> None:
        self.row: dict[str, Any] = {
            "id": SID, "sessionId": SID + "-9e9f-443f-bb0c-e441e31ff240", "status": status,
            "state": state, "name": "[TRIAL] a", "cwd": "/tmp/x", "kind": "background"}
        self.ran: list[list[str]] = []
        self.spawned: list[dict[str, Any]] = []

    async def list(self) -> list[dict[str, Any]]:
        return [self.row]

    async def run(self, argv: list[str]) -> tuple[int, str]:
        self.ran.append(argv)
        if argv[0] == "stop":
            self.row["state"] = "done"
        return 0, "ok"

    async def attached(self, row: dict[str, Any]) -> bool:
        return False

    async def spawn(self, repo: str, **kw: Any) -> str:
        self.spawned.append({"repo": repo, **kw})
        self.row["state"] = "working"
        return SID


async def test_the_list_of_models_comes_from_what_is_known(
    actions: Actions, tmp_path: Path,
) -> None:
    got = {m["id"]: m["why"] for m in await agent_model.models_offered(
        actions.pool, _settings(tmp_path))}
    assert {"opus", "sonnet", "haiku", "claude-haiku-5-5", "claude-sonnet-5-5"} <= set(got)
    assert "recorded by Claude Code" in got["claude-haiku-5-5"]
    # no settings file and no graph rows: still the names Claude Code accepts
    assert {m["id"] for m in await agent_model.models_offered(
        actions.pool, tmp_path / "none.json")} >= {"opus", "sonnet", "haiku"}


async def test_an_unknown_model_or_a_vague_ask_is_refused(
    actions: Actions, tmp_path: Path,
) -> None:
    f, c = _settings(tmp_path), Claude()
    bad = await agent_model.change(actions.pool, model="gpt-9", when="now", session=SID,
                                   settings_file=f, list_sessions=c.list, run=c.run)
    assert not bad["ok"] and "not a model this computer has used" in bad["detail"]
    assert (await agent_model.change(actions.pool, model="haiku", when="soon", session=SID,
                                     settings_file=f))["detail"].startswith("Choose now")
    assert (await agent_model.change(actions.pool, model="haiku", when="now",
                                     settings_file=f))["detail"].startswith("Say which agent")
    assert c.ran == []


async def test_a_turn_in_progress_is_not_cut_off_unless_asked(
    actions: Actions, tmp_path: Path,
) -> None:
    f, c = _settings(tmp_path), Claude(status="busy", state="working")
    refused = await agent_model.change(
        actions.pool, model="haiku", when="now", session=SID, settings_file=f,
        list_sessions=c.list, run=c.run, attached=c.attached, spawn=c.spawn, wait=0)
    assert not refused["ok"] and refused["running"] and c.ran == []
    done = await agent_model.change(
        actions.pool, model="haiku", when="now", session=SID, interrupt=True, settings_file=f,
        list_sessions=c.list, run=c.run, attached=c.attached, spawn=c.spawn, wait=0)
    assert done["ok"] and c.ran[0] == ["stop", SID] and c.spawned[0]["model"] == "haiku"


async def test_now_stops_clears_and_continues_the_same_conversation_on_the_new_model(
    actions: Actions, tmp_path: Path,
) -> None:
    f, c = _settings(tmp_path), Claude()
    out = await agent_model.change(
        actions.pool, model="haiku", when="now", session=SID, settings_file=f,
        list_sessions=c.list, run=c.run, attached=c.attached, spawn=c.spawn, wait=1)
    assert out["ok"], out
    assert [a[0] for a in c.ran] == ["stop", "rm"] and c.ran[1] == ["rm", SID]
    s = c.spawned[0]
    assert s["model"] == "haiku" and s["resume_session"].startswith(SID)
    assert s["name"] == "[TRIAL] a" and s["repo"] == "/tmp/x"
    row = await actions.pool.fetchrow(
        "SELECT actor, payload FROM audit_log WHERE action='operator_model_session'")
    assert row["actor"] == "operator" and "now: haiku" in str(row["payload"])


async def test_a_session_that_is_not_running_is_told_so(actions: Actions, tmp_path: Path) -> None:
    c = Claude(status="idle", state="done")
    out = await agent_model.change(actions.pool, model="haiku", when="now", session=SID,
                                   settings_file=_settings(tmp_path), list_sessions=c.list,
                                   run=c.run)
    assert not out["ok"] and "not running" in out["detail"] and c.ran == []


async def test_next_is_remembered_by_the_seat_and_touches_nothing_running(
    actions: Actions, tmp_path: Path,
) -> None:
    f = _settings(tmp_path)
    seat = (await ensure_seat(actions, house="osiris", handle="Ada", source="test"))["seat_id"]
    c = Claude()
    out = await agent_model.change(actions.pool, model="haiku", when="next", seat=seat,
                                   settings_file=f, list_sessions=c.list, run=c.run)
    assert out["ok"] and "mail" in out["detail"] and c.ran == []
    from src.orchestrator.seats import seat_facts

    assert (await seat_facts(actions.pool, seat))["intended_model"] == "haiku"
    # a session with no seat has nothing that could remember it
    none = await agent_model.change(actions.pool, model="haiku", when="next", session=SID,
                                    settings_file=f, list_sessions=c.list, run=c.run)
    assert not none["ok"] and "no seat" in none["detail"]


async def test_a_seat_is_continued_through_the_start_path_so_it_is_held_again(
    actions: Actions, tmp_path: Path,
) -> None:
    f = _settings(tmp_path)
    seat = (await ensure_seat(actions, house="osiris", handle="Ada", source="test"))["seat_id"]
    await actions.create_or_find_object("Agent", "agent:ccccdddd", "test")
    from src.orchestrator.seats import bind_holder

    await bind_holder(actions, seat_id=seat, agent_id="agent:ccccdddd")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, seat_id, last_seen) "
        "VALUES ($1,$2,'osiris','/tmp/x',$3, now())",
        f"/home/x/.claude/jobs/{SID}", "agent:ccccdddd", seat)
    c, calls = Claude(), []

    async def resume(acts: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "mode": "resumed"}

    out = await agent_model.change(
        actions.pool, model="haiku", when="now", session=SID, settings_file=f,
        list_sessions=c.list, run=c.run, attached=c.attached, resume=resume, wait=1)
    assert out["ok"] and "same seat" in out["detail"], out
    assert calls[0]["model"] == "haiku" and calls[0]["operator_authorized"] is True
    assert calls[0]["target"] == "Ada" and calls[0]["caller"] == "operator"


async def test_only_this_console_may_change_a_model(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    seen: list[str] = []

    async def fake(pool: Any, **kw: Any) -> dict[str, Any]:
        seen.append(kw["model"])
        return {"ok": True, "detail": "done"}

    monkeypatch.setattr(agent_model, "change", fake)
    body = json.dumps({"model": "haiku", "when": "next", "seat": "seat:x"})
    typed = {"content-type": "application/json"}

    async def call(method: str, path: str, host: str = "127.0.0.1", **h: str) -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.request(method, path, content=body if method == "POST" else None,
                                   headers={**(typed if method == "POST" else {}), **h})

    assert (await call("POST", "/agents/model")).json() == {"ok": True, "detail": "done"}
    assert (await call("POST", "/agents/model", host="10.0.0.9")).status_code == 403
    assert (await call("POST", "/agents/model", origin="https://evil.example")).status_code == 403
    assert (await call("GET", "/agents/models")).status_code == 200
    assert (await call("GET", "/agents/models", host="10.0.0.9")).status_code == 403
    assert seen == ["haiku"]
