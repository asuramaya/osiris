"""A picture pasted into a conversation's message box, sent to the running session as a file in
its own folder and the file's path in the message (orchestrator/pasted.py holds the rules).
Only this console, from its own page, as the operator; the same guard as /home/send."""
from __future__ import annotations

import asyncio
import base64
import binascii
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.api.read_guard import from_this_machine

router = APIRouter()
BODY_MAX = 12 * 8 * 1024 * 1024 * 4 // 3      # ten pictures of 8 MB in base64, and the words


def _guard(request: Request) -> JSONResponse | None:
    h = request.headers
    ok = from_this_machine(
        request.client.host if request.client else "", h.get("host"), h.get("origin"),
        h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
        page_load_ok=False)
    if ok and h.get("content-type", "").startswith("application/json"):
        return None
    return JSONResponse({"ok": False, "detail": "This only works from the console, on the "
                         "machine it runs on."}, status_code=403)


def _numbers(given: object, count: int) -> list[int]:
    """The page's own numbers for the pictures, one each; plain 1, 2, 3 where they make no sense."""
    if isinstance(given, list) and len(given) == count == len({str(n) for n in given}) \
            and all(type(n) is int and 0 < n < 100_000 for n in given):
        return given
    return list(range(1, count + 1))


def _words(text: str, paths: list[Path], numbers: list[int]) -> str:
    """The words as written, `{image 3}` where each picture was put, then which file each one is.
    The page reads this ending back to show the pictures in their places (talkPasted)."""
    said = text.strip()
    tail = "Pictures the operator pasted:\n" + "\n".join(
        f"- {{image {n}}}: {p}" for n, p in zip(numbers, paths, strict=True))
    return (said + "\n\n" if said else "") + tail


@router.post("/sessions/{job}/picture", response_model=None)
async def send_picture(job: str, request: Request) -> dict[str, Any] | JSONResponse:
    from src.orchestrator import conversation, home_actions, pasted

    if (denied := _guard(request)) is not None:
        return denied
    try:
        if int(request.headers.get("content-length") or 0) > BODY_MAX:
            return JSONResponse({"ok": False, "detail": "That is too much to send at once."},
                                status_code=413)
        body = await request.json()
        text = str(body.get("text") or "")
        blobs = [base64.b64decode(str(p), validate=True) for p in (body.get("pictures") or [])]
    except (ValueError, AttributeError, binascii.Error):
        return {"ok": False, "detail": "The picture could not be read."}
    state = conversation.find_job(job)
    if state is None or not isinstance(state.get("cwd"), str):
        return JSONResponse({"ok": False, "detail": "There is no such session."}, status_code=404)
    try:
        paths = pasted.save(state["cwd"], blobs)
    except pasted.Refused as why:
        return {"ok": False, "detail": str(why)}
    await asyncio.to_thread(pasted.sweep_known)      # old pictures go, once an hour
    ok, detail = await home_actions.send(job, _words(
        text, paths, _numbers(body.get("numbers"), len(paths))))
    if not ok:
        pasted.remove(paths)      # nothing was delivered: nothing stays on disk
    return {"ok": ok, "detail": detail, "pictures": len(paths) if ok else 0}
