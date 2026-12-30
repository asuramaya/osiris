"""A closing taken back: whoever closed a piece of work and with whatever proof, nothing says any more that it is done, the record
keeps what happened, and it can be closed again with the same proof. An agent may do it for its own project only."""
# ruff: noqa: E501
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.ingest.threads import _SOURCE as SOURCE_ID
from src.ingest.threads import resolve_threads
from src.orchestrator import work
from src.orchestrator.agents import AgentIdentity
from src.orchestrator.capture import (
    _thread_resolved_in,
    mint_bears_on,
    open_thread,
    record_decision,
    reopen_thread,
    resolve_thread,
)
from src.orchestrator.thread_closure import thread_closure_status

NOW = datetime.now(UTC)
LIVE = "(valid_until IS NULL OR valid_until > now())"


async def _links(a: Actions, tid: uuid.UUID, live: bool = True) -> list[str]:
    return [r["type"] for r in await a.pool.fetch(
        "SELECT type FROM links WHERE (from_id=$1 OR to_id=$1) AND type IN ('resolved_by','closed_by','answers') "
        + (f"AND {LIVE} " if live else "") + "ORDER BY type", tid)]


async def _says(a: Actions, tid: uuid.UUID) -> dict[str, str]:
    return {r["name"]: r["v"] for r in await a.pool.fetch(
        "SELECT DISTINCT ON (name) name, value #>> '{}' AS v FROM current_assertions WHERE object_id=$1 "
        "AND name IN ('status','resolved_because','resolved_in','resolved_artifact') "
        "ORDER BY name, confidence DESC, observed_at DESC, id DESC", tid)}


async def _commit(a: Actions) -> str:
    oid = await a.create_or_find_object("Commit", "commit:0123456789ab", "git-memory")
    await a.assert_property(oid, "subject", "Mend the roof", "git-memory", NOW, 0.9)
    return "0123456789ab"


@pytest.mark.parametrize("how", ["commit", "decision", "words", "by the decision itself"])
async def test_a_closing_by_an_agent_is_taken_back_whole_and_can_be_made_again(actions: Actions, how: str) -> None:
    tid = await open_thread(actions, "Mend the roof of the shed", repo="shed", kind="obligation", source="agent:ada")
    proof: str | None = None
    if how == "commit":
        proof = await _commit(actions)
    elif how == "decision":
        proof = str(await record_decision(actions, "The roof is mended with slate", repo="shed", source="agent:ada"))

    async def close() -> None:
        if how == "by the decision itself":
            await record_decision(actions, "The roof is done", repo="shed", source="agent:ada", resolves=str(tid))
        else:
            await resolve_thread(actions, str(tid), because="done", artifact=proof, source="agent:ada")
    kind = {"words": "closed_by", "by the decision itself": "answers"}.get(how, "resolved_by")
    await close()
    assert await _links(actions, tid) == [kind]
    back = await work.act(actions.pool, [str(tid)], "reopen", text="It rains in")
    assert back["done"] == [str(tid)] and await _links(actions, tid) == []
    assert await _links(actions, tid, live=False) == [kind]            # ended, not deleted
    said = await _says(actions, tid)
    assert said.pop("status") == "open" and not any(said.values()) and await _thread_resolved_in(actions.pool, tid) is None
    row = (await thread_closure_status(actions.pool, thread_ids=[tid]))[0]
    assert not row["closed_by_topology"] and row["property_status"] == "open"
    again = await work.act(actions.pool, [str(tid)], "reopen")
    assert again["done"] == [] and "open already" in again["failed"][0]["why"]
    await close()
    assert await _links(actions, tid) == [kind] and (await _says(actions, tid))["status"] == "resolved"


async def test_a_decision_that_only_speaks_to_it_stays_linked(actions: Actions) -> None:
    tid = await open_thread(actions, "Paint the door", repo="shed", kind="task", source="agent:ada")
    talk = await record_decision(actions, "Doors are green here", repo="shed", source="agent:ada")
    assert talk is not None and await mint_bears_on(actions, talk, tid, "agent:ada")
    await resolve_thread(actions, str(tid), because="painted", source="agent:ada")
    await reopen_thread(actions, str(tid), because="it is still red", source="agent:ada")
    assert await _links(actions, tid) == ["answers"]
    with pytest.raises(ValueError, match="say why"):
        await reopen_thread(actions, str(tid), because=" ", source="agent:ada")


async def test_an_old_commit_does_not_close_again_what_somebody_opened_again(actions: Actions) -> None:
    tid = await actions.create_or_find_object("Thread", "thread:mined", SOURCE_ID)
    old = NOW - timedelta(days=9)
    for name, value in (("summary", "mend the shingle gutter"), ("status", "open"), ("origin_date", old.isoformat())):
        await actions.assert_property(tid, name, value, SOURCE_ID, old, 0.6)
    oid = await actions.create_or_find_object("Commit", "commit:aaaabbbbcccc", "git-memory")
    for name, value in (("summary", "shingle gutter mended"), ("authored_date", (NOW - timedelta(days=2)).isoformat())):
        await actions.assert_property(oid, name, value, "git-memory", NOW, 0.9)
    assert (await resolve_threads(actions))["resolved"] == 1
    await reopen_thread(actions, str(tid), because="it leaks", source="agent:ada")
    assert (await resolve_threads(actions))["resolved"] == 0
    assert (await _says(actions, tid))["status"] == "open" and await _links(actions, tid) == []


class _Ctx:
    def __init__(self) -> None:
        self.request_context = type("R", (), {"request": None, "session": object()})()


async def test_an_agent_opens_again_only_its_own_projects_work_with_a_reason(actions: Actions) -> None:
    ours = await open_thread(actions, "Sweep the yard", repo="shed", kind="task", source="agent:ada")
    theirs = await open_thread(actions, "Feed the hens", repo="barn", kind="task", source="agent:bo")
    loose = await open_thread(actions, "Find the key", kind="task", source="agent:ada")
    said = await open_thread(actions, "Sell the cart", repo="shed", kind="task", source="agent:ada")
    for t in (ours, theirs, loose):
        await resolve_thread(actions, str(t), because="done", source="agent:bo")
    await work.act(actions.pool, [str(said)], "close")
    ctx, stranger = _Ctx(), _Ctx()
    saved, srv._pool = srv._pool, actions.pool
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(agent_id="agent:ada", session="s-ada", project="shed", model=None, cwd=None)

    async def again(t: Any, who: Any = ctx, because: str | None = "it came back") -> dict[str, Any]:
        return dict(await srv.thread(action="reopen", ref=str(t), because=because, ctx=who))
    try:
        assert "because" in (await again(ours, because=None))["error"]
        assert "barn" in (await again(theirs))["error"] and "no project" in (await again(loose))["error"]
        assert "operator closed" in (await again(said))["error"] and "mount first" in (await again(ours, stranger))["error"]
        assert {(await _says(actions, t))["status"] for t in (ours, theirs, loose, said)} == {"resolved"}
        assert await again(ours) == {"id": str(ours), "status": "open", "because": "it came back"}
        assert (await _says(actions, ours))["status"] == "open" and "open already" in (await again(ours))["error"]
    finally:
        srv._pool = saved
        srv._agents.pop(srv._conn_key(ctx), None)
