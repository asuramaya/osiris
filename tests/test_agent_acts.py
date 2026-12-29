"""Stop, restart and remove from the console: the id is checked against Claude Code's list, only
that id is handed on and never through a shell, a turn in progress is not cut off unless told
to, and every act is kept as the operator's. Claude Code is a stand-in here."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import agent_acts

A, B = "aaaa1111", "bbbb2222"


class Claude:
    """Claude Code as the console sees it: a list that changes when it is told to act."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, *, fail: str | None = None,
                 attached: bool = False) -> None:
        self.rows = rows if rows is not None else []
        self.argv: list[list[str]] = []
        self.fail, self.is_attached = fail, attached

    async def list(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows]

    async def run(self, argv: list[str]) -> tuple[int, str]:
        self.argv.append(argv)
        if self.fail is not None:
            return 1, self.fail
        row = next(r for r in self.rows if r["id"] == argv[1])
        if argv[0] == "stop":
            row["state"], row["status"], row["pid"] = "stopped", None, None
        elif argv[0] == "respawn":
            row["state"], row["status"], row["pid"] = "working", "idle", 99
        elif argv[0] == "rm":
            self.rows.remove(row)
        return 0, ""

    async def attached(self, row: dict[str, Any]) -> bool:
        return self.is_attached


def row(sid: str, state: str = "working", status: str | None = "idle") -> dict[str, Any]:
    return {"id": sid, "sessionId": f"{sid}-0000-4000-8000-000000000000",
            "name": f"[OS] seat {sid[:2]}", "state": state, "status": status,
            "pid": 99 if state not in ("stopped", "done") else None}


def payload(got: Any) -> dict[str, Any]:
    raw = got["payload"]
    return raw if isinstance(raw, dict) else json.loads(raw)


async def last_audit(actions: Actions, act: str) -> Any:
    return await actions.pool.fetchrow(
        "SELECT actor, payload FROM audit_log WHERE action=$1 ORDER BY id DESC LIMIT 1",
        f"operator_{act}_session")


async def test_a_bad_or_unknown_id_is_refused_and_nothing_is_run(actions: Actions) -> None:
    c = Claude([row(A)])
    for bad in ("", "x", f"{A}; rm -rf ~", "$(reboot)", "../../etc", "aaaa 1111"):
        out = await agent_acts.stop(actions.pool, bad, list_sessions=c.list, run=c.run)
        assert out["ok"] is False and "not known here" in out["detail"], bad
    out = await agent_acts.stop(actions.pool, B, list_sessions=c.list, run=c.run)
    assert out["ok"] is False and "does not know this session" in out["detail"]
    assert c.argv == []


async def test_an_unreadable_list_stops_everything(actions: Actions) -> None:
    from src.orchestrator.trigger import HarnessListUnreadable

    async def down() -> list[dict[str, Any]]:
        raise HarnessListUnreadable("no answer")

    c = Claude([row(A)])
    for act in (agent_acts.stop, agent_acts.restart, agent_acts.remove):
        out = await act(actions.pool, A, list_sessions=down, run=c.run)
        assert out["ok"] is False and "could not be read" in out["detail"]
    assert c.argv == []


async def test_stop_stops_it_says_so_and_keeps_the_record(actions: Actions) -> None:
    c = Claude([row(A, "working", "busy")])
    out = await agent_acts.stop(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert out["ok"] is True and "conversation is kept" in out["detail"]
    assert c.argv == [["stop", A]]            # the plain stop: no removal, nothing else
    assert "terminal" not in out["detail"]
    got = await last_audit(actions, "stop")
    assert got["actor"] == "operator" and payload(got)["session"] == A


async def test_stop_names_a_person_who_has_it_open(actions: Actions) -> None:
    c = Claude([row(A)], attached=True)
    out = await agent_acts.stop(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert out["ok"] is True and "open in a terminal" in out["detail"]
    assert "yours to stop" in out["detail"]


async def test_stop_of_one_that_is_not_running_does_nothing(actions: Actions) -> None:
    c = Claude([row(A, "done", None)])
    out = await agent_acts.stop(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert out["ok"] is True and "not running" in out["detail"] and c.argv == []


async def test_stop_that_claude_code_refuses_is_said_in_its_words(actions: Actions) -> None:
    c = Claude([row(A)], fail="no such session")
    out = await agent_acts.stop(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert out["ok"] is False and "no such session" in out["detail"]
    got = await last_audit(actions, "stop")
    assert payload(got)["ok"] is False


async def test_stop_goes_through_the_seats_own_path_when_it_has_one(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    c = Claude([row(A)])
    seen: list[str] = []

    async def seat_of(pool: Any, sid: str) -> str | None:
        return "seat:abcd0001"

    async def stop_seat(pool: Any, seat: str, kill: Any) -> dict[str, Any]:
        seen.append(seat)
        await kill(99, A)
        return {"status": "stopped"}

    monkeypatch.setattr(agent_acts, "_seat_of", seat_of)
    out = await agent_acts.stop(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached,
        stop_seat=stop_seat, wait=0)
    assert out["ok"] is True and seen == ["seat:abcd0001"]
    assert c.argv == [["stop", A]]            # once, through the seat's path, not twice


async def test_restart_does_not_cut_off_a_turn_unless_told_to(actions: Actions) -> None:
    c = Claude([row(A, "working", "busy")])
    out = await agent_acts.restart(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert out["ok"] is False and out["running"] is True and "middle of a turn" in out["detail"]
    assert c.argv == []
    out = await agent_acts.restart(
        actions.pool, A, interrupt=True, list_sessions=c.list, run=c.run,
        attached=c.attached, wait=0)
    assert out["ok"] is True and "cut off" in out["detail"]
    assert c.argv == [["respawn", A]]
    assert (await last_audit(actions, "restart"))["actor"] == "operator"


async def test_restart_of_a_waiting_session_needs_no_permission_and_a_stopped_one_is_refused(
        actions: Actions) -> None:
    c = Claude([row(A, "working", "idle"), row(B, "stopped", None)])
    ok = await agent_acts.restart(
        actions.pool, A, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    no = await agent_acts.restart(
        actions.pool, B, list_sessions=c.list, run=c.run, attached=c.attached, wait=0)
    assert ok["ok"] is True and c.argv == [["respawn", A]]
    assert no["ok"] is False and "Start it again from Home" in no["detail"]


async def test_remove_refuses_a_running_session_and_never_passes_a_flag(
        actions: Actions) -> None:
    c = Claude([row(A, "working", "busy"), row(B, "stopped", None)])
    out = await agent_acts.remove(actions.pool, A, list_sessions=c.list, run=c.run)
    assert out["ok"] is False and "Stop it first" in out["detail"] and c.argv == []
    out = await agent_acts.remove(actions.pool, B, list_sessions=c.list, run=c.run)
    assert out["ok"] is True and "conversation is kept" in out["detail"]
    assert c.argv == [["rm", B]]              # exactly this: no discard or force flag
    assert all(not a.startswith("--") for a in c.argv[0])
    assert (await last_audit(actions, "remove"))["actor"] == "operator"


async def test_remove_relays_a_refusal_about_unpushed_work_in_plain_words(
        actions: Actions) -> None:
    said = "refusing: the worktree has 3 unpushed commits (use --discard-unpushed)"
    c = Claude([row(A, "stopped", None)], fail=said)
    out = await agent_acts.remove(actions.pool, A, list_sessions=c.list, run=c.run)
    assert out["ok"] is False
    assert "never pushed" in out["detail"] and "only be done in a terminal" in out["detail"]
    assert said in out["detail"]
    assert c.argv == [["rm", A]]


async def test_remove_that_leaves_the_session_listed_is_not_called_done(
        actions: Actions) -> None:
    c = Claude([row(A, "stopped", None)])

    async def noop(argv: list[str]) -> tuple[int, str]:
        c.argv.append(argv)
        return 0, ""

    out = await agent_acts.remove(actions.pool, A, list_sessions=c.list, run=noop)
    assert out["ok"] is False and "still in the list" in out["detail"]


async def test_the_routes_take_the_same_guard_as_the_other_posts(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    called: list[str] = []

    async def fake(pool: Any, sid: str, **kw: Any) -> dict[str, Any]:
        called.append(sid)
        return {"ok": True, "detail": "done"}

    for name in ("stop", "restart", "remove"):
        monkeypatch.setattr(agent_acts, name, fake)
    here, json_type = "http://127.0.0.1:8011", {"content-type": "application/json"}

    async def post(path: str, host: str = "127.0.0.1", base: str = here,
                   **headers: str) -> int:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
            r = await c.post(path, content=json.dumps({"session": A}),
                             headers={**json_type, **headers})
        return r.status_code

    for path in ("/agents/stop", "/agents/restart", "/agents/remove"):
        assert await post(path) == 200 and await post(path, origin=here) == 200
        refused = [await post(path, host="10.0.0.9"),
                   await post(path, origin="https://evil.example"),
                   await post(path, base="http://evil.example:8011"),
                   await post(path, origin="null"),
                   await post(path, **{"content-type": "text/plain"})]
        assert all(code in (403, 422) for code in refused), (path, refused)
    assert called == [A] * 6
