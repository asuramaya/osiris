"""Which Osiris is this? One id, read from the database itself, never from its address.

A command line that talks to the database directly and to the memory server over its port can
be pointed at two different Osiris installs by accident (a trial on other ports that forgets
the server port reads someone else's memory). Both ends can name their database by what it
is: the PostgreSQL cluster's own identifier plus the database name. The server reports its
id on `/instance`; the command line reads its own and refuses, in one line, when they differ.
"""
from __future__ import annotations

import asyncio
import json
import urllib.request
from collections.abc import Callable
from typing import Any

# One id per process: a command asks once, not once per call.
_cache: dict[str, str | None] = {}


async def instance_id(conn: Any) -> str:
    """The id of the database `conn` (an asyncpg connection or pool) is attached to."""
    row = await conn.fetchrow(
        "SELECT (SELECT system_identifier FROM pg_control_system())::text AS cluster, "
        "current_database() AS db")
    return f"{row['cluster']}:{row['db']}"


def fetch_server_instance(base_url: str, *, timeout: float = 2.0) -> str | None:
    """Ask the memory server which instance it runs on. None when it cannot say (not up,
    an older server without the route): the caller then has nothing to compare."""
    url = base_url.rsplit("/mcp", 1)[0] + "/instance"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
            got = json.loads(resp.read().decode()).get("instance")
    except Exception:  # noqa: BLE001, a missing answer is not a refusal
        return None
    return str(got) if got else None


def mismatch_line(mine: str, theirs: str, base_url: str) -> str:
    """One plain line saying which is which."""
    def parts(ident: str) -> tuple[str, str]:
        cluster, _, db = ident.partition(":")
        return db or "?", cluster

    my_db, my_cluster = parts(mine)
    its_db, its_cluster = parts(theirs)
    return (f"osiris: refusing to run: DATABASE_URL points at database '{my_db}' "
            f"(cluster {my_cluster}) but the memory server at {base_url} runs on database "
            f"'{its_db}' (cluster {its_cluster}). "
            "Point OSIRIS_MCP_PORT at the matching server, or DATABASE_URL at its database.")


def check(mine: str | None, theirs: str | None, base_url: str) -> str | None:
    """The refusal line, or None when the two agree or either cannot be known."""
    if not mine or not theirs or mine == theirs:
        return None
    return mismatch_line(mine, theirs, base_url)


async def guard(base_url: str, my_id: Callable[[], Any]) -> None:
    """Raise SystemExit with the one-line refusal when the command line and the server it
    would call are different instances. Quiet when either end cannot answer."""
    if base_url in _cache:
        return
    _cache[base_url] = None
    try:
        mine = await my_id()
    except Exception:  # noqa: BLE001, no database of our own to compare is not a refusal
        return
    line = check(mine, await asyncio.to_thread(fetch_server_instance, base_url), base_url)
    if line:
        raise SystemExit(line)
