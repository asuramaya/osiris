"""What kinds of things the graph holds, in six groups, and which projects belong together.

One table says, for every kind of object, which group it is in, its plain name, and what a click
on it opens. The Map's bar, its totals and the pages read this, so a kind is never offered by one
and left out of another:

- Every group and kind count adds up to the total, for the whole graph and for one project.
- Type definitions (the objects that describe a kind) are left out everywhere and counted nowhere.
- A kind nobody has put in the table lands in "Other", named by its own word, visible. A test
  fails when the schema declares a kind that is not in the table.

A project's family is worked out from what is there, nothing more is stored: a seat that governs
several projects, or manages seats that govern them. The seat's own house, when it is not one of
those projects, is the family's head: a container that is never counted as one more project.
Seats that only share one project (two governors, a lead and its workers) make no family.

`map_overview` is the one function the Map's read and the pages call.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import asyncpg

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
    Group("work", "Work"),
    Group("changes", "Changes"),
    Group("messages", "Messages"),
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
    canons, names = _project_filter_arrays(project)
    rows = await pool.fetch(
        _PROJECT_MEMBERS_CTE +
        "SELECT o.type, count(*) AS n FROM objects o "
        "WHERE o.status NOT IN ('archived','merged','retired') AND o.type <> $2 "
        "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
        "        WHERE co.object_id = o.id AND co.case_id = $1)) "
        "  AND ($6::text[] IS NULL OR (o.canonical = ANY($6::text[]) "
        "        OR o.canonical = ANY($7::text[]) OR o.id IN (SELECT id FROM members))) "
        "  AND $3::text[] IS NULL AND $4::text[] IS NULL AND $5::text[] IS NULL "
        "GROUP BY o.type",
        case_id, DEFINITION_KIND, None, None, None, canons, names)
    by_group: dict[str, list[dict[str, Any]]] = {g.key: [] for g in GROUPS}
    for r in rows:
        k = kind_of(r["type"])
        by_group[k.group].append({"type": r["type"], "name": k.plural, "count": r["n"],
                                  "opens": k.opens, "opens_words": k.opens_words})
    groups: list[dict[str, Any]] = []
    for g in GROUPS:
        kinds = sorted(by_group[g.key], key=lambda x: (-x["count"], x["name"]))
        if kinds:
            groups.append({"key": g.key, "name": g.name, "count": sum(x["count"] for x in kinds),
                           "kinds": kinds})
    return {"groups": groups, "total": sum(g["count"] for g in groups)}


# --- families ----------------------------------------------------------------------------

async def project_families(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """The families of projects, from what is in the graph: a seat that governs several
    projects, or manages seats that do. Only the top seat of such a group is a lead (a seat
    managed by another that already has a family is part of it). A family lists its projects,
    its seats, and its head: the lead's own house, when that is a project; `container` is true
    when the head is none of the projects the family governs (it holds the agents' entries, not
    work of its own, and is never counted as one more project). A project governed from two
    families stays in both, marked `shared`. A project with several governors that manage each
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
            "lead": seats[s], "head": head, "container": bool(head and head not in reach[s]),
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


async def map_overview(
    pool: asyncpg.Pool, *, project: list[str] | None = None, case_id: Any = None,
) -> dict[str, Any]:
    """The one read for the Map and the pages: the kinds in their groups with counts for the
    scope asked (the whole graph, or the project or family named), and the families of projects.
    A name that is a family's lead or head (its seat or its container) stands for the whole
    family: its projects and the container together."""
    families = await project_families(pool)
    scope = project
    if project:
        wanted = {p.removeprefix("repo:") for p in project}
        for f in families:
            stands_for = {f["lead"]} | ({f["head"].removeprefix("repo:")} if f["head"] else set())
            if wanted & stands_for:
                scope = sorted(set(f["projects"]) | ({f["head"]} if f["head"] else set()))
                break
    return {**await kind_counts(pool, project=scope, case_id=case_id), "families": families,
            "scope": scope}
