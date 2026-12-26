"""What a person can recognise about each side of a possible duplicate.

A pair used to read "agent:667ed448-ii and agent:2618cd42-ii": the records' own names. This says
whose session each side is (its seat or name), which project, when it began and was last active,
how many things it wrote, and which model; if both sides then read the same, it says what differs.
Read only, one batch of queries for all pairs. A label with an internal id never shows."""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import asyncpg

INTERNAL = re.compile(
    r"\b(?:agent|seat|principal|repo|thread|dev|decision|person|practice):\S*|"
    r"\b[0-9a-f]{8}(?:-[0-9a-z]{1,6})?\b", re.I)
SOUL = re.compile(r"agent:(?:seat-)?[0-9a-f]{8}(?:-[0-9a-z]+)?")


def is_internal(text: str) -> bool:
    return bool(INTERNAL.search(text or ""))


def day(d: datetime | None) -> str:
    return f"{d.day} {d.strftime('%b %Y')}" if d else "not recorded"


def things(n: int) -> str:
    return "wrote nothing of its own" if n == 0 else f"wrote {n} thing{'s' if n != 1 else ''}"


async def _seats(pool: asyncpg.Pool, ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """{agent record: the name of the seat it holds, or held last}."""
    return {r["agent"]: r["handle"] for r in await pool.fetch(
        "SELECT DISTINCT ON (l.from_id) l.from_id AS agent, h.value #>> '{}' AS handle "
        "FROM links l JOIN current_assertions h ON h.object_id=l.to_id AND h.name='handle' "
        "WHERE l.type='holds' AND l.from_id = ANY($1::uuid[]) "
        "ORDER BY l.from_id, (l.valid_until IS NULL) DESC, l.first_seen DESC", ids)}


async def agents(pool: asyncpg.Pool, canonicals: list[str]) -> dict[str, dict[str, Any]]:
    """Facts for agent records, by canonical: who, project, model, began, last, wrote."""
    if not canonicals:
        return {}
    objs = {r["canonical"]: r for r in await pool.fetch(
        "SELECT id, canonical, created_at FROM objects WHERE canonical = ANY($1::text[])",
        canonicals)}
    ids = [r["id"] for r in objs.values()]
    props: dict[uuid.UUID, dict[str, str]] = {}
    for r in await pool.fetch(
            "SELECT DISTINCT ON (a.object_id, a.name) a.object_id, a.name, a.value #>> '{}' AS v "
            "FROM current_assertions a WHERE a.object_id = ANY($1::uuid[]) AND a.name IN "
            "('handle','name','project','source_model','cwd') "
            "ORDER BY a.object_id, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC", ids):
        props.setdefault(r["object_id"], {})[r["name"]] = r["v"]
    seats = await _seats(pool, ids)
    works = {r["agent"]: r["project"] for r in await pool.fetch(
        "SELECT DISTINCT ON (l.from_id) l.from_id AS agent, t.canonical AS project FROM links l "
        "JOIN objects t ON t.id=l.to_id WHERE l.type='works_in' AND l.from_id = ANY($1::uuid[]) "
        "ORDER BY l.from_id, l.first_seen DESC", ids)}
    seen = {r["agent_id"]: r["last"] for r in await pool.fetch(
        "SELECT agent_id, max(last_seen) AS last FROM agent_mounts "
        "WHERE agent_id = ANY($1::text[]) GROUP BY agent_id", canonicals)}
    for r in await pool.fetch(      # no mount on record: when it last wrote anything at all
            "SELECT source_id, max(observed_at) AS last FROM assertions "
            "WHERE source_id = ANY($1::text[]) GROUP BY source_id", canonicals):
        seen.setdefault(r["source_id"], r["last"])
    wrote = {r["source_id"]: int(r["n"]) for r in await pool.fetch(
        "SELECT a.source_id, count(*) AS n FROM assertions a JOIN objects o "
        "ON o.canonical=a.source_id WHERE a.source_id = ANY($1::text[]) AND a.object_id <> o.id "
        "GROUP BY a.source_id", canonicals)}
    out: dict[str, dict[str, Any]] = {}
    for c, o in objs.items():
        p = props.get(o["id"], {})
        who = seats.get(o["id"]) or p.get("handle")
        proj = p.get("project") or (works.get(o["id"]) or "").removeprefix("repo:") or None
        model = p.get("source_model")
        out[c] = {"who": who, "named": bool(who), "project": proj, "model": model,
                  "began": o["created_at"], "last": seen.get(c), "wrote": wrote.get(c, 0),
                  "cwd": p.get("cwd"), "seat": o["id"] in seats}
    return out


def agent_side(oid: str, canonical: str, f: dict[str, Any] | None) -> dict[str, Any]:
    """One side, in words a person recognises. `f` is agents()[canonical] (None: unknown)."""
    f = f or {}
    who = f.get("who") or ("an unnamed " + (f["model"] + " " if f.get("model") else "") + "session")
    lines = [("The seat " if f.get("seat") else "") + who + (
        f", project {f['project']}" if f.get("project") else ", no project recorded")]
    lines.append(f"Began {day(f.get('began'))}, last active {day(f.get('last'))}")
    lines.append(things(int(f.get("wrote") or 0)).capitalize()
                 + (f", on {f['model']}" if f.get("model") else ""))
    return {"id": oid, "kind": "agent", "type": "Agent", "label": who, "lines": lines,
            "facts": {"who": f.get("who") or "an unnamed session",
                      "project": f.get("project") or "", "model": f.get("model") or "",
                      "began": day(f.get("began")), "last": day(f.get("last")),
                      "wrote": int(f.get("wrote") or 0)}}


def plain_side(oid: str, kind: str, label: str, type_: str,
               began: datetime | None) -> dict[str, Any]:
    m = re.match(r"^(?:dev|person|org|email):(.+)$", label or "")
    if m and not is_internal(m.group(1)):
        label = m.group(1)
    name = label if label and not is_internal(label) else f"an unnamed {kind}"
    return {"id": oid, "kind": kind, "type": type_, "label": name,
            "lines": [f"A {kind} called {name}" if not name.startswith("an unnamed") else name,
                      f"Recorded {day(began)}"], "facts": {"who": name, "began": day(began)}}


def differs(a: dict[str, Any], b: dict[str, Any]) -> str:
    """When both sides read the same by name and project, what is different about them."""
    fa, fb = a.get("facts") or {}, b.get("facts") or {}
    if (fa.get("who"), fa.get("project")) != (fb.get("who"), fb.get("project")):
        return ""
    bits = []
    for key, words in (("began", "when it began"), ("last", "when it was last active"),
                       ("model", "the model"), ("wrote", "how much it wrote")):
        if fa.get(key) != fb.get(key):
            one, two = fa.get(key) or "not recorded", fb.get(key) or "not recorded"
            bits.append(f"{words} ({one} and {two})")
    return ("They read the same by name and project. They differ in " + ", ".join(bits) + "."
            if bits else "They read the same in every way recorded here.")


GROUPS = {
    "view": "look like another view of the same session",
    "check": "several agents work there, check by hand",
    "probably": "probably that one",
}


def group_of(reasons: dict[str, Any], score: float) -> str | None:
    kind, cls = reasons.get("kind"), reasons.get("class")
    if kind != "agent-fold":
        return None
    if cls == "view-alias":
        return "view"
    if cls in ("charter-match", "restart-mint"):
        return "check" if score < 0.7 else "probably"
    return None


def souls_in(signals: list[str], skip: set[str]) -> list[str]:
    """The agents a 'check by hand' signal lists, once each, without the pair's own two."""
    roots = dict.fromkeys(m for s in signals for m in SOUL.findall(str(s)))
    return [r for r in roots if not any(r == k or k.startswith(r + "-") for k in skip)]


async def names_of(pool: asyncpg.Pool, roots: list[str]) -> dict[str, str]:
    """{root: name} for every agent listed on the page, all in one read: the name its newest
    generation goes by (its seat's first, then its own). One without a name is left out."""
    if not roots:
        return {}
    # '.' is the letter after '-', so the two bounds hold exactly what begins with "root-"
    newest = {r["root"]: r["id"] for r in await pool.fetch(
        "SELECT w.root, n.id FROM unnest($1::text[]) AS w(root) CROSS JOIN LATERAL ("
        " SELECT id FROM (SELECT id, created_at FROM objects "
        "  WHERE type='Agent' AND canonical = w.root "
        "  UNION ALL SELECT id, created_at FROM objects WHERE type='Agent' "
        "  AND canonical ~>=~ (w.root || '-') AND canonical ~<~ (w.root || '.')) g "
        " ORDER BY created_at DESC LIMIT 1) n", list(dict.fromkeys(roots)))}
    ids = list(set(newest.values()))
    own = {r["object_id"]: r["who"] for r in await pool.fetch(
        "SELECT DISTINCT ON (a.object_id) a.object_id, a.value #>> '{}' AS who "
        "FROM current_assertions a WHERE a.object_id = ANY($1::uuid[]) AND a.name='handle' "
        "ORDER BY a.object_id, a.confidence DESC, a.observed_at DESC, a.id DESC", ids)}
    seats = await _seats(pool, ids)
    return {root: who for root, oid in newest.items() if (who := seats.get(oid) or own.get(oid))}


def check_sentence(project: str | None, cwd: str | None, names: list[str]) -> str:
    folder = "/".join(str(cwd).rstrip("/").split("/")[-2:]) if cwd else ""
    where = (f"It started in the folder {folder}" if folder else "It started in a folder") + (
        f" of the project {project}" if project else "")
    if not names:
        return where + ". Check which agent it was; if none, it is not the same one."
    return (f"{where}, where these agents work: {', '.join(names)}. "
            "Check which of them it was; if none, it is not the same one.")
