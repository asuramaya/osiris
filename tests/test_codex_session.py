"""Codex names its session and model on every call. The `_meta` is as Codex 0.135.0 sent it."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.ingest.harness import codex_call
from src.orchestrator.recall import recall

A = "01a2abc0-b4f9-7e12-b3bc-977f5fa56d17"
B = "01a2abc0-96d8-7cd0-a42b-ce1c6fe27f60"  # begun in the same minute


def _meta(thread: str, model: str | None = "gpt-one") -> dict[str, Any]:
    turn = {"session_id": A, "thread_id": thread, "turn_id": "t", "model": model}
    return {"threadId": thread, "x-codex-turn-metadata": turn}


def test_two_sessions_begun_in_the_same_minute_stay_two() -> None:
    a, b = codex_call.read(_meta(A)), codex_call.read(_meta(B))
    assert a and b and a.model == "gpt-one"
    assert a.anchor == f"/codex/{A}/jobs/977f5fa5" and b.anchor.endswith("/jobs/ce1c6fe2")


@pytest.mark.parametrize("meta", [
    None, {}, {"threadId": A}, {"x-codex-turn-metadata": "x", "threadId": A}, _meta("../../etc")])
def test_nothing_else_is_taken_for_codex(meta: dict[str, Any] | None) -> None:
    assert codex_call.read(meta) is None


async def test_each_entry_carries_the_session_and_model_of_its_own_call(
    actions: Actions, tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Also with two sessions on one connection, after a restart, and when the model changes."""
    monkeypatch.setattr(srv, "_pool", actions.pool)
    monkeypatch.setattr(srv, "_agents", {})
    (tmp_path / "widget").mkdir()
    cwd = str(tmp_path / "widget")

    async def call(tool: str, thread: str, model: str | None = "gpt-one", **args: Any) -> Any:
        live = SimpleNamespace(client_params=SimpleNamespace(
            clientInfo=SimpleNamespace(name=codex_call.CLIENT)))
        ctx = SimpleNamespace(session=live, client_id=None, request_id="1",
                              request_context=SimpleNamespace(
                                  request=SimpleNamespace(headers={"mcp-session-id": "one"}),
                                  session=live,
                                  meta=SimpleNamespace(model_extra=_meta(thread, model))))
        return await getattr(srv, tool)(ctx=ctx, **args)

    async def signed(thread: str, model: str | None, text: str) -> dict[str, Any]:
        made = await call("record_decision", thread, model, summary=text)
        by = (await recall(actions.pool, made["id"]))["written_by"]
        return {k: by[k] for k in ("agent", "harness", "model")}

    a = (await call("mount", A, cwd=cwd))["agent"]
    b = (await call("mount", B, cwd=cwd))["agent"]
    assert (a, b) == ("agent:977f5fa5", "agent:ce1c6fe2")
    assert await signed(A, "gpt-one", "The first") == {
        "agent": a, "harness": "codex", "model": "gpt-one"}
    assert await signed(B, "gpt-two", "The second") == {
        "agent": b, "harness": "codex", "model": "gpt-two"}
    # a lasting agent without a seat that names itself: kept, and the answer says whose it is
    kept = await call("open_thread", A, summary="Write it", kind="obligation", owner=a)
    assert "belongs to the project" in kept["owner_note"]
    assert not (await recall(actions.pool, kept["id"])).get("owner")
    srv._agents.clear()  # what a server restart forgets
    assert await signed(A, None, "The third") == {
        "agent": a, "harness": "codex", "model": "unknown"}
