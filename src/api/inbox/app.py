"""THE INBOX'S ONE ROUTE. GET / redirects to /ui (the consolidated entry point minted on
2026-09-10). The standalone inbox page this module used to draw, its live stream (GET /stream)
and its POST /inbox/{id}/{action} are gone: nothing in the console, the hooks, the scripts or
the services called them (checked against the console's own access log), and the pages that
shared its chrome (/desk, /mail, /fleet, /overhead) went with them. Mounted into the existing
:8011 process via create_app()'s own include_router()."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

router = APIRouter()


@router.get("/")
async def inbox_shell(request: Request) -> RedirectResponse:
    """:8011's entry point is /ui: this redirect is all that is left of the standalone page."""
    asked = request.url.query                # which conversation a link names goes along
    return RedirectResponse(url="/ui/" + (f"?{asked}" if asked else ""))
