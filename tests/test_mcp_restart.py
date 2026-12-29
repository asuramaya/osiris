"""A client of the memory server survives its restart (the deploy that cut every session's tools).

Every deploy restarts osiris-mcp. For the seconds between the old process stopping and the new one
listening, the port REFUSED connections, and a running Claude Code that meets one refusal marks the
server failed and drops its tools until a person types /mcp. The fix is a systemd socket unit that
keeps the port open across the restart (deploy/user/osiris-mcp.socket; the service takes it as
descriptor 3). This file holds both halves of the cause: the server answers an unknown session id
the way the Streamable HTTP specification asks (404, then the client starts anew), and a held
socket turns a restart into a short wait where a plain restart is a refusal."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]

_CHILD = textwrap.dedent("""
    import os, sys, asyncio
    sys.path.insert(0, %r)
    if len(sys.argv) > 2 and sys.argv[2] == "activated":
        os.environ["LISTEN_PID"] = str(os.getpid()); os.environ["LISTEN_FDS"] = "1"
    from src.shutdown_signal import serve_http

    async def app(scope, receive, send):
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

    asyncio.run(serve_http(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error"))
""") % str(ROOT)


def _free_port() -> int:
    with socket.socket() as s:  # unbounded-wait-ok: only bound to find a free port, never waited on
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start(port: int, held: socket.socket | None) -> subprocess.Popen[bytes]:
    """The server as systemd would run it: with the held socket as descriptor 3, or on its own."""
    def inherit() -> None:
        if held is not None:
            os.dup2(held.fileno(), 3)
            os.set_inheritable(3, True)

    args = [sys.executable, "-c", _CHILD, str(port)] + (["activated"] if held else [])
    return subprocess.Popen(  # noqa: PLW1509
        args, preexec_fn=inherit if held else None, close_fds=held is None,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _wait_up(port: int, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise AssertionError("the server did not come up")


def _restart_run(held: bool) -> tuple[int, int, float]:
    """A client asks every 50 ms while the server is stopped and started again 2 s later.
    Returns (answered, failed, the longest wait of one answered request)."""
    port = _free_port()
    sock: socket.socket | None = None
    if held:
        sock = socket.socket()  # unbounded-wait-ok: our own listener, never read
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
    first = _start(port, sock)
    _wait_up(port)
    stop = threading.Event()
    seen = {"ok": 0, "bad": 0, "longest": 0.0}

    def client() -> None:
        while not stop.is_set():
            t = time.monotonic()
            try:
                httpx.get(f"http://127.0.0.1:{port}/", timeout=15)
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
    time.sleep(2.0)                      # the gap between the old process and the new one
    second = _start(port, sock)
    time.sleep(2.0)
    stop.set()
    worker.join(timeout=30)
    second.terminate()
    second.wait(timeout=20)
    if sock is not None:
        sock.close()
    return seen["ok"], seen["bad"], seen["longest"]


def test_a_plain_restart_refuses_connections_for_the_gap() -> None:
    ok, bad, _ = _restart_run(held=False)
    assert bad > 5 and ok > 0        # refused again and again while nothing was listening


def test_a_held_socket_turns_the_restart_into_a_wait() -> None:
    ok, bad, longest = _restart_run(held=True)
    # nobody is refused; one request the old server had just taken may be cut off as it ends
    assert bad <= 1
    assert ok > 5 and longest > 1.0  # a request that came in the gap waited, and was answered


def test_the_service_takes_the_socket_from_systemd_and_a_hand_start_binds_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.shutdown_signal import activated_fd

    monkeypatch.delenv("LISTEN_PID", raising=False)
    monkeypatch.delenv("LISTEN_FDS", raising=False)
    assert activated_fd() is None
    monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
    monkeypatch.setenv("LISTEN_FDS", "1")
    assert activated_fd() == 3
    monkeypatch.setenv("LISTEN_PID", str(os.getpid() + 1))     # meant for another process
    assert activated_fd() is None


def test_the_units_say_the_same_thing() -> None:
    sock = (ROOT / "deploy" / "user" / "osiris-mcp.socket").read_text()
    svc = (ROOT / "deploy" / "user" / "osiris-mcp.service").read_text()
    assert "ListenStream=127.0.0.1:8790" in sock and "WantedBy=sockets.target" in sock
    assert "Requires=osiris-mcp.socket" in svc and "After=osiris-mcp.socket" in svc


async def test_an_unknown_session_gets_404_and_a_new_initialize_works() -> None:
    """What the Streamable HTTP specification asks: a server that no longer knows a session id
    answers 404, and the client then starts a new session. The server does that; what is lost in a
    restart is the connection, not the protocol."""
    from mcp.server.fastmcp import FastMCP

    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"}}}
    hdr = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    sid = ""
    for generation in (1, 2):           # two servers: the second does not know the first's sessions
        app = FastMCP("t").streamable_http_app()
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            base = "http://127.0.0.1:8790"
            async with httpx.AsyncClient(transport=transport, base_url=base) as c:
                if generation == 1:
                    first = await c.post("/mcp", json=body, headers=hdr)
                    sid = first.headers["mcp-session-id"]
                    assert first.status_code == 200 and sid
                else:
                    old = await c.post("/mcp", json={**body, "method": "tools/list", "id": 2},
                                       headers={**hdr, "mcp-session-id": sid})
                    assert old.status_code == 404 and "Session not found" in old.text
                    fresh = await c.post("/mcp", json=body, headers=hdr)     # starts anew
                    assert fresh.status_code == 200 and fresh.headers["mcp-session-id"] != sid


async def test_a_held_port_with_nobody_behind_it_is_not_taken_for_a_running_server() -> None:
    import asyncio
    import socket

    from src.cli import _http_answer_probe, _port_open_probe

    with socket.create_server(("127.0.0.1", 0)) as held:      # open, but no process ever answers
        port = held.getsockname()[1]
        assert await _port_open_probe("127.0.0.1", port)()
        assert not await _http_answer_probe("127.0.0.1", port)()

    async def hello(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.wait_for(reader.readline(), timeout=5)
        writer.write(b"HTTP/1.1 406 Not Acceptable\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(hello, "127.0.0.1", 0)
    async with server:
        assert await _http_answer_probe("127.0.0.1", server.sockets[0].getsockname()[1])()


def test_the_deploy_guard_runs_alongside_serving_not_before_it() -> None:
    """The guard is 'a loud alarm, never a refusal', yet it ran before the server listened and held
    every client in the queue for its three database checks. It now starts as a task next to
    serve_http (its pools open and close inside the task)."""
    text = (ROOT / "src" / "mcp_server.py").read_text()
    main = text[text.index("def main() -> None:"):]
    assert "asyncio.run(_boot_check())" not in main
    assert "guard = asyncio.create_task(_boot_check())" in main
    assert main.index("guard = asyncio.create_task") < main.index("await serve_http(")
