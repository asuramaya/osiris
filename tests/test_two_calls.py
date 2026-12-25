"""The small profile's two calls: orient mounts by itself, settle takes on what was gone on from."""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from src import mcp_profile
from src import mcp_server as srv
from src.actions.core import Actions
from src.ingest.harness import crush_sqlite

Say = Callable[..., Awaitable[dict[str, Any]]]


@pytest.fixture
def say(actions: Actions, monkeypatch: pytest.MonkeyPatch) -> Say:
    """A call as a program makes it, through the server's own front door."""
    monkeypatch.setattr(srv, "_pool", actions.pool)
    monkeypatch.setattr(srv, "_agents", {})
    monkeypatch.setattr(srv.mcp, "profile", "core", raising=False)
    lives: dict[str, Any] = {}

    async def call(who: str, tool: str, client: str = "some-agent", **args: Any) -> dict[str, Any]:
        live = lives.setdefault(who, SimpleNamespace(
            client_params=SimpleNamespace(clientInfo=SimpleNamespace(name=client))))
        request = SimpleNamespace(headers={"mcp-session-id": who})
        ctx = SimpleNamespace(session=live, client_id=None, request_id="1",
                              request_context=SimpleNamespace(request=request, session=live))
        monkeypatch.setattr(srv.mcp, "get_context", lambda: ctx)
        got = await srv.mcp.call_tool(tool, args)
        block = got[0][0] if isinstance(got, tuple) else got[0]
        return dict(json.loads(block.text))

    return call


async def test_two_calls_carry_a_fact_to_the_next_session(say: Say, tmp_path: Path) -> None:
    folder = tmp_path / "widget"
    folder.mkdir()
    first = await say("one", "orient", cwd=str(folder))
    assert first["project"] == "widget" and first["you"].startswith("agent:temp-some-agent-")
    left = await say("one", "settle", decisions=[
        {"kind": "handoff", "summary": "The count is done", "rationale": "Amounts are in cents."}])
    ref = left["accepted"]["decisions"][0]["id"][:8]
    assert "taken_on" not in left

    second = await say("two", "orient", cwd=str(folder))
    assert second["you"] != first["you"]
    assert [(h["id"], h["reason"]) for h in second["handoff"]] == [(ref, "Amounts are in cents.")]
    assert "took_on" in second["to_take_it_on"]
    # it waits until the work is written back: a session that dies half way leaves it standing
    assert (await say("three", "orient", cwd=str(folder)))["handoff"][0]["id"] == ref
    done = await say("two", "settle", took_on=[ref, "0badc0de"], decisions=[
        {"kind": "choice", "summary": "The total is printed in euros"}])
    assert done["taken_on"] == [ref] and done["accepted"]["decisions"][0]["id"]
    assert [x["id"] for x in done["not_taken_on"]] == ["0badc0de"]
    after = await say("four", "orient", cwd=str(folder))
    assert ref not in [h["id"] for h in after.get("handoff") or []]


async def test_orient_mounts_once_and_says_what_is_missing_without_a_folder(
    say: Say, tmp_path: Path,
) -> None:
    refused = await say("one", "orient")
    assert "cwd" in refused["error"] and "orient" in refused["error"]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    me = await say("one", "orient", cwd=str(tmp_path / "a"))
    # already mounted: another folder changes nothing
    again = await say("one", "orient", cwd=str(tmp_path / "b"))
    assert (again["you"], again["project"]) == (me["you"], "a")
    assert (await say("one", "orient"))["you"] == me["you"]


async def test_a_session_the_hook_names_is_known_again_after_a_restart(
    say: Say, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "widget").mkdir()
    anchor = tmp_path / "jobs" / "abcdef12"
    anchor.mkdir(parents=True)
    args = {"cwd": str(tmp_path / "widget"), "session_anchor": str(anchor)}
    me = await say("one", "orient", **args)
    assert not me["you"].startswith("agent:temp-")
    monkeypatch.setattr(srv, "_agents", {})
    assert (await say("two", "orient", **args))["you"] == me["you"]


async def test_a_program_known_by_its_own_record_is_looked_up_by_the_call_it_made(
    say: Say, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Crush names no session; its record shows which one is waiting for an answer to this call."""
    asked: list[str] = []

    def look(cwd: str | None, *, tool: str = "mount", now: float | None = None) -> Any:
        asked.append(tool)
        return crush_sqlite.CallingSession(None, 0)

    monkeypatch.setattr(crush_sqlite, "calling_session", look)
    (tmp_path / "widget").mkdir()
    await say("one", "orient", cwd=str(tmp_path / "widget"))
    await say("two", "mount", cwd=str(tmp_path / "widget"))
    assert asked == ["orient", "mount"]


async def test_only_the_two_are_loaded_from_the_start(say: Say) -> None:
    first = {t.name for t in await srv.mcp.list_tools() if t.meta == {"anthropic/alwaysLoad": True}}
    assert first == set(mcp_profile.FIRST) == {"orient", "settle"}


async def test_a_short_list_is_whole_and_an_id_is_taken_where_ref_is_meant(
    say: Say, tmp_path: Path,
) -> None:
    """Real sessions spent two turns on this: a cut summary, then recall(id=...) refused."""
    (tmp_path / "widget").mkdir()
    await say("one", "orient", cwd=str(tmp_path / "widget"))
    long = "Amounts are in cents, " + "so 1250 means 12.50, " * 10 + "always"
    made = await say("one", "record_decision", summary=long)
    seen = (await say("two", "orient", cwd=str(tmp_path / "widget")))["recent_decisions"]
    assert [d["summary"] for d in seen] == [long]
    assert (await say("two", "recall", id=made["id"][:8]))["summary"] == long
    many = {"recent_decisions": [{"id": str(n), "summary": long} for n in range(4)]}
    shaped = mcp_profile.shape_result("orient", many)
    assert all(len(d["summary"]) < 200 for d in shaped["recent_decisions"])
