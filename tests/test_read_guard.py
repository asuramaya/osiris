"""Every page the console serves by GET is private to this machine's console, except a short named
list. A forged Host, another Origin, or another site gets a plain refusal before any route runs;
a page opened from outside (typed address, bookmark, mailed link) and the event streams keep
working."""
from __future__ import annotations

from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.read_guard import OPEN_ROUTES, from_this_machine, is_open

HERE = "http://127.0.0.1:8011"


@pytest.fixture(autouse=True)
def _strict_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about real host names: the tests' own one-word hosts are switched off."""
    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)


def _app(actions: Actions) -> Any:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    return app


def _get_routes(app: Any) -> list[str]:
    return sorted({r.path for r in app.routes
                   if hasattr(r, "methods") and "GET" in r.methods and "{" not in r.path})


async def _status(app: Any, path: str, host: str = "127.0.0.1", base: str = HERE,
                  **headers: str) -> int:
    async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
        try:
            r = await c.get(path, headers=headers, timeout=5)
        except Exception:  # noqa: BLE001 - a route that errors is not a refusal
            return 500
        return r.status_code


async def test_every_get_route_refuses_a_stranger_unless_it_is_on_the_open_list(
    actions: Actions,
) -> None:
    app = _app(actions)
    routes = _get_routes(app)
    assert len(routes) > 40
    for path in routes:
        if is_open(path):
            continue
        stranger = [
            await _status(app, path, host="10.0.0.9"),
            await _status(app, path, base="http://evil.example:8011"),
            await _status(app, path, origin="https://evil.example"),
            await _status(app, path, **{"sec-fetch-site": "cross-site", "sec-fetch-mode": "cors"}),
            await _status(app, path, **{"sec-fetch-site": "same-site", "sec-fetch-mode": "cors"}),
        ]
        assert stranger == [403] * 5, (path, stranger)


async def test_the_open_list_names_a_reason_and_only_real_routes(actions: Actions) -> None:
    app = _app(actions)
    routes = set(_get_routes(app)) | {r.path for r in app.routes if hasattr(r, "path")}
    for path, why in OPEN_ROUTES.items():
        assert why and len(why) > 10
        assert path in routes or path.rstrip("/") in routes or path in ("/ui/", "/static/"), path


async def test_the_console_itself_still_works_from_this_machine(actions: Actions) -> None:
    app = _app(actions)
    ok = await _status(app, "/objects/counts")
    assert ok != 403
    for path in ("/work", "/home", "/mail", "/objects/counts", "/console"):
        assert await _status(app, path, **{"sec-fetch-site": "same-origin",
                                           "sec-fetch-mode": "cors"}) != 403, path
        assert await _status(app, path, origin=HERE) != 403, path
    assert await _status(app, "/sessions/nope/conversation") == 404


async def test_a_page_opened_from_outside_works_but_cannot_read_private_data(
    actions: Actions,
) -> None:
    app = _app(actions)
    for site in ("none", "cross-site"):
        nav = {"sec-fetch-site": site, "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}
        assert await _status(app, "/", **nav) in (200, 307), site
        assert await _status(app, "/ui/", **nav) != 403, site
    # a script on another site asking for the same data is refused
    script = {"sec-fetch-site": "cross-site", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}
    assert await _status(app, "/work", **script) == 403
    assert await _status(app, "/stream", **script) == 403
    assert await _status(app, "/health", host="10.0.0.9") != 403


@pytest.mark.timeout(120)   # a stream that never ends is a hang; 23 s alone
async def test_a_stream_keeps_working_for_the_console(actions: Actions) -> None:
    app = _app(actions)
    app.state.shutting_down.set()
    # a tab from before livestream.js is told to stop for good, so it frees its connections
    assert await _status(app, "/console/stream") == 204
    assert await _status(app, "/graph/stream/deltas") == 204
    sse = {"sec-fetch-site": "same-origin", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty",
           "accept": "text/event-stream"}
    assert await _status(app, "/sessions/nope/conversation/stream", **sse) == 404
    assert await _status(app, "/graph/stream/deltas?v=2", **sse) != 403


@pytest.mark.parametrize("args,ok", [
    (("127.0.0.1", "127.0.0.1:8011", None, None, None, None), True),
    (("::1", "[::1]:8011", None, "same-origin", None, None), True),
    (("127.0.0.1", "localhost:8011", "http://localhost:8011", "none", None, None), True),
    (("127.0.0.1", "test", None, None, None, None), False),
    (("10.0.0.9", "127.0.0.1:8011", None, None, None, None), False),
    (("127.0.0.1", "evil.example", None, None, None, None), False),
    (("127.0.0.1", "127.0.0.1:8011", "https://evil.example", None, None, None), False),
    (("127.0.0.1", "127.0.0.1:8011", "null", None, None, None), False),
    (("127.0.0.1", "127.0.0.1:8011", None, "cross-site", "cors", "empty"), False),
    (("127.0.0.1", "127.0.0.1:8011", None, "cross-site", "navigate", "document"), True),
])
def test_who_may_read(args: tuple[Any, ...], ok: bool) -> None:
    assert from_this_machine(*args) is ok


def test_a_page_load_from_another_site_may_never_change_anything() -> None:
    assert not from_this_machine("127.0.0.1", "127.0.0.1:8011", None, "cross-site", "navigate",
                                 "document", page_load_ok=False)


def test_the_tests_own_one_word_host_is_only_accepted_when_the_tests_say_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OSIRIS_TEST_ANY_HOST", "1")
    assert from_this_machine("127.0.0.1", "test", None, None, None, None)
    assert not from_this_machine("127.0.0.1", "evil.example", None, None, None, None)
    assert not from_this_machine("127.0.0.1", "10.0.0.9:8011", None, None, None, None)
