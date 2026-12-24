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


def test_the_first_answers_are_asked_for_the_moment_the_server_answers() -> None:
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "src" / "api" / "app.py").read_text()
    prime = src.split("async def _prime(app: FastAPI) -> None:", 1)[1][:900]
    assert "asyncio.sleep(0.1)" in prime and '"/global", "/home"' in prime
    assert "prime = asyncio.create_task(_prime(app))" in src
