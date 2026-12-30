"""An answer the page already holds is not sent again.

Every open page asks every eight seconds for the lists beside it, and most of the time they are
what they were. A page that says what it holds (`If-None-Match`, netget.js) gets 304 and no body
when the answer is still that one; otherwise the answer, with a tag to say next time. It is worked
out each time all the same: nothing old is ever taken for new. An answer with a tag of its own, a
stream and whoever does not ask are left as they are. The moment an answer was worked out (its
`now`) is no part of what it says: two answers that differ in nothing else are the same one.

These answers are the person's own. The page holds them in its memory, and `no-store` keeps the
browser from writing them to its disk."""
from __future__ import annotations

import hashlib
import re
from collections.abc import MutableMapping
from typing import Any

_JSON = b"application/json"
_MOMENT = re.compile(rb'"now":"\d{4}-\d\d-\d\dT[0-9:.+Z-]+"')


class Unchanged:
    """ASGI middleware; stands inside the one that packs, so the tag is of the words themselves."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        held = None
        if scope["type"] == "http" and scope["method"] == "GET":
            held = dict(scope["headers"]).get(b"if-none-match")
        if held is None:
            await self.app(scope, receive, send)
            return
        start: MutableMapping[str, Any] | None = None
        parts: list[bytes] = []

        async def watch(message: MutableMapping[str, Any]) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                said = dict(message["headers"])
                if (message["status"] == 200 and b"etag" not in said
                        and said.get(b"content-type", b"").startswith(_JSON)):
                    start = message         # kept until all of it is there
                    return
            elif start is not None and message["type"] == "http.response.body":
                parts.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = b"".join(parts)
                tag = b'"' + hashlib.sha256(_MOMENT.sub(b"", body)).hexdigest()[:20].encode() + b'"'
                headers = [h for h in start["headers"] if h[0] != b"cache-control"]
                headers += [(b"etag", tag), (b"cache-control", b"no-store")]
                if tag == held:
                    headers = [h for h in headers if h[0] not in (b"content-length",
                                                                  b"content-type")]
                    start, body = {**start, "status": 304}, b""
                await send({**start, "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return
            await send(message)

        await self.app(scope, receive, watch)
