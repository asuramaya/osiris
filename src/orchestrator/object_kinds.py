"""What kinds of things the graph holds, in six groups, and which projects belong together.

One table says, for every kind of object, which group it is in, its plain name, and what a click
on it opens. The Map's bar, its totals and the pages read this, so a kind is never offered by one
and left out of another:

- Every group and kind count adds up to the total, for the whole graph and for one project.
- Type definitions (the objects that describe a kind) are left out everywhere and counted nowhere.
- A kind nobody has put in the table lands in "Other", named by its own word, visible. A test
  fails when the schema declares a kind that is not in the table.

A project's system is worked out from what is there, nothing more is stored: a seat that governs
several projects, or manages seats that govern them. The seat's own house, when it is not one of
those projects, is the system's head: a container that is never counted as one more project.
Seats that only share one project (two governors, a lead and its workers) make no system.

`map_overview` is the one function the Map's read and the pages call.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import asyncpg

from src.orchestrator.automatic import closed_note_sql, closed_sql, machine_handoff_sql
from src.orchestrator.compositions import (
    _PROJECT_MEMBERS_CTE,
    _project_filter_arrays,
)

# What the object describes the kinds themselves: never a thing a person works with.
DEFINITION_KIND = "Type"
_TERMINAL = ("archived", "merged", "retired")


@dataclass(frozen=True)
class Group:
    key: str
    name: str


GROUPS: tuple[Group, ...] = (
    Group("work", "All work"),
    Group("changes", "Changes"),
    # "All mail", not "Messages": that word is the unread number of the foot bar and the right side
    Group("messages", "All mail"),
    Group("people", "Agents and people"),
    Group("knowledge", "Knowledge"),
    Group("suggestions", "Suggestions"),
    Group("other", "Other"),
)
_GROUP_NAME = {g.key: g.name for g in GROUPS}


@dataclass(frozen=True)
class Kind:
    group: str
    plural: str      # the plain name on a button
    opens: str       # what a click opens, as a key the page maps to a view
    opens_words: str  # the same in plain words


# opens keys: moment (the conversation where it was made), change, file, letter, agent, seat,
# person, project, reference, page
_PAGE = "its page"
KINDS: dict[str, Kind] = {
    "Decision": Kind("work", "Decisions", "moment", "the conversation where it was made"),
    "Thread": Kind("work", "Threads", "moment", "the conversation where it was opened"),
    "Postponement": Kind("work", "Postponements", "page", _PAGE),
    "SoftwareProject": Kind("work", "Projects", "project", "the project's page"),
    "Commit": Kind("changes", "Commits", "change", "the change"),
    "File": Kind("changes", "Files", "file", "the file"),
    "Worktree": Kind("changes", "Worktrees", "page", _PAGE),
    "Artifact": Kind("changes", "Artifacts", "page", _PAGE),
    "Message": Kind("messages", "Messages", "letter", "the message"),
    "Agent": Kind("people", "Agents", "agent", "the agent's page"),
    "Seat": Kind("people", "Seats", "seat", "the seat's page"),
    "Person": Kind("people", "People", "person", "the person"),
    "Organization": Kind("people", "Organizations", "page", _PAGE),
    "Identity": Kind("people", "Identities", "page", _PAGE),
    "MachineIdentity": Kind("people", "Machines", "page", _PAGE),
    "Reference": Kind("knowledge", "References", "reference", "the reference"),
    "Practice": Kind("knowledge", "Practices", "page", _PAGE),
    "URL": Kind("knowledge", "Web addresses", "page", _PAGE),
    "BlindSpot": Kind("knowledge", "Blind spots", "page", _PAGE),
    "Superstition": Kind("knowledge", "Superstitions", "page", _PAGE),
    "Tension": Kind("knowledge", "Tensions", "page", _PAGE),
    "SystemSource": Kind("knowledge", "System sources", "page", _PAGE),
    "Evaluation": Kind("knowledge", "Evaluations", "page", _PAGE),
    "Reflection": Kind("knowledge", "Reflections", "page", _PAGE),
    "Proposal": Kind("suggestions", "Proposals", "page", _PAGE),
}
# Kinds the schema declares for outside material (indicators, accounts, trials, and so on):
# none is part of the work of the fleet, so they are put in Other on purpose, by name, which keeps
# the schema test strict: a declared kind with no entry here or above fails it.
_OTHER_ON_PURPOSE = frozenset({
    "Account", "AttackPattern", "Campaign", "ClinicalTrial", "CourseOfAction", "CourtCase",
    "CryptoAddress", "Domain", "Email", "FileHash", "IPv4", "Indicator", "IntrusionSet", "Malware",
    "ObservedData", "Phone", "Phrase", "Property", "Tactic", "TelegramChannel", "ThreatActor",
    "Tool", "Username",
})


def kind_of(type_name: str) -> Kind:
    """The kind's entry; a kind nobody has placed is in Other under its own word."""
    got = KINDS.get(type_name)
    if got is not None:
        return got
    return Kind("other", _plural(type_name), "page", _PAGE)


def _plural(word: str) -> str:
    plain = "".join(f" {c.lower()}" if c.isupper() and i else c for i, c in enumerate(word))
    plain = plain[:1].upper() + plain[1:]
    return plain if plain.endswith("s") else plain + "s"


def placed(type_name: str) -> bool:
    return type_name in KINDS or type_name in _OTHER_ON_PURPOSE


async def kind_counts(
    pool: asyncpg.Pool, *, project: list[str] | None = None, case_id: Any = None,
) -> dict[str, Any]:
    """How many things there are of each kind, grouped, over the whole graph or one project (or
    several, as one set): live objects only (not archived, merged or retired), type definitions
    never. Group totals and the total are sums of what is shown, so they always agree."""
    canons, names = _project_filter_arrays(await expand_systems(pool, project))
    rows = await pool.fetch(
        _PROJECT_MEMBERS_CTE +
        "SELECT o.type, count(*) AS n, "
        f"  count(*) FILTER (WHERE {closed_sql('o')}) AS closed, "
        f"  count(*) FILTER (WHERE {closed_note_sql('o')}) AS notes, "
        f"  count(*) FILTER (WHERE {machine_handoff_sql('o')}) AS handoffs FROM objects o "
        "WHERE o.status NOT IN ('archived','merged','retired') AND o.type <> $2 "
        "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
        "        WHERE co.object_id = o.id AND co.case_id = $1)) "
        "  AND ($6::text[] IS NULL OR (o.canonical = ANY($6::text[]) "
        "        OR o.canonical = ANY($7::text[]) OR o.id IN (SELECT id FROM members))) "
        "  AND $3::text[] IS NULL AND $4::text[] IS NULL AND $5::text[] IS NULL "
        "GROUP BY o.type",
        case_id, DEFINITION_KIND, None, None, None, canons, names)
    # what the table leaves out until it is asked for: closed work, and what programs noted
    closed = sum(r["closed"] - r["notes"] for r in rows)
    notes = {r["type"]: r["notes"] + r["handoffs"] for r in rows if r["notes"] + r["handoffs"]}
    return {**_assemble({r["type"]: r["n"] for r in rows}),
            "closed": closed, "notes": sum(notes.values()), "notes_of": notes}


def _assemble(by_type: dict[str, int]) -> dict[str, Any]:
    """Kinds with their counts into groups, in the order of GROUPS; the totals are sums of what
    is shown."""
    by_group: dict[str, list[dict[str, Any]]] = {g.key: [] for g in GROUPS}
    for t, n in by_type.items():
        k = kind_of(t)
        by_group[k.group].append({"type": t, "name": k.plural, "count": n,
                                  "opens": k.opens, "opens_words": k.opens_words})
    groups: list[dict[str, Any]] = []
    for g in GROUPS:
        kinds = sorted(by_group[g.key], key=lambda x: (-x["count"], x["name"]))
        if kinds:
            groups.append({"key": g.key, "name": g.name, "count": sum(x["count"] for x in kinds),
                           "kinds": kinds})
    return {"groups": groups, "total": sum(g["count"] for g in groups)}


# --- systems ----------------------------------------------------------------------------

async def project_systems(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """The systems of projects, from what is in the graph: a seat that governs several
    projects, or manages seats that do. Only the top seat of such a group is a lead (a seat
    managed by another that already has a system is part of it). A system lists its projects,
    its seats, its `name` (the lead's own name: what the system is called) and its head:
    the lead's own house, when that is a project; `container` is true
    when the head is none of the projects the system governs (it holds the agents' entries, not
    work of its own, and is never counted as one more project). A project governed from two
    systems stays in both, marked `shared`. A project with several governors that manage each
    other, or none of which leads, is just a project."""
    seats = {r["id"]: r["canonical"] for r in await pool.fetch(
        "SELECT id, canonical FROM objects WHERE type = 'Seat' "
        "AND status NOT IN ('archived','merged','retired')")}
    governs: dict[Any, set[str]] = {}
    for r in await pool.fetch(
        "SELECT l.from_id, p.canonical FROM links l JOIN objects p ON p.id = l.to_id "
        "WHERE l.type = 'governs' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "  AND p.type = 'SoftwareProject' AND p.status NOT IN ('archived','merged','retired')"):
        if r["from_id"] in seats:
            governs.setdefault(r["from_id"], set()).add(r["canonical"])
    manages: dict[Any, set[Any]] = {}
    for r in await pool.fetch(
        "SELECT l.from_id AS worker, l.to_id AS boss FROM links l "
        "WHERE l.type = 'managed_by' AND (l.valid_until IS NULL OR l.valid_until > now())"):
        if r["worker"] in seats and r["boss"] in seats and r["worker"] != r["boss"]:
            manages.setdefault(r["boss"], set()).add(r["worker"])

    def below(seat: Any) -> set[Any]:
        seen: set[Any] = set()
        todo = [seat]
        while todo:
            for w in manages.get(todo.pop(), ()):
                if w not in seen and w != seat:
                    seen.add(w)
                    todo.append(w)
        return seen

    reach: dict[Any, set[str]] = {}
    under: dict[Any, set[Any]] = {}
    for s in seats:
        under[s] = below(s)
        reach[s] = set(governs.get(s, ())).union(*(governs.get(w, set()) for w in under[s]))
    wide = {s for s, ps in reach.items() if len(ps) >= 2}
    leads = [s for s in wide if not any(s in under[o] for o in wide if o != s)]
    houses = {r["object_id"]: r["v"] for r in await pool.fetch(
        "SELECT DISTINCT ON (a.object_id) a.object_id, a.value #>> '{}' AS v "
        "FROM current_assertions a WHERE a.name = 'house' AND a.object_id = ANY($1::uuid[]) "
        "ORDER BY a.object_id, a.created_at DESC", list(leads))}
    live = {r["canonical"] for r in await pool.fetch(
        "SELECT canonical FROM objects WHERE type = 'SoftwareProject' "
        "AND status NOT IN ('archived','merged','retired')")}
    out: list[dict[str, Any]] = []
    for s in leads:
        projects = sorted(reach[s])
        house = houses.get(s)
        head = next((c for c in (f"repo:{house}", house) if c in live), None) if house else None
        out.append({
            "lead": seats[s], "name": await _seat_name(pool, seats[s]), "head": head,
            "container": bool(head and head not in reach[s]),
            "projects": projects, "seats": sorted(seats[w] for w in under[s]) + [seats[s]],
        })
    owners: dict[str, int] = {}
    for f in out:
        for p in f["projects"]:
            owners[p] = owners.get(p, 0) + 1
    for f in out:
        f["shared"] = sorted(p for p in f["projects"] if owners[p] > 1)
    out.sort(key=lambda f: (-len(f["projects"]), f["lead"]))
    return out


async def expand_systems(pool: asyncpg.Pool, project: list[str] | None) -> list[str] | None:
    """The projects a place stands for. A name that is no project but the name of a system's lead
    stands for the whole system: its projects and its container, so that a system has a page, a
    table and counts as a project has. Anything else is returned as it came. Whoever scopes a read
    by project passes the names through here first."""
    if not project:
        return project
    wanted = {p.removeprefix("repo:") for p in project}
    known = {str(r["c"]).removeprefix("repo:").lower() for r in await pool.fetch(
        "SELECT canonical AS c FROM objects WHERE type = 'SoftwareProject' "
        "AND lower(regexp_replace(canonical, '^repo:', '')) = ANY($1::text[])",
        [w.lower() for w in wanted])}
    loose = {w for w in wanted if w.lower() not in known}
    if not loose:
        return project
    out = [p for p in project if p.removeprefix("repo:") not in loose]
    for f in await project_systems(pool):
        if f["name"] in loose or f["name"].lower() in {w.lower() for w in loose}:
            out += sorted(set(f["projects"]) | ({f["head"]} if f["head"] else set()))
            loose -= {w for w in loose if w.lower() == f["name"].lower()}
    return out + sorted(loose) if out or loose else project


async def map_overview(
    pool: asyncpg.Pool, *, project: list[str] | None = None, case_id: Any = None,
) -> dict[str, Any]:
    """The one read for the Map and the pages: the kinds in their groups with counts for the
    scope asked (the whole graph, or the project or system named), and the systems of projects.
    A name that is a system's lead or head (its seat or its container) stands for the whole
    system: its projects and the container together."""
    systems = await project_systems(pool)
    scope = project
    if project:
        wanted = {p.removeprefix("repo:") for p in project}
        for f in systems:
            stands_for = {f["lead"]} | ({f["head"].removeprefix("repo:")} if f["head"] else set())
            if wanted & stands_for:
                scope = sorted(set(f["projects"]) | ({f["head"]} if f["head"] else set()))
                break
    return {**await kind_counts(pool, project=scope, case_id=case_id), "systems": systems,
            "scope": scope}


async def systems_and_counts(pool: asyncpg.Pool) -> dict[str, Any]:
    """Every project and every system with its kinds and counts, from ONE read of the links (not
    one read per scope). A project's scope is what map_overview gives it (the project, and what
    is linked to it); a system's is the union of its projects and its container, each thing once.
    A system is headed by its lead's own name. `system_of` answers {project name: system name} for
    every project of a system (without "repo:", with its own capitals), for pages that only need
    to know who belongs together; a project shared by two systems answers with the larger one."""
    systems = await project_systems(pool)
    pcs: list[str] = []
    fis: list[int] = []
    for i, f in enumerate(systems):
        for pc in set(f["projects"]) | ({f["head"]} if f["head"] else set()):
            pcs.append(pc)
            fis.append(i)
    rows = await pool.fetch(
        "WITH proj AS (SELECT id, canonical FROM objects WHERE type = 'SoftwareProject' "
        "    AND status NOT IN ('archived','merged','retired')), "
        "mem AS ("
        "  SELECT p.canonical AS pc, l.to_id AS oid FROM links l JOIN proj p ON p.id = l.from_id "
        "   WHERE l.valid_until IS NULL OR l.valid_until > now() "
        "  UNION SELECT p.canonical, l.from_id FROM links l JOIN proj p ON p.id = l.to_id "
        "   WHERE l.valid_until IS NULL OR l.valid_until > now() "
        "  UNION SELECT canonical, id FROM proj), "
        "typed AS MATERIALIZED (SELECT m.pc, m.oid, o.type FROM mem m "
        "  JOIN objects o ON o.id = m.oid "
        " WHERE o.status NOT IN ('archived','merged','retired') AND o.type <> $3), "
        "fam AS (SELECT * FROM unnest($1::text[], $2::int[]) AS t(pc, fi)) "
        "SELECT 'p' AS scope, pc AS key, type, count(*) AS n FROM typed GROUP BY pc, type "
        "UNION ALL "
        "SELECT 'f', fi::text, type, count(*) FROM (SELECT DISTINCT f.fi, t.oid, t.type "
        "  FROM typed t JOIN fam f ON f.pc = t.pc) u GROUP BY fi, type",
        pcs, fis, DEFINITION_KIND)
    per: dict[tuple[str, str], dict[str, int]] = {}
    for r in rows:
        per.setdefault((r["scope"], r["key"]), {})[r["type"]] = r["n"]
    projects = {k: _assemble(v) for (sc, k), v in per.items() if sc == "p"}
    for i, f in enumerate(systems):
        f.update(_assemble(per.get(("f", str(i)), {})))
    system_of: dict[str, str] = {}
    for f in sorted(systems, key=lambda x: len(x["projects"])):   # the larger one wins
        for pc in set(f["projects"]) | ({f["head"]} if f["head"] else set()):
            system_of[pc.removeprefix("repo:")] = f["name"]
    return {"projects": projects, "systems": systems, "system_of": system_of}


async def _seat_name(pool: asyncpg.Pool, seat: str) -> str:
    """A seat's own name (its current name fact), else the house it sits in, else its label."""
    got = await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "WHERE o.canonical = $1 AND o.type = 'Seat' AND a.name IN ('name', 'house') "
        "ORDER BY (a.name = 'name') DESC, a.created_at DESC LIMIT 1", seat)
    return str(got) if got else seat


async def count_new(
    pool: asyncpg.Pool, *, since: Any, project: list[str] | None = None,
) -> int:
    """How many things (as a table lists them: no definitions, notices or agents that hold no seat,
    no single files) were recorded after `since`, in the whole graph or one project."""
    from src.orchestrator.compositions import OPEN_SQL, QUIET_SQL

    canons, names = _project_filter_arrays(await expand_systems(pool, project))
    got = await pool.fetchval(
        _PROJECT_MEMBERS_CTE +
        "SELECT count(*) FROM objects o "
        "WHERE o.status NOT IN ('archived','merged','retired') AND o.type NOT IN ('Type', 'File') "
        "  AND o.created_at > $1 "
        "  AND ($6::text[] IS NULL OR (o.canonical = ANY($6::text[]) "
        "        OR o.canonical = ANY($7::text[]) OR o.id IN (SELECT id FROM members))) "
        "  AND $2::text IS NULL AND $3::text IS NULL AND $4::text IS NULL AND $5::text IS NULL "
        + QUIET_SQL + OPEN_SQL, since, None, None, None, None, canons, names)
    return int(got or 0)
