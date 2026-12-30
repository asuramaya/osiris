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
  6. an agent that names none itself belongs where it came from: to the agent that spawned it or
     that it succeeds, or to the seat it held, a few steps up, where that is one project;
  7. for a message, the project its sender was working in when it was sent.

Nothing here is written back and nothing is inferred from similarity: an object with none of
these is honestly unfiled."""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

import asyncpg

from src.actions.core import PASSERS_BY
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
    # an ended one still says where it last worked, but not one that a repair took back
    f"WHERE l.type='works_in' AND ({_LIVE} OR l.source_id NOT LIKE '{PASSERS_BY}:%') "
    "  AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    f"ORDER BY l.from_id, {_LIVE} DESC, l.created_at DESC, l.id DESC",
)

# Where an agent came from: (object_id, kin_id), the kin an agent or a seat.
_KIN = (
    "SELECT l.from_id AS object_id, l.to_id AS kin_id FROM links l "
    "JOIN objects f ON f.id = l.from_id AND f.type = 'Agent' "
    "WHERE l.type IN ('spawned_by','succeeded_from','succeeds_seat','holds') "
    f"  AND (l.type = 'holds' OR {_LIVE}) "
    "  AND l.to_id <> l.from_id AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    "UNION SELECT a.object_id, k.id FROM current_assertions a "
    "JOIN objects f ON f.id = a.object_id AND f.type = 'Agent' "
    "JOIN objects k ON k.type = 'Agent' AND k.canonical = a.value #>> '{}' "
    "WHERE a.name = 'succeeded_from' AND k.id <> a.object_id "
    "  AND ($1::uuid[] IS NULL OR a.object_id = ANY($1))"
)
# the same from the other end: who came from these
_KIN_OF = (_KIN.replace("$1::uuid[] IS NULL OR l.from_id = ANY($1)", "l.to_id = ANY($1::uuid[])")
           .replace("$1::uuid[] IS NULL OR a.object_id = ANY($1)", "k.id = ANY($1::uuid[])"))
KIN_STEPS = 6

_SENDERS = (
    "SELECT DISTINCT ON (l.from_id) l.from_id AS object_id, l.to_id AS sender_id, "
    "  (SELECT w.to_id FROM links w JOIN objects p ON p.id=w.to_id AND p.type='SoftwareProject' "
    "   WHERE w.from_id=l.to_id AND w.type='works_in' AND w.created_at <= o.created_at "
    "   ORDER BY w.created_at DESC, w.id DESC LIMIT 1) AS project_id "
    "FROM links l JOIN objects o ON o.id=l.from_id AND o.type='Message' "
    f"WHERE l.type='sent_by' AND {_LIVE} AND ($1::uuid[] IS NULL OR l.from_id = ANY($1)) "
    "ORDER BY l.from_id, l.id"
)

# A practice is a lesson for whoever works anywhere: one that names no project is for all of them
# and is not missing one. One that does name a project stays there.
FOR_ALL = ("Practice",)

# Housekeeping belongs to no project and is not missing one: the graph's own type definitions,
# its queue of proposals, and what its scheduled jobs write (notices to the operator, mostly).
HOUSEKEEPING = (
    "(o.type IN ('Type','Proposal') "
    "  OR EXISTS (SELECT 1 FROM object_events e WHERE e.object_id=o.id AND e.event_type='create' "
    "               AND (e.actor LIKE 'cron:%' OR e.actor LIKE 'system:%')))"
)


_ALL_OR_THESE = re.compile(r"\(\$1::uuid\[\] IS NULL OR ([\w.]+) = ANY\(\$1\)\)")


def _of_these(sql: str, ids: list[uuid.UUID] | None) -> str:
    """The same question where it is about some objects only. After a few times the database keeps
    one plan for a question; with "or all of them" in it that plan reads every row there is."""
    return sql if ids is None else _ALL_OR_THESE.sub(r"\1 = ANY($1::uuid[])", sql)


async def projects_of(
    pool: asyncpg.Pool, ids: list[uuid.UUID] | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """`{object id: live project id}` for `ids`, or for every object. A project that was folded
    into another is answered as the survivor. An object missing from the result is unfiled."""
    if ids is not None and not ids:
        return {}
    filed = await _own(pool, ids)
    rest = None if ids is None else [x for x in ids if x not in filed]
    if rest == []:
        return filed
    lost = [r["id"] for r in await pool.fetch(_of_these(
        "SELECT id FROM objects WHERE type='Agent' AND ($1::uuid[] IS NULL OR id = ANY($1))",
        rest), rest) if r["id"] not in filed]
    filed |= await _inherited(pool, lost, filed if ids is None else None)

    rest = None if rest is None else [x for x in rest if x not in filed]
    unsaid = [r["id"] for r in await pool.fetch(_of_these(
        "SELECT id FROM objects WHERE type='Message' AND ($1::uuid[] IS NULL OR id = ANY($1))",
        rest), rest) if r["id"] not in filed]
    if unsaid:
        sent = await pool.fetch(_of_these(_SENDERS, unsaid), unsaid)
        await _add_active(pool, filed, [r for r in sent if r["project_id"] is not None])
        # a sender with no recorded place of work can still name its project itself
        senders = {r["sender_id"] for r in sent if r["object_id"] not in filed}
        named = filed if ids is None else await projects_of(pool, list(senders))
        for r in sent:
            if r["sender_id"] in named:
                filed.setdefault(r["object_id"], named[r["sender_id"]])
    return filed


async def _inherited(
    pool: asyncpg.Pool, lost: list[uuid.UUID], own: dict[uuid.UUID, uuid.UUID] | None,
) -> dict[uuid.UUID, uuid.UUID]:
    """The projects of agents that name none, from where they came from. The nearest step at which
    anybody has a project decides: one project is the answer, two are none. `own`: what everybody
    says of themselves, where the caller has it already."""
    out: dict[uuid.UUID, uuid.UUID] = {}
    at = {i: {i} for i in lost}
    met = {i: {i} for i in lost}
    known: dict[uuid.UUID, uuid.UUID] = {} if own is None else own
    for _ in range(KIN_STEPS):
        ask = list({k for ks in at.values() for k in ks})
        if not ask:
            break
        kin: dict[uuid.UUID, set[uuid.UUID]] = {}
        for r in await pool.fetch(_of_these(_KIN, ask), ask):
            kin.setdefault(r["object_id"], set()).add(r["kin_id"])
        if own is None:
            known |= await _own(pool, list({k for ks in kin.values() for k in ks}))
        higher: dict[uuid.UUID, set[uuid.UUID]] = {}
        for i, here in at.items():
            up = {k for h in here for k in kin.get(h, ())} - met[i]
            there = {known[k] for k in up if k in known}
            if len(there) == 1:
                out[i] = there.pop()
            elif not there and up:
                higher[i] = up
                met[i] |= up
        at = higher
    return out


async def _own(
    pool: asyncpg.Pool, ids: list[uuid.UUID] | None,
) -> dict[uuid.UUID, uuid.UUID]:
    """What the first five rules say: what each object states or implies of itself."""
    if ids is not None and not ids:
        return {}
    filed: dict[uuid.UUID, uuid.UUID] = {}

    def unplaced() -> list[uuid.UUID] | None:
        """What no rule has placed yet: a later rule has nothing to say about the others."""
        return None if ids is None else [x for x in ids if x not in filed]

    for sql in _STATED:
        if (rest := unplaced()) != []:
            for r in await pool.fetch(_of_these(sql, rest), rest):
                filed.setdefault(r["object_id"], r["project_id"])
    survivors = await resolve_merge_survivors(pool, set(filed.values()))
    filed = {oid: survivors.get(pid, pid) for oid, pid in filed.items()}

    for sql in _IMPLIED:
        if (rest := unplaced()) != []:
            await _add_active(pool, filed, await pool.fetch(_of_these(sql, rest), rest))
    return filed


async def maybe_of(pool: asyncpg.Pool, project: uuid.UUID) -> list[uuid.UUID]:
    """Everything `projects_of` could file to this one project, and some it will not: found from
    the project's end, so one small project is not looked for among all objects. Ask
    `projects_of` about these; tests/test_filing.py holds that none is missing."""
    names = await pool.fetch(
        "WITH RECURSIVE f(id, canonical, depth) AS ("
        "  SELECT id, canonical, 0 FROM objects WHERE id = $1 UNION"
        "  SELECT o.id, o.canonical, f.depth + 1 FROM objects o JOIN f ON o.merged_into = f.id"
        "  WHERE f.depth < 100) "
        "SELECT f.id, f.canonical, al.alias FROM f LEFT JOIN object_aliases al "
        "  ON al.object_id = f.id AND al.type = 'SoftwareProject'", project)
    ids = list({r["id"] for r in names})
    called = {str(r[k]).removeprefix("repo:") for r in names for k in ("canonical", "alias")
              if r[k]}
    found = {*ids, *(r["id"] for r in await pool.fetch(
        "SELECT from_id AS id FROM links WHERE to_id = ANY($1::uuid[]) AND type IN "
        "('in_repo','worktree_of','governs','broadcast_to','works_in') UNION "
        "SELECT object_id FROM current_assertions "
        "WHERE name = 'project' AND value #>> '{}' = ANY($2::text[])", ids, list(called)))}
    heirs = found
    for _ in range(KIN_STEPS):      # and whoever came from one of these, down the same steps
        heirs = {r["object_id"] for r in await pool.fetch(
            f"SELECT object_id FROM ({_KIN_OF}) q", list(heirs))} - found if heirs else set()
        found |= heirs
    found |= {r["id"] for r in await pool.fetch(
        "SELECT from_id AS id FROM links WHERE type = 'sent_by' AND to_id = ANY($1::uuid[])",
        list(found))}
    return list(found)


async def _add_active(
    pool: asyncpg.Pool, filed: dict[uuid.UUID, uuid.UUID], rows: list[Any],
) -> None:
    fresh = [r for r in rows if r["object_id"] not in filed]
    if not fresh:
        return
    survivors = await resolve_merge_survivors(pool, {r["project_id"] for r in fresh})
    active = {r["id"] for r in await pool.fetch(
        "SELECT id FROM objects WHERE id = ANY($1::uuid[]) AND status='active'",
        list(set(survivors.values())))}
    for r in fresh:
        project = survivors.get(r["project_id"], r["project_id"])
        if project in active:
            filed[r["object_id"]] = project


def _tally_sql() -> str:
    """The rules above as ONE statement that answers with counts, so a picture of everything does
    not carry every object through the server. The texts are the same ones `projects_of` runs;
    tests/test_filing.py holds the two to one answer."""
    stated = [f"SELECT q.object_id, coalesce(m.living, q.project_id) AS project_id FROM ({sql}) q "
              "LEFT JOIN m ON m.raw = q.project_id" for sql in _STATED]
    implied = [f"SELECT q.object_id, m.living AS project_id FROM ({sql}) q "
               "JOIN m ON m.raw = q.project_id AND m.active" for sql in _IMPLIED]
    rules = [*stated, *implied]
    named = ", ".join(f"r{i} AS MATERIALIZED ({sql})" for i, sql in enumerate(rules))
    joined = " ".join(f"LEFT JOIN r{i} ON r{i}.object_id = o.id" for i in range(len(rules)))
    first = ", ".join(f"r{i}.project_id" for i in range(len(rules)))
    return (
        "WITH RECURSIVE m AS MATERIALIZED (SELECT * "
        "  FROM unnest($2::uuid[], $3::uuid[], $4::bool[]) "
        f"  AS t(raw, living, active)), {named}, "
        f"own AS MATERIALIZED (SELECT o.id, coalesce({first}) AS project_id "
        f"  FROM objects o {joined}), "
        f"kin AS MATERIALIZED ({_KIN}), "
        "up AS (SELECT own.id, own.id AS at, 0 AS step FROM own JOIN objects o ON o.id = own.id "
        "    AND o.type = 'Agent' WHERE own.project_id IS NULL "
        "  UNION SELECT up.id, kin.kin_id, up.step + 1 FROM up JOIN kin ON kin.object_id = up.at "
        f"  JOIN own w ON w.id = up.at AND w.project_id IS NULL WHERE up.step < {KIN_STEPS}), "
        # the nearest step at which anybody has a project, where that is one project
        "heir AS MATERIALIZED (SELECT id, (array_agg(project_id))[1] AS project_id FROM ("
        "  SELECT up.id, w.project_id, rank() OVER (PARTITION BY up.id ORDER BY up.step) AS near "
        "  FROM up JOIN own w ON w.id = up.at AND w.project_id IS NOT NULL) n "
        "  WHERE near = 1 GROUP BY id HAVING count(DISTINCT project_id) = 1), "
        "sent AS MATERIALIZED (SELECT q.object_id, "
        "    coalesce(m.living, s.project_id, hs.project_id) AS project_id "
        f"  FROM ({_SENDERS}) q LEFT JOIN m ON m.raw = q.project_id AND m.active "
        "  LEFT JOIN own s ON s.id = q.sender_id LEFT JOIN heir hs ON hs.id = q.sender_id), "
        "filed AS (SELECT o.id, o.type, o.created_at, "
        "    coalesce(own.project_id, heir.project_id, sent.project_id) AS project_id "
        "  FROM objects o JOIN own ON own.id = o.id LEFT JOIN heir ON heir.id = o.id "
        "    LEFT JOIN sent ON sent.object_id = o.id "
        "  WHERE o.status NOT IN ('archived','merged','retired')), "
        "said AS (SELECT o.id, o.type, o.created_at, o.project_id, "
        f"    CASE WHEN o.project_id IS NOT NULL THEN false ELSE {HOUSEKEEPING} END AS upkeep "
        "  FROM filed o), "
        "steps AS (SELECT project_id, upkeep, type, date_trunc("
        "      CASE WHEN created_at >= $5 THEN 'hour' ELSE 'day' END, created_at, 'UTC') AS at, "
        "    count(*) AS n, max(created_at) AS last, "
        "    array_agg(id) FILTER (WHERE project_id IS NULL) AS ids "
        "  FROM said GROUP BY 1, 2, 3, 4), "
        # those of no project one by one: they are few, and a page lists them
        "apart AS (SELECT upkeep, type, array_agg(i) AS ids FROM steps, unnest(ids) i "
        "  WHERE project_id IS NULL GROUP BY 1, 2) "
        "SELECT s.project_id, s.upkeep, s.type, max(s.last) AS last, "
        "  array_agg(extract(epoch FROM s.at)::bigint ORDER BY s.at) AS at, "
        "  array_agg(s.n ORDER BY s.at) AS n, "
        "  CASE WHEN s.project_id IS NULL THEN (SELECT a.ids FROM apart a "
        "    WHERE a.upkeep = s.upkeep AND a.type = s.type) END AS ids "
        "FROM steps s GROUP BY 1, 2, 3")


async def tally(pool: asyncpg.Pool, hourly_since: datetime) -> list[asyncpg.Record]:
    """How many live objects were made when, by project and kind: `(project_id, upkeep, type, last,
    at[], n[], ids[])`, `at` being the start of each hour from `hourly_since` on and of each day
    (UTC) before it. No project is housekeeping (`upkeep`) or unfiled; only those carry `ids`."""
    raw = [r["id"] for r in await pool.fetch("SELECT id FROM objects WHERE type='SoftwareProject'")]
    survivors = await resolve_merge_survivors(pool, set(raw))
    living = [survivors.get(i, i) for i in raw]
    active = {r["id"] for r in await pool.fetch(
        "SELECT id FROM objects WHERE id = ANY($1::uuid[]) AND status='active'", living)}
    return list(await pool.fetch(
        _tally_sql(), None, raw, living, [i in active for i in living], hourly_since, timeout=120))
