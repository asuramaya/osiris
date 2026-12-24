"""One guard for everything the console serves: only this machine, and only the console's own
pages, may read it, and only they may change anything (every POST, PUT, PATCH and DELETE, whether
or not the route checks for itself: a name that points at this machine, a page of another site
and another computer are all refused before any route runs).

The console listens on this computer's own address, but a web page open in the same browser could
still ask it for things (another site, or a rebinding trick that points a name at this machine).
Those requests give themselves away: a Host that is not this machine, an Origin that is not the
console, or a browser saying the request comes from another site. The guard refuses them with a
plain 403 before any route runs, so a new route is guarded by default.

What stays open, and why, is the list below. Everything else is guarded. A link opened from outside
(typed address, bookmark, a link in a mail) is a page load, which the browser marks as a
navigation: it is let through, since a page that was merely opened cannot read the answer."""
from __future__ import annotations

import os
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import urlsplit

WRITING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
# Tests talk to the app through an in-process client with made-up one-word host names; they set
# this variable (tests/conftest.py) to say so. A real run never does.
_LAX = "OSIRIS_TEST_ANY_HOST"
_CLIENTS = LOOPBACK | {"testclient"}

# route -> why it needs no guard. A prefix ends in "/".
OPEN_ROUTES: dict[str, str] = {
    "/": "the console's front page: it carries no data, and must open from a bookmark or a link",
    "/ui/": "the console's own pages and scripts: no data in them",
    "/static/": "fixed style and script files: no data in them",
    "/docs": "the interface documentation: no data",
    "/docs/oauth2-redirect": "part of the interface documentation: no data",
    "/redoc": "the interface documentation: no data",
    "/openapi.json": "the interface documentation: no data",
    "/health": "is the server up: a yes or no, used by scripts",
    "/health/worker": "is the background worker up: an age, used by scripts",
    "/pulse": "the header's counts of who is running and what is owed: numbers, no text",
    "/watermark": "the last event number the console has seen: one number",
    "/readiness": "the first-run checklist: done or not done for each step",
    "/deploy-status": "which build is running and whether a newer one exists",
    "/schema": "the list of kinds of things and links Osiris knows: a fixed catalogue",
    "/console": "which page and object the console is on: ids only",
    "/console/stream": "the same, as a stream",
}


def is_open(path: str) -> bool:
    if path in OPEN_ROUTES:
        return True
    return any(path.startswith(p) for p in OPEN_ROUTES if p.endswith("/") and p != "/")


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    for key, value in headers:
        if key == name:
            return value.decode("latin-1")
    return None


def from_this_machine(client: str, host: str | None, origin: str | None,
                      site: str | None, mode: str | None, dest: str | None,
                      *, page_load_ok: bool = True) -> bool:
    """May this request read private pages? Pure, so every route and the tests share it.
    `page_load_ok` is False for anything that changes state: a page another site sent the
    browser to must never be able to do that."""
    name = (host or "").rsplit(":", 1)[0].strip("[]") if host and not host.startswith("[") else (
        (host or "").split("]")[0].strip("[]"))
    one_word = "." not in name and ":" not in name and name != ""
    if client not in _CLIENTS or (name not in LOOPBACK and not (
            os.environ.get(_LAX) and one_word)):
        return False
    if origin is not None and urlsplit(origin).netloc != host:
        return False
    if site in (None, "same-origin", "none"):
        return True
    # another site: only a plain page load, which cannot read what comes back
    return page_load_ok and mode == "navigate" and dest == "document"


Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


class ReadGuard:
    """ASGI middleware: refuses reading requests that do not come from this machine's console.
    Plain ASGI, not Starlette's BaseHTTPMiddleware, so streams are passed through untouched."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        method = scope.get("method")
        reads = method in ("GET", "HEAD") and not is_open(scope.get("path", ""))
        writes = method in WRITING          # no write route is ever open
        if scope["type"] == "http" and (reads or writes):
            headers = scope.get("headers") or []
            client = (scope.get("client") or ("", 0))[0]
            if not from_this_machine(
                    client, _header(headers, b"host"), _header(headers, b"origin"),
                    _header(headers, b"sec-fetch-site"), _header(headers, b"sec-fetch-mode"),
                    _header(headers, b"sec-fetch-dest"), page_load_ok=not writes):
                body = (b'{"ok":false,"error":"This only answers on the machine it runs on, '
                        b'from the console.","detail":"This only answers on the machine it runs '
                        b'on, from the console."}')
                await send({"type": "http.response.start", "status": 403, "headers": [
                    (b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                    (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)
