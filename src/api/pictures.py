"""A picture or document pasted into a conversation's message box, sent to the running session as
a file in its own folder and the file's path in the message (orchestrator/pasted.py has the rules).
Only this console, from its own page, as the operator; the same guard as /home/send."""
from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.api.read_guard import from_this_machine
from src.api.session_words import SESSION_GONE

log = logging.getLogger(__name__)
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


def _numbers(given: object, kinds: list[str]) -> list[int]:
    """The page's own numbers, one for each file and counted apart for pictures and documents;
    plain 1, 2, 3 (in each kind) where they make no sense."""
    plain: list[int] = []
    seen = {"image": 0, "document": 0}
    for k in kinds:
        seen[k] += 1
        plain.append(seen[k])
    if isinstance(given, list) and len(given) == len(kinds) \
            and all(type(n) is int and 0 < n < 100_000 for n in given) \
            and len({(k, n) for k, n in zip(kinds, given, strict=True)}) == len(kinds):
        return list(given)
    return plain


def _words(text: str, paths: list[Path], numbers: list[int], kinds: list[str]) -> str:
    """The words as written, `{image 3}` or `{document 1}` where each file was put, then which file
    each one is. The page reads this ending back to show them in their places (talkPasted)."""
    said = text.strip()
    parts = []
    for kind, head, word in (("image", "Pictures the operator pasted:", "image"),
                             ("document", "Documents the operator attached:", "document")):
        rows = [f"- {{{word} {n}}}: {p}" for p, n, k in zip(paths, numbers, kinds, strict=True)
                if k == kind]
        if rows:
            parts.append(head + "\n" + "\n".join(rows))
    return (said + "\n\n" if said else "") + "\n\n".join(parts)


def _label(kind: str, n: int, name: str) -> str:
    """"Document 3 (notes.txt)": which file is meant, in the words of the page."""
    return f"{'Image' if kind == 'image' else 'Document'} {n}" + (f" ({name})" if name else "")


def _refusal(why: object, label: str) -> str:
    """A refusal that says which file: "Document 3 (a.txt) was not sent: it holds ..."."""
    said = str(why)
    if len(said) > 1 and said[1].islower():
        said = said[0].lower() + said[1:]
    return f"{label} was not sent: {said}"


def _ask_about_keys(names: list[str], blobs: list[bytes], kinds: list[str],
                    numbers: list[int]) -> str:
    """One sentence for the files that look like they hold a key, or ''. Pictures are not read."""
    from src.orchestrator import pasted

    found = [(_label("document", n, name), why) for blob, name, k, n in
             zip(blobs, names, kinds, numbers, strict=True)
             if k == "document" and (why := pasted.key_reason(blob, name))]
    if not found:
        return ""
    who = " and ".join(label for label, _ in found)
    if len(found) == 1:
        return (f"{who} looks like it holds a key ({found[0][1]}). "
                "Send it anyway, or take it out and send the rest?")
    return (f"{who} look like they hold keys ({'; '.join(f'{lab}: {why}' for lab, why in found)}). "
            "Send them anyway, or take them out first?")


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
        names = [str(n)[:200] for n in (body.get("names") or [""] * len(blobs))]
        kinds = [str(k) for k in (body.get("kinds") or ["image"] * len(blobs))]
    except (ValueError, AttributeError, binascii.Error):
        return {"ok": False, "detail": "The file could not be read."}
    if len(names) != len(blobs) or len(kinds) != len(blobs) \
            or any(k not in ("image", "document") for k in kinds):
        return {"ok": False, "detail": "The files could not be read."}
    state = conversation.find_job(job)
    if state is None or not isinstance(state.get("cwd"), str):
        return JSONResponse({"ok": False, "detail": SESSION_GONE}, status_code=404)
    numbers = _numbers(body.get("numbers"), kinds)
    for blob, name, want, n in zip(blobs, names, kinds, numbers, strict=True):
        try:
            pasted.check(blob, name, want)         # a refusal comes before any question
        except pasted.Refused as why:
            return {"ok": False, "detail": _refusal(why, _label(want, n, name))}
    try:
        if body.get("allow_keys") is not True and (
                ask := _ask_about_keys(names, blobs, kinds, numbers)):
            return {"ok": False, "ask": "keys", "detail": ask}
        paths = pasted.save(state["cwd"], blobs, names, kinds)
    except pasted.Refused as why:
        return {"ok": False, "detail": str(why)}
    await asyncio.to_thread(pasted.sweep_known)      # old pictures go, once an hour
    try:
        ok, detail = await home_actions.send(job, _words(text, paths, numbers, kinds),
                                            person=True)
    except Exception:
        # the program that runs the agent did not answer: it is not known whether the words went in
        # and a picture that was delivered must not be taken from under them. It is sent again.
        log.exception("a picture was saved and the answer of the session was lost: it stays")
        return JSONResponse(
            {"ok": False, "detail": "The agent's program did not answer."}, status_code=503)
    if not ok:
        pasted.remove(paths)      # the session said plainly that nothing was delivered: none stays
    return {"ok": ok, "detail": detail, "pictures": len(paths) if ok else 0}


async def start_with_files(pool: Any, body: Any) -> dict[str, Any] | JSONResponse:
    """Start an agent that does not run, with pictures and documents together with the words: the
    files are saved in the agent's own folder (known before the start), their places go into the
    words that the start sends, and they are taken away only when the start surely did not happen.
    Files alone start it as well: the list of them is then the message."""
    from src.orchestrator import home_start, pasted, workspace_trust

    try:
        blobs = [base64.b64decode(str(p), validate=True) for p in (body.pictures or [])]
        names = [str(n)[:200] for n in (body.names or [""] * len(blobs))]
        kinds = [str(k) for k in (body.kinds or ["image"] * len(blobs))]
    except (ValueError, binascii.Error):
        return {"ok": False, "detail": "The file could not be read."}
    if len(names) != len(blobs) or len(kinds) != len(blobs) \
            or any(k not in ("image", "document") for k in kinds):
        return {"ok": False, "detail": "The files could not be read."}
    numbers = _numbers(body.numbers, kinds)
    for blob, name, want, n in zip(blobs, names, kinds, numbers, strict=True):
        try:
            pasted.check(blob, name, want)
        except pasted.Refused as why:
            return {"ok": False, "detail": _refusal(why, _label(want, n, name))}
    if body.allow_keys is not True and (ask := _ask_about_keys(names, blobs, kinds, numbers)):
        return {"ok": False, "ask": "keys", "detail": ask}
    ident = await home_start._seat_id(pool, body.seat)
    if ident is None:
        return {"ok": False, "detail": "There is no such agent."}
    folders = [d for d in await workspace_trust.seat_dirs(pool, ident)
               if await asyncio.to_thread(Path(d).is_dir)]
    if not folders:
        return {"ok": False, "detail": "That agent has no folder to keep the files in."}
    try:
        paths = pasted.save(folders[0], blobs, names, kinds)
    except pasted.Refused as why:
        return {"ok": False, "detail": str(why)}
    try:
        out: dict[str, Any] = await home_start.start(
            pool, body.seat, _words(body.text or "", paths, numbers, kinds))
    except Exception:
        # the start did not answer: whether it happened is not known, so the files stay
        log.exception("an agent was started with files and the answer was lost: they stay")
        return JSONResponse({"ok": False, "detail": "The start did not answer."}, status_code=503)
    if not out.get("ok") and out.get("status") != "already-live":
        pasted.remove(paths)      # nothing was started and nothing was delivered: none stays
    return out
