"""A cold start reads Home once, not once for each page that needs it: the /home route and the
"needs you" list (which the bar and the details also read) share one reading of the part of Home
that is the same for every reader."""
from __future__ import annotations

import asyncio
from typing import Any

import httpx
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator import home as home_mod


async def test_home_and_the_needs_list_share_one_cold_reading(
    actions: Actions, monkeypatch: Any,
) -> None:
    reads = {"core": 0, "happened": 0}

    async def core(pool: Any, **_k: Any) -> dict[str, Any]:
        reads["core"] += 1
        await asyncio.sleep(0.2)          # slow enough that the second asker arrives while it runs
        return {"sessions": [], "unsure": False, "needs_you": [], "older_requests": 0,
                "owed": None, "now": "2026-12-24T00:00:00+00:00"}

    async def done(pool: Any, since: Any) -> list[Any]:
        reads["happened"] += 1
        return []

    monkeypatch.setattr(home_mod, "read_home_core", core)
    monkeypatch.setattr(home_mod, "happened", done)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
            base_url="http://127.0.0.1:8011", headers={"origin": "http://127.0.0.1:8011"},
            timeout=30) as c:
        first, second, third = await asyncio.gather(c.get("/home"), c.get("/needs"), c.get("/home"))
    assert first.status_code == second.status_code == third.status_code == 200
    assert first.json()["sessions"] == []
    assert reads["core"] == 1, reads          # one reading of the shared part, however many asked
    assert reads["happened"] == 1, reads


async def test_the_list_and_what_waits_never_count_what_happened(
    actions: Actions, monkeypatch: Any,
) -> None:
    """The count took 120 to 560 ms, for every open page every eight seconds, shown by neither."""
    async def core(pool: Any, **_k: Any) -> dict[str, Any]:
        return {"sessions": [{"id": "a"}], "unsure": False, "needs_you": [], "older_requests": 0,
                "owed": None, "now": "2026-12-24T00:00:00+00:00"}

    counted = 0

    async def done(pool: Any, since: Any) -> list[Any]:
        nonlocal counted
        counted += 1
        return []

    monkeypatch.setattr(home_mod, "read_home_core", core)
    monkeypatch.setattr(home_mod, "happened", done)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
            base_url="http://127.0.0.1:8011", timeout=30) as c:
        got = (await c.get("/home?happened=no")).json()
        assert (await c.get("/needs")).status_code == 200
        assert got["sessions"] == [{"id": "a"}] and "happened" not in got and counted == 0
        assert (await c.get("/home")).json()["happened"] == [] and counted == 1
    await app.state.warm.close()


def test_the_first_answers_are_asked_for_the_moment_the_server_answers() -> None:
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src" / "api" / "app.py").read_text()
    prime = src.split("async def _prime(app: FastAPI) -> None:", 1)[1][:900]
    assert "asyncio.sleep(0.1)" in prime and '"/global", "/home?happened=no"' in prime
    assert "prime = asyncio.create_task(_prime(app))" in src
    # then the pages one goes to first, with the very requests the page makes
    pages = src.split("async def _prime(app: FastAPI) -> None:", 1)[1].split("lifespan", 1)[0]
    assert '"limit": 100' in pages and '"limit": 40' in pages and "[:8]" in pages


async def test_a_conversation_takes_its_agent_from_the_kept_home_and_starts_no_program(
    actions: Actions, monkeypatch: Any, tmp_path: Any,
) -> None:
    """Naming the agent once started Claude Code's own list for every opening of a conversation,
    which took seconds on a busy computer while the words were already read."""
    from src.orchestrator import conversation, trigger

    lists = 0
    here = tmp_path / "t.jsonl"
    here.write_text("")

    async def listed() -> list[dict[str, Any]]:
        nonlocal lists
        lists += 1
        return []

    async def core(pool: Any, **_k: Any) -> dict[str, Any]:
        return {"sessions": [{"id": "ab12cd34", "name": "Ada", "state": "idle"}], "unsure": False,
                "needs_you": [], "older_requests": 0, "owed": None,
                "now": "2026-12-24T00:00:00+00:00"}

    async def done(pool: Any, since: Any) -> list[Any]:
        return []

    monkeypatch.setattr(trigger, "_claude_agents_json_strict", listed)
    monkeypatch.setattr(home_mod, "read_home_core", core)
    monkeypatch.setattr(home_mod, "happened", done)
    monkeypatch.setattr(conversation, "find_job", lambda job, *_a: {"name": "old name"})
    monkeypatch.setattr(conversation, "find_transcript", lambda state, *_a: here)
    monkeypatch.setattr(conversation, "read_page", lambda path, **_k: {"items": [], "older": None})
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
            base_url="http://127.0.0.1:8011", headers={"origin": "http://127.0.0.1:8011"},
            timeout=30) as c:
        cold = await c.get("/sessions/ab12cd34/conversation")
        asked = lists
        await c.get("/home")
        warm = [await c.get("/sessions/ab12cd34/conversation") for _ in range(3)]
    assert cold.status_code == 200 and asked == 1      # nothing kept yet: it is asked for once
    assert [w.json()["name"] for w in warm] == ["Ada"] * 3
    assert lists == 1                                  # and never again while Home is kept
