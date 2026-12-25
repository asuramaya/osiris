"""The memory server's plain HTTP routes answer programs on this computer, never a web page.

The protocol's own route (/mcp) is checked by its library. The routes beside it, which the
hooks use (/automount, /spawn, /stop and the rest), had no check: a page open in the browser
could post to them, and a name made to point at this machine could read what came back. Here
they get the console's rule. A hook or a plugin sends no Origin and calls this machine by its
own name, so it notices nothing. Every route but the protocol's is covered, a new one too."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from src.api.read_guard import Receive, Scope, Send, from_this_machine

_CHECKED_BY_THE_LIBRARY = ("/mcp", "/sse", "/messages")
_REFUSED = b'{"error": "this only answers programs on the machine it runs on, not a web page"}'


class SideDoors:
    """Plain ASGI, so streams pass through untouched."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path") or "")
        if scope["type"] == "http" and not any(
                path == p or path.startswith(p + "/") for p in _CHECKED_BY_THE_LIBRARY):
            said = {k: v.decode("latin-1") for k, v in scope.get("headers") or []}
            # who is connecting is left to the address the server listens on, as before
            if not from_this_machine(
                    "127.0.0.1", said.get(b"host"), said.get(b"origin"),
                    said.get(b"sec-fetch-site"), None, None, page_load_ok=False):
                await send({"type": "http.response.start", "status": 403, "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(_REFUSED)).encode())]})
                await send({"type": "http.response.body", "body": _REFUSED})
                return
        await self.app(scope, receive, send)
