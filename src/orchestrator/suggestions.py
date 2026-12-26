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
    """Each pair with both sides in words a person recognises (see duplicate_words.py), the
    reason in plain words, its group, and for the check-by-hand ones what there is to check."""
    import json

    from src.api.merge_words import plain_reason
    from src.ontology.labels import fetch_label_props, resolve_label
    from src.ontology.resolution import review_tray
    from src.orchestrator import duplicate_words as dw

    def coerce(v: Any) -> Any:
        return json.loads(v) if isinstance(v, str) else v

    tray = await review_tray(pool)
    ids = [x for c in tray for x in (c["a_id"], c["b_id"])]
    info = {r["id"]: r for r in await pool.fetch(
        "SELECT id, type, canonical, created_at FROM objects WHERE id = ANY($1::uuid[])", ids)}
    agent_names = [info[i]["canonical"] for i in ids if i in info and info[i]["type"] == "Agent"]
    facts = await dw.agents(pool, agent_names)
    others = [i for i in ids if i in info and info[i]["type"] != "Agent"]
    labels = await fetch_label_props(pool, others)
    # the agents each check-by-hand pair lists: gathered first, so all their names are one read
    why = {c["id"]: coerce(c["reasons"]) or {} for c in tray}
    listed = {c["id"]: dw.souls_in(
        why[c["id"]].get("signals") or [],
        {str(why[c["id"]].get("dupe")), str(why[c["id"]].get("into"))})
        for c in tray if dw.group_of(why[c["id"]], float(c["score"])) == "check"}
    called = await dw.names_of(pool, [r for roots in listed.values() for r in roots])
    out = []
    for c in tray:
        reasons = why[c["id"]]
        sides = []
        for oid in (c["a_id"], c["b_id"]):
            o = info.get(oid)
            if o is None:
                sides.append(dw.plain_side(str(oid), "record", "", "?", None))
            elif o["type"] == "Agent":
                sides.append(dw.agent_side(str(oid), o["canonical"], facts.get(o["canonical"])))
            else:
                label = resolve_label(o["type"], labels.get(oid, {}), o["canonical"]).label
                sides.append(dw.plain_side(str(oid), kind_words(o["type"]), label,
                                           o["type"], o["created_at"]))
        a, b = sides
        reason = plain_reason(reasons, float(c["score"]))
        if dw.is_internal(reason):
            reason = "They look like records of one thing."
        group = dw.group_of(reasons, float(c["score"]))
        check = ""
        if group == "check":
            dupe = reasons.get("dupe") or ""
            f = facts.get(dupe) or {}
            names = list(dict.fromkeys(
                called.get(r, "an agent with no name") for r in listed[c["id"]]))
            check = dw.check_sentence(f.get("project"), f.get("cwd"), names)
        out.append({
            "source": DUPLICATE, "id": str(c["id"]), "candidate": int(c["id"]),
            "title": f"{a['label']} and {b['label']}", "plain": reason,
            "group": group, "group_words": dw.GROUPS.get(group or ""), "check": check,
            "differs": dw.differs(a, b), "a": a, "b": b,
            "person": "Person" in (a.get("type"), b.get("type")), "project": None})
    out.sort(key=lambda d: (list(dw.GROUPS).index(str(d["group"])) if d["group"] else 99,
                            d["candidate"]))
    return out


async def count_waiting(
    pool: asyncpg.Pool, kind: str, state: dict[str, dict[str, Any]],
) -> int | None:
    """How many of a kind wait, WITHOUT reading their words: the exact number the full read would
    leave on the list, or None when it cannot be known without reading them (a child put off or
    handed back has to be compared with its own words). The first answer of Needs you gives this
    count; the words are read when the row is opened."""
    if kind == NOTE:
        from src.orchestrator.proposal_queue import pending

        ids = [str(p["ref"]) for p in await pending(pool)]
    else:
        from src.ontology.resolution import review_tray

        ids = [str(c["id"]) for c in await review_tray(pool)]
    if any(f"{kind}:{i}" in state for i in ids):
        return None
    return len(ids)


def folded_count(kind: str, n: int) -> dict[str, Any] | None:
    """The row with its count only: `children_pending` says the words are read when it opens."""
    row = folded(kind, [{}] * n)
    if row is None:
        return None
    row["children"] = []
    row["children_pending"] = True
    row["count"] = n
    return row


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
