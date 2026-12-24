"""Filing suggestions and possible duplicates, as two folded rows of Needs you.

The miner proposes things to file and the matcher finds records that may be the same one; both
wait for a person. They are read from what already holds them (proposal_queue.pending, the merge
review tray) and shown as ONE row each ("14 notes to file", "3 possible duplicates"), so they
never drown the questions: each folded row counts as one everywhere the number is shown, and
opens in place into its children. Nothing here judges anything; the routes that do (POST
/proposals/judge, /proposals/reopen, /merge-candidates/{id}/resolve, the merge step) are the
person's own click. Read only.
"""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg

NOTE, DUPLICATE = "note", "duplicate"
_LINKS = {"in_repo": "under the project", "works_in": "as working in", "part_of": "as part of"}


def kind_words(t: str) -> str:
    return {"SoftwareProject": "project", "Thread": "thread"}.get(t) or "".join(
        " " + c.lower() if c.isupper() else c for c in str(t)).strip() or "record"


def stands_words(days_left: int) -> str:
    if days_left <= 0:
        return "It stands until the end of today."
    return f"It stands for {days_left} more day{'s' if days_left != 1 else ''}."


# The miner's own names for its reasons, in words. Any other one-word code says nothing to a reader
# and is left out; a reason already written as a sentence is kept.
_WHY = {
    "dominance": "it names that project far more often than any other",
    "author_tiebreak": "its author works on that project",
}


def why_words(signal: str) -> str:
    signal = signal.strip().rstrip(".")
    return _WHY.get(signal, signal if " " in signal else "")


def note_sentence(p: dict[str, Any]) -> str:
    """What would be filed where, and why, in one plain sentence."""
    kind = kind_words(p.get("type") or "")
    title = str(p.get("title") or "this").strip()
    target = str(p.get("target") or "").strip()
    why = why_words(str(p.get("signal") or ""))
    if p.get("link") == "create" or target in ("", "(new)"):
        what = f"Add {kind} “{title}” as a new record"
    else:
        how = _LINKS.get(str(p.get("link")), str(p.get("link") or "to").replace("_", " "))
        what = f"File {kind} “{title}” {how} {target}"
    return what + (f", because {why[0].lower() + why[1:]}." if why else ".")


async def _label(pool: asyncpg.Pool, oid: uuid.UUID) -> dict[str, str]:
    from src.ontology.labels import fetch_label_props, resolve_label

    r = await pool.fetchrow("SELECT type, canonical FROM objects WHERE id=$1", oid)
    if r is None:
        return {"label": "a record that is gone", "type": "record"}
    props = (await fetch_label_props(pool, [oid])).get(oid, {})
    return {"label": resolve_label(r["type"], props, r["canonical"]).label, "type": r["type"]}


async def read_notes(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    from src.orchestrator.proposal_queue import pending

    out = []
    for p in await pending(pool):
        out.append({
            "source": NOTE, "id": p["ref"], "ref": p["ref"], "title": note_sentence(p),
            "stands": stands_words(int(p["days_left"])), "days_left": int(p["days_left"]),
            "project": p["target"] if p["target"] not in ("", "(new)") else None,
            "expires_at": p["expires_at"], "handle": p.get("handle")})
    return out


async def read_duplicates(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    from src.api.merge_words import plain_reason
    from src.ontology.resolution import review_tray

    def coerce(v: Any) -> Any:
        import json
        return json.loads(v) if isinstance(v, str) else v

    out = []
    for c in await review_tray(pool):
        a, b = await _label(pool, c["a_id"]), await _label(pool, c["b_id"])
        reasons = coerce(c["reasons"]) or {}
        out.append({
            "source": DUPLICATE, "id": str(c["id"]), "candidate": int(c["id"]),
            "title": f"{a['label']} and {b['label']}",
            "plain": plain_reason(reasons, float(c["score"])),
            "a": {"id": str(c["a_id"]), "label": a["label"], "kind": kind_words(a["type"]),
                  "type": a["type"]},
            "b": {"id": str(c["b_id"]), "label": b["label"], "kind": kind_words(b["type"]),
                  "type": b["type"]},
            "person": "Person" in (a["type"], b["type"]), "project": None})
    return out


def folded(kind: str, children: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The one row for a kind, or None when nothing waits. It counts once."""
    n = len(children)
    if not n:
        return None
    title = (f"{n} note{'s' if n != 1 else ''} to file" if kind == NOTE
             else f"{n} possible duplicate{'s' if n != 1 else ''}")
    return {"source": f"{kind}s", "id": f"{kind}s", "title": title, "text": "", "project": None,
            "who": None, "since": None, "label": "To decide", "acts": [], "via": None,
            "folded": True, "children": children, "default_owner": False}
