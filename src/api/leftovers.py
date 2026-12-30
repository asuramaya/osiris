"""Programs left over by agents that are gone (orchestrator/leftovers.py): the list, and End. Only
this console, from its own page, as the operator."""
from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src.api.deps import get_pool
from src.api.file_save import _guard
from src.orchestrator import leftovers
from src.orchestrator.trigger import HarnessListUnreadable

router = APIRouter()


class EndBody(BaseModel):
    pid: int
    start: str


def _watch(request: Request) -> leftovers.Watch:
    state = request.app.state
    if not hasattr(state, "leftovers"):
        state.leftovers = leftovers.Watch()
    kept: leftovers.Watch = state.leftovers
    return kept


@router.get("/leftovers", response_model=None)
async def list_leftovers(
    request: Request, pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """Programs whose agent is gone, oldest first; `unknown` when it cannot be told now."""
    from src.orchestrator.home import _mounted_jobs

    if (denied := _guard(request, reading=True)) is not None:
        return denied
    try:
        found = await leftovers.current(request.app.state.listed, _watch(request))
    except HarnessListUnreadable:
        return {"items": [], "unknown": True}
    if not found:
        return {"items": []}
    names = await request.app.state.names().load(pool)
    projects, _lines = await _mounted_jobs(pool)
    booted = await asyncio.to_thread(leftovers.booted)
    return {"items": [leftovers.shown(one, names.of, projects, booted) for one in found]}


@router.post("/leftovers/end", response_model=None)
async def end_leftover(request: Request, body: EndBody) -> dict[str, Any] | JSONResponse:
    """The person's click on End, after its question: this program and what it started."""
    if (denied := _guard(request, reading=False)) is not None:
        return denied
    try:
        ok, detail = await leftovers.end(
            request.app.state.listed, _watch(request), body.pid, body.start)
    except HarnessListUnreadable:
        ok, detail = False, "Which agents are running cannot be read just now. Nothing ended."
    return {"ok": ok, "detail": detail}
