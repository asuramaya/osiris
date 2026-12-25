"""Merging two duplicates from the console: the plan first, then one click, then Undo.

Nothing here merges by itself. `GET /merge/plan` only reads: what each record is, what the merge
would do and how to undo it. `POST /merge/do` carries out ONE pair that a person chose and read the
plan for, through the merge path that already exists (an agent, seat or project goes through the
fold code with its own refusals; anything else is one reversible merge event). `POST /merge/undo`
puts the folded record back. No bulk form exists. Only a page of this console on this machine may
call any of it."""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from src.actions.core import ActionError, Actions
from src.api.deps import get_pool
from src.api.read_guard import from_this_machine
from src.ontology.labels import fetch_label_props, resolve_label

router = APIRouter()
OPERATOR = "analyst:operator"
FOLDED = {"Agent", "Seat", "SoftwareProject"}  # these go through the fold code, with its refusals
# PEOPLE ARE NEVER MERGED FROM HERE (constitution 1, and the standing ruling that the console
# may only say two people are not the same). TO PUT THE PERSON MERGE BACK, only on an operator
# ruling: empty NOT_FROM_HERE; add to _result() the line "These are people. Nothing merges them
# unless you do it here, by hand."; and flip
# tests/test_merge_ui.py::test_people_are_never_merged_from_the_console.
NOT_FROM_HERE = {"Person"}
PERSON_WORDS = ("These are people. A person is never merged from here: a possible match "
                "can only be marked as not the same, and a merge goes through review.")


class MergeBody(BaseModel):
    winner: str
    loser: str
    because: str = ""
    candidate: int | None = None


class UndoBody(BaseModel):
    loser: str
    because: str = ""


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


def _refuse(why: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "detail": why}, status_code=code)


def _id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError):
        return None


_KIND = {"SoftwareProject": "project", "Thread": "thread"}


def _kind(t: str) -> str:
    return _KIND.get(t) or "".join(" " + c.lower() if c.isupper() else c for c in t).strip()


async def _side(pool: asyncpg.Pool, oid: uuid.UUID) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        "SELECT id, type, canonical, status, merged_into FROM objects WHERE id=$1", oid)
    if row is None:
        return None
    labels = await fetch_label_props(pool, [oid])
    label = resolve_label(row["type"], labels.get(oid, {}), row["canonical"]).label
    if row["type"] == "SoftwareProject":
        label = str(row["canonical"]).removeprefix("repo:")
    props = {r["name"]: r["v"] for r in await pool.fetch(
        "SELECT DISTINCT ON (name) name, value #>> '{}' AS v FROM current_assertions "
        "WHERE object_id=$1 AND name IN "
        "('summary','corrected_summary','status','rationale','imported_from') "
        "ORDER BY name, confidence DESC NULLS LAST, observed_at DESC, id DESC", oid)}
    text = props.get("corrected_summary") or props.get("summary") or props.get("rationale") or ""
    state = ("merged" if row["status"] == "merged" else
             "from a file" if "imported_from" in props else
             "closed" if row["type"] == "Thread" and props.get("status", "open") != "open" else
             "open" if row["type"] == "Thread" else "active")
    return {
        "id": str(oid), "type": row["type"], "kind": _kind(row["type"]),
        "canonical": row["canonical"],
        "label": " ".join(label.split())[:160], "text": " ".join(text.split())[:300],
        "state": state,
        "links": await pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) "
            "AND (valid_until IS NULL OR valid_until > now())", oid),
        "facts": await pool.fetchval(
            "SELECT count(DISTINCT name) FROM current_assertions WHERE object_id=$1", oid),
        "status": row["status"],
    }


def _short(label: str, n: int = 70) -> str:
    return label if len(label) <= n else label[: n - 1].rsplit(" ", 1)[0] + "…"


def _result(w: dict[str, Any], lo: dict[str, Any], fold: bool) -> list[str]:
    lines = [f"“{_short(w['label'])}” stays. “{_short(lo['label'])}” is folded into it and stops "
             f"showing in lists and search.",
             f"The {lo['links']} links and {lo['facts']} facts of the folded {lo['kind']} stay "
             f"on record and are read as belonging to the one that stays. Nothing is deleted."]
    if fold:
        lines.append("Because this is an agent, seat or project, its mail, threads and sessions "
                     "move over to the one that stays.")
    if lo["type"] == "Thread" and lo["state"] == "open" and w["state"] == "closed":
        lines.append("The one that stays is closed, so the open one leaves your list without "
                     "being done.")
    return lines


@router.get("/merge/plan", response_model=None)
async def plan(
    request: Request, winner: str, loser: str, p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """What each one is, what merging would do, and how to undo it. Writes nothing."""
    if (denied := _guard(request, reading=True)) is not None:
        return denied
    w_id, l_id = _id(winner), _id(loser)
    if w_id is None or l_id is None:
        return _refuse("Those are not two records.")
    w, lo = await _side(p, w_id), await _side(p, l_id)
    if w is None or lo is None:
        return _refuse("One of them no longer exists.", 404)
    out: dict[str, Any] = {"ok": True, "winner": w, "loser": lo, "refused": None,
                           "needs_reason": w["type"] in FOLDED}
    if w_id == l_id:
        out["refused"] = "That is the same record twice."
    elif w["type"] != lo["type"]:
        out["refused"] = (f"One is a {w['kind']} and the other is a {lo['kind']}. Only two of "
                          "the same kind are ever merged.")
    elif "merged" in (w["status"], lo["status"]):
        out["refused"] = "One of them was already merged into something else."
    elif w["type"] in NOT_FROM_HERE:
        out["refused"] = PERSON_WORDS
    out["result"] = _result(w, lo, w["type"] in FOLDED)
    out["undo"] = ("Right after, press Undo. Later, “unmerge” puts the folded record back as its "
                   "own. Either way the merge stays in the history.")
    return out


@router.post("/merge/do", response_model=None)
async def do(
    request: Request, body: MergeBody, p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """Merge ONE pair the person chose. The same refusals as the plan, checked again here."""
    if (denied := _guard(request, reading=False)) is not None:
        return denied
    w_id, l_id = _id(body.winner), _id(body.loser)
    if w_id is None or l_id is None:
        return _refuse("Those are not two records.")
    w, lo = await _side(p, w_id), await _side(p, l_id)
    if w is None or lo is None:
        return _refuse("One of them no longer exists.", 404)
    if w["type"] in NOT_FROM_HERE and w["type"] == lo["type"]:
        return _refuse(PERSON_WORDS)
    if w_id == l_id or w["type"] != lo["type"] or "merged" in (w["status"], lo["status"]):
        return _refuse("These two cannot be merged (see the plan).")
    because = body.because.strip()
    acts = Actions(p)
    if w["type"] in FOLDED:
        if not because:
            return _refuse("Say why these are the same before merging them.")
        from src.orchestrator.merge import merge

        res = await merge(acts, dupe=lo["canonical"], into=w["canonical"], evidence=because,
                          actor=OPERATOR)
        if res.get("error"):
            return _refuse(str(res["error"]))
    else:
        try:
            await acts.merge_objects(w_id, l_id, because or "Merged by hand from the console",
                                     OPERATOR)
        except ActionError as exc:
            return _refuse(str(exc))
    if body.candidate is not None:
        await p.execute(
            "UPDATE merge_candidates SET resolved='merged', resolved_by=$2, resolved_at=now() "
            "WHERE id=$1 AND resolved IS NULL AND ((a_id=$3 AND b_id=$4) OR (a_id=$4 AND b_id=$3))",
            body.candidate, OPERATOR, w_id, l_id)
    return {"ok": True, "detail": f"“{_short(lo['label'])}” is now part of “{_short(w['label'])}”.",
            "winner": w["id"], "loser": lo["id"]}


@router.post("/merge/undo", response_model=None)
async def undo(
    request: Request, body: UndoBody, p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """Put one folded record back."""
    if (denied := _guard(request, reading=False)) is not None:
        return denied
    l_id = _id(body.loser)
    lo = await _side(p, l_id) if l_id else None
    if lo is None or l_id is None:
        return _refuse("That record no longer exists.", 404)
    if lo["status"] != "merged":
        return _refuse("That one is not merged.")
    because = body.because.strip() or "Undone from the console"
    if lo["type"] in FOLDED:
        from src.orchestrator.merge import unmerge

        res = await unmerge(Actions(p), dupe=lo["canonical"], because=because, actor=OPERATOR,
                            execute=True)
        if res.get("error"):
            return _refuse(str(res["error"]))
    else:
        try:
            await Actions(p).unmerge_objects(l_id, because, OPERATOR)
        except ActionError as exc:
            return _refuse(str(exc))
    return {"ok": True, "detail": f"“{_short(lo['label'])}” is back on its own."}
