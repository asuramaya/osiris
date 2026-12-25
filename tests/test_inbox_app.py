"""THE INBOX's wiring: its one remaining route (the redirect to /ui) and that the module
still imports on its own. The stream, the action route, the page blocks and their tests were
removed (nothing called them).

A circular import lived here since the inbox cutover: src.api.inbox.app imported
get_pool straight from src.api.app, while src.api.app (at module scope, via
`app = create_app()`) lazily imports src.api.inbox.app's own router. Importing
src.api.inbox.app FIRST, in a process where src.api.app has never been imported,
re-entered src.api.app's module execution, reached create_app(), and tried to import
src.api.inbox.app back while it was still mid-import (only partially initialized,
`router` not yet defined) -- raising an ImportError. The in-process import above (line
13, historically) never caught it, because by the time this test file's collection ran,
some OTHER test module had already imported src.api.app first, leaving it fully
initialized in sys.modules. Fixed by moving get_pool into its own dependency-free module
(src.api.deps) that both sides import instead of each other; test_inbox_app_imports_
standalone_in_a_fresh_process below is what would have caught the regression, since it
runs in a subprocess with neither module preloaded, mirroring the collect-this-file-
alone repro (`pytest tests/test_inbox_app.py` on its own)."""
from __future__ import annotations

import subprocess
import sys
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from fastapi import FastAPI
from src.actions.core import Actions
from src.api.inbox.app import router


def test_inbox_app_imports_standalone_in_a_fresh_process() -> None:
    """`import src.api.inbox.app` with nothing preloaded, in a real subprocess so no
    module already sits in sys.modules from an earlier import in this same test run --
    the exact shape that let the circular import above hide behind import order."""
    result = subprocess.run(
        [sys.executable, "-c", "import src.api.inbox.app"],
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    app.state.pool = actions.pool
    app.include_router(router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_inbox_shell_route_redirects_to_the_console(client: httpx.AsyncClient) -> None:
    """The standalone Inbox shell is dead: :8011's front door is /ui,
    after the consolidation; GET / just redirects there now."""
    r = await client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/ui/"
    named = await client.get("/?open=agent%3Aabc&v=chat", follow_redirects=False)
    assert named.headers["location"] == "/ui/?open=agent%3Aabc&v=chat"


async def test_the_old_inbox_routes_are_gone(client: httpx.AsyncClient) -> None:
    """The stream and the action route nobody called were removed: they answer 404/405 now."""
    assert (await client.get("/stream")).status_code == 404
    assert (await client.post("/inbox/abc/ack", content="{}")).status_code in (404, 405)
