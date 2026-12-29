"""A message that was sent is not done twice.

The page (outbox.js) gives every message it sends an id of its own made in the page (the header
`X-Client-Id`). When the console restarts, the answer to a message can be lost though the message
arrived; the page then sends it again with the same id. A message whose id is known (kept ten
minutes, the answer with it) is not done again: the first answer is given again, and
`X-Replayed: 1` says so. An id that is being worked on waits for its first answer. A first answer
that was a failure of the server (500 and up) is not kept, so a message that did not get through
can be sent again.

What is kept lives in memory and is gone when the console restarts. A message that was taken and
delivered just before the console died is found again in what the store holds: the page says
since when it has been trying (`X-Client-Since`, ms), and for the messages that are written to the
store (a talk, a conversation, a mail, an answer) the same words from the person since then mean
it arrived: it is answered as sent, not done again. (What is typed into a running session is
looked for by the page itself, in the conversation.)"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import MutableMapping
from typing import Any

_ID = re.compile(rb"^[A-Za-z0-9_-]{8,80}$")
# the writes whose words stand in the store afterwards (fleet_messages, written by the person)
_STORED = re.compile(
    r"^/(talks/[^/]+/write|conversations|conversations/[^/]+/write|messages/send|home/answer|work/act)$"
)
KEPT_SECS = 600.0
MOST = 2000


class SentOnce:
    """ASGI middleware, inside the one that packs, so what is kept is the words themselves."""

    def __init__(self, app: Any, pool_of: Any = None) -> None:
        self.app = app
        self.pool_of = pool_of or (lambda scope: getattr(scope["app"].state, "pool", None))
        self.known: dict[tuple[str, str], tuple[float, int, list[tuple[bytes, bytes]], bytes]] = {}
        self.busy: dict[tuple[str, str], asyncio.Event] = {}

    def _forget(self) -> None:
        now = time.monotonic()
        for k in [k for k, v in self.known.items() if now - v[0] > KEPT_SECS]:
            del self.known[k]
        while len(self.known) > MOST:
            del self.known[next(iter(self.known))]

    async def _look(
        self, scope: MutableMapping[str, Any], receive: Any, since_ms: int
    ) -> tuple[Any, bool]:
        """Read the request, look in the store for the same words from the person since
        `since_ms`, and give the request back to be read again."""
        chunks: list[bytes] = []
        while True:
            m = await receive()
            if m["type"] != "http.request":
                return receive, False
            chunks.append(m.get("body", b""))
            if not m.get("more_body"):
                break
        whole = b"".join(chunks)
        gave = False

        async def again() -> MutableMapping[str, Any]:
            nonlocal gave
            if not gave:
                gave = True
                return {"type": "http.request", "body": whole, "more_body": False}
            return dict(await receive())

        pool = self.pool_of(scope)
        try:
            said = json.loads(whole or b"{}")
            text = str(said.get("text") or "").strip()
            if scope["path"] == "/work/act" and said.get("act") != "answer":
                text = ""  # only an answer is words of the person
        except (ValueError, AttributeError):
            text = ""
        if pool is None or not text:
            return again, False
        found = await pool.fetchval(
            "SELECT 1 FROM fleet_messages WHERE from_agent = 'operator' AND body = $1 "
            "AND created_at >= to_timestamp($2::double precision / 1000.0) LIMIT 1",
            text,
            float(since_ms),
        )
        return again, bool(found)

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        cid = dict(scope["headers"]).get(b"x-client-id") if scope["type"] == "http" else None
        if scope["type"] != "http" or scope["method"] != "POST" or not cid or not _ID.match(cid):
            await self.app(scope, receive, send)
            return
        key = (cid.decode(), scope["path"])
        while True:
            self._forget()
            if key in self.known:
                _, status, headers, body = self.known[key]
                await send(
                    {
                        "type": "http.response.start",
                        "status": status,
                        "headers": [*headers, (b"x-replayed", b"1")],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
            if key in self.busy:
                await self.busy[key].wait()  # the first one answers, and that is read again
                continue
            break
        since = dict(scope["headers"]).get(b"x-client-since")
        if since and since.isdigit() and _STORED.match(scope["path"]):
            receive, said = await self._look(scope, receive, int(since))
            if said:  # the words are in the store since then: it arrived before the console died
                body = json.dumps(
                    {"ok": True, "detail": "It had arrived before.", "arrived_before": True}
                ).encode()
                headers = [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ]
                self.known[key] = (time.monotonic(), 200, headers, body)
                await send(
                    {
                        "type": "http.response.start",
                        "status": 200,
                        "headers": [*headers, (b"x-replayed", b"1")],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        self.busy[key] = done = asyncio.Event()
        start: MutableMapping[str, Any] | None = None
        parts: list[bytes] = []
        try:

            async def watch(message: MutableMapping[str, Any]) -> None:
                nonlocal start
                if message["type"] == "http.response.start":
                    start = message
                elif message["type"] == "http.response.body":
                    parts.append(message.get("body", b""))
                    if not message.get("more_body") and start is not None and start["status"] < 500:
                        headers = [(k, v) for k, v in start["headers"] if k != b"content-length"]
                        body = b"".join(parts)
                        headers.append((b"content-length", str(len(body)).encode()))
                        self.known[key] = (time.monotonic(), start["status"], headers, body)
                await send(message)

            await self.app(scope, receive, watch)
        finally:
            del self.busy[key]
            done.set()
