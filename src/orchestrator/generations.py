"""generations: how many layers an agent's onion has. One honest read, no repair.

THE NUMBER (settled 2026-12-24 after counting the live graph): a generation is the
ordinal of a holder among the DISTINCT holders of
its seat, in the order they first held it, plus the offset the earliest stored
`seat_generation` proves. One holder counts once even if it held the seat twice: it is the
same mind. Three other numbers exist and none is the true one: the roman or `-gN` suffix of
the id (restarts when a line changes root, skips holders that never held the seat), the
stored `seat_generation` (a copy of a counter at mint time: it repeats and lags), and the
length of the `succeeded_from` walk (one conversation's share only). They are left as they
are; this module only reads.

THE OFFSET: history from before the seat's `holds` links began has no rows. The earliest
holder that still carries a stored number proves how many came before it
(`stored - ordinal`, never below 0). The lineage says so as one honest line and never
invents rows, and every number says when it rests on an offset.
"""
from __future__ import annotations

import asyncio
from typing import Any

import asyncpg

from src.orchestrator.line_title import line_title

PAGE = 20
MAX_PAGE = 100

# why a generation began, in plain words (what the stored `minted_because` says)
_BEGAN = (
    ("backfill:", ""),
    ("compaction", "condensed"),
    ("harness compaction", "condensed"),
    ("model-succession", "model changed"),
    ("live-swap", "model changed"),
    ("context-clear", "new conversation"),
    ("office-birth", "new conversation"),
    ("launch_seat", "new conversation"),
    ("reanimation-of-retired", "taken over"),
)



def _note(handoff: str | None, headline: str | None) -> str:
    """The title of a generation's handoff (line_title.py); a system-made one has none."""
    if not handoff or handoff.strip().upper().startswith("MACHINE-MINTED"):
        return ""
    return line_title(handoff, headline, limit=150)

def began_words(minted_because: str | None, model_changed: bool, harness_changed: bool) -> str:
    """Why a generation began. What was SEEN (another model, another harness than the one
    before) outranks what was said; unknown reasons stay unknown rather than guessed."""
    if harness_changed:
        return "harness changed"
    if model_changed:
        return "model changed"
    text = (minted_because or "").strip()
    while text.startswith("backfill:"):
        text = text[len("backfill:"):]
    for key, words in _BEGAN:
        if key and text.startswith(key):
            return words
    return "not recorded" if not text else "new conversation"


async def seat_holders(pool: asyncpg.Pool, seat: str) -> list[dict[str, Any]]:
    """The seat's distinct holders, oldest first by FIRST hold. A holder that held the seat
    twice is one row: from its first hold, to its last end (None while it holds now)."""
    rows = await pool.fetch(
        "SELECT f.canonical AS agent, min(l.first_seen) AS since, "
        " bool_or(l.valid_until IS NULL) AS holds_now, max(l.valid_until) AS until, "
        " count(*) AS stints, min(l.id) AS first_link "
        "FROM links l JOIN objects f ON f.id=l.from_id JOIN objects s ON s.id=l.to_id "
        "WHERE s.canonical=$1 AND l.type='holds' GROUP BY f.canonical "
        "ORDER BY min(l.first_seen), min(l.id)", seat)
    return [dict(r) for r in rows]


async def _props(pool: asyncpg.Pool, agents: list[str]) -> dict[str, dict[str, str]]:
    """The few current properties the read needs, for many agents in one query."""
    if not agents:
        return {}
    rows = await pool.fetch(
        "SELECT DISTINCT ON (o.canonical, a.name) o.canonical AS c, a.name AS n, "
        " a.value #>> '{}' AS v FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical = ANY($1::text[]) AND a.name IN "
        " ('seat_generation','minted_because','source_model','harness','session') "
        "ORDER BY o.canonical, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC",
        agents)
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        out.setdefault(r["c"], {})[r["n"]] = r["v"]
    return out


def offset_from(holders: list[dict[str, Any]], props: dict[str, dict[str, str]]) -> int:
    """What the earliest still-numbered holder proves about the generations before the
    seat's holds links began. Never below 0: a stored number BELOW the ordinal is drift,
    not history."""
    for i, h in enumerate(holders):
        raw = props.get(h["agent"], {}).get("seat_generation")
        if raw and str(raw).isdigit():
            return max(0, int(raw) - (i + 1))
    return 0


async def _seat_of_agent(pool: asyncpg.Pool, agent: str) -> str | None:
    seat = await pool.fetchval(
        "SELECT s.canonical FROM links l JOIN objects f ON f.id=l.from_id "
        "JOIN objects s ON s.id=l.to_id WHERE f.canonical=$1 AND l.type='holds' "
        "ORDER BY (l.valid_until IS NULL) DESC, l.first_seen DESC LIMIT 1", agent)
    return str(seat) if seat else None


async def running_generations(pool: asyncpg.Pool, agents: list[str]) -> dict[str, dict[str, Any]]:
    """For each agent id: its generation on its seat, or nothing when it never held one.
    {agent: {"generation": int, "seat": str, "offset": int, "counted": int,
    "rests_on_offset": bool}}. One read per distinct seat, not per agent."""
    out: dict[str, dict[str, Any]] = {}
    seats: dict[str, list[str]] = {}
    # every agent's seat in ONE read (the same pick as `_seat_of_agent`: a hold still running
    # first, then the newest), where it was one read per agent
    unique = list(dict.fromkeys(agents))
    for r in await pool.fetch(
            "SELECT DISTINCT ON (f.canonical) f.canonical AS agent, s.canonical AS seat "
            "FROM links l JOIN objects f ON f.id=l.from_id JOIN objects s ON s.id=l.to_id "
            "WHERE f.canonical = ANY($1::text[]) AND l.type='holds' "
            "ORDER BY f.canonical, (l.valid_until IS NULL) DESC, l.first_seen DESC", unique):
        seats.setdefault(str(r["seat"]), []).append(str(r["agent"]))

    async def one(seat: str, members: list[str]) -> list[tuple[str, dict[str, Any]]]:
        holders = await seat_holders(pool, seat)
        props = await _props(pool, [h["agent"] for h in holders])
        off = offset_from(holders, props)
        ordinal = {h["agent"]: i + 1 for i, h in enumerate(holders)}
        return [(a, {"generation": ordinal[a] + off, "seat": seat, "offset": off,
                     "counted": ordinal[a], "rests_on_offset": off > 0})
                for a in members if a in ordinal]

    for rows in await asyncio.gather(*(one(s, m) for s, m in seats.items())):
        out.update(rows)
    return out


async def _handoffs(pool: asyncpg.Pool, agents: list[str]) -> dict[str, tuple[str, str | None]]:
    """The handoff note each agent left, if any: the record it marked is_handoff=true,
    most recent first, as its own summary words, and the headline it gave it or None."""
    from src.orchestrator import headline

    rows = await pool.fetch(
        "SELECT DISTINCT ON (x.source_id) x.source_id AS agent, x.object_id AS id, "
        " (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=x.object_id "
        "   AND s.name='summary' ORDER BY s.confidence DESC, s.observed_at DESC, "
        "s.id DESC LIMIT 1) AS note "
        "FROM assertions x WHERE x.name='is_handoff' AND x.value #>> '{}'='true' "
        " AND x.source_id = ANY($1::text[]) "
        "ORDER BY x.source_id, x.observed_at DESC, x.id DESC", agents)
    said = await headline.of(pool, [r["id"] for r in rows])
    return {r["agent"]: (r["note"], said.get(str(r["id"]))) for r in rows if r["note"]}


async def lineage(pool: asyncpg.Pool, ref: str, *, limit: int = PAGE,
                  before: int | None = None) -> dict[str, Any] | None:
    """The seat line an agent (or a seat) sits on, newest first, one page.

    `before` is a generation number: rows strictly older than it (the cursor a page hands
    back as `next_before`). Returns None when the ref is not an agent or seat that ever held
    one. Rows: number, agent, model, harness, since, until, began (why THIS one began, in
    words), ended (why it ended = why the next one began, or None while it holds now),
    wrote_anything, handoff, headline (its one plain sentence, or None). The generations
    before the offset are one `earlier` line, and `rests_on_offset` says the numbers lean on it."""
    limit = max(1, min(int(limit or PAGE), MAX_PAGE))
    seat = ref if ref.startswith("seat:") else await _seat_of_agent(pool, ref)
    if not seat:
        return None
    holders = await seat_holders(pool, seat)
    if not holders:
        return None
    props = await _props(pool, [h["agent"] for h in holders])
    off = offset_from(holders, props)

    def why(i: int) -> str:
        p = props.get(holders[i]["agent"], {})
        q = props.get(holders[i - 1]["agent"], {}) if i else {}
        return began_words(
            p.get("minted_because"),
            bool(i and p.get("source_model") and q.get("source_model")
                 and p["source_model"] != q["source_model"]),
            bool(i and p.get("harness") and q.get("harness") and p["harness"] != q["harness"]))

    numbered = [(i, i + 1 + off) for i in range(len(holders))]
    newest_first = [t for t in reversed(numbered) if before is None or t[1] < before]
    page = newest_first[:limit]
    notes = await _handoffs(pool, [holders[i]["agent"] for i, _ in page])
    wrote = await pool.fetch(
        "SELECT o.canonical AS c, (EXISTS (SELECT 1 FROM assertions x "
        " WHERE x.source_id=o.canonical AND x.object_id != o.id) "
        " OR EXISTS (SELECT 1 FROM fleet_messages m "
        " WHERE m.from_agent=o.canonical)) AS w FROM objects o WHERE o.canonical = ANY($1::text[])",
        [holders[i]["agent"] for i, _ in page])
    wrote_map = {r["c"]: bool(r["w"]) for r in wrote}
    rows = []
    for i, n in page:
        h = holders[i]
        p = props.get(h["agent"], {})
        rows.append({
            "number": n, "agent": h["agent"], "model": p.get("source_model"),
            "harness": p.get("harness"), "since": h["since"].isoformat(),
            "until": None if h["holds_now"] else (h["until"].isoformat() if h["until"] else None),
            "holds_now": bool(h["holds_now"]), "began": why(i),
            "ended": why(i + 1) if i + 1 < len(holders) else None,
            "wrote_anything": wrote_map.get(h["agent"], False),
            "handoff": notes.get(h["agent"], (None, None))[0],
            "headline": notes.get(h["agent"], (None, None))[1], "held_twice": h["stints"] > 1,
            "note": _note(*notes.get(h["agent"], (None, None))),
        })
    reached_oldest = bool(page) and page[-1][0] == 0
    next_before = page[-1][1] if page and not reached_oldest else None
    return {
        "seat": seat, "total": len(holders) + off, "counted": len(holders), "offset": off,
        "rests_on_offset": off > 0, "rows": rows, "next_before": next_before,
        "more": next_before is not None,
        "earlier": ({"count": off, "words": f"{off} earlier generations, no record here"}
                    if off > 0 and reached_oldest else None),
    }


async def for_jobs(pool: asyncpg.Pool, jobs: list[str]) -> dict[str, dict[str, Any]]:
    """The generation of each running session, keyed by job id. A session counts as the
    agent that mounted from its job folder most recently; a session that never mounted, or
    whose agent never held a seat, is left out (the page then shows no number, not 0).
    Values: {number, rests_on_offset, seat, agent}: `agent` is the ref
    GET /agents/lineage reads."""
    if not jobs:
        return {}
    rows = await pool.fetch(
        "SELECT DISTINCT ON (name) name, agent_id FROM ("
        " SELECT regexp_replace(job_dir, '^.*/', '') AS name, agent_id, mounted_at "
        " FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/%') m "
        "WHERE name = ANY($1::text[]) ORDER BY name, mounted_at DESC", jobs)
    agent_of = {r["name"]: r["agent_id"] for r in rows}
    got = await running_generations(pool, list(agent_of.values()))
    return {job: {"number": got[a]["generation"], "rests_on_offset": got[a]["rests_on_offset"],
                  "seat": got[a]["seat"], "agent": a} for job, a in agent_of.items() if a in got}
