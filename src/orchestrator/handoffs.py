"""Whose a handoff is, and who took it on.

A handoff left from a seat belongs to that seat: only the seat's own lineage may acknowledge it.
One left by an agent that never held a seat belongs to its project: the next agent there may be a
different program altogether, so any agent mounted in the project may take it on, by an explicit
act. Who did, with which program and when, stays on the handoff, so the next reader sees it was
picked up instead of a handoff that silently went away."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.orchestrator.writer import current_writer

PICKED_UP = "handoff_picked_up"

# every generation of one agent, both ways along succeeded_from; UNION ends a corrupt cycle
_LINEAGE_HELD_A_SEAT_SQL = """
WITH RECURSIVE step AS (
    SELECT o.canonical AS heir, a.value #>> '{}' AS ancestor
    FROM current_assertions a JOIN objects o ON o.id = a.object_id AND o.type = 'Agent'
    WHERE a.name = 'succeeded_from'
), line(agent) AS (
    SELECT $1::text
    UNION
    SELECT CASE WHEN s.heir = l.agent THEN s.ancestor ELSE s.heir END
    FROM line l JOIN step s ON l.agent IN (s.heir, s.ancestor)
)
SELECT EXISTS (
    SELECT 1 FROM links k JOIN objects h ON h.id = k.from_id
    WHERE k.type = 'holds' AND h.canonical IN (SELECT agent FROM line))
"""


def whole_words(text: str, n: int) -> str:
    """The first n characters without the word the cut runs through. Text that begins with
    more than n blanks has no word there: that is an empty string, not an error."""
    return "".join(text[:n].rsplit(None, 1)[:1])


async def may_pick_up(
    pool: asyncpg.Pool, handoff: uuid.UUID, *, author: str, project: str | None,
) -> str | None:
    """Why an agent outside the author's lineage may NOT acknowledge this handoff, or None when
    it may. A seat held at any time counts: a vacated seat's handoff still waits for its heir.
    Only a handoff marked as one qualifies, never a decision that merely mentions the word."""
    from src.orchestrator.capture import _resolve_repo

    marked = await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1 "
        "AND a.name='is_handoff' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "LIMIT 1", handoff)
    if marked != "true":
        return "it was never marked as a handoff"
    if await pool.fetchval(_LINEAGE_HELD_A_SEAT_SQL, author):
        return "it belongs to a seat, and only that seat's own lineage may take it on"
    here = await _resolve_repo(pool, project) if project else None
    if here is None:
        return "mount in its project first"
    if not await pool.fetchval(
            "SELECT 1 FROM links WHERE from_id=$1 AND to_id=$2 AND type='in_repo' "
            "AND (valid_until IS NULL OR valid_until > now()) LIMIT 1", handoff, here):
        return "it belongs to another project than the one you are mounted in"
    return None


async def record_pick_up(
    actions: Actions, handoff: uuid.UUID, *, actor: str, when: datetime,
) -> None:
    """Keep who took a handoff on, beside the retired marker."""
    who = current_writer.get()
    harness = who.harness if who is not None and who.agent_id == actor else None
    await actions.assert_property(
        handoff, PICKED_UP, {"agent": actor, "harness": harness}, actor, when, 0.9,
        evidence_class="self_declared")


async def picked_up_in(
    pool: asyncpg.Pool, project: uuid.UUID, *, limit: int = 20,
) -> dict[str, dict[str, Any]]:
    """The project's handoffs that somebody took on, newest first, by short id."""
    rows = await pool.fetch(
        "SELECT * FROM (SELECT DISTINCT ON (o.id) o.id, a.value AS took, a.observed_at, "
        " (SELECT s.value #>> '{}' FROM current_assertions s WHERE s.object_id=o.id "
        "  AND s.name='summary' ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC "
        "  LIMIT 1) AS summary "
        " FROM links l JOIN objects o ON o.id=l.from_id AND o.status='active' "
        " JOIN current_assertions a ON a.object_id=o.id AND a.name=$2 "
        " WHERE l.to_id=$1 AND l.type='in_repo' "
        " AND (l.valid_until IS NULL OR l.valid_until > now()) "
        " ORDER BY o.id, a.confidence DESC, a.observed_at DESC, a.id DESC) t "
        "ORDER BY observed_at DESC, id DESC LIMIT $3", project, PICKED_UP, limit)
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        took = json.loads(r["took"]) if isinstance(r["took"], str) else dict(r["took"])
        by = took["agent"] + (f" ({took['harness']})" if took.get("harness") else "")
        out[str(r["id"])[:8]] = {"id": str(r["id"])[:8], "summary": (r["summary"] or "")[:160],
                                 "by": by, "at": r["observed_at"].isoformat()}
    return out


_OPEN_HANDOFFS_SQL = """
WITH open_ones AS (
    SELECT o.id, o.type, m.observed_at, m.author
    FROM objects o
    JOIN LATERAL (SELECT a.value #>> '{}' AS v, a.observed_at, a.source_id AS author
                  FROM current_assertions a
                  WHERE a.object_id=o.id AND a.name='is_handoff'
                  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) m ON m.v='true'
    WHERE o.status='active' AND o.type IN ('Decision', 'Thread')
      -- candidates from the state index (a current row saying so); the winner is checked above
      AND o.id IN (SELECT object_id FROM assertions_hot WHERE is_current AND name='is_handoff'
                   AND left(value #>> '{}', 200) = 'true')
      AND EXISTS (SELECT 1 FROM links l WHERE l.from_id=o.id AND l.to_id=$1 AND l.type='in_repo'
                  AND (l.valid_until IS NULL OR l.valid_until > now()))
      -- a decision a later one replaced, or one that was withdrawn, is no handoff to take on;
      -- an emptied mark is one taken back
      AND NOT EXISTS (SELECT 1 FROM current_assertions s WHERE s.object_id=o.id
                      AND s.name IN ('superseded_by', 'retracted') AND s.value #>> '{}' <> '')
      -- a promise that was closed keeps its marker: only an open one counts
      AND (o.type <> 'Thread' OR COALESCE((SELECT s.value #>> '{}' FROM current_assertions s
                  WHERE s.object_id=o.id AND s.name='status'
                  ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1),
                  'open') = 'open')
)
"""


REASON_CHARS = 600  # of a handoff's reason in orient


async def open_in(
    pool: asyncpg.Pool, project: uuid.UUID, *, limit: int = 5, reasons: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """The project's handoffs any agent there may take on and nobody has yet, newest first, asked
    of the database itself so a long list of later decisions cannot push one out of sight.
    Returns up to `limit` rows and how many are open in all (also when limit is 0).
    Left out: one left from a seat (it waits for that seat's own next session, which gets it as
    its succession note), one a later decision replaced or that was withdrawn, a closed promise
    (its marker is never retired), and one taken on (its marker is retired, picked_up_in lists
    those). A record linked twice to the project counts once. `reasons` adds each one's reason,
    cut at a word: what the next session must know stands there as often as in the summary."""
    from src.orchestrator.agents import _generation

    rows = await pool.fetch(
        _OPEN_HANDOFFS_SQL + "SELECT id, type, observed_at, author FROM open_ones "
        "ORDER BY observed_at DESC, id", project)
    if not rows:
        return [], 0
    # the name's root settles nearly every author; the full walk is for the few it does not
    seated = {_generation(r["canonical"])[0] for r in await pool.fetch(
        "SELECT DISTINCT h.canonical FROM links k JOIN objects h ON h.id=k.from_id "
        "WHERE k.type='holds'")}
    held: dict[str, bool] = {}
    for author in {_generation(r["author"])[0]: r["author"] for r in rows}.values():
        root = _generation(author)[0]
        held[root] = root in seated or bool(
            await pool.fetchval(_LINEAGE_HELD_A_SEAT_SQL, author))
    mine = [r for r in rows if not held[_generation(r["author"])[0]]]
    shown = mine[:max(limit, 0)]
    words = {(r["object_id"], r["name"]): r["text"] for r in await pool.fetch(
        "SELECT DISTINCT ON (object_id, name) object_id, name, value #>> '{}' AS text "
        "FROM current_assertions WHERE name = ANY($2) AND object_id = ANY($1::uuid[]) "
        "ORDER BY object_id, name, confidence DESC, observed_at DESC, id DESC",
        [r["id"] for r in shown], ["summary", "rationale"] if reasons else ["summary"])}
    return ([{"id": str(r["id"])[:8], "kind": r["type"].lower(),
              "summary": words.get((r["id"], "summary")) or "",
              **({"reason": _cut_reason(why, str(r["id"])[:8])}
                 if (why := words.get((r["id"], "rationale"))) else {}),
              "at": r["observed_at"].isoformat()} for r in shown], len(mine))


def _cut_reason(text: str, ref: str) -> str:
    if len(text) <= REASON_CHARS:
        return text
    kept = whole_words(text, REASON_CHARS)
    return f"{kept} ... (cut here: recall {ref} shows the other {len(text) - len(kept)} characters)"
