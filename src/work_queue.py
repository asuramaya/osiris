"""The job queue between the servers and the worker holds plain JSON, never Python objects.

The queue library's own default is pickle, and reading a pickle runs whatever code is in it:
anyone able to write to Redis could run code as the person who installed Osiris. So both ends
use the pair below, and every pool is made here. Nothing falls back to reading a pickle."""

from __future__ import annotations

import json
import logging
import math
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:     # the package is in the `full` group: a small install does not have it
    from arq.connections import ArqRedis


# The name an unreadable job is given. No such function exists, so the worker logs one line
# ("function ... not found") and removes the job.
DROPPED = "(dropped, never run: this job is not plain JSON)"


def _refuse_all_but_plain(value: Any, where: str) -> None:
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, float) and math.isfinite(value):
        return
    if isinstance(value, list):
        for n, item in enumerate(value):
            _refuse_all_but_plain(item, f"{where}[{n}]")
        return
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        for key, item in value.items():
            _refuse_all_but_plain(item, f"{where}.{key}")
        return
    raise TypeError(f"a queued job takes plain JSON values only; {where} is "
                    f"{type(value).__name__}")


def pack(data: dict[str, Any]) -> bytes:
    """A job, refused when an argument would not come out as it went in; or a finished job's
    result, which nothing reads back, so anything odd in it is kept as text."""
    if "s" in data:
        return json.dumps(data, default=str).encode()
    _refuse_all_but_plain(list(data["a"]), "argument ")
    _refuse_all_but_plain(data["k"], "argument ")
    return json.dumps(data, allow_nan=False).encode()


def unpack(raw: bytes) -> dict[str, Any]:
    try:
        got = json.loads(raw)
    except (ValueError, RecursionError):
        got = None
    if (isinstance(got, dict) and isinstance(got.get("f"), str) and isinstance(got.get("a"), list)
            and isinstance(got.get("k"), dict) and isinstance(got.get("t"), int | None)
            and isinstance(got.get("et"), int)):
        return got
    return {"f": DROPPED, "a": [], "k": {}, "t": None, "et": 0}


async def queue_pool(redis_url: str) -> ArqRedis:
    from arq import create_pool
    from arq.connections import RedisSettings

    return await create_pool(RedisSettings.from_dsn(redis_url),
                             job_serializer=pack, job_deserializer=unpack)


_said = False


def queue_wanted(redis_url: str) -> bool:
    """Is a background queue asked for at all? An EMPTY address (or "off", "none") says no: the
    small install runs without Redis and without the worker. This is a choice, not a failure."""
    return redis_url.strip().lower() not in ("", "off", "none")


async def optional_queue_pool(redis_url: str) -> ArqRedis | None:
    """The queue, or None when none was asked for (an empty address): said once in the log, and
    what needs the worker then says so in a sentence where it is asked for. A REAL address that
    does not answer is not "no queue": it fails exactly as it always did (the console retries
    and does not start, a hook route answers its error and leaves its record), so a box whose
    Redis comes up a moment after the console is restarted until it does."""
    global _said
    if not queue_wanted(redis_url):
        if not _said:
            _said = True
            logging.getLogger("osiris.queue").info(
                "no background queue is configured (REDIS_URL is empty): background jobs "
                "are off; the memory server and the console work without it")
        return None
    return await queue_pool(redis_url)


NO_WORKER = ("This needs the background worker, which is not running here. "
             "Start it with `./osiris setup --with-worker`.")
