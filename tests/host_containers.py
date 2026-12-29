"""The test run's containers on this computer's own network, without one of their own.

Each container on Docker's bridge adds a network interface to the computer and takes it away
again. A browser watches the interfaces and drops every request it has open when one changes
(ERR_NETWORK_CHANGED), so while a few test runs were going the console "did not answer" in a
real browser, though it was well (2026-12-24: 18 containers in two minutes). Here the three
containers of a run (Postgres, Redis and the library's cleaner) use the host's network on a free
port instead, Postgres and Redis on 127.0.0.1 only. Linux only: elsewhere Docker runs in a
machine of its own and the ordinary containers are used."""

from __future__ import annotations

import random
import socket
import sys
from typing import Any

from testcontainers.core import container as _core
from testcontainers.core.container import DockerContainer, Reaper
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

# below Linux's range for outgoing connections, so nothing takes a port between here and start
_PORTS = range(20000, 30000)


def free_port() -> int:
    for port in random.sample(_PORTS, 200):
        with socket.socket() as s:
            s.settimeout(1)
            try:
                s.bind(("0.0.0.0", port))
            except OSError:
                continue
            return port
    raise RuntimeError("no free port for a test container")


class _OnHost(DockerContainer):
    host_port: int

    def _use_host(self) -> None:
        self.host_port = free_port()
        self.ports = {}
        self.with_kwargs(**self._kwargs, network_mode="host")

    def _get_exposed_port(self, port: int) -> int:
        return self.host_port


class HostPostgres(_OnHost, PostgresContainer):
    def __init__(self, image: str, **kw: Any) -> None:
        PostgresContainer.__init__(self, image, **kw)
        self._use_host()
        self.with_env("PGPORT", str(self.host_port))  # the server and its own psql read it
        # log_lock_waits: a statement that waits more than a second for a lock is written to the
        # server's log with who holds it, so a failure "canceling statement due to lock timeout"
        # can be answered (conftest prints those lines beside the failure)
        self.with_command("postgres -c listen_addresses=127.0.0.1 -c log_lock_waits=on "
                          "-c deadlock_timeout=1s")


class HostRedis(_OnHost, RedisContainer):
    def __init__(self, image: str, databases: int) -> None:
        RedisContainer.__init__(self, image)
        self._use_host()
        self.with_command(f"redis-server --databases {databases} "
                          f"--bind 127.0.0.1 --port {self.host_port}")


class _HostCleaner(_OnHost):
    """The library's own cleaner (it removes the containers of a run that died)."""

    def with_kwargs(self, **kw: Any) -> _HostCleaner:
        super().with_kwargs(**{**kw, "network_mode": "host"})
        return self

    def start(self) -> _HostCleaner:
        self.host_port = free_port()
        self.ports = {}
        self.with_env("RYUK_PORT", str(self.host_port))
        super().start()
        return self


def start_cleaner() -> None:
    """Start the cleaner on the host's network, before the first container would start it on
    the bridge."""
    if _core.c.ryuk_disabled:
        return
    ordinary = _core.DockerContainer
    _core.DockerContainer = _HostCleaner  # type: ignore[misc]
    try:
        Reaper.get_instance()
    finally:
        _core.DockerContainer = ordinary  # type: ignore[misc]


def start_postgres() -> PostgresContainer:
    kw = {"username": "test", "password": "test", "dbname": "test"}
    if sys.platform != "linux":
        pg = PostgresContainer("postgres:16", **kw)
    else:
        start_cleaner()
        pg = HostPostgres("postgres:16", **kw)
    pg.start()
    return pg


def start_redis(databases: int) -> RedisContainer:
    if sys.platform != "linux":
        redis = RedisContainer("redis:7")
        redis.with_command(f"redis-server --databases {databases}")
    else:
        start_cleaner()
        redis = HostRedis("redis:7", databases)
    redis.start()
    return redis


# --- containers a run left behind --------------------------------------------------------------

_STALE_AFTER_S = 6 * 3600


def describe_standing(rows: list[dict[str, Any]], now: float, *, older_than: float = _STALE_AFTER_S,
                      own_session: str = "") -> list[str]:
    """One plain line for each test container that is older than `older_than` seconds and
    not of this run: its short id, image, state, age and run. Nothing is removed here; a person
    looks, then decides. `rows` are {id, image, status, created (epoch s), session}."""
    out: list[str] = []
    for r in sorted(rows, key=lambda r: r["created"]):
        age = now - r["created"]
        if age < older_than or (own_session and r.get("session") == own_session):
            continue
        out.append(f"{r['id'][:12]}  {r['image']}  {r['status']}  {int(age // 3600)} h old  "
                   f"run {str(r.get('session') or 'unknown')[:8]}")
    return out


def standing_containers() -> list[dict[str, Any]]:
    """The test containers on this computer, read from Docker (labels the library puts on
    them); an empty list when Docker cannot be asked."""
    try:
        from testcontainers.core.docker_client import DockerClient

        found = DockerClient().client.containers.list(
            all=True, filters={"label": "org.testcontainers=true"})
    except Exception:  # noqa: BLE001 - a warning must never stop a run
        return []
    rows: list[dict[str, Any]] = []
    for c in found:
        if c.name.startswith("testcontainers-ryuk"):
            continue
        tags = c.image.tags
        rows.append({"id": c.id, "image": tags[0] if tags else "?",
                     "status": c.status, "created": _epoch(c.attrs.get("Created", "")),
                     "session": c.labels.get("org.testcontainers.session-id", "")})
    return rows


def _epoch(stamp: str) -> float:
    """Docker's "2026-12-27T08:27:10.123456789Z" as seconds since 1970 (0 when unreadable)."""
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(stamp[:19]).replace(tzinfo=dt.UTC).timestamp()
    except ValueError:
        return 0.0


def stop_on_signal(containers: dict[str, Any]) -> None:
    """A run that is told to stop (a time limit, a closed window) stops its own containers
    before it goes, instead of leaving that to the library's cleaner alone. The signal's usual
    effect follows."""
    import os
    import signal

    def _go(signum: int, _frame: object) -> None:
        for name in list(containers):
            box = containers.pop(name, None)
            if box is not None:
                try:
                    box.stop()
                except Exception:  # noqa: BLE001 - going down: the cleaner still has it
                    pass
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for sig in (signal.SIGTERM, signal.SIGHUP):   # Ctrl-C keeps pytest's own way out
        signal.signal(sig, _go)
