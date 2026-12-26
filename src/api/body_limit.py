"""One limit on how much a route that changes something will read, in one place.

A write route used to take whatever body it was sent, however large: one large settings value or
one huge list would be read whole into memory. Now every POST, PUT, PATCH and DELETE is refused with
413 and a sentence once its body passes the limit (1 MB), by the declared length at once and by
counting what actually arrives for a body that does not declare one. A few routes that really carry
large lists take more, named below with why. Reads are not limited here (they carry no body).
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

MB = 1024 * 1024
DEFAULT_LIMIT = 1 * MB
# route prefix -> bytes. Only where the body is genuinely a long list or a whole document.
LARGER: dict[str, int] = {
    "/objects/batch": 8 * MB,               # a list of object ids the map asks about at once
    "/objects/resolve-canonicals": 8 * MB,  # a long list of names to look up
    "/graph/stream/objects": 8 * MB,        # the ids of every object the map has in view
    "/cases/": 16 * MB,                     # case intake: a whole document or a pasted export
}
# routes of one session, by how their path ends: what a person sends from the message box or saves
# in the editor. Each route checks its own, exact measures; this only lets the body reach it.
SESSION_LARGER: dict[str, int] = {
    "/picture": 128 * MB,                   # ten pictures or documents of 8 MB, in base64
    "/files/save": 5 * MB,                  # one text file of up to 4 MB
}
WRITING = frozenset({"POST", "PUT", "PATCH", "DELETE"})

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


def limit_for(path: str) -> int:
    for prefix, size in LARGER.items():
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
            return size
    if path.startswith("/sessions/"):
        for end, size in SESSION_LARGER.items():
            if path.endswith(end):
                return size
    return DEFAULT_LIMIT


def words(limit: int) -> str:
    return (f"That is too big to send here: this takes up to {limit // MB} MB. "
            "Send less, or send it in parts.")


class BodyLimit:
    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in WRITING:
            await self.app(scope, receive, send)
            return
        limit = limit_for(scope.get("path", ""))
        declared = None
        for key, value in scope.get("headers") or []:
            if key == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
        if declared is not None and declared > limit:
            await self._refuse(send, limit)
            return
        seen = 0
        started = False
        refused = False

        async def counted() -> MutableMapping[str, Any]:
            # FastAPI turns any error raised while it reads a body into its own 400, so the 413
            # is sent from here and the route is told the client went away
            nonlocal seen, refused
            message = await receive()
            if message["type"] == "http.request" and not refused:
                seen += len(message.get("body") or b"")
                if seen > limit:
                    refused = True
                    if not started:
                        await self._refuse(send, limit)
                    return {"type": "http.disconnect"}
            return message

        async def watched(message: MutableMapping[str, Any]) -> None:
            nonlocal started
            if refused:
                return                     # the 413 is the answer; nothing after it is sent
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except Exception:  # noqa: BLE001 - a route that was told the client left may complain
            if not refused:
                raise

    @staticmethod
    async def _refuse(send: Send, limit: int) -> None:
        body = json.dumps({"ok": False, "detail": words(limit), "error": words(limit)}).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [
            (b"content-type", b"application/json"), (b"cache-control", b"no-store"),
            (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
