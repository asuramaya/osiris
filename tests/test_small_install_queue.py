"""No queue ASKED FOR (an empty address) is not the same as a queue that is NOT ANSWERING.

An empty REDIS_URL means a small install: the console starts, the three things that need the
worker say so in a sentence, the pre-compaction hook route answers 200 and enqueued false.
A real address that does not answer fails as it always did: the console does not start (so a
box whose Redis comes up a moment late is restarted until it does), and the hook route answers
its error and leaves its record."""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app
from src.work_queue import NO_WORKER, optional_queue_pool, queue_wanted

DEAD = "redis://127.0.0.1:1/0"


@pytest.mark.parametrize("value", ["", "  ", "off", "None"])
def test_an_empty_or_off_address_means_no_queue(value: str) -> None:
    assert not queue_wanted(value)
    assert queue_wanted(DEAD)


async def test_off_gives_none_and_a_real_address_keeps_the_old_failure(
        monkeypatch: pytest.MonkeyPatch) -> None:
    assert await optional_queue_pool("") is None

    async def refuse(url: str) -> Any:
        raise ConnectionError("Error 111 connecting")

    monkeypatch.setattr("src.work_queue.queue_pool", refuse)
    with pytest.raises(ConnectionError):
        await optional_queue_pool(DEAD)


async def test_the_console_starts_with_an_empty_address_and_says_what_needs_the_worker(
        pg_dsn: str, actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "DATABASE_URL", pg_dsn)
    monkeypatch.setitem(os.environ, "REDIS_URL", "")
    app = create_app()
    async with app.router.lifespan_context(app):
        assert app.state.arq is None and app.state.redis is None
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8011",
                                     headers={"origin": "http://127.0.0.1:8011"}) as c:
            assert (await c.get("/health")).status_code == 200
            case = await actions.pool.fetchval(
                "INSERT INTO cases (name, owner) VALUES ('c','t') RETURNING id")
            for method, path in (("POST", f"/cases/{case}/expand"),
                                 ("GET", f"/cases/{case}/stats")):
                r = await c.request(method, path)
                assert r.status_code == 503 and NO_WORKER in r.text, path


async def test_the_console_does_not_start_when_a_real_address_does_not_answer(
        pg_dsn: str, actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(os.environ, "DATABASE_URL", pg_dsn)
    monkeypatch.setitem(os.environ, "REDIS_URL", DEAD)
    app = create_app()
    with pytest.raises(Exception):  # noqa: B017, PT011 - whatever the queue library raises
        async with app.router.lifespan_context(app):
            pass


class _Request:
    async def json(self) -> dict[str, Any]:
        return {"transcript_path": "/tmp/x.jsonl", "session_id": "s1"}


async def test_the_hook_route_is_quiet_when_off_and_keeps_its_error_when_down(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import mcp_server as srv

    saved = srv._pool
    srv._pool = actions.pool
    try:
        monkeypatch.setitem(os.environ, "REDIS_URL", "")
        srv._arq = None
        n0 = await actions.pool.fetchval(
            "SELECT count(*) FROM assertions WHERE value::text LIKE '%sweep route (precompact)%'")
        ok = await srv.sweep_route(_Request())
        assert n0 == await actions.pool.fetchval(
            "SELECT count(*) FROM assertions WHERE value::text LIKE '%sweep route (precompact)%'")
        assert ok.status_code == 200 and b'"enqueued":false' in ok.body.replace(b" ", b"")
        monkeypatch.setitem(os.environ, "REDIS_URL", DEAD)
        srv._arq = None
        down = await srv.sweep_route(_Request())
        assert down.status_code == 500
        assert await actions.pool.fetchval(
            "SELECT count(*) FROM assertions WHERE value::text LIKE '%sweep route (precompact)%'"
        ) >= 1  # the failure record a hook route has always left
    finally:
        srv._pool = saved
        srv._arq = None
