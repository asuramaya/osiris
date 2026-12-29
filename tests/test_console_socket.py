# ruff: noqa: E501
"""A deploy of the console is a wait for the page, not a refusal.

The console starts slowly (about 10 seconds of import and application start before uvicorn listens,
measured on a deploy), and until it listened every request was refused. deploy/user/osiris-console.socket
keeps the port open (as osiris-mcp.socket does for the memory server) and the service takes it as
descriptor 3 (uvicorn --fd 3). This file holds the shipped units and the mechanism with a real uvicorn."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import httpx
import pytest
from src.actions.core import Actions
from src.cli import deploy_unit_names, user_socket_sources, user_unit_sources

from tests.test_mcp_restart import _free_port, _wait_up

ROOT = Path(__file__).resolve().parents[1]
_UNITS = ROOT / "deploy" / "user"

_APP = textwrap.dedent("""
    import asyncio
    from contextlib import asynccontextmanager

    async def _slow():
        await asyncio.sleep(1.5)        # the console's own start takes seconds before it listens

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await _slow()
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        elif scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
""")


def test_the_shipped_service_takes_its_socket_from_systemd_and_no_longer_binds_its_own() -> None:
    service = (_UNITS / "osiris-console.service").read_text()
    exec_line = next(line for line in service.splitlines() if line.startswith("ExecStart="))
    assert "--fd 3" in exec_line and "--host" not in exec_line and "--port" not in exec_line
    assert "Requires=osiris-console.socket" in service
    assert "osiris-console.socket" in next(
        line for line in service.splitlines() if line.startswith("After="))


def test_the_shipped_socket_holds_the_consoles_port_with_a_long_queue() -> None:
    socket_unit = (_UNITS / "osiris-console.socket").read_text()
    lines = [line.strip() for line in socket_unit.splitlines()]
    assert "ListenStream=127.0.0.1:8011" in lines
    assert any(line.startswith("Backlog=") and int(line.split("=")[1]) >= 128 for line in lines)
    assert "WantedBy=sockets.target" in lines


def test_a_deploy_installs_the_socket_but_never_restarts_it() -> None:
    assert "osiris-console.socket" in [p.name for p in user_socket_sources(ROOT)]
    assert "osiris-console.socket" not in deploy_unit_names(ROOT)
    assert "osiris-console.service" in [p.name for p in user_unit_sources(ROOT)]


def _serve(tmp_path: Path, port: int, held: socket.socket | None) -> subprocess.Popen[bytes]:
    """uvicorn as the unit runs it: on descriptor 3 from the held socket, or on its own port."""
    (tmp_path / "slowapp.py").write_text(_APP)
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    cmd = [sys.executable, "-m", "uvicorn", "slowapp:app", "--loop", "asyncio", "--log-level", "error"]

    def inherit() -> None:
        assert held is not None
        os.dup2(held.fileno(), 3)
        os.set_inheritable(3, True)

    if held is not None:
        return subprocess.Popen(  # noqa: PLW1509
            [*cmd, "--fd", "3"], env=env, preexec_fn=inherit, close_fds=False,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return subprocess.Popen([*cmd, "--host", "127.0.0.1", "--port", str(port)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _restart(tmp_path: Path, held: bool) -> tuple[int, int, float]:
    port = _free_port()
    sock: socket.socket | None = None
    if held:
        sock = socket.socket()  # unbounded-wait-ok: our own listener, never read
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
    first = _serve(tmp_path, port, sock)
    _wait_up(port)
    stop = threading.Event()
    seen = {"ok": 0, "bad": 0, "longest": 0.0}

    def client() -> None:
        while not stop.is_set():
            t = time.monotonic()
            try:
                httpx.get(f"http://127.0.0.1:{port}/", timeout=20)
                seen["ok"] += 1
                seen["longest"] = max(seen["longest"], time.monotonic() - t)
            except httpx.HTTPError:
                seen["bad"] += 1
            time.sleep(0.05)

    worker = threading.Thread(target=client)
    worker.start()
    time.sleep(0.5)
    first.terminate()
    first.wait(timeout=20)
    second = _serve(tmp_path, port, sock)      # the new one needs 1.5 s before it listens
    time.sleep(3.5)
    stop.set()
    worker.join(timeout=30)
    second.terminate()
    second.wait(timeout=20)
    if sock is not None:
        sock.close()
    return seen["ok"], seen["bad"], seen["longest"]


def test_a_plain_restart_of_a_slow_starting_app_refuses_connections(tmp_path: Path) -> None:
    ok, bad, _ = _restart(tmp_path, held=False)
    assert bad > 5 and ok > 0


def test_with_the_held_socket_the_same_restart_is_a_wait_and_nothing_is_refused(tmp_path: Path) -> None:
    ok, bad, longest = _restart(tmp_path, held=True)
    assert bad == 0
    assert ok > 5 and longest > 1.0            # a request that came during the start waited, and was answered


# ---- the settings still reach the address, and the deploy puts the socket in place ----------------

def test_the_console_settings_write_the_sockets_listen_line(tmp_path: Path) -> None:
    from scripts.render_units import render

    deploy = tmp_path / "deploy"
    (deploy / "user").mkdir(parents=True)
    (deploy / "user" / "osiris-console.socket").write_text((_UNITS / "osiris-console.socket").read_text())
    out = tmp_path / "out"
    assert render(deploy, out, {"daemon.osiris_console.host": "127.0.0.1", "daemon.osiris_console.port": 8011}) == 0
    assert not (out / "user" / "osiris-console.socket").exists()           # the defaults leave the file as shipped
    assert render(deploy, out, {"daemon.osiris_console.host": "0.0.0.0", "daemon.osiris_console.port": 9000}) == 1
    text = (out / "user" / "osiris-console.socket").read_text()
    assert "ListenStream=0.0.0.0:9000" in text and "ListenStream=127.0.0.1:8011" not in text
    assert render(deploy, out, {"daemon.osiris_console.port": 9100}) == 1
    assert "ListenStream=127.0.0.1:9100" in (out / "user" / "osiris-console.socket").read_text()


class _Systemd:
    """systemctl --user as a stand-in: which units are active and enabled, and what was asked."""

    def __init__(self, active: bool = False, enabled: bool = False, port_held: bool = False) -> None:
        self.active, self.enabled, self.port_held, self.asked = active, enabled, port_held, []  # type: ignore[var-annotated]

    async def __call__(self, *args: str) -> tuple[int, str]:
        self.asked.append(args)
        verb = args[0]
        if verb == "is-active":
            return (0, "active") if self.active else (3, "inactive")
        if verb == "is-enabled":
            return (0, "enabled") if self.enabled else (1, "disabled")
        if verb == "stop":
            self.port_held = False
            return 0, ""
        if verb == "start":
            return 0, ""
        if verb == "enable":
            if self.port_held:
                return 1, "Address already in use"
            self.active = self.enabled = True
            return 0, ""
        raise AssertionError(args)


def _root(tmp_path: Path) -> Path:
    """A checkout with just the console's units."""
    (tmp_path / "deploy" / "user").mkdir(parents=True)
    for name in ("osiris-console.service", "osiris-console.socket"):
        (tmp_path / "deploy" / "user" / name).write_text((_UNITS / name).read_text())
    return tmp_path


async def test_the_deploy_stops_the_service_that_holds_the_port_then_starts_the_socket(
        tmp_path: Path) -> None:
    from src.cli import _real_ensure_sockets

    systemd = _Systemd(port_held=True)
    notes = await _real_ensure_sockets(_root(tmp_path), systemd)
    verbs = [a[0] for a in systemd.asked]
    assert verbs == ["is-active", "is-enabled", "enable", "stop", "enable"]       # the socket is tried, the service let go, the socket taken
    assert ("stop", "osiris-console.service") in systemd.asked
    assert notes == ["socket: stopped osiris-console.service so that osiris-console.socket can take its port",
                     "socket: enabled and started osiris-console.socket"]


async def test_the_deploy_leaves_a_listening_socket_alone_and_says_so(tmp_path: Path) -> None:
    from src.cli import _real_ensure_sockets

    root = _root(tmp_path)

    systemd = _Systemd(active=True, enabled=True)
    assert await _real_ensure_sockets(root, systemd) == ["socket: osiris-console.socket is listening and enabled"]
    assert [a[0] for a in systemd.asked] == ["is-active", "is-enabled"]          # nothing was changed
    # a second run after the first made it: still nothing to do
    fresh = _Systemd()
    await _real_ensure_sockets(root, fresh)
    again = await _real_ensure_sockets(root, fresh)
    assert again == ["socket: osiris-console.socket is listening and enabled"]


async def test_a_socket_that_cannot_start_is_said_and_the_deploy_refuses_to_restart(
        tmp_path: Path) -> None:
    from src.cli import _real_ensure_sockets

    class Stuck(_Systemd):
        async def __call__(self, *args: str) -> tuple[int, str]:
            if args[0] == "enable":
                self.asked.append(args)
                return 1, "Address already in use"
            return await super().__call__(*args)

    stuck = Stuck(port_held=True)
    notes = await _real_ensure_sockets(_root(tmp_path), stuck)
    assert any(n.startswith("socket: osiris-console.socket FAILED to start") for n in notes)
    # the service was let go for the socket, so it is started again, and that is said
    assert ("start", "osiris-console.service") in stuck.asked
    assert notes[-1] == "socket: osiris-console.service started again, as it was"


async def test_a_service_that_cannot_be_started_again_is_said_to_be_down(tmp_path: Path) -> None:
    from src.cli import _real_ensure_sockets

    class Dead(_Systemd):
        async def __call__(self, *args: str) -> tuple[int, str]:
            if args[0] in ("enable", "start"):
                self.asked.append(args)
                return 1, "failed"
            return await super().__call__(*args)

    notes = await _real_ensure_sockets(_root(tmp_path), Dead(port_held=True))
    assert notes[-1].startswith("socket: osiris-console.service could NOT be started again, it is DOWN")


async def test_a_socket_that_fails_even_with_the_service_let_go_brings_the_service_back(
        tmp_path: Path) -> None:
    from src.cli import _real_ensure_sockets

    class Never(_Systemd):
        async def __call__(self, *args: str) -> tuple[int, str]:
            if args[0] == "enable":
                self.asked.append(args)
                return 1, "denied"
            return await super().__call__(*args)

    ok = Never()
    ok.port_held = False
    notes = await _real_ensure_sockets(_root(tmp_path), ok)
    assert ("stop", "osiris-console.service") in ok.asked          # the first try failed, so it was let go
    assert notes[-1] == "socket: osiris-console.service started again, as it was"


# ---- the start of the app: what does not have to come before listening comes after -----------------

async def test_the_catalog_of_types_is_seeded_beside_when_there_is_one_and_first_when_there_is_none(
        actions: Actions, pg_dsn: str, redis_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import src.api.app as appmod

    calls: list[str] = []

    async def slow_seed(acts: object) -> None:
        calls.append("begin")
        await asyncio.sleep(1.5)
        calls.append("done")

    monkeypatch.setattr(appmod, "seed_catalog", slow_seed)
    assert await actions.pool.fetchval("SELECT 1 FROM objects WHERE type = 'Type' LIMIT 1")
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.setenv("REDIS_URL", redis_url)
    app = appmod.create_app()
    began = time.monotonic()
    async with app.router.lifespan_context(app):
        waited = time.monotonic() - began
        assert waited < 1.0, f"the start waited {waited:.1f} s for the seeding"      # it did not come first
        await asyncio.sleep(0.2)
        assert calls == ["begin"]                                    # it runs beside, and has not ended
    assert calls == ["begin"]                                        # shutdown ended it, it did not hold the stop


async def test_a_first_start_with_no_type_yet_seeds_before_it_listens(
        actions: Actions, pg_dsn: str, redis_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import src.api.app as appmod

    seen: list[str] = []

    async def seed(acts: object) -> None:
        await asyncio.sleep(0.3)
        seen.append("seeded")

    for table in ("assertions", "object_events"):
        await actions.pool.execute(
            f"DELETE FROM {table} x USING objects o WHERE x.object_id = o.id AND o.type = 'Type'")
    await actions.pool.execute("DELETE FROM objects WHERE type = 'Type'")
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setattr(appmod, "seed_catalog", seed)
    app = appmod.create_app()
    async with app.router.lifespan_context(app):
        assert seen == ["seeded"]                                    # done before the lifespan let the app start
