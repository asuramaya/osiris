"""A sanctioned function to retire a dead SoftwareProject stub, shaped after seats.py's
retire_seat/vacate_holder: a single self-contained function that gathers its own refusal
evidence and, only once every check clears, performs the write. Unlike vacate_dead_seat's
seat-liveness check, every signal a project needs (commits, open threads, a recent mount)
is already a graph/table read, no external process or transcript evidence to gather, so
this needed no trigger.py-style split.

THE STATUS FLIP IS A COMPENSATING EVENT, not a bare property assertion: `Actions.set_status`
writes an append-only `object_events` row (event_type='status_change') alongside the
`objects.status` column flip, so a retirement is auditable and reversible (re-`set_status`
back to 'active') exactly like every other lifecycle transition in this codebase, never a
DELETE.

REFUSES LOUDLY on: a blank `because`; a `project` ref that doesn't resolve to a
SoftwareProject (scoped to that type ONLY, never resolves through to a Seat or Agent of the
same name; stub PROJECTS named the same as a seat are a real ambiguity and must be kept
distinct from the seats of the same names); a project already non-active; any commit
recorded against it (`in_repo` from a Commit); any open Thread pointing in (`in_repo`,
status='active'); or a mount seen against it within the live window (15 minutes, the same
threshold `mounts.agent_liveness` already uses for a live session). The result always names
the project by its CANONICAL (`repo:<name>`), never a bare name, so it can never be misread
as a seat's result."""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.parsers.base import EvidenceClass
from src.parsers.evidence import confidence_for

_LIVE_MOUNT_WINDOW = timedelta(minutes=15)
_EC = EvidenceClass.SELF_DECLARED.value
_CONF = confidence_for(EvidenceClass.SELF_DECLARED)


class AmbiguousProjectRef(Exception):
    """Raised by `_resolve_software_project` when a bare label resolves to MORE THAN ONE
    active SoftwareProject (a real shape seen in production: two live objects, one
    canonicaled by its bare name and one by its full disk path, each still answering to
    the same `name` assertion). The old fallback was `LIMIT 1` with no `ORDER BY`,
    whichever row postgres felt like, silently, for every caller including retire_project
    and fold_project. A PERMANENT correctness property, not a workaround for today's
    specific duplicates: a function that mutates the graph must never guess which of two
    live objects a bare label meant, this month or the next time a pair collides.
    `candidates` names every match so the caller reports, never guesses."""

    def __init__(self, ref: str, candidates: list[str]) -> None:
        self.ref = ref
        self.candidates = candidates
        super().__init__(f"{ref!r} resolves to {len(candidates)} active SoftwareProjects: "
                         f"{', '.join(candidates)}")


async def _resolve_software_project(pool: asyncpg.Pool, ref: str) -> asyncpg.Record | None:
    """A SoftwareProject ONLY: a full UUID, an 8-char short id, an exact canonical
    (`repo:<name>` accepted with or without the prefix), or its `name` property. Never
    widens to another object type: this is the structural half of keeping a stub project
    distinct from a seat/agent of the same name, not just wording in the result.

    Raises `AmbiguousProjectRef` (never silently picks) when the `name`-property fallback
    matches more than one distinct active object, the UUID/short-id/canonical paths above
    stay exact-key lookups and can never collide."""
    ref = ref.strip()
    try:
        oid = uuid.UUID(ref)
    except ValueError:
        oid = None
    if oid is not None:
        row = await pool.fetchrow(
            "SELECT id, canonical, status FROM objects WHERE id=$1 AND type='SoftwareProject'",
            oid)
        if row is not None:
            return row  # an exact object id, never ambiguous by construction
    short = ref.lower()
    if re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", short):
        row = await pool.fetchrow(
            "SELECT id, canonical, status FROM objects "
            "WHERE type='SoftwareProject' AND id::text LIKE $1 || '%' LIMIT 1", short)
        if row is not None:
            return row  # a short id prefix, practically unique, same convention elsewhere

    # From here `ref` denotes a LABEL, not an object id: canonical-string match and
    # `name`-property match are BOTH label lookups and must be checked for a collision
    # TOGETHER, or an object findable only by canonical (repo:ballgem) would hide a
    # sibling findable only by its own `name` property (a differently-canonicaled
    # duplicate whose winning name still equals this same bare label) without either
    # lookup ever noticing the other existed.
    bare = ref.removeprefix("repo:")
    canon = ref if ref.startswith("repo:") else f"repo:{ref}"
    rows = await pool.fetch(
        "SELECT o.id, o.canonical, o.status FROM objects o "
        "WHERE o.type='SoftwareProject' AND o.status='active' "
        "AND (o.canonical=$1 OR (SELECT a.value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) = $2)", canon, bare)
    if len(rows) > 1:
        raise AmbiguousProjectRef(ref, sorted(str(r["canonical"]) for r in rows))
    if rows:
        return rows[0]
    # Case is not identity: a label typed or pinned as `Lilguy` is the project whose stored
    # canonical is `repo:lilguy`. Tried only after the exact lookup found nothing (an exact
    # spelling always wins), and answering with the stored canonical, whatever its case.
    rows = await pool.fetch(
        "SELECT o.id, o.canonical, o.status FROM objects o "
        "WHERE o.type='SoftwareProject' AND o.status='active' "
        "AND (lower(o.canonical)=lower($1) OR lower((SELECT a.value #>> '{}' "
        "  FROM current_assertions a WHERE a.object_id=o.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1)) = lower($2))",
        "repo:" + re.sub(r"(?i)^repo:", "", ref), re.sub(r"(?i)^repo:", "", ref))
    if len(rows) > 1:
        raise AmbiguousProjectRef(ref, sorted(str(r["canonical"]) for r in rows))
    if rows:
        return rows[0]
    # A RETIRED CANONICAL (object_aliases: a rename migrated the canonical) still names
    # the SAME object: found, and flagged `resolved_via_alias` so no caller is surprised
    # that the label it typed is no longer the object's own canonical.
    aliased = await pool.fetchrow(
        "SELECT o.id, o.canonical, o.status, al.alias AS resolved_via_alias "
        "FROM object_aliases al JOIN objects o ON o.id=al.object_id "
        "WHERE al.type='SoftwareProject' AND al.alias=$1 AND o.canonical <> al.alias",
        canon)
    if aliased is not None:
        return aliased
    # a non-active (retired/merged) object is reachable only by its exact canonical: a
    # caller resolving a KNOWN-dead label (retire_project's own "already retired" message)
    # must still find it, just never through the ambiguity-checked label path above
    return await pool.fetchrow(
        "SELECT id, canonical, status FROM objects WHERE type='SoftwareProject' AND "
        "canonical=$1", canon)


async def _resolve_project_ref(
    pool: asyncpg.Pool, ref: str, *, verb: str,
) -> tuple[asyncpg.Record | None, dict[str, Any] | None]:
    """Shared refusal wrapper over `_resolve_software_project`: (row, None) on a clean
    resolution, (None, error_dict) on an ambiguous ref: every function below reports that
    shape identically rather than re-writing the same try/except each time. A `None` row
    with no error still means "not found," exactly as `_resolve_software_project` itself
    signals it; callers keep their own "no such SoftwareProject" message."""
    try:
        row = await _resolve_software_project(pool, ref)
    except AmbiguousProjectRef as amb:
        return None, {"error": f"{amb.ref!r} is ambiguous, {len(amb.candidates)} active "
                               f"SoftwareProjects answer to it: "
                               f"{', '.join(amb.candidates)}. Name the exact one "
                               f"(canonical or id); {verb} never guesses which."}
    return row, None


async def retire_project(
    actions: Actions, *, project: str, actor: str, because: str,
    agents_json: Any = None, live_by_cwd: Any = None,
) -> dict[str, Any]:
    """Retire a dead SoftwareProject stub: status flip to 'retired' via a compensating
    event (`Actions.set_status`). Refuses on: blank `because`; an unresolved or non-active
    project; any commit, any open thread pointing in, or any mount seen within the last 15
    minutes against it (live signal, this function never evicts a project that's actually in
    use)."""
    because = (because or "").strip()
    if not because:
        return {"error": "because is required; retiring a project is a deliberate act on "
                         "the record"}
    project = (project or "").strip()
    if not project:
        return {"error": "project is required"}
    row, err = await _resolve_project_ref(actions.pool, project, verb="retire_project")
    if err:
        return err
    if row is None:
        return {"error": f"no such SoftwareProject: {project!r}"}
    pid, canonical, status = row["id"], row["canonical"], row["status"]
    if status != "active":
        return {"error": f"{canonical} is already {status}; nothing to retire"}
    commits = await actions.pool.fetchval(
        "SELECT count(*) FROM links l JOIN objects c ON c.id=l.from_id "
        "WHERE l.to_id=$1 AND l.type='in_repo' AND c.type='Commit' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", pid)
    if commits:
        return {"error": f"{canonical} has {commits} commit(s); live signal, "
                         "retire_project refuses"}
    open_threads = await actions.pool.fetchval(
        "SELECT count(*) FROM links l JOIN objects t ON t.id=l.from_id "
        "WHERE l.to_id=$1 AND l.type='in_repo' AND t.type='Thread' AND t.status='active' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", pid)
    if open_threads:
        return {"error": f"{canonical} has {open_threads} open thread(s) pointing in; "
                         "live signal, retire_project refuses"}
    bare_name = canonical.removeprefix("repo:")
    mount_seen = await actions.pool.fetchval(
        "SELECT max(last_seen) FROM agent_mounts WHERE project=$1", bare_name)
    if mount_seen is not None and (datetime.now(UTC) - mount_seen) < _LIVE_MOUNT_WINDOW:
        # A recent mount is not a body: one ended outside osiris (`claude stop`, a crash)
        # reads live for the whole window. When the strict harness list was read and shows
        # nothing for the project's recent mounts, and no process is in their directories,
        # the record is stale and does not block. An unreadable list keeps the refusal.
        from src.orchestrator.trigger import harness_shows_no_body

        recent = await actions.pool.fetch(
            "SELECT agent_id, cwd FROM agent_mounts WHERE project=$1 AND last_seen > $2",
            bare_name, datetime.now(UTC) - _LIVE_MOUNT_WINDOW)
        if not await harness_shows_no_body(
                actions.pool, agent_ids=[r["agent_id"] for r in recent],
                cwds=[r["cwd"] for r in recent], agents_json=agents_json,
                live_by_cwd=live_by_cwd):
            return {"error": f"{canonical} has a live mount (seen {mount_seen.isoformat()}); "
                             "live signal, retire_project refuses"}
    await actions.set_status(pid, "retired", because, actor)
    return {"retired_project": canonical, "id": str(pid)[:8], "because": because}


async def assert_project_property(
    actions: Actions, *, project: str, name: str, value: str, actor: str,
) -> dict[str, Any]:
    """The sanctioned write for a SINGLE project-scoped property. The status-flip function
    alone had no way to record anything beyond a status change, forcing in-process
    scripts for every other lifecycle stamp. Resolves `project` exactly like
    retire_project (UUID/short-id/canonical/name, SoftwareProject ONLY, the same
    disambiguation that keeps a stub project distinct from a same-named seat/agent).
    NOT self-scoped, and OPEN BY DESIGN, not merely unenforced (an earlier review found
    "any authorized caller" a vacuous claim: no authorization concept was ever checked
    here; corrected to say what is actually true): any mounted caller may stamp any named
    project's property; `actor` is attribution, never an authority gate (same reasoning as
    correct_agent_house). A property write is reversible (a fresh assert supersedes
    cleanly) and fully visible in the record; if a manager-only restriction is ever
    wanted, it belongs here as a real check, not as prose a reader has to trust.

    Refuses LOUDLY on: blank project/name/value; an unresolved project; `name=='status'`
    (status has its OWN compensating-event path, retire_project -> Actions.set_status,
    the object_events audit trail); a bare assertion here would silently reopen the exact
    status-tracking gap already fixed once for seats (retire_seat)."""
    project = (project or "").strip()
    name = (name or "").strip()
    value = (value or "").strip()
    if not project:
        return {"error": "project is required"}
    if not name:
        return {"error": "name is required; a property needs a name"}
    if not value:
        return {"error": "value is required; asserting a blank value is not a fact"}
    if name == "status":
        return {"error": "status has its own compensating-event path; use "
                         "retire_project (or a future sibling), never a bare property "
                         "assertion"}
    row, err = await _resolve_project_ref(actions.pool, project, verb="assert_project_property")
    if err:
        return err
    if row is None:
        return {"error": f"no such SoftwareProject: {project!r}"}
    await actions.assert_property(row["id"], name, value, actor, datetime.now(UTC), _CONF,
                                  evidence_class=_EC)
    return {"project": row["canonical"], "name": name, "value": value, "id": str(row["id"])}


# --- set_project_window_tag (giving the window tag an explicit owner, not just a derivation) ---

_WINDOW_TAG_RE = re.compile(r"[A-Z]{1,4}")


async def set_project_window_tag(
    actions: Actions, *, project: str, tag: str, actor: str, because: str,
) -> dict[str, Any]:
    """THE PERSISTED OVERRIDE for the window's `[TAG]` prefix (trigger.py's `_house_tag`/
    `_window_name`): today that prefix is a PURE DERIVATION, the first two letters of
    `house`, else of the governed project, else nothing, recomputed fresh at every
    launch/resume with no way to declare a different one. `set_tag` closes that gap: an
    explicit code (e.g. "MH" for monsterhouse instead of the derived "MO") that
    `_house_tag` now checks FIRST, before ever deriving.

    Anchored on the SoftwareProject `project` resolves to, via `_resolve_project_ref`, the
    same ambiguity-refusing resolver `assert_project_property`/`rename_project` already
    share (there is no House object type; the project is the only thing an assertion can
    hang off). Written as `_project_impl`'s own house discipline: a single-property write,
    same shape as `assert_project_property`, but with a NAMED, non-bypassable shape check
    that function deliberately does not carry (assert_property accepts any value under any
    name; a tag is not "any value", it renders literally in the UI).

    WRITTEN AS `window_tag`, NEVER `tag`: `tag` already names a totally different,
    additive/multi-valued property on arbitrary objects (frontier.py's/dossier.py's
    case-subject marking, stored as `{"tag": "subject"}`); reusing that name here would
    silently collide two unrelated meanings under one property name. `_house_tag` (trigger.
    py) reads `window_tag` specifically, never the bare `tag` property, for exactly this
    reason.

    STRICT SHAPE, NEVER SILENTLY COERCED (refuse-don't-guess): 1-4 uppercase letters
    (A-Z), exactly as given. "mh", "MHouse", "M-H", or a blank string all refuse by name
    rather than being quietly lowercased/truncated/uppercased into something the caller
    never asked for, the same discipline `_validate_repo_name` holds for a project name
    shaped like a path."""
    project = (project or "").strip()
    tag = (tag or "").strip()
    because = (because or "").strip()
    if not project:
        return {"error": "project is required"}
    if not tag:
        return {"error": "tag is required; asserting a blank tag is not a fact"}
    if not because:
        return {"error": "because is required; a tag assertion is testimony, the same "
                         "discipline every other declared project property in this house "
                         "holds"}
    if not _WINDOW_TAG_RE.fullmatch(tag):
        return {"error": f"{tag!r} is not a legal window tag; 1-4 uppercase letters "
                         "(A-Z), exactly as given; set_tag refuses rather than silently "
                         "truncating, lowercasing, or uppercasing it for you; pass the "
                         "exact code you want rendered as `[TAG] handle`"}
    row, err = await _resolve_project_ref(actions.pool, project, verb="set_project_window_tag")
    if err:
        return err
    if row is None:
        return {"error": f"no such SoftwareProject: {project!r}"}
    await actions.assert_property(row["id"], "window_tag", tag, actor, datetime.now(UTC),
                                  _CONF, evidence_class=_EC)
    return {"project": row["canonical"], "window_tag": tag}


# --- fold_project (the deliberate merge primitive for two duplicate SoftwareProjects) ---

async def _contradicting_properties(
    pool: asyncpg.Pool, a_id: uuid.UUID, b_id: uuid.UUID,
) -> list[str]:
    """A mark-not-resolve primitive (dossier.py's `agreement` field, compositions.py's
    `contradicted` triage bucket), reused here as a REFUSAL SIGNAL instead of a display
    marker: for every property name either object currently carries, does each object's
    own BELIEF (its winning value, the same `confidence DESC, observed_at DESC, id DESC`
    resolution every other belief-read site in this codebase already uses, e.g.
    `trace_evidence`'s `believes`) disagree between the two objects? `name`/`tag` are
    excluded: a label difference is a fold's own PREMISE (two tags for one referent is
    exactly the "same data, different tags means merge is correct" case), never a sign
    these are two different things; every OTHER property disagreeing is the opposite case
    ("same tag, different data") that a merge must never cross.

    BELIEF-RESOLVED, NOT RAW: `current_assertions` is every un-superseded assertion, and
    `assert_property` only supersedes WITHIN the same source (actions/core.py's own
    advisory lock is keyed on object+name+SOURCE), so a stale assertion from a DIFFERENT
    source than the one that later corrected it stays live in that view forever. The old
    raw `GROUP BY name HAVING count(DISTINCT value) > 1` query saw that stale cross-source
    row as a second "current" value even on a SINGLE object with no real disagreement at
    all: merge()'s gate was comparing "has anyone ever asserted something different"
    (raw), not "do these two objects currently disagree" (belief). A corrector
    (assert_project_property, etc.) that WINS on confidence/recency must be able to
    unblock a fold without a second, unexposed act (retiring the loser assertion by row
    id, no read function surfaces one) just to make the old row stop counting.

    LAYOUT/CRON-OWNED PROPERTIES EXCLUDED TOO: `graph_x`/`graph_y`/`graph_layout_v`
    (graph_layout.py's own placement cron) are a RENDERING COORDINATE, never an
    identity fact: two distinct objects always carry independently-placed positions,
    by construction, whether or not they are the same real-world referent. Counting
    them as identity evidence meant a genuine duplicate (the exact live specimen: a stub
    SoftwareProject minted mid-rename, one edge, its own layout position assigned on
    the very next cron tick) could NEVER fold, the gate would report "contradicting"
    on the layout properties forever, the same false-positive shape `name`/`tag`
    were already excluded for, just from a different direction (those two are
    IDENTICAL-by-construction across a real duplicate; these three are DIFFERENT-by-
    construction regardless)."""
    rows = await pool.fetch(
        "WITH belief AS ("
        "  SELECT DISTINCT ON (object_id, name) object_id, name, "
        "    value #>> '{}' AS v "
        "  FROM current_assertions "
        "  WHERE object_id = ANY($1::uuid[]) "
        "  AND name NOT IN ('name', 'tag', 'graph_x', 'graph_y', 'graph_layout_v') "
        "  ORDER BY object_id, name, confidence DESC, observed_at DESC, id DESC"
        ") "
        "SELECT name FROM belief GROUP BY name HAVING count(DISTINCT v) > 1",
        [a_id, b_id])
    return sorted(r["name"] for r in rows)


# every live link type link_repo/works_in/governs/informs can put ON a SoftwareProject
# (src/ontology/schema.py) is re-pointed FROM `dupe` TO `into` before the kernel merge,
# since Actions.merge_objects never touches a pre-existing `links` row itself (see its
# own docstring: "assertions are never rewritten"; the same is true of links).
_PROJECT_ESTATE_LINK_TYPES = ("in_repo", "works_in", "governs", "informs")


async def _live_third_party_on_project(
    pool: asyncpg.Pool, project_canonical: str, actor: str | None,
    *, agents_json: Any = None, read_exe: Any = None, read_cwd: Any = None,
) -> str | None:
    """THE LIVENESS GUARD'S OWN CHECK: does `project_canonical` currently have a
    harness-confirmed live agent_mounts row whose agent is a DIFFERENT lineage than
    `actor`? Returns that agent's canonical (the first one found) or None. One
    `registry_census` call, reused across every candidate row: the liveness check is a
    subprocess plus a bounded /proc walk, not free, and this is never a hot loop, but N
    separate calls for N rows on one project is still waste the single shared census
    avoids."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mounts import registry_census

    bare = project_canonical.removeprefix("repo:")
    rows = await pool.fetch(
        "SELECT DISTINCT agent_id FROM agent_mounts WHERE project=$1", bare)
    if not rows:
        return None
    census = await registry_census(
        pool, agents_json=agents_json, read_exe=read_exe, read_cwd=read_cwd)
    matched = {m.get("agent_id") for m in census.get("matched", [])}
    actor_base = _generation(actor)[0] if actor else None
    for r in rows:
        agent_id = str(r["agent_id"])
        if agent_id in matched and _generation(agent_id)[0] != actor_base:
            return agent_id
    return None


async def fold_project(
    actions: Actions, *, dupe: str, into: str, evidence: str, actor: str,
    force: bool = False, because: str | None = None,
    agents_json: Any = None, read_exe: Any = None, read_cwd: Any = None,
) -> dict[str, Any]:
    """Fold SoftwareProject `dupe` into `into`: the deliberate, evidence-gated cure for a
    DUPLICATE (two SoftwareProject objects that are really one project under two labels; a
    path-shaped mint colliding with a basename are real live cases, not a merge machine
    built ahead of need).

    BOTH ENDPOINTS MUST ALREADY EXIST (from a counterexample found in practice: a project
    whose graph presence is real, hundreds of edges, a seat, a succession chain, while its
    code identity has moved on needs a RENAME-WITH-SUCCESSION primitive, a different
    function, not this one; `into` not existing means the caller wants that function).
    fold_project never find-or-CREATEs `into`, that would reintroduce the exact path-shaped-mint
    disease inside a merge function. The refusal on a missing target NAMES the right tool
    rather than silently minting one.

    THE GUARD IS THE DESIGN (a categorical rule): SAME data, DIFFERENT tags means one
    referent, merge is correct. SAME tag, DIFFERENT data means two things, or one thing
    with contested facts, so merge is WRONG. `_contradicting_properties` checks every
    property OTHER than name/tag (a label difference is this fold's own premise, not a
    conflict) for genuine cross-object disagreement between `dupe` and `into`: a hit
    refuses loudly and names exactly what conflicts, because a wrong merge does not just
    lose a duplicate, it DESTROYS a recorded disagreement, which was data.

    Never gates on commits, or the lack of them (unlike retire_project's stub-cull guard):
    a project's graph presence can be real while its code presence is zero, and this
    function must fit that shape.

    LINKED EDGES MOVE BEFORE the kernel call: every live edge of `_PROJECT_ESTATE_LINK_TYPES`
    pointing FROM another object INTO `dupe` re-points to `into` (idempotent, a link
    already live to `into` is never duplicated), then `agent_mounts.project` (a loose
    string match, never a FK, same shape fold_agent's raw `agent_mounts.agent_id` UPDATE)
    is re-addressed the same way. Only then does `Actions.merge_objects` run.

    REVERSIBLE, never a delete: the kernel stamps `merged_into` + `status='merged'` on
    `dupe`; `unmerge_objects` restores that projection. The re-pointed link set is NOT
    automatically restored by an unmerge (the same `estate_unreturnable` class
    `unfold_agent` already reports); the result names every edge moved so a reversal by
    hand has the list.

    Refuses LOUDLY, nothing written, on: empty evidence (an auto-merge wearing a
    signature); blank dupe/into; dupe==into; either label not resolving to an ACTIVE
    SoftwareProject (missing, wrong type, or already merged); a genuine cross-object
    contradiction on any non-name/tag property.

    THE LIVENESS GUARD: self (the caller's own lineage currently holds `dupe`) stays
    fully open, no change. A DIFFERENT lineage's harness-confirmed live session currently
    mounted on `dupe` refuses the fold by default; `force=True` (requires a non-empty
    `because`) is the deliberate override, and the result then carries
    `live_session_repointed`, the exception's price is always a visible signal, never a
    silent one."""
    dupe, into = (dupe or "").strip(), (into or "").strip()
    if not (evidence or "").strip():
        return {"error": "a fold without evidence is an auto-merge wearing a signature; "
                         "cite what proves these are one project"}
    if not dupe or not into:
        return {"error": "fold_project needs both labels: dupe and into"}
    if dupe == into:
        return {"error": "dupe and into name the same project; nothing to fold"}
    dupe_row, dupe_err = await _resolve_project_ref(actions.pool, dupe, verb="fold_project")
    if dupe_err:
        return dupe_err
    into_row, into_err = await _resolve_project_ref(actions.pool, into, verb="fold_project")
    if into_err:
        return into_err
    if dupe_row is None or into_row is None:
        missing = [label for label, row in ((dupe, dupe_row), (into, into_row))
                  if row is None]
        return {"error": f"unknown SoftwareProject(s): {', '.join(missing)}; fold_project "
                         "never invents either side; if the target doesn't exist yet, this "
                         "is a RENAME, not a fold; a different function for a different act"}
    if dupe_row["id"] == into_row["id"]:
        # Two names, one project: a renamed project answers to its old name too. The label
        # check above cannot see that, and folding it into itself once ended every link it had.
        return {"error": f"{dupe!r} and {into!r} are both {into_row['canonical']}, one project "
                         "under two names; nothing to fold"}
    if dupe_row["status"] == "merged":
        return {"error": f"{dupe_row['canonical']} is already folded; nothing to do"}
    if into_row["status"] == "merged":
        return {"error": f"{into_row['canonical']} is itself folded; fold into the "
                         "living project instead"}
    conflicts = await _contradicting_properties(actions.pool, dupe_row["id"], into_row["id"])
    if conflicts:
        return {"error": f"{dupe_row['canonical']} and {into_row['canonical']} carry "
                         f"contradicting values on: {', '.join(conflicts)}; this may be "
                         "two different projects, not one under two names; fold_project "
                         "refuses rather than destroy the disagreement",
                "contradicted_on": conflicts}
    if force and not (because or "").strip():
        return {"error": "force=True requires because; a forced fold of a live project "
                         "is not self-justifying"}
    live_third_party = await _live_third_party_on_project(
        actions.pool, dupe_row["canonical"], actor,
        agents_json=agents_json, read_exe=read_exe, read_cwd=read_cwd)
    if live_third_party and not force:
        return {"error": f"{dupe_row['canonical']} is currently mounted by a "
                         f"harness-confirmed live session ({live_third_party}), a "
                         f"different lineage than the caller ({actor!r}); refusing "
                         "a THIRD-PARTY fold of a live project (standing guard: self "
                         "stays open, third-party-on-live refuses by "
                         "default). Pass force=True with a because to override",
                "occupied_by": live_third_party}
    now = datetime.now(UTC)
    moved, mounts_moved = await _move_project_estate(
        actions, dupe_row["id"], into_row["id"], dupe_row["canonical"],
        into_row["canonical"], actor, now)
    await actions.merge_objects(into_row["id"], dupe_row["id"], justification=evidence,
                                actor=actor)
    from src.orchestrator.identity_heal import detect_possibly_stale_seats

    out = {"folded": dupe_row["canonical"], "into": into_row["canonical"],
          "edges_moved": moved, "mounts_moved": mounts_moved,
          # A FOLD NOW NAMES WHO IT LEFT BEHIND: the self-service reconcilers already
          # worked, but nothing NAMED which seats went stale, so nobody knew to call
          # them. Detection only; writes nothing.
          "possibly_stale_seats": await detect_possibly_stale_seats(
              actions.pool, dupe_row["canonical"])}
    if live_third_party:
        # THE EXCEPTION'S PRICE: force=True bypassed the guard above, never the report.
        # A live session's own agent_mounts.project row just got re-pointed out from
        # under it, and that stays MANDATORY, visible output, not a silent side effect
        # the exception buys away. This block must survive any future merge of this
        # function with a parallel branch that dropped it; both belong.
        out["live_session_repointed"] = live_third_party
    return out


async def unfold_project(
    actions: Actions, *, dupe: str, because: str, actor: str, execute: bool = False,
) -> dict[str, Any]:
    """Reverse a wrongful fold_project: the Project sibling of `folds.unfold_agent`, built
    for PARITY (fold_project shipped with NO reversal at all, so a fold here was
    permanent and unrepairable until this function existed). DRY RUN IS THE DEFAULT
    (`execute=False`): returns the plan without writing.

    Refuses LOUDLY on: blank `because`; `dupe` not resolving to a SoftwareProject (the SAME
    flexible resolution `fold_project` itself uses: UUID, short id, canonical, or bare
    name; an already-merged object is reachable only by its exact canonical, exactly as
    `_resolve_software_project` already documents); `dupe.status != 'merged'`; the original
    fold's own justification when `because` doesn't carry a fresh one.

    LINKED EDGES: every `_PROJECT_ESTATE_LINK_TYPES` edge `fold_project` moved is event-sourced
    and restored automatically WHEN AND ONLY WHEN nothing has re-pointed it since
    (`folds._reversible_moved_links`, the same 'unchanged since the fold' proof
    `unfold_agent`'s own thread reversal uses, generalized to links). `agent_mounts.project`
    was moved by a raw UPDATE, reported as `estate_unreturnable`, never guessed back,
    exactly like `fold_agent`'s own mount rows."""
    from src.orchestrator.folds import (
        _reversible_moved_links,
        fold_justification_and_parity_check,
    )

    dupe, because = (dupe or "").strip(), (because or "").strip()
    if not because:
        return {"error": "an unfold without a because is an un-audited reversal; cite "
                         "the evidence/ruling that proves the fold was wrong"}
    if not dupe:
        return {"error": "unfold_project needs a dupe label"}
    try:
        row = await _resolve_software_project(actions.pool, dupe)
    except AmbiguousProjectRef as amb:
        return {"error": f"{amb.ref!r} is ambiguous; {len(amb.candidates)} active "
                         f"SoftwareProjects answer to it: {', '.join(amb.candidates)}. "
                         "Name the exact one (canonical or id); unfold_project never "
                         "guesses which."}
    if row is None:
        return {"error": f"no such SoftwareProject: {dupe!r}; an unfold never invents "
                         "a label"}
    if row["status"] != "merged":
        return {"error": f"{row['canonical']} is not folded (status={row['status']}); "
                         "nothing to unfold"}
    into_id = await actions.pool.fetchval(
        "SELECT merged_into FROM objects WHERE id=$1", row["id"])
    into_canon = await actions.pool.fetchval(
        "SELECT canonical FROM objects WHERE id=$1", into_id)
    ev, original_evidence, parity_error = await fold_justification_and_parity_check(
        actions.pool, row["id"], because, label=row["canonical"])
    if parity_error is not None:
        return parity_error

    moved: dict[str, list[dict[str, Any]]] = {}
    for link_type in _PROJECT_ESTATE_LINK_TYPES:
        found = await _reversible_moved_links(
            actions.pool, dupe_id=row["id"], into_id=into_id, link_type=link_type,
            from_dupe=True)
        if found:
            moved[link_type] = found
    unreturnable_mounts = [dict(r) for r in await actions.pool.fetch(
        "SELECT job_dir, cwd, mounted_at FROM agent_mounts WHERE project=$1 "
        "AND mounted_at <= $2 ORDER BY mounted_at",
        str(into_canon).removeprefix("repo:"),
        ev["created_at"] if ev else datetime.now(UTC))]

    plan: list[dict[str, Any]] = [
        {"op": "unmerge_objects", "target": row["canonical"], "detail":
         f"status merged→active, merged_into cleared (was {into_canon})"}]
    for link_type, items in moved.items():
        for it in items:
            plan.append({"op": "move_link", "target": it["label"], "detail":
                        f"{link_type} {into_canon} → {row['canonical']}"})

    report: dict[str, Any] = {
        "dupe": row["canonical"], "was_merged_into": into_canon,
        "fold_actor": ev["actor"] if ev else None, "fold_justification": original_evidence,
        "plan": plan,
        "estate_unreturnable": {
            "mounts": unreturnable_mounts,
            "note": ("pre-fold UPDATEs overwrote agent_mounts.project in place; these "
                     "predate the fold and still sit on the living project, but nothing "
                     "proves they were ever mounted against dupe rather than already "
                     "into's own; read them and judge by hand, never auto-moved")
                    if unreturnable_mounts else
                    "none found; no pre-fold mount rows sit unclaimed on the living "
                    "project",
        },
        "execute": execute,
    }
    if not execute:
        return report

    now = datetime.now(UTC)
    await actions.unmerge_objects(row["id"], because, actor)
    edges_restored = 0
    for link_type, items in moved.items():
        for it in items:
            await actions.invalidate_link(it["fid"], into_id, link_type, actor, now)
            await actions.create_link(it["fid"], row["id"], link_type, actor, now, _CONF,
                                      evidence_class=_EC)
            edges_restored += 1
    report.update({
        "unmerged": True, "edges_restored": edges_restored,
        "note": (f"{row['canonical']} is active again; provenance for the folded era "
                 "stays on the record (the merge event and same_as link are witnesses, "
                 "never erased). "
                 + (f"{edges_restored} edge(s) restored. " if edges_restored else "")
                 + ("Unreturnable mount rows are listed above for a human to judge by "
                    "hand." if unreturnable_mounts else "")),
    })
    return report


async def _move_project_estate(
    actions: Actions, dupe_oid: uuid.UUID, into_oid: uuid.UUID, dupe_canonical: str,
    into_canonical: str, actor: str, now: datetime,
) -> tuple[dict[str, int], int]:
    """The linked-edge move itself, factored out of fold_project so reconcile_project_fold can
    run the EXACT same repair on an already-merged pair rather than a second
    implementation that could drift from what a normal fold already does. Every live
    _PROJECT_ESTATE_LINK_TYPES edge on `dupe_oid` re-points to `into_oid` (idempotent, a
    link already live to `into_oid` is never duplicated); `agent_mounts.project` is
    re-addressed the same way. Never calls merge_objects: that stays each caller's own
    decision about whether a merge should happen at all.

    A MOVE, NOT A DECLARATION (found by tracing a real write-attribution bug): the
    re-pointed edge carries over the ORIGINAL edge's own `source_id`, `confidence`, and
    `evidence_class` rather than being stamped as a fresh SELF_DECLARED assertion by
    whoever ran the fold. The prior version passed `actor`/`_CONF`/`_EC` into
    `create_link`, which silently reattributed every moved edge to the fold's own actor: a
    MOVE was being written as a DECLARATION, and every reader keyed on `source_id`
    (write-attribution's own lineage filter chief among them) lost the original writer
    permanently, with no way for any read-side fix to recover it after the fact. `actor`
    is passed to `invalidate_link` only, where it correctly records WHO performed the
    fold, that act really is the fold's own, unlike the edge's authorship."""
    if dupe_oid == into_oid:
        raise ValueError(f"{into_canonical} cannot be moved into itself: every link would end")
    moved: dict[str, int] = {}
    for link_type in _PROJECT_ESTATE_LINK_TYPES:
        rows = await actions.pool.fetch(
            "SELECT from_id AS oid, source_id, confidence, evidence_class FROM links "
            "WHERE to_id=$1 AND type=$2 AND (valid_until IS NULL OR valid_until > now())",
            dupe_oid, link_type)
        n = 0
        for r in rows:
            exists = await actions.pool.fetchval(
                "SELECT 1 FROM links WHERE from_id=$1 AND to_id=$2 AND type=$3 "
                "AND (valid_until IS NULL OR valid_until > now())",
                r["oid"], into_oid, link_type)
            await actions.invalidate_link(r["oid"], dupe_oid, link_type, actor, now)
            if not exists:
                # source_id/confidence/evidence_class carry the ORIGINAL writer's belief
                # attribution forward; `actor` (the fold's own executor) is passed
                # separately so the audit trail still records who performed THIS write.
                # The two are different questions and this is the only line where the
                # fold's actor belongs at all.
                await actions.create_link(
                    r["oid"], into_oid, link_type, r["source_id"], now, r["confidence"],
                    evidence_class=r["evidence_class"], actor=actor)
            n += 1
        if n:
            moved[link_type] = n
    bare_dupe = dupe_canonical.removeprefix("repo:")
    bare_into = into_canonical.removeprefix("repo:")
    mount_tag = await actions.pool.execute(
        "UPDATE agent_mounts SET project=$1 WHERE project=$2", bare_into, bare_dupe)
    return moved, int(mount_tag.rsplit(" ", 1)[-1])


# --- reconcile_project_fold (the repair path fold_project never had) ---------------------

async def reconcile_project_fold(
    actions: Actions, *, dupe: str, into: str, actor: str,
) -> dict[str, Any]:
    """THE REPAIR PATH fold_project never had: folds are idempotent-by-REFUSAL when they
    need to be idempotent-by-REPAIR. The refusal that makes a SECOND fold safe
    (`dupe.status=='merged'` -> "already folded, nothing to do") is exactly what makes a
    PARTIAL first fold permanent, because nothing can ever revisit it. This is that
    revisit: re-points any live _PROJECT_ESTATE_LINK_TYPES edge still aimed at an
    ALREADY-merged dupe, using the SAME `_move_project_estate` fold_project itself calls,
    not a second implementation that could drift from what a normal fold already does.

    THE INVERSE PRECONDITION of fold_project, on purpose, so the two verbs' refusal
    conditions never overlap and a caller can never reach the merge event through this
    entry point: fold_project REQUIRES status=='active' on both sides and refuses a merged
    dupe; reconcile REQUIRES dupe.status=='merged' AND dupe's own `merged_into`
    pointing at exactly `into` (refuses to redirect a dupe merged into some OTHER
    object, never guesses which pair a caller means).

    NEVER re-performs the merge: no `merge_objects` call, no `_contradicting_properties`
    gate (that gate decides whether a merge SHOULD happen; this object already IS
    merged, so the question this asks is only "was the link-set move complete").

    NEGATIVE CONTROL BY CONSTRUCTION: a dupe whose link set was already fully re-pointed
    (a clean prior fold, or a reconcile that already ran) has nothing live left to find,
    so it reports every count as zero and writes nothing. Safe to run on a healthy fold;
    safe to run twice.

    Refuses LOUDLY on: blank dupe/into; dupe==into; dupe not resolving to a
    SoftwareProject (ambiguity refused the same way as every other project function);
    dupe.status != 'merged' (fold_project's job, not this one's); dupe's own
    `merged_into` not equal to `into`'s id; into not resolving, ambiguous, or not
    ACTIVE."""
    dupe, into = (dupe or "").strip(), (into or "").strip()
    if not dupe or not into:
        return {"error": "reconcile_project_fold needs both labels: dupe and into"}
    if dupe == into:
        return {"error": "dupe and into name the same project; nothing to reconcile"}
    try:
        dupe_row = await _resolve_software_project(actions.pool, dupe)
    except AmbiguousProjectRef as amb:
        return {"error": f"{amb.ref!r} is ambiguous; {len(amb.candidates)} active "
                         f"SoftwareProjects answer to it: {', '.join(amb.candidates)}. "
                         "Name the exact one (canonical or id); reconcile_project_fold "
                         "never guesses which."}
    if dupe_row is None:
        return {"error": f"no such SoftwareProject: {dupe!r}"}
    if dupe_row["status"] != "merged":
        return {"error": f"{dupe_row['canonical']} is {dupe_row['status']}, not merged; "
                         "reconcile_project_fold only repairs an ALREADY-completed fold; "
                         "use fold_project to merge it in the first place"}
    into_row, err = await _resolve_project_ref(actions.pool, into,
                                               verb="reconcile_project_fold")
    if err:
        return err
    if into_row is None:
        return {"error": f"no such SoftwareProject: {into!r}"}
    if into_row["status"] != "active":
        return {"error": f"{into_row['canonical']} is {into_row['status']}, not active"}
    actual_target = await actions.pool.fetchval(
        "SELECT merged_into FROM objects WHERE id=$1", dupe_row["id"])
    if actual_target != into_row["id"]:
        target_canon = (await actions.pool.fetchval(
            "SELECT canonical FROM objects WHERE id=$1", actual_target)
            if actual_target else None)
        return {"error": f"{dupe_row['canonical']} is merged into "
                         f"{target_canon or '(unknown)'}, not {into_row['canonical']}; "
                         "reconcile_project_fold never redirects a merge; name the "
                         "ACTUAL survivor"}
    now = datetime.now(UTC)
    moved, mounts_moved = await _move_project_estate(
        actions, dupe_row["id"], into_row["id"], dupe_row["canonical"],
        into_row["canonical"], actor, now)
    return {"reconciled": dupe_row["canonical"], "into": into_row["canonical"],
           "edges_moved": moved, "mounts_moved": mounts_moved}


# --- restore_attribution (self-healing repair for historical edge attribution, not a ----
# --- one-off manually-applied bandaid) ----------------------------------------------------

async def restore_attribution(
    actions: Actions, *, project: str, actor: str, dry_run: bool = True,
    because: str | None = None,
) -> dict[str, Any]:
    """Repair the HISTORICAL damage the old `_move_project_estate` left before its own
    write-time bug was fixed: every fold performed with that code stamped a moved
    works_in/governs/informs/in_repo edge with the fold's
    OWN actor as `source_id` and a fresh SELF_DECLARED `evidence_class`, discarding the
    original writer, a MOVE recorded as a fresh DECLARATION. `invalidate_link` only
    stamps `valid_until`, never touches a row's own data, so the pre-fold row still
    carries the correct `source_id`/`confidence`/`evidence_class` untouched, no
    object_events archaeology needed, this is a straightforward re-derivation from
    evidence already on the record.

    SELF-SERVICE SCOPE: resolves every SoftwareProject whose `merged_into` points at
    `project` (its own merged-in dupes) and repairs damage from THOSE folds only, never
    reaches into an unrelated project's history uninvited. A third party repairing
    ANOTHER project's history on someone else's behalf uses the same function; `because` is
    the audit trail either way once `dry_run=False`, same gate `reconcile_seat_identity_
    third_party` uses for an unrequested correction.

    DETECTS damage by matching an INVALIDATED pre-fold row (`to_id`=dupe, `valid_until`
    set) against its LIVE post-fold sibling (same `from_id`/`type`, `to_id`=into,
    `valid_until IS NULL`): a live row whose `source_id` equals the fold's OWN recorded
    actor (read off the `merge` object_event, never guessed) rather than the pre-fold
    row's original `source_id` is exactly the buggy code's signature. A live row already
    carrying the pre-fold `source_id` is left alone, already correct, or already
    repaired; safe to run twice. A pre-fold row with nothing live to match (moved
    elsewhere, or dropped by `_move_project_estate`'s own de-dup) is skipped, never
    guessed at.

    DRY RUN IS THE DEFAULT: returns the plan (what would be invalidated + recreated, per
    edge) without writing. `dry_run=False` refuses a blank `because`, mutating
    historical edge attribution is a deliberate act on the record, never silent.

    Refuses LOUDLY on: blank `project`; an ambiguous bare label (never guesses which);
    `project` not resolving to a SoftwareProject; `dry_run=False` with a blank
    `because`."""
    project = (project or "").strip()
    if not project:
        return {"error": "restore_attribution needs a project"}
    try:
        into_row = await _resolve_software_project(actions.pool, project)
    except AmbiguousProjectRef as amb:
        return {"error": f"{amb.ref!r} is ambiguous, {len(amb.candidates)} active "
                         f"SoftwareProjects answer to it: {', '.join(amb.candidates)}. "
                         "Name the exact one (canonical or id); restore_attribution "
                         "never guesses which."}
    if into_row is None:
        return {"error": f"no such SoftwareProject: {project!r}"}
    if not dry_run and not (because or "").strip():
        return {"error": "restoring historical attribution without a because is an "
                         "un-audited reversal, cite the evidence/ruling that "
                         "authorizes it"}

    dupes = await actions.pool.fetch(
        "SELECT id, canonical FROM objects WHERE merged_into=$1 AND type='SoftwareProject'",
        into_row["id"])

    plan: list[dict[str, Any]] = []
    for dupe in dupes:
        fold_ev = await actions.pool.fetchrow(
            "SELECT actor FROM object_events WHERE event_type='merge' AND related_id=$1 "
            "ORDER BY created_at DESC LIMIT 1", dupe["id"])
        fold_actor = fold_ev["actor"] if fold_ev else None
        for link_type in _PROJECT_ESTATE_LINK_TYPES:
            prefold_rows = await actions.pool.fetch(
                "SELECT from_id, source_id, confidence, evidence_class FROM links "
                "WHERE to_id=$1 AND type=$2 AND valid_until IS NOT NULL",
                dupe["id"], link_type)
            for pf in prefold_rows:
                live = await actions.pool.fetchrow(
                    "SELECT source_id, evidence_class FROM links WHERE from_id=$1 "
                    "AND to_id=$2 AND type=$3 AND (valid_until IS NULL OR valid_until > now())",
                    pf["from_id"], into_row["id"], link_type)
                if live is None or live["source_id"] == pf["source_id"]:
                    continue
                if fold_actor is not None and live["source_id"] != fold_actor:
                    continue
                obj_canon = await actions.pool.fetchval(
                    "SELECT canonical FROM objects WHERE id=$1", pf["from_id"])
                plan.append({
                    "edge": f"{link_type} {obj_canon} → {into_row['canonical']}",
                    "from_id": str(pf["from_id"]), "type": link_type,
                    "wrong_source_id": live["source_id"],
                    "restore_source_id": pf["source_id"],
                    "restore_confidence": pf["confidence"],
                    "restore_evidence_class": pf["evidence_class"],
                    "via_dupe": dupe["canonical"],
                })

    report: dict[str, Any] = {
        "project": into_row["canonical"], "dry_run": dry_run,
        "dupes_examined": [d["canonical"] for d in dupes],
        "edges_to_restore": len(plan), "plan": plan,
    }
    if dry_run or not plan:
        return report

    now = datetime.now(UTC)
    restored = 0
    for item in plan:
        from_id = uuid.UUID(item["from_id"])
        await actions.invalidate_link(from_id, into_row["id"], item["type"], actor, now)
        await actions.create_link(
            from_id, into_row["id"], item["type"], item["restore_source_id"], now,
            item["restore_confidence"], evidence_class=item["restore_evidence_class"],
            actor=actor)
        restored += 1
    report.update({"restored": restored, "because": because})
    return report


# --- correct_project_name (the delegated exception for case/whitespace-only corrections) --

async def find_case_variant_projects(pool: asyncpg.Pool) -> dict[str, Any]:
    """SURVEY, never writes: every active SoftwareProject carrying more than one
    distinct `name` value, classified by the EXACT same proof correct_project_name
    itself runs before writing, so a caller of this function never gets a different
    verdict from the settle step than this survey promised. `proven` entries reduce to
    one `strip().casefold()` form (bytebye's OWN 'ByeByte' would NOT qualify, it is a
    genuine transposition, not a case variant, and belongs in `genuine` beside every
    other real rename). Built because capitalization merging is meant to be automatic
    rather than requiring a human to bottleneck every case, this is the "find every
    pair first" half; correct_project_name itself is the "settle it" half, called
    separately, per project, only after a caller has seen this report."""
    projects = await pool.fetch(
        "SELECT id, canonical FROM objects WHERE type='SoftwareProject' AND status='active'")
    proven: list[dict[str, Any]] = []
    genuine: list[dict[str, Any]] = []
    for p in projects:
        rows = await pool.fetch(
            "SELECT value #>> '{}' AS v FROM current_assertions "
            "WHERE object_id=$1 AND name='name'", p["id"])
        distinct_raw = sorted({r["v"] for r in rows if r["v"]})
        if len(distinct_raw) <= 1:
            continue
        entry = {"project": p["canonical"], "distinct_names": distinct_raw}
        normalized = {v.strip().casefold() for v in distinct_raw}
        (proven if len(normalized) == 1 else genuine).append(entry)
    return {"scanned": len(projects), "proven_case_variant": proven,
           "genuine_contradiction": genuine}


async def correct_project_name(
    actions: Actions, *, project: str, actor: str, because: str | None = None,
) -> dict[str, Any]:
    """THE DELEGATED EXCEPTION: case/whitespace normalization, where identity is
    provably unchanged, is a correction, not a rename, and is safe for an agent to
    perform unattended. Mirrors correct_house/correct_agent_house's own naming and
    self-authorizing shape: no external sign-off required, BECAUSE this function
    re-proves the identity-unchanged claim itself before writing, rather than trusting
    the caller's word for it. `because` is accepted for the record but never required;
    the proof below is what authorizes the write, not a stated reason.

    PROOF, not assumption: every current `name` value this project's own assertion
    history carries (not just the winning one, bytebye's own case has 20, 12 lowercase
    and 8 mixed-case, all at the SAME confidence, so "current" has been flip-flopping
    for two weeks depending only on which was asserted last) must reduce to exactly ONE
    normalized form (`strip().casefold()`). A single genuinely different name anywhere
    in that set, redmonth vs ballgem, not bytebye vs ByeByte, REFUSES loudly and names
    rename_project as the right tool instead; that refusal IS the negative control that
    keeps this delegation safe: a genuine rename must refuse here without an explicit
    declaration.

    SETTLES TO THE MAJORITY, not the most recent: most-recent-wins is the exact
    mechanism that let bytebye's name genuinely oscillate for two weeks. Majority vote
    among the raw historical assertions picks whichever casing this object's own history
    actually favors, using that casing's own most-recent instance to break nothing extra.
    A TIE refuses rather than guess; the caller settles it by hand
    (assert_project_property) with a stated reason on the record.

    PRIOR-ART SURFACED, NEVER REFUSED (from the bytebye/byebyte incident): this function's
    own majority-vote CAN legitimately re-settle onto a casing a standing decision
    specifically rejected, since "provably identity-unchanged" says nothing about WHICH
    equivalent form was ordered. The result's own `prior_art`/`prior_art_flag` keys,
    when present, name a standing Decision that may already cover this exact name, the
    same search()-based guard record_decision runs on itself, generalized here. Cannot
    distinguish a deliberate correction from an uninformed one; only ensures the write
    does not land silently unread."""
    row, err = await _resolve_project_ref(actions.pool, project, verb="correct_project_name")
    if err:
        return err
    if row is None:
        return {"error": f"no such SoftwareProject: {project!r}"}
    if row["status"] != "active":
        return {"error": f"{row['canonical']} is {row['status']}, not active; nothing to "
                         "correct"}
    values = await actions.pool.fetch(
        "SELECT value #>> '{}' AS v, observed_at FROM current_assertions "
        "WHERE object_id=$1 AND name='name' ORDER BY observed_at", row["id"])
    distinct_raw = sorted({v["v"] for v in values if v["v"]})
    if len(distinct_raw) <= 1:
        return {"project": row["canonical"], "corrected": False,
                "note": "already a single value; nothing to correct"}
    normalized = {v.strip().casefold() for v in distinct_raw}
    if len(normalized) > 1:
        return {"error": f"{row['canonical']} carries genuinely different names, not just "
                         f"case/whitespace drift: {', '.join(distinct_raw)}; this is a "
                         "rename, not a correction; correct_project_name refuses rather "
                         "than guess. Use rename_project with an explicit declaration "
                         "instead.",
                "distinct_names": distinct_raw}
    counts: dict[str, int] = {}
    latest: dict[str, Any] = {}
    for v in values:
        val = v["v"]
        if not val:
            continue
        counts[val] = counts.get(val, 0) + 1
        latest[val] = v["observed_at"]
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], -latest[kv[0]].timestamp()))
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return {"error": f"{row['canonical']}'s name assertions are tied "
                         f"{ranked[0][1]}-{ranked[1][1]} between {ranked[0][0]!r} and "
                         f"{ranked[1][0]!r}; correct_project_name refuses to break a tie "
                         "by guessing; settle it by hand (assert_project_property) with a "
                         "stated reason.",
                "vote": dict(counts)}
    settled = ranked[0][0]
    # the same choke point a path-shaped-canonical bug once slipped through
    # (capture.py's `_validate_repo_name`), reused verbatim: this function mints no NEW
    # SoftwareProject (it only re-asserts a value already present in `row`'s own
    # assertion history), but the value it's about to bless as CANONICAL still needs to
    # be well-formed, a caller could otherwise settle onto a garbage historical value
    # (e.g. a path or placeholder some earlier bypass let through) and this function's
    # own "self-proving" authority would entrench it rather than catch it.
    from src.orchestrator.capture import _validate_repo_name
    try:
        _validate_repo_name(settled, settled)
    except ValueError as exc:
        return {"error": f"{row['canonical']}'s own majority historical name is malformed "
                         f"({exc}); correct_project_name refuses to bless it as canonical; "
                         "use rename_project with an explicit declaration instead.",
                "distinct_names": distinct_raw}
    now = datetime.now(UTC)
    await actions.assert_property(row["id"], "name", settled, actor, now, _CONF,
                                  evidence_class=_EC)
    from src.orchestrator.capture import property_prior_art

    prior_art_bits = await property_prior_art(
        actions.pool, subject_canonical=row["canonical"], field="name",
        new_value=settled, because=because or "", actor=actor)
    return {"project": row["canonical"], "corrected": True, "settled_to": settled,
           "was": distinct_raw, "vote": dict(counts),
           "because": because or "case/whitespace-only correction, self-proved",
           **prior_art_bits}


# --- normalize_project_casing (the composed case-duplicate-collapse primitive) ----------

def _peek_pin_value(path: str, key: str) -> dict[str, Any]:
    """Read-only preflight for ONE seat's `.osiris` pin, same TOML parsing
    `correct_pin_value` itself uses, never writes, never advances any state. Returns
    `{"ok": True, "value": <current>}` when the file is valid TOML and carries `key`,
    or `{"ok": False, "error": ...}` naming EXACTLY what's wrong (missing file, invalid
    TOML, missing key), `normalize_project_casing`'s own precondition check calls this
    for every named seat BEFORE writing anything anywhere, so a bad path is refused
    up front rather than discovered mid-write with the graph side already moved."""
    import tomllib

    p = Path(path) / ".osiris"
    if not p.is_file():
        return {"ok": False, "error": f"{p} does not exist"}
    try:
        existing = tomllib.loads(p.read_text())
    except (tomllib.TOMLDecodeError, ValueError) as exc:
        return {"ok": False, "error": f"{p} is not valid TOML ({type(exc).__name__}: {exc})"}
    if key not in existing:
        return {"ok": False, "error": f"{key!r} is not declared in {p}"}
    return {"ok": True, "value": existing[key]}


async def normalize_project_casing(
    actions: Actions, *, populated: str, phantom: str, correct_case: str, evidence: str,
    actor: str, seat_pin_paths: tuple[str, ...] = (), pin_key: str = "project",
    execute: bool = True,
) -> dict[str, Any]:
    """THE COMPOSITION a standing ruling on case-only project duplicates asked for: the
    DUPLICATE-COLLAPSE shape specifically: two SoftwareProject objects already exist under
    case-variant canonicals (RAMstein/ramstein, bytebye/byebyte), one populated, one an
    empty phantom (agent_count 0). NOT A SIXTH WRITE PATH: every real write here is
    `fold_project` (already moves the exact edge set this codebase already enumerates as
    `_PROJECT_ESTATE_LINK_TYPES` = in_repo/works_in/governs/informs, read from its own
    code, not assumed from its docstring), `rename_project` (the display-name fix, same
    object, same id, never re-derived here either), and `correct_pin_value` (the one
    piece no graph function reaches, by design, a seat's `.osiris` pin is a local file, not
    a graph object). This function is the hallway between three existing rooms, not a
    fourth room.

    DIRECTION MATTERS, AND GETTING IT WRONG SILENTLY DESTROYS DATA. the finding that
    changed this function's own first draft: `Actions.merge_objects` NEVER copies
    property assertions from the retired object onto the survivor (its own docstring:
    "assertions are never rewritten... leave assertions in place"), and
    `current_assertions` is scoped strictly by `object_id`, never following
    `merged_into`, confirmed by reading both, not assumed. So folding the POPULATED
    object (real `on_disk_path`/`remote_url`/etc.) INTO the empty PHANTOM would silently
    discard every one of the populated object's own properties, keeping only what
    `_PROJECT_ESTATE_LINK_TYPES` moves (links, never properties). This function always
    folds the OTHER way: `phantom` is retired INTO `populated` (which has nothing to
    lose; it was empty), and ONLY THEN does `rename_project` fix `populated`'s own
    `name` to `correct_case` IN PLACE, same object, same id, every property untouched
    throughout. `populated`'s uuid never changes; its CANONICAL now migrates too
    (a rename migrates the canonical too, by standing rule) when `correct_case` differs
    in case from its own: the case fix lands on the canonical as well as the name, and
    the pre-fix spelling becomes a resolvable alias.

    ATOMIC OR REFUSED, THE INVERTED RULE (a partial rename is strictly WORSE than none,
    because it destroys the one signal, agent_count 0, that currently tells the
    populated project apart from its phantom duplicate). EVERY precondition for EVERY
    step is checked BEFORE any write happens anywhere: `fold_project`'s own guards
    (both active, neither already merged, no contradicting non-name property) via the
    SAME `_resolve_project_ref`/`_contradicting_properties` fold_project itself uses,
    never re-derived, so this can never drift from what a bare fold_project call would
    decide, AND every named seat pin (`_peek_pin_value`, read-only) must exist, parse
    as valid TOML, and already declare `pin_key`. A pin already correct (its OWN current
    value equals `correct_case`) is not a failure, nothing to write for that seat,
    named in the result's `pins_already_correct`. ANY OTHER precondition failure
    anywhere, the fold's own guards OR a single unreadable/missing/keyless pin,
    REFUSES THE WHOLE OPERATION before a single write, naming exactly what failed.

    CROSS-DOMAIN HONESTY: the graph writes (fold, then rename, two separate
    transactions, since each function owns its own) and each pin file (a separate local
    filesystem write) cannot share one atomic commit. No function in this codebase can
    promise that, and this one does not pretend to. What it DOES promise: every
    precondition is proven BEFORE the first write, so the only way a partial state can
    occur is a genuine race between the preflight check and the write itself,
    vanishingly unlikely for a one-seat-at-a-time correction, but reported LOUDLY rather
    than silently if it happens: the result's `rename_failed`/`pin_write_failed` keys
    name exactly what's left inconsistent, and `unfold_project` is named as the recovery
    path for the fold half, never auto-invoked (a rollback is its own deliberate act,
    same law ack_handoff/every other reversal in this codebase already holds).

    SEAT-PIN REACH IS LOCAL-BOX ONLY, named not hidden (the same limit `push_guard`'s
    own reach question already surfaced): `seat_pin_paths` must be filesystem paths
    reachable from wherever this call runs. This function does not discover which
    seats need correcting; that is a separate, harder question (which seats exist,
    which box each one's `.osiris` actually lives on) deliberately left to the caller,
    matching correct_pin_value's own existing calling convention rather than inventing
    auto-discovery this pass.

    NAMED, NOT CLOSED, RESIDUAL: `on_disk_path`/`remote_url` are real SoftwareProject
    properties, never in the original enumeration of moved link types, and this
    function's DIRECTION CHOICE is what keeps them safe (the populated survivor's own
    properties are simply never touched), but that is a consequence of the direction,
    not a property this function proves. A caller who accidentally names the EMPTY
    object as `populated` would not be caught here; the property-preservation guarantee
    rests on the caller correctly identifying which side is actually populated, same
    trust boundary `fold_project` itself already carries for dupe/into.

    `execute=False` (the casefold auto-merge's own dry-run requirement, built as a
    function plus a dry-run mode from the start): runs EVERY precondition above unchanged, every
    check is already read-only, proven before any write, and returns `{"plan": {...}}`
    naming exactly what WOULD happen, without
    calling fold_project/rename_project/correct_pin_value at all. Same refusal shape
    either way: a precondition failure returns the identical `{"error": ...}` whether
    executing or previewing, since nothing has been written yet in either case. Default
    stays `True` (execute) so every existing caller is unchanged.

    Refuses LOUDLY, nothing written, on: blank populated/phantom/correct_case/evidence;
    populated==phantom; either not resolving to an ACTIVE SoftwareProject; either
    already merged; a genuine cross-object contradiction on any non-name/tag property
    (fold_project's own guard, reused verbatim); or ANY named seat pin failing its
    preflight read."""
    from src.orchestrator.offices import correct_pin_value
    from src.orchestrator.project_identity import rename_project

    populated = (populated or "").strip()
    phantom = (phantom or "").strip()
    correct_case = (correct_case or "").strip()
    evidence = (evidence or "").strip()
    if not evidence:
        return {"error": "evidence is required; a fold without evidence is an "
                         "auto-merge wearing a signature"}
    if not populated or not phantom or not correct_case:
        return {"error": "normalize_project_casing needs populated, phantom, and "
                         "correct_case"}
    if populated == phantom:
        return {"error": "populated and phantom name the same project; nothing to "
                         "normalize"}

    populated_row, populated_err = await _resolve_project_ref(
        actions.pool, populated, verb="normalize_project_casing")
    if populated_err:
        return populated_err
    phantom_row, phantom_err = await _resolve_project_ref(
        actions.pool, phantom, verb="normalize_project_casing")
    if phantom_err:
        return phantom_err
    if populated_row is None or phantom_row is None:
        missing = [label for label, row in
                  ((populated, populated_row), (phantom, phantom_row)) if row is None]
        return {"error": f"unknown SoftwareProject(s): {', '.join(missing)}; "
                         "normalize_project_casing never invents either side; both "
                         "duplicates must already exist"}
    if phantom_row["status"] == "merged":
        return {"error": f"{phantom_row['canonical']} is already folded; nothing to do"}
    if populated_row["status"] != "active":
        return {"error": f"{populated_row['canonical']} is {populated_row['status']}, "
                         "not active"}
    if phantom_row["status"] != "active":
        return {"error": f"{phantom_row['canonical']} is {phantom_row['status']}, "
                         "not active"}
    conflicts = await _contradicting_properties(
        actions.pool, phantom_row["id"], populated_row["id"])
    if conflicts:
        return {"error": f"{phantom_row['canonical']} and {populated_row['canonical']} "
                         f"carry contradicting values on: {', '.join(conflicts)}; this "
                         "may be two different projects, not one under two names; "
                         "normalize_project_casing refuses rather than destroy the "
                         "disagreement, exactly as fold_project would",
                "contradicted_on": conflicts}

    pins_ok: list[str] = []
    pins_already_correct: list[str] = []
    pin_failures: list[dict[str, Any]] = []
    for pin_path in seat_pin_paths:
        peek = _peek_pin_value(pin_path, pin_key)
        if not peek["ok"]:
            pin_failures.append({"path": pin_path, "error": peek["error"]})
            continue
        if peek["value"] == correct_case:
            pins_already_correct.append(pin_path)
        else:
            pins_ok.append(pin_path)
    if pin_failures:
        return {"error": "one or more seat pins failed preflight; REFUSING THE WHOLE "
                         "OPERATION before any write, a partial normalization is worse "
                         "than none",
                "pin_failures": pin_failures}

    if not execute:
        return {"plan": {
            "would_fold": phantom_row["canonical"], "into": populated_row["canonical"],
            "would_rename": populated_row["canonical"], "new_name": correct_case,
            "would_write_pins": pins_ok, "pins_already_correct": pins_already_correct,
        }}

    # THE NAMED EXCEPTION: normalize_project_casing has exactly one caller anywhere
    # (casefold_auto_merge_candidates, wired unconditionally into deploy so
    # capitalization merges never need to bottleneck on a human) and this fold_project
    # call is baked to force=True PERMANENTLY here, not exposed as a param, so the
    # deploy path can never be silently re-bottlenecked by this guard. The phantom side
    # is, by this function's own precondition, an empty duplicate (agent_count 0), so the
    # guard should almost never actually have anything to bypass, but force=True still
    # buys the mandatory `live_session_repointed` signal in fold_result if it does.
    fold_result = await fold_project(
        actions, dupe=phantom_row["canonical"], into=populated_row["canonical"],
        evidence=evidence, actor=actor, force=True,
        because="casefold_auto_merge_candidates: standing ruling authorizes automatic "
                "case-duplicate merge on deploy, never bottlenecked on a human")
    if fold_result.get("error"):
        # every precondition above was proven immediately before this call, a refusal
        # here would mean the graph changed between the check and the write (a real
        # race, not a bug in the check), and NOTHING has been written anywhere yet, so
        # the operation is still cleanly all-nothing.
        return {"error": f"fold_project itself refused despite passing every "
                         f"precondition above (a concurrent write, most likely): "
                         f"{fold_result['error']}"}

    rename_result = await rename_project(
        actions, project=populated_row["canonical"], new_name=correct_case,
        because=evidence, actor=actor, dry_run=False,
        # merge_into=True: the fold just above is WHY new_name collides. phantom_row
        # (the object correct_case's OWN canonical was minted under) was just folded
        # into populated_row a few lines up, so a collision here is the deliberate
        # point of this function, never a mistake to refuse (found by tracing a real
        # gap: the old active-only collision check never caught this because
        # fold_project had already flipped the phantom's status to 'merged' by the time
        # rename ran; widening the check to any status, correctly, made this call newly
        # refuse without this flag).
        merge_into=True)
    if rename_result.get("error"):
        return {"error": rename_result["error"], "folded": fold_result["folded"],
               "into": fold_result["into"],
               "note": "THE FOLD SUCCEEDED BUT THE RENAME THAT WAS SUPPOSED TO FOLLOW IT "
                       "REFUSED; a genuine race (the graph changed between the "
                       "precondition check and this call), not a design gap. The "
                       "duplicate is already retired; only the display NAME is still wrong. "
                       f"Recover with rename_project directly once the cause is clear: "
                       f"{rename_result['error']}"}

    pin_writes: list[dict[str, Any]] = []
    pin_write_failed: list[dict[str, Any]] = []
    for pin_path in pins_ok:
        result = correct_pin_value(
            pin_path, pin_key, correct_case,
            reason=f"normalize_project_casing: {evidence}")
        if result.get("error"):
            pin_write_failed.append({"path": pin_path, "error": result["error"]})
        else:
            pin_writes.append({"path": pin_path, **result})

    out: dict[str, Any] = {
        "folded": fold_result["folded"], "into": fold_result["into"],
        "edges_moved": fold_result["edges_moved"], "mounts_moved": fold_result["mounts_moved"],
        "renamed": rename_result["project"], "old_name": rename_result["old_name"],
        "new_name": rename_result["new_name"],
        "pins_written": pin_writes, "pins_already_correct": pins_already_correct,
    }
    if "live_session_repointed" in fold_result:
        # THE EXCEPTION'S PRICE, carried through: force=True on the fold above must
        # never make this signal silently vanish a layer up.
        out["live_session_repointed"] = fold_result["live_session_repointed"]
    if pin_write_failed:
        out["pin_write_failed"] = pin_write_failed
        out["note"] = ("THE GRAPH SIDE (FOLD + RENAME) SUCCEEDED BUT AT LEAST ONE PIN "
                      "WRITE FAILED AFTER PASSING PREFLIGHT; a genuine race, not a "
                      "design gap; this is a PARTIAL STATE, reported loudly rather than "
                      "silently. Recovery: unfold_project reverses the fold half (a "
                      "deliberate, separate act, never auto-invoked here); the failed "
                      "pin(s) above still need hand correction either way.")
    return out


async def casefold_auto_merge_candidates(
    actions: Actions, *, evidence: str, actor: str, execute: bool = False,
) -> dict[str, Any]:
    """The cheap, deterministic, no-model-arbitration blocking signal for case-only
    duplicates, "lowercase is law" and capitalization merging is meant to be automatic
    rather than bottlenecked on a human, ahead of any future model-arbitration layer.
    NOT A NEW MERGE MECHANISM: this is entirely a CANDIDATE FINDER that composes with
    `normalize_project_casing` (an existing primitive that already ships the reversible
    atomic-or-refused five-thing move); every write this function can ever cause is
    `normalize_project_casing`'s, never a re-derivation of fold/rename/pin logic here.

    THE DISCRIMINATION THAT MUST BE MADE EXPLICITLY: "coldspot/kast/rotten-apple may NOT
    be case duplicates; do not fold those." Measured live against the triage buckets
    (SoftwareProject/active, 58 objects): those three ARE `duplicate_suspect`, but each
    pair is a PATH-SHAPED canonical colliding with a BARE one on basename alone
    (`repo:/home/x/code/REPOS/coldspot` vs `repo:coldspot`), the same path-shaped-mint
    disease guarded against elsewhere, a DIFFERENT gap this function must never touch.
    Grouping by the FULL case-folded `canonical` (not a basename grouping) is what keeps
    this structurally correct: two canonicals differing ONLY in letter case group
    together; a path-shaped canonical never case-folds equal to a bare one no matter how
    their basenames match. Confirmed empirically the same way: the live population at
    the time of writing groups into ZERO genuine case-duplicate pairs (ramstein's own duplicate was
    already folded by hand before this function existed), reported honestly as
    `candidates: []`, never padded or assumed stale.

    THREE WAYS A GROUP IS SKIPPED, ALL NAMED LOUDLY IN `skipped`, NEVER A SILENT DROP:
    more than 2 members sharing one case-folded canonical (an N-way collision, not a
    clean pair, a human question); BOTH sides carrying live links (both populated, a
    genuine two-different-things possibility, exactly the case fold_project's own
    contradiction gate exists to catch one layer down, never guessed here); NEITHER side
    matching a fully-lowercase spelling (no clear lowercase-is-law winner between two
    mixed-case spellings, a human call). Only a pair with EXACTLY one populated (nonzero
    live link count) side, one phantom (zero) side, and exactly one of the two spelled
    fully lowercase becomes a candidate.

    `execute=False` IS THE DEFAULT (unlike `normalize_project_casing`'s own default):
    THIS function's whole purpose is a dry-run-first population survey; a caller wanting
    the live auto-merge must pass `execute=True` explicitly, an intentional asymmetry
    from its underlying primitive. Every candidate is still run through
    `normalize_project_casing` even in preview mode (its own `execute=False` proves
    every real precondition, contradiction, pin preflight, the SAME way the live path
    would, so a dry-run report is never optimistic about a merge that would actually
    refuse).

    NO TRIGGER SITE WIRED YET, by deliberate choice, not an oversight: this is the
    function only. Nothing calls it yet."""
    rows = await actions.pool.fetch(
        "SELECT lower(canonical) AS key, array_agg(id) AS ids, "
        "array_agg(canonical) AS canonicals FROM objects "
        "WHERE type='SoftwareProject' AND status='active' "
        "GROUP BY lower(canonical) HAVING count(*) > 1")
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        ids, canonicals = row["ids"], row["canonicals"]
        if len(ids) > 2:
            skipped.append({"canonicals": canonicals,
                            "reason": f"{len(ids)} active projects share this case-"
                            "folded canonical, not a clean pair; a human question"})
            continue
        oid_a, oid_b = ids
        can_a, can_b = canonicals
        link_a = await actions.pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) "
            "AND (valid_until IS NULL OR valid_until > now())", oid_a)
        link_b = await actions.pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) "
            "AND (valid_until IS NULL OR valid_until > now())", oid_b)
        if bool(link_a) == bool(link_b):
            skipped.append({"canonicals": canonicals,
                            "reason": f"both sides carry live links ({link_a}, {link_b}); "
                            "genuinely ambiguous which is the phantom, never guessed"
                            if link_a and link_b else
                            "neither side carries any live links; no populated side to "
                            "fold the other into, never guessed"})
            continue
        populated_can, phantom_can = (can_a, can_b) if link_a else (can_b, can_a)
        bare_a = str(can_a).removeprefix("repo:")
        bare_b = str(can_b).removeprefix("repo:")
        lower_a, lower_b = bare_a == bare_a.lower(), bare_b == bare_b.lower()
        if lower_a == lower_b:
            skipped.append({"canonicals": canonicals,
                            "reason": "no single fully-lowercase spelling between the "
                            "two; LOWERCASE IS LAW has no clear winner to apply, a "
                            "human question"})
            continue
        correct_case = (bare_a if lower_a else bare_b)
        result = await normalize_project_casing(
            actions, populated=populated_can.removeprefix("repo:"),
            phantom=phantom_can.removeprefix("repo:"), correct_case=correct_case,
            evidence=evidence, actor=actor, execute=execute)
        candidates.append({"populated": populated_can, "phantom": phantom_can,
                           "correct_case": correct_case, "result": result})
    return {"executed": execute, "candidates": candidates, "skipped": skipped}


async def remote_url_duplicate_candidates(
    actions: Actions, *, evidence: str, actor: str, execute: bool = False,
) -> dict[str, Any]:
    """CONSERVATIVE FIRST CUT: the population `duplicate_suspect` leaves after the
    casefold pass, SAME-BASENAME SoftwareProject pairs that are NOT case-fold duplicates (the
    casefold pass's own full-canonical grouping already excludes them). Measured live:
    exactly 3 SoftwareProject groups (rotten-apple 3-way, coldspot 2-way, kast 2-way),
    all a path-shaped local clone sharing a basename with a bare, heavily-linked
    canonical, the same path-shaped-mint disease guarded against elsewhere, structurally
    distinct from the case-fold question.

    THE BAR (deliberately narrow, per the scope this function was built to): auto-merge
    ONLY when both sides of a clean PAIR (never an N-way group, same skip discipline as
    the casefold pass) carry an IDENTICAL, non-empty `remote_url` assertion; matching
    basename alone is never sufficient (that trap is exactly what the casefold pass's own
    full-canonical grouping, one layer down, was built to dodge). On today's real
    population every group has remote_url on only ONE side (the bare canonical) and None
    on the path-shaped side, so the honest result is UNCERTAIN for all three, not a
    false positive; a future census run that lands a remote_url on the path-shaped clone
    too is what would make one a genuine candidate.

    DIRECTION, when the bar is met: the side with MORE live links survives as `into`; the
    other folds as `dupe`. Equal counts (no clear survivor) skips loudly, a human
    question, same as an N-way group.

    NOT A NEW MERGE MECHANISM, same law as the casefold pass: composes with
    `fold_project` (the reversible, contradiction-gated primitive already built for
    exactly this) and never re-derives its guard, but fold_project itself has no dry-run
    mode, so this preflights with the SAME `_contradicting_properties` check fold_project
    runs internally (the identical pattern normalize_project_casing's own dry-run preview
    already uses), so a dry-run report is never optimistic about a merge that would
    actually refuse. `execute=False` is the default, same asymmetry as its sibling."""
    rows = await actions.pool.fetch(
        "SELECT lower(CASE "
        "  WHEN canonical LIKE '%/%' THEN regexp_replace(canonical, '^.*/', '') "
        "  WHEN canonical LIKE '%:%' THEN regexp_replace(canonical, '^[^:]*:', '') "
        "  ELSE canonical END) AS basename, "
        "array_agg(id) AS ids, array_agg(canonical) AS canonicals "
        "FROM objects WHERE type='SoftwareProject' AND status='active' "
        "GROUP BY basename HAVING count(*) > 1")
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        ids, canonicals = row["ids"], row["canonicals"]
        if len(ids) > 2:
            skipped.append({"canonicals": canonicals,
                            "reason": f"{len(ids)} active projects share this basename, "
                            "not a clean pair; a human question"})
            continue
        oid_a, oid_b = ids
        can_a, can_b = canonicals
        remote_a = await actions.pool.fetchval(
            "SELECT value #>> '{}' FROM current_assertions "
            "WHERE object_id=$1 AND name='remote_url'", oid_a)
        remote_b = await actions.pool.fetchval(
            "SELECT value #>> '{}' FROM current_assertions "
            "WHERE object_id=$1 AND name='remote_url'", oid_b)
        if not remote_a or not remote_b or remote_a != remote_b:
            skipped.append({"canonicals": canonicals,
                            "reason": "remote_url does not match on both sides "
                            f"({remote_a!r} vs {remote_b!r}); the only bar this "
                            "conservative first cut trusts; a human question otherwise"})
            continue
        link_a = await actions.pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) "
            "AND (valid_until IS NULL OR valid_until > now())", oid_a)
        link_b = await actions.pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) "
            "AND (valid_until IS NULL OR valid_until > now())", oid_b)
        if link_a == link_b:
            skipped.append({"canonicals": canonicals,
                            "reason": f"equal live link counts ({link_a}); no clear "
                            "survivor to fold the other into, a human question"})
            continue
        into_can, into_oid = (can_a, oid_a) if link_a > link_b else (can_b, oid_b)
        dupe_can, dupe_oid = (can_b, oid_b) if link_a > link_b else (can_a, oid_a)
        conflicts = await _contradicting_properties(actions.pool, dupe_oid, into_oid)
        if conflicts:
            skipped.append({"canonicals": canonicals,
                            "reason": f"contradicting values on: {', '.join(conflicts)}; "
                            "likely two different projects sharing a basename, not one "
                            "under two paths"})
            continue
        if execute:
            result = await fold_project(actions, dupe=dupe_can, into=into_can,
                                        evidence=evidence, actor=actor)
        else:
            result = {"plan": {"would_fold": dupe_can, "into": into_can}}
        candidates.append({"dupe": dupe_can, "into": into_can, "remote_url": remote_a,
                           "result": result})
    return {"executed": execute, "candidates": candidates, "skipped": skipped}


async def name_alias_duplicate_candidates(
    actions: Actions, *, evidence: str, actor: str, execute: bool = False,
) -> dict[str, Any]:
    """The SECOND grounding signal remote_url_duplicate_candidates' own scope left for
    later: a SURVIVOR whose own graph already asserts a rename ("I am also called X") is
    stronger evidence than remote_url matching, which the house already trusts
    unattended; it is also stronger than the casefold lane's own bar (a spelling
    coincidence), which already executes on nothing but string shape.

    A REAL SPECIMEN, MEASURED, PROVED THE OPPOSITE OF WHAT IT LOOKED LIKE: repo:dtfb
    carries `name`='dealer-to-fb' as a CURRENT alias alongside its own 'dtfb', and
    repo:dealer-to-fb has no remote_url and no on_disk_path, exactly this clause's
    shape. But repo:dealer-to-fb was ALREADY status='merged' (self-service, a standing
    procedure working as intended) by the time this was scoped, a fully self-healed
    pair, not a live candidate. Checked ALL TEN live multi-current-name SoftwareProjects
    at the same time: every alias that resolves to a DIFFERENT object resolves to one
    already merged; the rest are self-declared aliases on one object with no separate
    duplicate at all. ZERO LIVE TARGETS IN THIS FLEET TODAY, built anyway because repos
    change name over time and a future rename needs this coverage, tested against
    synthetic fixtures the same way a comparable timestamp lane was tested. Only a REAL
    future rename whose husk carries no disk evidence will ever populate `candidates`
    here.

    THE BAR: a SURVIVOR (active) carries some OTHER active SoftwareProject's bare
    canonical or current `name` as one of its OWN current `name` aliases (never its own
    primary spelling), that is the husk. The husk must carry NO current `remote_url` AND
    NO current `on_disk_path` of its own: any disk evidence on the husk CONTRADICTS the
    alias rather than confirming it, a human question, never guessed. Both sides must be
    `status='active'` (from the dtfb/dealer-to-fb correction: a clause proposing to fold
    an already-merged object is worse than no clause), the husk-lookup itself already
    excludes non-active objects, so this can never even construct a stale candidate. An
    alias matching MORE THAN ONE other active object skips loudly as ambiguous, never
    guessed.

    NOT A NEW MERGE MECHANISM: composes with `fold_project` exactly like pieces 2/3,
    including its own `_contradicting_properties` preflight (a genuine disagreement on
    any OTHER property still refuses, same as every other lane), `execute=False` is the
    default, same asymmetry as its siblings."""
    rows = await actions.pool.fetch(
        "SELECT o.id AS survivor_id, o.canonical AS survivor_canonical, "
        "array_agg(DISTINCT a.value #>> '{}') AS names "
        "FROM objects o JOIN current_assertions a "
        "  ON a.object_id=o.id AND a.name='name' "
        "WHERE o.type='SoftwareProject' AND o.status='active' "
        "GROUP BY o.id, o.canonical HAVING count(DISTINCT a.value #>> '{}') > 1")
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        survivor_id, survivor_can = row["survivor_id"], row["survivor_canonical"]
        survivor_bare = str(survivor_can).removeprefix("repo:")
        for alias in (n for n in row["names"] if n != survivor_bare):
            husks = await actions.pool.fetch(
                "SELECT o2.id, o2.canonical FROM objects o2 "
                "WHERE o2.type='SoftwareProject' AND o2.status='active' "
                "AND o2.id <> $1 AND (o2.canonical = $2 OR EXISTS ("
                "  SELECT 1 FROM current_assertions ca WHERE ca.object_id=o2.id "
                "  AND ca.name='name' AND ca.value #>> '{}' = $3))",
                survivor_id, f"repo:{alias}", alias)
            if not husks:
                continue  # a self-declared alias matching no other active object, nothing to fold
            if len(husks) > 1:
                skipped.append({"survivor": survivor_can, "alias": alias,
                                "reason": f"{len(husks)} active projects answer to alias "
                                f"{alias!r}; ambiguous, never guessed"})
                continue
            husk_id, husk_can = husks[0]["id"], husks[0]["canonical"]
            remote = await actions.pool.fetchval(
                "SELECT value #>> '{}' FROM current_assertions "
                "WHERE object_id=$1 AND name='remote_url'", husk_id)
            disk = await actions.pool.fetchval(
                "SELECT value #>> '{}' FROM current_assertions "
                "WHERE object_id=$1 AND name='on_disk_path'", husk_id)
            if remote or disk:
                skipped.append({"survivor": survivor_can, "alias": alias, "husk": husk_can,
                                "reason": f"husk carries its own disk evidence "
                                f"(remote_url={remote!r}, on_disk_path={disk!r}); "
                                "contradicts the alias rather than confirming it, a "
                                "human question"})
                continue
            conflicts = await _contradicting_properties(actions.pool, husk_id, survivor_id)
            if conflicts:
                skipped.append({"survivor": survivor_can, "alias": alias, "husk": husk_can,
                                "reason": f"contradicting values on: {', '.join(conflicts)}; "
                                "likely two different projects, not one under two names"})
                continue
            if execute:
                result = await fold_project(actions, dupe=husk_can, into=survivor_can,
                                            evidence=evidence, actor=actor)
            else:
                result = {"plan": {"would_fold": husk_can, "into": survivor_can}}
            candidates.append({"dupe": husk_can, "into": survivor_can, "alias": alias,
                               "result": result})
    return {"executed": execute, "candidates": candidates, "skipped": skipped}
