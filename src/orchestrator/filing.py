"""Which project an object belongs to: the one answer the graph's canvas, its live updates and
its layout all use. When each kept its own query they disagreed, and all of them missed renamed
projects and every kind of object that names its project through another link.

Strongest statement first; a later rule only speaks for objects no earlier rule placed:

  1. a live `in_repo` link;
  2. its own `project` property, by the project's canonical or a name it was renamed from;
  3. a project belongs to itself;
  4. another live link that names one project: a worktree's repository, a seat's charge, the
     project a message was broadcast to;
  5. for an agent, the project it works in, or last worked in;
  6. for a message, the project its sender was working in when it was sent.

Nothing here is written back and nothing is inferred from similarity: an object with none of
these is honestly unfiled."""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from src.orchestrator.project_identity import resolve_merge_survivors

_LIVE = "(l.valid_until IS NULL OR l.valid_until > now())"

# $1 is NULL for every object, or the ids asked about. Each yields (object_id, project_id).
_STATED: tuple[str, ...] = (
    "SELECT DISTINCT ON (l.from_id) l.from_id AS object_id, l.to_id AS project_id "
    "FROM links l JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
    f"WHERE l.type='in_repo' AND {_LIVE} AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    "ORDER BY l.from_id, l.id",
    "SELECT DISTINCT ON (a.object_id) a.object_id, p.id AS project_id "
    "FROM current_assertions a "
    "JOIN objects p ON p.type='SoftwareProject' AND p.canonical = 'repo:' || (a.value #>> '{}') "
    "WHERE a.name='project' AND ($1::uuid[] IS NULL OR a.object_id = ANY($1)) "
    "ORDER BY a.object_id, a.confidence DESC, a.observed_at DESC, a.id DESC",
    "SELECT DISTINCT ON (a.object_id) a.object_id, al.object_id AS project_id "
    "FROM current_assertions a JOIN object_aliases al "
    "  ON al.type='SoftwareProject' AND al.alias = 'repo:' || (a.value #>> '{}') "
    "WHERE a.name='project' AND ($1::uuid[] IS NULL OR a.object_id = ANY($1)) "
    "ORDER BY a.object_id, a.confidence DESC, a.observed_at DESC, a.id DESC",
)

# These speak only when they name a project that is still active: an old broadcast address like
# the operator's own mailbox was never a project the message is about.
_IMPLIED: tuple[str, ...] = (
    "SELECT o.id AS object_id, o.id AS project_id FROM objects o "
    "WHERE o.type='SoftwareProject' AND ($1::uuid[] IS NULL OR o.id = ANY($1))",
    # one project or none: a seat in charge of two belongs to neither
    "SELECT l.from_id AS object_id, (array_agg(l.to_id))[1] AS project_id "
    "FROM links l JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
    f"WHERE l.type IN ('worktree_of','governs','broadcast_to') AND {_LIVE} "
    "  AND p.status='active' AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    "GROUP BY l.from_id HAVING count(DISTINCT l.to_id) = 1",
    "SELECT DISTINCT ON (l.from_id) l.from_id AS object_id, l.to_id AS project_id "
    "FROM links l JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
    "WHERE l.type='works_in' AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    f"ORDER BY l.from_id, {_LIVE} DESC, l.created_at DESC, l.id DESC",
)

_SENDERS = (
    "SELECT DISTINCT ON (l.from_id) l.from_id AS object_id, l.to_id AS sender_id, "
    "  (SELECT w.to_id FROM links w JOIN objects p ON p.id=w.to_id AND p.type='SoftwareProject' "
    "   WHERE w.from_id=l.to_id AND w.type='works_in' AND w.created_at <= o.created_at "
    "   ORDER BY w.created_at DESC, w.id DESC LIMIT 1) AS project_id "
    "FROM links l JOIN objects o ON o.id=l.from_id AND o.type='Message' "
    f"WHERE l.type='sent_by' AND {_LIVE} AND l.from_id = ANY($1) ORDER BY l.from_id, l.id"
)


async def projects_of(
    pool: asyncpg.Pool, ids: list[uuid.UUID] | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """`{object id: live project id}` for `ids`, or for every object. A project that was folded
    into another is answered as the survivor. An object missing from the result is unfiled."""
    if ids is not None and not ids:
        return {}
    filed: dict[uuid.UUID, uuid.UUID] = {}
    for sql in _STATED:
        for r in await pool.fetch(sql, ids):
            filed.setdefault(r["object_id"], r["project_id"])
    survivors = await resolve_merge_survivors(pool, set(filed.values()))
    filed = {oid: survivors.get(pid, pid) for oid, pid in filed.items()}

    for sql in _IMPLIED:
        await _add_active(pool, filed, await pool.fetch(sql, ids))

    unsaid = [r["id"] for r in await pool.fetch(
        "SELECT id FROM objects WHERE type='Message' AND ($1::uuid[] IS NULL OR id = ANY($1))",
        ids) if r["id"] not in filed]
    if unsaid:
        sent = await pool.fetch(_SENDERS, unsaid)
        await _add_active(pool, filed, [r for r in sent if r["project_id"] is not None])
        # a sender with no recorded place of work can still name its project itself
        senders = {r["sender_id"] for r in sent if r["object_id"] not in filed}
        named = filed if ids is None else await projects_of(pool, list(senders))
        for r in sent:
            if r["sender_id"] in named:
                filed.setdefault(r["object_id"], named[r["sender_id"]])
    return filed


async def _add_active(
    pool: asyncpg.Pool, filed: dict[uuid.UUID, uuid.UUID], rows: list[Any],
) -> None:
    fresh = [r for r in rows if r["object_id"] not in filed]
    survivors = await resolve_merge_survivors(pool, {r["project_id"] for r in fresh})
    active = {r["id"] for r in await pool.fetch(
        "SELECT id FROM objects WHERE id = ANY($1::uuid[]) AND status='active'",
        list(set(survivors.values())))}
    for r in fresh:
        project = survivors.get(r["project_id"], r["project_id"])
        if project in active:
            filed[r["object_id"]] = project
