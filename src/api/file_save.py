"""Opening one file of the folder an agent works in for editing, saving it back, making a new file
or folder and renaming one (the rules are in orchestrator/file_save.py and file_new.py). Only this
console, from its own page, as the operator: the writing guard (a JSON post from this machine's
own page), never the reading one."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.api.read_guard import from_this_machine
from src.api.session_words import SESSION_GONE

router = APIRouter()
BODY_MAX = 4 * 1024 * 1024 + 4096


def _guard(request: Request, *, reading: bool) -> JSONResponse | None:
    h = request.headers
    ok = from_this_machine(
        request.client.host if request.client else "", h.get("host"), h.get("origin"),
        h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
        page_load_ok=reading)
    if ok and (reading or h.get("content-type", "").startswith("application/json")):
        return None
    return JSONResponse({"ok": False, "detail": "This only works from the console, on the "
                         "machine it runs on."}, status_code=403)


async def _session(job: str) -> tuple[dict[str, Any], Any] | JSONResponse:
    from src.orchestrator import conversation

    state = await asyncio.to_thread(conversation.find_job, job)
    if state is None:
        return JSONResponse({"ok": False, "detail": SESSION_GONE}, status_code=404)
    return state, await asyncio.to_thread(conversation.find_transcript, state)


@router.get("/sessions/{job}/files/edit", response_model=None)
async def open_for_edit(job: str, request: Request, path: str, tree: str = "") -> Any:
    """The whole text of one file, its hash, line ends and mode, for the editor."""
    from src.orchestrator import file_save

    if (denied := _guard(request, reading=True)) is not None:
        return denied
    found = await _session(job)
    if isinstance(found, JSONResponse):
        return found
    state, transcript = found
    out = await asyncio.to_thread(file_save.open_file, state, transcript, path, tree)
    return JSONResponse(out, status_code=200 if out.get("ok") else 404,
                        headers={"Cache-Control": "private, no-store",
                                 "X-Content-Type-Options": "nosniff"})


@router.post("/sessions/{job}/files/save", response_model=None)
async def save(job: str, request: Request) -> Any:
    """Write the page's text over one file of that folder if it is still the file the page read."""
    from src.orchestrator import file_save

    if (denied := _guard(request, reading=False)) is not None:
        return denied
    if int(request.headers.get("content-length") or 0) > BODY_MAX:
        return JSONResponse({"ok": False, "detail": "That is too much text to save here."},
                            status_code=413)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"ok": False, "detail": "That was not understood."}, status_code=400)
    if not isinstance(body, dict) or not all(
            isinstance(body.get(k), str) for k in ("path", "text", "base")):
        return JSONResponse({"ok": False, "detail": "That was not understood."}, status_code=400)
    found = await _session(job)
    if isinstance(found, JSONResponse):
        return found
    state, transcript = found
    tree = str(body.get("tree") or "")
    out = await asyncio.to_thread(file_save.save_file, state, transcript, body["path"],
                                  body["text"], body["base"], tree)
    status = 200 if out.get("ok") else 409 if out.get("conflict") else 422
    return JSONResponse(out, status_code=status, headers={"Cache-Control": "private, no-store"})


async def _changed(job: str, request: Request, words: tuple[str, ...], act: Any) -> Any:
    if (denied := _guard(request, reading=False)) is not None:
        return denied
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not all(isinstance(body.get(k), str) for k in words):
        return JSONResponse({"ok": False, "detail": "That was not understood."}, status_code=400)
    found = await _session(job)
    if isinstance(found, JSONResponse):
        return found
    said: list[Any] = [*found, *(body[k] for k in words), str(body.get("tree") or "")]
    out: dict[str, Any] = await asyncio.to_thread(lambda: act(*said))
    status = 200 if out.get("ok") else 409 if out.get("taken") else 422
    return JSONResponse(out, status_code=status, headers={"Cache-Control": "private, no-store"})


@router.post("/sessions/{job}/files/new", response_model=None)
async def new(job: str, request: Request) -> Any:
    """An empty file or folder (`kind`) at `path`, only where nothing is yet."""
    from src.orchestrator import file_new

    return await _changed(job, request, ("path", "kind"), file_new.make)


@router.post("/sessions/{job}/files/rename", response_model=None)
async def rename(job: str, request: Request) -> Any:
    """Another `name` for the file or folder at `path`, in its folder, never one that is taken."""
    from src.orchestrator import file_new

    return await _changed(job, request, ("path", "name"), file_new.rename)
