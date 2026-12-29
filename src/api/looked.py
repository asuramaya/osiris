"""Where the operator last looked in one conversation, kept on the console's own computer so that
it holds on another device too. A time per session in one small file; reading and writing are
private to this console like the other pages."""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.api.read_guard import from_this_machine
from src.api.session_words import SESSION_GONE

router = APIRouter()
# a preview or a test points this at a temporary file with OSIRIS_LOOKED_FILE, never the real home
FILE = Path(os.environ.get("OSIRIS_LOOKED_FILE")
            or Path.home() / ".osiris" / "conversation-looked.json")
_JOB = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
KEEP = 400  # sessions remembered; the oldest marks go first
_writing = threading.Lock()     # one mark after the other: each reads the file and writes it anew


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


def read_marks(path: Path | None = None) -> dict[str, str]:
    try:
        data = json.loads((path or FILE).read_text())
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def write_mark(job: str, at: str, path: Path | None = None) -> None:
    target = path or FILE
    with _writing:
        marks = read_marks(target)
        marks[job] = max(at, marks.get(job, ""))
        if len(marks) > KEEP:
            for old in sorted(marks, key=lambda k: marks[k])[: len(marks) - KEEP]:
                del marks[old]
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".looked-")
        with os.fdopen(fd, "w") as fh:
            json.dump(marks, fh)
        os.replace(tmp, target)


@router.get("/sessions/{job}/looked", response_model=None)
async def looked(job: str, request: Request) -> dict[str, Any] | JSONResponse:
    """When the operator last looked at this conversation, or null."""
    if (denied := _guard(request, reading=True)) is not None:
        return denied
    if not _JOB.match(job):
        return JSONResponse({"ok": False, "detail": SESSION_GONE}, status_code=404)
    return {"at": (await asyncio.to_thread(read_marks)).get(job)}


@router.post("/sessions/{job}/looked", response_model=None)
async def looked_now(job: str, request: Request) -> dict[str, Any] | JSONResponse:
    """The operator is looking at this conversation now."""
    if (denied := _guard(request, reading=False)) is not None:
        return denied
    if not _JOB.match(job):
        return JSONResponse({"ok": False, "detail": SESSION_GONE}, status_code=404)
    now = datetime.now(UTC).isoformat()
    # beside the loop: a busy disk held the whole console for eight seconds here
    await asyncio.to_thread(write_mark, job, now)
    return {"ok": True, "at": now}
