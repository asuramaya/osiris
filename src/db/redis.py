from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:     # the package is in the `full` group: a small install does not have it
    import redis.asyncio as aioredis


def create_redis(url: str) -> aioredis.Redis:
    """Async Redis client. decode_responses=True so token-bucket/budget counters
    come back as str (we parse them), matching the Lua scripts' string returns."""
    import redis.asyncio as aioredis

    client: aioredis.Redis = aioredis.from_url(  # type: ignore[no-untyped-call]
        url, decode_responses=True
    )
    return client
