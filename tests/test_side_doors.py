"""A web page can reach 127.0.0.1 from the person's own browser. It gets nothing."""
from __future__ import annotations

from typing import Any

import httpx
import pytest
from src.mcp_server import mcp
from src.side_doors import SideDoors

HERE = "127.0.0.1:8790"
PAGES = {
    "another site posting": {"origin": "http://evil.example", "sec-fetch-site": "cross-site"},
    "an old browser posting": {"origin": "http://evil.example"},
    "a page on another local port": {"origin": "http://127.0.0.1:3000",
                                     "sec-fetch-site": "same-site"},
    "a picture or script tag": {"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"},
    "a sandboxed frame": {"origin": "null", "sec-fetch-site": "cross-site"},
    "a link that was followed": {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
                                 "sec-fetch-dest": "document"},
    "a name made to point here": {"host": "evil.example:8790",
                                  "origin": "http://evil.example:8790",
                                  "sec-fetch-site": "same-origin"},
}
PROGRAMS = {
    "a hook": {}, "node's fetch": {"sec-fetch-mode": "cors"},
    "by its other name": {"host": "localhost:8790"}, "over IPv6": {"host": "[::1]:8790"},
}


def _paths() -> list[str]:
    return sorted(r.path for r in mcp._custom_starlette_routes)


async def _ask(path: str, headers: dict[str, str]) -> tuple[int, bool]:
    reached = False

    async def app(scope: Any, receive: Any, send: Any) -> None:
        nonlocal reached
        reached = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=SideDoors(app)),
                                 base_url=f"http://{HERE}") as c:
        return (await c.post(path, headers=headers, content=b"{}")).status_code, reached


@pytest.mark.parametrize("page", sorted(PAGES))
async def test_no_web_page_reaches_a_side_door(page: str) -> None:
    assert len(_paths()) >= 9
    for path in [*_paths(), "/one-added-tomorrow"]:
        assert await _ask(path, PAGES[page]) == (403, False), path


@pytest.mark.parametrize("program", sorted(PROGRAMS))
async def test_programs_here_still_do(program: str) -> None:
    for path in _paths():
        assert await _ask(path, PROGRAMS[program]) == (200, True), path


async def test_the_protocol_route_keeps_its_own_check() -> None:
    assert await _ask("/mcp", PAGES["a page on another local port"]) == (200, True)
    guard = mcp.settings.transport_security
    assert guard is not None and guard.enable_dns_rebinding_protection
    assert all(h.startswith(("127.0.0.1", "localhost", "[::1]")) for h in guard.allowed_hosts)
