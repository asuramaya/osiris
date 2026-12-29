"""Answers the console asks for again and again, kept ready.

Home is read every few seconds by every open tab, and each read repeats the same work: a process
list, a pile of state files, several database reads. A `WarmCache` does that work once for them
all: the first caller waits, then a background loop keeps the answer fresh for as long as anyone
keeps asking (and stops a minute after the last asker). A later read is a lookup. Nothing is
invented: the answer is at most a few seconds old, and anything that changes it (a button on the
page) clears the cache so the next read is a fresh one."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Hashable
from typing import Any

_NONE: Any = object()


class _Entry:
    def __init__(self) -> None:
        self.value: Any = _NONE
        self.at = 0.0
        self.error: BaseException | None = None
        self.last_used = time.monotonic()
        self.cleared = False
        self.ready = asyncio.Event()
        self.task: asyncio.Task[None] | None = None


class WarmCache:
    def __init__(self, *, fresh: float = 4.0, idle: float = 60.0, give_up: float = 120.0) -> None:
        self.fresh, self.idle, self.give_up = fresh, idle, give_up
        self._entries: dict[Hashable, _Entry] = {}
        self.computed = 0
        self._ttl: dict[Hashable, tuple[float, Any]] = {}
        self._flight: dict[Hashable, asyncio.Task[Any]] = {}
        self._gen = 0

    async def cached(self, key: Hashable, compute: Callable[[], Awaitable[Any]],
                     ttl: float = 5.0) -> Any:
        """A read asked for by several readers within a few seconds, done once: an answer younger
        than `ttl` seconds is returned as it is, and readers who ask while one is being read share
        that one reading. Unlike `get` nothing runs in the background: no reader, no work. A change
        (`clear`) forgets it; an error is never kept."""
        hit = self._ttl.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        task = self._flight.get(key)
        if task is None:
            task = self._flight[key] = asyncio.create_task(self._fill(key, compute, self._gen))
        return await asyncio.shield(task)   # a reader who goes away never cancels the shared read

    async def _fill(self, key: Hashable, compute: Callable[[], Awaitable[Any]], gen: int) -> Any:
        try:
            value = await compute()
            if gen == self._gen:    # nothing changed while it was read
                now = time.monotonic()
                self._ttl[key] = (now, value)
                self.computed += 1
                if len(self._ttl) > 32:     # memory never grows: what nobody asked for lately goes
                    self._ttl = {k: v for k, v in self._ttl.items() if now - v[0] < 60}
            return value
        finally:
            if self._flight.get(key) is asyncio.current_task():
                del self._flight[key]

    async def get(
        self, key: Hashable, compute: Callable[[], Awaitable[Any]], *,
        fresh: float | None = None,
    ) -> Any:
        entry = self._entries.get(key)
        if entry is None:
            entry = self._entries[key] = _Entry()
        entry.last_used = time.monotonic()
        if entry.task is None or entry.task.done():
            entry.task = asyncio.create_task(
                self._keep(key, entry, compute, fresh or self.fresh))
        await entry.ready.wait()
        if entry.cleared:
            return await self.get(key, compute, fresh=fresh)   # a change landed: ask afresh
        if entry.value is _NONE:
            raise entry.error or RuntimeError("no answer")
        if time.monotonic() - entry.at > self.give_up and entry.error is not None:
            raise entry.error   # the keeper has been failing for a long time: say so
        return entry.value

    def ready(self, key: Hashable) -> Any:
        """The kept answer as it is at this moment, or None: never waits, starts nothing."""
        entry = self._entries.get(key)
        return None if entry is None or entry.value is _NONE or (
            time.monotonic() - entry.at > 4 * self.fresh) else entry.value

    async def _keep(
        self, key: Hashable, entry: _Entry, compute: Callable[[], Awaitable[Any]], fresh: float,
    ) -> None:
        try:
            while True:
                try:
                    entry.value, entry.at, entry.error = await compute(), time.monotonic(), None
                    self.computed += 1
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - keep the last good answer
                    entry.error = exc
                finally:
                    entry.ready.set()
                if time.monotonic() - entry.last_used > self.idle:
                    return
                await asyncio.sleep(fresh)
        finally:
            if self._entries.get(key) is entry:
                del self._entries[key]

    def clear(self) -> None:
        """Something changed the answers: forget them, so the next read is a fresh one."""
        entries, self._entries = list(self._entries.values()), {}
        self._gen += 1
        self._ttl.clear()
        self._flight.clear()
        for entry in entries:
            entry.cleared = True
            entry.ready.set()
            if entry.task is not None:
                entry.task.cancel()

    async def close(self) -> None:
        tasks = [e.task for e in self._entries.values() if e.task is not None]
        self.clear()
        for task in tasks:
            await asyncio.gather(task, return_exceptions=True)


# POSTs that only READ (a body too big for an address, a note in a local file): they change
# nothing the kept answers show, so they leave them alone. Each of these used to throw every kept
# answer away: opening Backups or the Map, or any page visit, made the next /home, /global and
# /needs cold.
READ_ONLY_POSTS = ("/compositions/run-spec", "/home/visit", "/objects/batch", "/graph/stream/")
# how far the operator has read in a conversation: an open one says so every 15 seconds
READ_ONLY_ENDS = "/looked"


class ClearOnWrite:
    """ASGI middleware: any request that is not a read and was accepted clears the warm cache,
    so a button on a page is never followed by a read of how things were before it."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS")
                or str(scope.get("path", "")).startswith(READ_ONLY_POSTS)
                or str(scope.get("path", "")).endswith(READ_ONLY_ENDS)):
            await self.app(scope, receive, send)
            return

        async def watch(message: Any) -> None:
            # before the answer goes out: the page may read again the moment it has it
            if message["type"] == "http.response.start":
                cache = getattr(getattr(scope.get("app"), "state", None), "warm", None)
                if cache is not None:
                    cache.clear()
            await send(message)

        await self.app(scope, receive, watch)
