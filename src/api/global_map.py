"""The Global level of the Map in one read (orchestrator/global_map.py)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.api.deps import get_pool
from src.api.read_guard import from_this_machine
from src.orchestrator import global_map

router = APIRouter()


def _aware(at: datetime | None) -> datetime | None:
    return at.replace(tzinfo=UTC) if at is not None and at.tzinfo is None else (
        None if at is None else at.astimezone(UTC))


@router.get("/map/global", response_model=None)
async def global_map_route(
    request: Request, since: datetime | None = None, until: datetime | None = None,
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """A cloud per project, the agents, and one line per pair of people who wrote to each other,
    for a span of time (the last seven days when none is named). Private, like the messages."""
    h = request.headers
    if not from_this_machine(
            request.client.host if request.client else "", h.get("host"), h.get("origin"),
            h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
            page_load_ok=True):
        return JSONResponse({"detail": "This only works from the console, on the machine it "
                                       "runs on."}, status_code=403)
    since, until = _aware(since), _aware(until)
    if since is not None and since >= (until or datetime.now(UTC)):
        return JSONResponse({"detail": "The span ends before it begins."}, status_code=400)
    state = request.app.state
    if not hasattr(state, "global_map"):
        state.global_map = global_map.Kept()
    kept: global_map.Kept = state.global_map
    got = await kept.get(pool)
    home = await state.read_home(pool)
    who = await global_map.sessions_as_people(pool, got, home["sessions"])
    return {**global_map.picture(got, who, since, until), "renewing": kept.renewing}
