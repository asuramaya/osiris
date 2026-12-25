"""Strangers on a real small-profile server, over the wire: one after the other, and at once."""
from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import Implementation

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from handoff_stack import Stack, throwaway_stack  # noqa: E402

_LIMIT = 60


@pytest.fixture(scope="module")
def server() -> Iterator[Stack]:
    with throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:
        yield stack


class Stranger:
    def __init__(self, session: ClientSession) -> None:
        self.session, self.name = session, ""

    async def __call__(self, tool: str, **args: Any) -> dict[str, Any]:
        out = await self.session.call_tool(tool, args)
        text = out.content[0].text  # type: ignore[union-attr]
        assert not out.isError, text
        got = dict(json.loads(text))
        assert "error" not in got, got
        return got


@contextlib.asynccontextmanager
async def _stranger(server: Stack, program: str, folder: Path) -> AsyncIterator[Stranger]:
    async with (asyncio.timeout(_LIMIT), streamablehttp_client(server.url) as (read, write, _),
                ClientSession(read, write, client_info=Implementation(
                    name=program, version="1")) as session):
        await session.initialize()
        me = Stranger(session)
        me.name = (await me("mount", cwd=str(folder)))["agent"]
        assert me.name.startswith(f"agent:temp-{program}-")
        yield me


def _folder(server: Stack, name: str) -> Path:
    folder = server.work / name
    folder.mkdir()
    return folder


async def test_a_promise_left_by_one_who_is_gone_is_the_projects(server: Stack) -> None:
    folder = _folder(server, "gone")
    async with _stranger(server, "first", folder) as one:
        own = await one("open_thread", summary="Write the export", kind="obligation",
                        owner=one.name)
        plain = await one("open_thread", summary="Write the readme", kind="obligation")
        batch = await one("settle", threads_open=[
            {"summary": "Write the changelog", "kind": "obligation", "owner": one.name}])
        assert "belongs to the project" in own["owner_note"] and "owner_note" not in plain
        assert "owner_note" in batch["accepted"]["threads_opened"][0]
        left = {own["id"][:8], plain["id"][:8], batch["accepted"]["threads_opened"][0]["id"][:8]}
    async with _stranger(server, "second", folder) as two:
        assert two.name != one.name
        for somebody in (one.name, "Somebody"):  # who cannot own it: still refused
            with pytest.raises(AssertionError, match="does not resolve"):
                await two("open_thread", summary=f"For {somebody}",
                          kind="obligation", owner=somebody)
        shown = {t["id"][:8]: t for t in (await two("orient"))["open_threads"]}
        assert left <= set(shown)
        for ref in left:
            assert not shown[ref].get("owner")
            full = await two("recall", ref=ref)
            assert not full.get("owner")                       # nobody's
            assert full["written_by"]["agent"] == one.name     # but it says who made it
            await two("thread", action="resolve", ref=ref, because="done")
        assert not left & {t["id"][:8] for t in (await two("orient"))["open_threads"]}
        assert (await two("recall", ref=own["id"]))["status"] == "resolved"


async def test_two_at_once_never_sign_for_each_other(server: Stack) -> None:
    folder = _folder(server, "both")

    async def ten(me: Stranger, program: str) -> list[str]:
        made = await asyncio.gather(*(
            me("record_decision", summary=f"{program} settles point {n}", kind="choice")
            if n % 2 else
            me("open_thread", summary=f"{program} promises part {n}", kind="obligation")
            for n in range(10)))
        return [m["id"] for m in made]

    async with (_stranger(server, "alpha", folder) as a, _stranger(server, "beta", folder) as b):
        by_a, by_b = await asyncio.gather(ten(a, "alpha"), ten(b, "beta"))
        assert len({*by_a, *by_b}) == 20
        for me, program, made in ((a, "alpha", by_a), (b, "beta", by_b)):
            for entry in await asyncio.gather(*(a("recall", ref=ref) for ref in made)):
                assert entry["summary"].startswith(program)
                assert (entry["written_by"]["agent"], entry["written_by"]["harness"]) == (
                    me.name, program)


async def test_settle_refuses_only_the_promise_nobody_can_own(server: Stack) -> None:
    """The refused ones come back word for word, however many and however long."""
    async with _stranger(server, "leaving", _folder(server, "leaving")) as me:
        long = "Ask about the export " + "and its many details " * 450 + "END"
        got = await me("settle", threads_open=[
            {"summary": "Kept before", "kind": "obligation"},
            *({"summary": f"{n} {long}", "kind": "obligation", "owner": "Somebody"}
              for n in range(8)),
            {"summary": "Kept after", "kind": "obligation"}])
        assert got["complete"] is False
        assert len(got["accepted"]["threads_opened"]) == 2
        assert [(r["item"]["summary"], r["item"]["owner"]) for r in got["rejected"]] == [
            (f"{n} {long}", "Somebody") for n in range(8)]
        assert all("NOT kept" in r["error"] for r in got["rejected"])
        again = await me("settle", threads_open=[
            {"summary": got["rejected"][0]["item"]["summary"], "kind": "obligation"}])
        assert not again.get("rejected") and len(again["accepted"]["threads_opened"]) == 1
