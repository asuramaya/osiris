"""The Global level of the Map in one read (orchestrator/global_map.py), and the inside of one
project (orchestrator/project_map.py)."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, Response

from src.api.deps import get_pool
from src.api.read_guard import from_this_machine
from src.orchestrator import global_map, project_map

router = APIRouter()


def _aware(at: datetime | None) -> datetime | None:
    return at.replace(tzinfo=UTC) if at is not None and at.tzinfo is None else (
        None if at is None else at.astimezone(UTC))


def _refused(request: Request) -> JSONResponse | None:
    """These say who wrote to whom, so they answer the console on this machine and nobody else."""
    h = request.headers
    if not from_this_machine(
            request.client.host if request.client else "", h.get("host"), h.get("origin"),
            h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
            page_load_ok=True):
        return JSONResponse({"detail": "This only works from the console, on the machine it "
                                       "runs on."}, status_code=403)
    return None


async def _counted(
    request: Request, pool: asyncpg.Pool,
) -> tuple[global_map.Kept, global_map.Counted, list[dict[str, Any]]]:
    state = request.app.state
    if not hasattr(state, "global_map"):
        state.global_map = global_map.Kept()
    kept: global_map.Kept = state.global_map
    got = await kept.get(pool)
    home = await state.read_home(pool)
    return kept, got, await global_map.sessions_as_people(pool, got, home["sessions"])


def _insides(request: Request) -> project_map.Insides:
    state = request.app.state
    if not hasattr(state, "project_map"):
        state.project_map = project_map.Insides()
    kept: project_map.Insides = state.project_map
    return kept


@router.get("/map/global", response_model=None)
async def global_map_route(
    request: Request, since: datetime | None = None, until: datetime | None = None,
    days: int | None = Query(None, ge=0, le=90),
    pool: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """A cloud per project, the agents, and one line per pair of people who wrote to each other,
    for a span of time (the last seven days when none is named). `days` names it by its length back
    from now (0: from the first day on), whatever `until` is. Private, like the messages."""
    if (no := _refused(request)) is not None:
        return no
    since, until = _aware(since), _aware(until)
    wrong = JSONResponse({"detail": "The span ends before it begins."}, status_code=400)
    if since is not None and since >= (until or datetime.now(UTC)):
        return wrong
    kept, got, who = await _counted(request, pool)
    if days is not None:
        since = got.back(days)
        if until is not None and since >= until:
            return wrong
    _insides(request).warm(pool, got, who)
    return {**global_map.picture(got, who, since, until), "renewing": kept.renewing}


@router.get("/map/project/{name:path}", response_model=None)
async def project_map_route(
    request: Request, name: str, days: int = Query(4, ge=0, le=90),
    pool: asyncpg.Pool = Depends(get_pool),
) -> Response:
    """The inside of one project: its agents, and what each made in the last `days` (0: ever).
    One where nobody worked in that time is shown as it was when somebody last did."""
    if (no := _refused(request)) is not None:
        return no
    _kept, got, who = await _counted(request, pool)
    text = await _insides(request).get(pool, got, who, name, days)
    if text is None:
        return JSONResponse({"detail": "There is no project of that name."}, status_code=404)
    return Response(text, media_type="application/json")
