"""A program the server cannot recognise again gets a name for one connection, in the small
profile only, and may do only what that profile's rule allows."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.orchestrator.recall import recall


@pytest.fixture
def folder(actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(srv, "_pool", actions.pool)
    monkeypatch.setattr(srv, "_agents", {})
    monkeypatch.setattr(srv.mcp, "profile", "core", raising=False)
    (tmp_path / "widget").mkdir()
    return str(tmp_path / "widget")


async def _call(monkeypatch: pytest.MonkeyPatch, tool: str, session: str = "s-1",
                client: str = "some-agent", **args: Any) -> dict[str, Any]:
    """Through the server's own front door, where the line is drawn."""
    live = SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name=client)))
    request = SimpleNamespace(headers={"mcp-session-id": session})
    ctx = SimpleNamespace(session=live, client_id=None, request_id="1",
                          request_context=SimpleNamespace(request=request, session=live))
    monkeypatch.setattr(srv.mcp, "get_context", lambda: ctx)
    fn = getattr(srv, tool)
    await srv._refuse_beyond_temporary(ctx, tool, args)  # type: ignore[arg-type]
    return dict(await fn(ctx=ctx, **args))


async def test_it_works_and_every_entry_shows_it_is_temporary(
    actions: Actions, folder: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    me = await _call(monkeypatch, "mount", cwd=folder)
    assert me["temporary"] is True and me["project"] == "widget"
    assert me["agent"].startswith("agent:temp-some-agent-") and "s-1" not in me["agent"]
    assert (await _call(monkeypatch, "mount", cwd=folder))["agent"] == me["agent"]
    other = await _call(monkeypatch, "mount", session="s-2", cwd=folder)
    assert other["agent"] != me["agent"]

    did = await _call(monkeypatch, "record_decision", summary="Exports use UTC names")
    tid = await _call(monkeypatch, "open_thread", summary="Write the export", kind="obligation")
    left = await _call(monkeypatch, "settle", decisions=[
        {"summary": "HANDOFF: the export is not written", "is_handoff": True}])
    ref = left["accepted"]["decisions"][0]["id"]
    for made in (did["id"], tid["id"], ref):
        by = (await recall(actions.pool, made))["written_by"]
        assert by == {"agent": me["agent"], "temporary": True, "harness": "some-agent",
                      "model": "unknown", "at": by["at"]}
    await _call(monkeypatch, "thread", action="resolve", ref=tid["id"], because="written")
    assert (await recall(actions.pool, tid["id"]))["status"] == "resolved"
    # the next temporary program carries on from it
    took = await _call(monkeypatch, "ack_handoff", session="s-2", ref=ref)
    assert took["acknowledged"] is True
    # nothing but the closing itself hangs on it: no seat, no place in the roster
    links = await actions.pool.fetch(
        "SELECT l.type FROM links l JOIN objects o ON o.id IN (l.from_id, l.to_id) "
        "WHERE o.canonical=$1", me["agent"])
    assert {r["type"] for r in links} == {"closed_by"}


@pytest.mark.parametrize(("tool", "args"), [
    ("inbox", {}), ("send", {"body": "hi", "to_agent": "Someone"}),
    ("claim_name", {"name": "Someone"}), ("seat", {"action": "list"}),
    ("record_decision", {"summary": "x", "subagent_id": "abcdef12"}),
    ("record_decision", {"summary": "x", "operator_authorized": True}),
    ("settle", {"decisions": [{"summary": "x", "operator_authorized": True}]}),
    ("mount", {"cwd": "/w", "job_dir": "/home/x/.claude/jobs/abcdef12"}),
])
async def test_what_it_may_not_do(
    folder: str, monkeypatch: pytest.MonkeyPatch, tool: str, args: dict[str, Any],
) -> None:
    await _call(monkeypatch, "mount", cwd=folder)
    with pytest.raises(ValueError, match="temporary identity"):
        await _call(monkeypatch, tool, **args)


async def test_mail_needs_a_mount_and_the_full_server_still_refuses(
    folder: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="mount first"):
        await _call(monkeypatch, "inbox")
    monkeypatch.setattr(srv.mcp, "profile", "full")
    assert "mount refused" in (await _call(monkeypatch, "mount", cwd=folder))["error"]


async def test_it_cannot_take_a_seat_by_standing_in_its_folder(
    folder: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def claim(*_: Any, **__: Any) -> str:
        raise AssertionError("a temporary identity was offered a seat")
    monkeypatch.setattr(srv.handshake, "office_claim", claim)
    assert (await _call(monkeypatch, "mount", cwd=folder))["temporary"] is True


async def test_the_line_is_drawn_on_every_real_call(
    folder: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _call(monkeypatch, "mount", cwd=folder)
    with pytest.raises(ValueError, match="temporary identity"):
        await srv.mcp.call_tool("record_decision", {"summary": "x", "subagent_id": "ab"})
