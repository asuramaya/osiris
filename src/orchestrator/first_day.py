# ruff: noqa: E501
"""What a newcomer's console shows: the programs that worked here, and what they wrote.

A small install has no seats and no live agent list: the Agents page has nothing to open, though work was
done. This reads the decisions and promises themselves, with which program and model wrote each, so the page
can show the open handoff first, then the open promises, then the decisions. `small` is true while no seat
was ever held in this graph; the large installation keeps its page exactly as it is.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import asyncpg

from src.installer import FIRST_SENTENCE, connect_lines
from src.missing import RUN
from src.orchestrator import open_format
from src.orchestrator.recall import _written_by, recall

SETUP = "agent:setup"   # osiris setup writes the first decision itself: not a program that worked here
LIMITS = {"handoff": 10, "promise": 20, "decision": 40}   # entries read for each group, newest first; the rest is counted

_ROWS = """
WITH x AS (
SELECT o.id, o.type, p.canonical AS project, f.observed_at AS written_at, f.source_id AS author,
 (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='summary'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS summary,
 (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='kind'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS kind,
 (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='status'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS status,
 (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='is_handoff'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS handoff,
 (SELECT s.value FROM current_assertions s WHERE s.object_id=o.id AND s.name='handoff_picked_up'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS took,
 (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='superseded_by'
  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS replaced_by,
 EXISTS (SELECT 1 FROM current_assertions s WHERE s.object_id=o.id AND s.name='retracted') AS withdrawn
FROM objects o
JOIN LATERAL (SELECT a.observed_at, a.source_id FROM assertions a WHERE a.object_id=o.id AND a.name='summary'
              ORDER BY a.observed_at, a.id LIMIT 1) f ON true
LEFT JOIN LATERAL (SELECT po.canonical FROM links l JOIN objects po ON po.id=l.to_id
                   WHERE l.from_id=o.id AND l.type='in_repo'
                   AND (l.valid_until IS NULL OR l.valid_until > now()) LIMIT 1) p ON true
WHERE o.status='active' AND o.type IN ('Decision', 'Thread')
  AND o.id = ANY($5::uuid[])
  AND f.source_id <> 'agent:setup'
  AND ($1::text IS NULL OR f.source_id = $1)
 
), g AS (
SELECT x.*, CASE WHEN withdrawn THEN NULL
                 WHEN replaced_by IS NOT NULL THEN CASE WHEN type = 'Decision' THEN 'decision' END
                 WHEN handoff = 'true' AND (type = 'Decision' OR COALESCE(status, 'open') = 'open') THEN 'handoff'
                 WHEN type = 'Thread' AND COALESCE(status, 'open') = 'open' THEN 'promise'
                 WHEN type = 'Decision' THEN 'decision' END AS grp
FROM x WHERE summary IS NOT NULL
), r AS (
SELECT g.*, row_number() OVER (PARTITION BY grp ORDER BY written_at DESC, id) AS n,
       count(*) OVER (PARTITION BY grp) AS total
FROM g WHERE grp IS NOT NULL
)
SELECT * FROM r WHERE n <= CASE grp WHEN 'handoff' THEN $2::int WHEN 'promise' THEN $3::int ELSE $4::int END
ORDER BY written_at DESC
"""


def _took(value: Any) -> str | None:
    """Who took a handoff on, as the page says it: the program, else the agent."""
    import json

    if value is None:
        return None
    got = json.loads(value) if isinstance(value, str) else dict(value)
    harness = got.get("harness")
    return str(harness).replace("-", " ").title() if harness else str(got.get("agent") or "") or None


def _program(who: dict[str, Any]) -> str:
    if who.get("agent") == SETUP:
        return "Osiris setup"
    if who.get("harness"):
        return str(who["harness"]).replace("-", " ").title()
    return "an unknown program"


BACKUP_COMMAND = f"{RUN} setup --backup"


def backup_state(home: Path | None = None) -> dict[str, Any]:
    """Whether this install has a copy of its records, when, and the one command that makes it. `show` is
    true only on an install made by `osiris setup` (it keeps setup.json) that has no copy yet: the
    operator's own computer has neither file and never gets the line. The line and its check come from
    this one function."""
    import json

    folder = (home or Path.home()) / ".local" / "state" / "osiris"
    made = (folder / "setup.json").is_file()
    at = None
    try:
        at = json.loads((folder / "last_copy.json").read_text()).get("at")
    except (OSError, ValueError, AttributeError):
        pass
    if at and not any((folder / "copies").glob("osiris-*.dump")):
        at = None        # the note says a copy was made, but no copy is there any more
    return {"show": made and not at, "exists": bool(at), "at": at, "command": BACKUP_COMMAND}


async def _candidates(pool: asyncpg.Pool, agent: str | None) -> tuple[list[Any], int]:
    """The entries worth reading in full, found without reading them all: every open handoff (they carry
    a marker nothing else does), every promise, and the newest decisions (of the picked program, when one
    is picked). Also how many decisions the page could show in all, so a cut says how much it cut."""
    marked = await pool.fetch(
        "SELECT DISTINCT a.object_id FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE a.name='is_handoff' AND a.value #>> '{}' = 'true' AND o.status='active' "
        "AND o.type IN ('Decision', 'Thread')")
    threads = await pool.fetch("SELECT id FROM objects WHERE type='Thread' AND status='active'")
    gone = ("EXISTS (SELECT 1 FROM current_assertions g WHERE g.object_id=o.id "
            "AND g.name = 'retracted')")
    if agent is None:
        newest = await pool.fetch(
            "SELECT id FROM objects WHERE type='Decision' AND status='active' "
            "ORDER BY created_at DESC LIMIT $1", LIMITS["decision"] * 4)
        total = int(await pool.fetchval(
            "SELECT (SELECT count(*) FROM objects WHERE type='Decision' AND status='active') - "
            "(SELECT count(DISTINCT o.id) FROM objects o JOIN current_assertions a ON a.object_id=o.id "
            " WHERE o.type='Decision' AND o.status='active' AND a.name = 'retracted') - "
            "(SELECT count(DISTINCT o.id) FROM objects o JOIN assertions a ON a.object_id=o.id "
            " AND a.name='summary' AND a.source_id=$1 WHERE o.type='Decision' AND o.status='active')",
            SETUP) or 0)
    else:   # one program's own newest, not the newest of everybody
        newest = await pool.fetch(
            "SELECT o.id FROM objects o JOIN assertions a ON a.object_id=o.id AND a.name='summary' "
            "AND a.source_id=$1 WHERE o.type='Decision' AND o.status='active' "
            "GROUP BY o.id, o.created_at ORDER BY o.created_at DESC LIMIT $2", agent, LIMITS["decision"] * 4)
        total = int(await pool.fetchval(
            "SELECT count(DISTINCT o.id) FROM objects o JOIN assertions a ON a.object_id=o.id "
            f"AND a.name='summary' AND a.source_id=$1 WHERE o.type='Decision' AND o.status='active' AND NOT {gone}",
            agent) or 0)
    ids = {r[0] for r in [*marked, *threads, *newest]}
    return list(ids), total


async def read_first_day(pool: asyncpg.Pool, *, mcp_url: str, agent: str | None = None) -> dict[str, Any]:
    """{small, connect, programs, handoffs, promises, decisions}; each entry says who wrote it."""
    seated = await pool.fetchval("SELECT EXISTS (SELECT 1 FROM links WHERE type='holds')")
    if seated:
        return {"small": False}
    candidates, decisions_total = await _candidates(pool, agent)
    entries: list[dict[str, Any]] = []
    more = {"handoff": 0, "promise": 0, "decision": 0}
    for r in await pool.fetch(_ROWS, agent, LIMITS["handoff"], LIMITS["promise"], LIMITS["decision"], candidates):
        if r["grp"] != "decision":   # these two groups were read whole: their totals are exact
            more[r["grp"]] = max(int(r["total"]) - LIMITS[r["grp"]], 0)
        who = await _written_by(pool, r["id"])
        entries.append({
            "id": str(r["id"])[:8], "uuid": str(r["id"]), "replaced_by_id": r["replaced_by"], "what": "promise" if r["type"] == "Thread" else "decision", "grp": r["grp"],
            "kind": r["kind"], "summary": r["summary"], "project": (r["project"] or "").removeprefix("repo:"),
            "at": r["written_at"].isoformat(), "agent": who.get("agent"),
            "program": _program(who), "model": who.get("model"), "picked_up": _took(r["took"])})
    marks = await open_format.imported_marks(pool, [e["uuid"] for e in entries])
    for e in entries:   # a record that came in from a file is not a program that worked here: say so
        if (m := marks.get(e["uuid"])) is not None:
            e["from_file"] = True
            e["program"] = f"from a file, says {m.get('claimed_by') or 'someone unnamed'}"
            e["model"] = None
    shown = sum(1 for e in entries if e["grp"] == "decision")
    handed = sum(1 for e in entries if e["grp"] == "handoff" and e["what"] == "decision") + more["handoff"]
    more["decision"] = max(decisions_total - handed - shown, 0)
    # promises that were kept: the Map's Promises tab counts every promise, this page's group only the open ones
    kept = int(await pool.fetchval(
        "SELECT count(*) FROM objects o WHERE o.type='Thread' AND o.status='active' AND "
        "(SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='status' "
        " ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) = 'resolved' "
        "AND ($1::text IS NULL OR EXISTS (SELECT 1 FROM assertions a WHERE a.object_id=o.id "
        " AND a.name='summary' AND a.source_id=$1))", agent) or 0)
    wanted = [e["replaced_by_id"] for e in entries if e.get("replaced_by_id")]
    names = {str(r["id"]): r["summary"] for r in await pool.fetch(
        "SELECT o.id, (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='summary' "
        " ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS summary "
        "FROM objects o WHERE o.id::text = ANY($1::text[])", wanted)} if wanted else {}
    short = [w for w in wanted if len(w) < 36]   # old records: only the beginning of the id
    for w in short:
        found = await pool.fetch("SELECT id FROM objects WHERE id::text LIKE $1 || '%' LIMIT 2", w)
        if len(found) == 1:
            names[w] = (await _named(pool, [found[0]["id"]]) or [{"summary": ""}])[0]["summary"]
    for e in entries:
        e["replaced_by"] = names.get(str(e.pop("replaced_by_id", None))) or None
    programs: dict[str, dict[str, Any]] = {}
    for e in (x for x in entries if not x.get("from_file")):   # newest first, so the first sighting is the latest
        key = str(e["agent"])
        got = programs.setdefault(key, {"agent": e["agent"], "program": e["program"], "model": e["model"],
                                        "project": e["project"], "at": e["at"], "count": 0})
        got["count"] += 1
    return {
        "small": True,
        "connect": connect_lines(mcp_url),
        "first_sentence": FIRST_SENTENCE,   # the one sentence setup itself ends with
        "backup": backup_state(),
        "programs": list(programs.values()),
        "handoffs": [e for e in entries if e["grp"] == "handoff"],
        "promises": [e for e in entries if e["grp"] == "promise"],
        "decisions": [e for e in entries if e["grp"] == "decision"],
        "more": {"handoffs": more["handoff"], "promises": more["promise"], "decisions": more["decision"]},
        "kept": kept,
    }


async def _named(pool: asyncpg.Pool, ids: list[Any]) -> list[dict[str, str]]:
    """{id (the short one), uuid, summary} for each object, in the order given. An id may be the whole
    one or, in old records, its beginning."""
    out = []
    for oid in ids:
        row = await pool.fetchrow(
            "SELECT o.id, (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id AND s.name='summary' "
            " ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1) AS summary FROM objects o "
            "WHERE o.id::text = $1::text OR (length($1::text) < 36 AND o.id::text LIKE $1::text || '%') LIMIT 1", str(oid))
        if row and row["summary"]:
            out.append({"id": str(row["id"])[:8], "uuid": str(row["id"]), "summary": row["summary"]})
    return out


async def read_item(pool: asyncpg.Pool, ref: str) -> dict[str, Any]:
    """The history of one record, in the order a person asks: what was decided, why, who said it and
    when, what it replaced and what replaced it, how a promise was kept and on what evidence, who took a
    handoff on. Only what exists is there; everything is read from properties and links."""
    got = await recall(pool, ref)
    if "error" in got:
        return {"error": got["error"]}
    oid = await pool.fetchval(
        "SELECT id FROM objects WHERE id::text LIKE $1 || '%' AND type IN ('Decision', 'Thread') LIMIT 1",
        str(got["id"]))
    who = got.get("written_by") or {}
    is_thread = got.get("type") == "Thread"
    replaced = await pool.fetch(   # a replaced decision carries `superseded_by` naming the one that replaced it
        "SELECT a.object_id FROM current_assertions a JOIN objects t ON t.id=a.object_id "
        "WHERE a.name='superseded_by' AND (a.value #>> '{}' = $1::text "
        " OR (length(a.value #>> '{}') BETWEEN 8 AND 35 AND $1::text LIKE (a.value #>> '{}') || '%'))", str(oid))
    replaced_by = got.get("superseded_by")
    kept: dict[str, Any] | None = None
    if is_thread and got.get("status") == "resolved":
        step = await pool.fetchrow(
            "SELECT source_id, observed_at FROM current_assertions WHERE object_id=$1 AND name='status' "
            "AND value #>> '{}' = 'resolved' ORDER BY observed_at DESC, id DESC LIMIT 1", oid)
        proof = await pool.fetch("SELECT to_id FROM links WHERE from_id=$1 AND type='resolved_by'", oid)
        kept = {"how": got.get("resolved_because"), "evidence_text": got.get("resolved_artifact"),
                "evidence": await _named(pool, [r["to_id"] for r in proof]),
                "by": step["source_id"] if step else None,
                "at": step["observed_at"].isoformat() if step else None}
    took_row = await pool.fetchrow(
        "SELECT value, observed_at FROM current_assertions WHERE object_id=$1 AND name='handoff_picked_up' "
        "ORDER BY observed_at DESC, id DESC LIMIT 1", oid)
    took = took_row["value"] if took_row else None
    grounds = await pool.fetch("SELECT to_id FROM links WHERE from_id=$1 AND type='grounded_by'", oid)
    mark = (await open_format.imported_marks(pool, [oid])).get(str(oid))
    from_file = None
    if mark is not None:
        read_in = await pool.fetchval(
            "SELECT observed_at FROM current_assertions WHERE object_id=$1 AND name='imported_from' "
            "ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1", oid)
        from_file = {"claimed_by": mark.get("claimed_by"), "at": read_in.isoformat() if read_in else None}
    return {
        "uuid": str(oid),
        "kind": "promise" if is_thread else ("handoff" if took is not None or got.get("is_handoff") == "true" else "decision"),
        "summary": got.get("summary"), "why": got.get("rationale"), "status": got.get("status"),
        "program": _program(who), "model": who.get("model"), "at": who.get("at"), "agent": who.get("agent"),
        "from_file": from_file,
        "replaced": await _named(pool, [r["object_id"] for r in replaced]),
        "replaced_by": await _named(pool, [replaced_by]) if replaced_by else [],
        "kept": kept, "picked_up": {"by": _took(took), "at": took_row["observed_at"].isoformat()} if took_row else None,
        "based_on": await _named(pool, [r["to_id"] for r in grounds]),
        "notes": [n.get("text") or n.get("note") or "" for n in got.get("notes") or []]}


async def programs_recent(pool: asyncpg.Pool, minutes: int = 10) -> int:
    """How many programs wrote anything in the last few minutes, from the graph: Claude Code counts once
    however many of its sessions wrote. An agent whose program nobody recorded counts as itself."""
    return int(await pool.fetchval(
        "SELECT count(DISTINCT COALESCE("
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "  JOIN assertions s ON s.object_id=a.object_id AND s.name='summary' AND s.source_id=w.source_id "
        "  WHERE a.name='written_harness' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1), "
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "  JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.canonical=w.source_id "
        "  WHERE a.name='harness' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1), "
        " w.source_id)) FROM (SELECT DISTINCT source_id FROM assertions WHERE source_id LIKE 'agent:%' AND source_id <> 'agent:setup' "
        " AND observed_at > now() - make_interval(mins => $1)) w", minutes) or 0)
