"""thread(action='file'): put an existing thread under a project, without minting one."""
from __future__ import annotations

from typing import Any

from src import mcp_server as srv
from src.actions.core import Actions
from src.orchestrator import capture


class _Ctx:
    class request_context:  # noqa: N801
        request = None
        session = object()


async def _file(pool: Any, **kw: Any) -> dict[str, Any]:
    saved = srv._pool
    srv._pool = pool
    try:
        return await srv.thread(action="file", ctx=_Ctx(), **kw)
    finally:
        srv._pool = saved


async def _mk(actions: Actions) -> tuple[str, str]:
    await capture.open_thread(actions, "an unfiled loose end for the file action",
                              kind="task")
    tid = await capture._find_thread(actions.pool, "an unfiled loose end for the file")
    assert tid is not None
    from datetime import UTC, datetime
    await capture._mint_or_find_repo(
        actions, "repo:fileproj", datetime.now(UTC), source="test",
        evidence_class="self_declared", confidence=0.9)
    return str(tid), "fileproj"


async def test_file_links_the_thread_and_changes_nothing_else(actions: Actions) -> None:
    tid, repo = await _mk(actions)
    out = await _file(actions.pool, ref=tid, repo=repo, because="belongs here")
    assert out["status"] == "filed" and out["repo"] == "repo:fileproj"
    again = await _file(actions.pool, ref=tid, repo=repo)
    assert again["status"] == "already filed"
    n = await actions.pool.fetchval(
        "SELECT count(*) FROM links WHERE from_id=$1::uuid AND type='in_repo' "
        "AND (valid_until IS NULL OR valid_until > now())", tid)
    assert n == 1
    status = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1::uuid "
        "AND a.name='status' LIMIT 1", tid)
    assert status == "open"


async def test_file_refuses_an_unknown_project_and_never_mints_it(actions: Actions) -> None:
    tid, _ = await _mk(actions)
    out = await _file(actions.pool, ref=tid, repo="no-such-project-anywhere")
    assert "error" in out
    assert await capture._resolve_repo(actions.pool, "no-such-project-anywhere") is None


async def test_file_refuses_an_unknown_thread(actions: Actions) -> None:
    _, repo = await _mk(actions)
    out = await _file(actions.pool, ref="zzzzzzzz-not-a-thread", repo=repo)
    assert "error" in out


async def test_words_reach_only_a_promise_of_ones_own_project_an_id_reaches_any(
        actions: Actions) -> None:
    """Two projects promise the same in the same words: closing it by its words in one used to
    close whichever was shorter or first."""
    from src import mcp_server as srv
    from src.orchestrator.agents import AgentIdentity

    class Request:
        request = None

        def __init__(self) -> None:
            self.session = object()

    class Ctx:
        def __init__(self) -> None:
            self.request_context = Request()

    async def status(tid: Any) -> Any:
        return await actions.pool.fetchval(
            "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1 AND "
            "a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1",
            tid)

    words = "Write the test for the export"
    first = await capture.open_thread(actions, words, repo="firstproj", kind="task")
    second = await capture.open_thread(actions, words, repo="secondproj", kind="task")
    only = await capture.open_thread(actions, "Paint the shed green", repo="firstproj", kind="task")
    assert first != second
    ctxs = {name: Ctx() for name in ("firstproj", "secondproj", None)}
    saved, srv._pool = srv._pool, actions.pool
    for name, ctx in ctxs.items():
        srv._agents[srv._conn_key(ctx)] = AgentIdentity(
            agent_id=f"agent:{name}", session=f"s-{name}", project=name, model=None, cwd=None)
    here, nowhere = ctxs["secondproj"], ctxs[None]
    try:
        out = await srv.thread(action="resolve", ref="for the EXPORT", because="done", ctx=here)
        assert out["id"] == str(second)
        assert (await status(first), await status(second)) == ("open", "resolved")
        calls = [dict(action="resolve", because="x"), dict(action="annotate", note="x"),
                 dict(action="correct_summary", corrected_summary="x"),
                 dict(action="reclassify", kind="question"), dict(action="file", repo="secondproj")]
        for call in calls:
            no = await srv.thread(ref="Paint the shed", ctx=here, **call)
            assert str(only)[:8] in no["error"] and "in firstproj" in no["error"], call
        batch = await srv.settle(
            ctx=here, threads_resolve=[{"ref": "Paint the shed", "because": "x"}])
        assert "firstproj" in batch["rejected"][0]["error"] and await status(only) == "open"
        lost = await srv.thread(action="annotate", ref="the export", note="x", ctx=nowhere)
        assert "firstproj" in lost["error"] and "secondproj" in lost["error"]
        one = await srv.thread(action="annotate", ref="Paint the shed", note="soon", ctx=nowhere)
        assert one["id"] == str(only)
        far = await srv.thread(action="resolve", ref=str(only)[:8], because="done", ctx=here)
        assert far["id"] == str(only) and await status(only) == "resolved"
    finally:
        srv._pool = saved
        for ctx in ctxs.values():
            srv._agents.pop(srv._conn_key(ctx), None)
