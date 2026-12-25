"""OWNER NORMALIZATION: ships mechanically, never via a coordinator's hand pass. Every
OPEN obligation Thread whose `owner` is one of three recognizable non-durable shapes
gets a compensating assertion pointing it at a durable one:

  (a) a bare PROJECT NAME (e.g. "ballgem", not "seat:..." or a seat handle) resolves to
      that project's COORDINATING SEAT. Reuses roster()'s own hard-won agreement
      classification (governed/shared-house/single-match/conflict/no-match, the same
      precedent obligation_hygiene.py's resolve_owner_target ladder rung 1 already
      established) rather than a second, cheaper, and inevitably drifting re-derivation
      of the same judgment calls.
  (b) a DEAD/RETIRED agent id resolves to that lineage's live head (agents.py's own
      `lineage_head`, the same forward succeeded_by walk send_message's reply-routing
      already trusts). "Dead" is never read off objects.status (a superseded ancestor
      can stay status='active' forever, lineage_head's own documented husk gap), only
      whether lineage_head's own walk lands somewhere else.
  (c) an EMPTY owner (no current assertion, or an empty string) on a thread that DOES
      carry a `repo` property resolves the same way as (a), via that repo.

A row this can't resolve a coordinator for (no-match/conflict/shared-house-with-no-
manager, or an empty owner with no repo to resolve from at all) is never guessed at.
It folds into ONE Thread on the operator's own backlog per affected project (never one
row-per-obligation; the whole point is that the desk stops being the pile, exactly the
failure a prior specimen of dozens of individual nudges landing on the operator's desk
showed), with a STABLE summary text carrying no live count: an embedded count breaks
open_thread's own dedup-on-summary and mints one thread per run instead of one, ever.

Compensating, never destructive: `assert_property` at the SAME evidence class the prior
owner almost always carries (self_declared) writes a NEW current row from a NEW source
(`migration:<name>`). The prior owner's own assertion stays exactly where it was, under
its own source, in history (the constitution's own compensating-event law); this is
ordinary multi-source corroboration, the same shape a prior census/retire pass already
used to normalize thousands of other (object,name) pairs.

A live agent id, a `seat:` canonical, a bare seat HANDLE (checked before the project-name
rung: resolve_owner_target's own rung 0 correction, since a seat's bare handle and a
project's bare name are indistinguishable strings), or the literal 'operator' are already
durable or already-routed and are left untouched.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.parsers.base import EvidenceClass
from src.parsers.evidence import confidence_for

MIGRATION_SOURCE = "migration:0059_owner_normalization"
_EC = EvidenceClass.SELF_DECLARED.value
_CONF = confidence_for(EvidenceClass.SELF_DECLARED)


async def _coordinating_seat_for_project(
    pool: asyncpg.Pool, project: str,
) -> tuple[str | None, str | None]:
    """The durable SEAT that coordinates `project`: roster()'s own agreement
    classification, stopped at the seat id (never descended to a live holder, since this
    writes a permanent owner, not a DM target, so occupancy must never enter the choice).
    (seat_id, None) on a clean resolution; (None, reason) otherwise, never guessed,
    EXCEPT the operator's own peer-pair-with-no-manager case, which resolves to
    the literal `("operator", None)` (see the `agreement == "conflict"` branch below):
    a project two PEER-BONDED seats jointly govern, with NEITHER carrying any manager
    edge at all, ships mechanically to the operator's own queue rather than folding into
    a "needs a human call" surfacing thread. The operator already IS that human call,
    named durably instead of via an extra hop through a thread."""
    from src.orchestrator.seats import manager_of_seat, peer_of_seat, roster

    out = await roster(pool, repo=project)
    agreement, matches = out.get("agreement"), out.get("matches") or []

    if agreement == "conflict" and len(matches) == 2:
        seat_a, seat_b = matches[0]["seat"], matches[1]["seat"]
        if await peer_of_seat(pool, seat_a) == seat_b:
            if (await manager_of_seat(pool, seat_a) is None
                    and await manager_of_seat(pool, seat_b) is None):
                # PEER-GOVERNED PROJECT OWNS TO THE OPERATOR: when a project's governors
                # are peers with no manager, this rung answers 'operator', never None and
                # never a fold thread. "No manager" is read literally: NEITHER peer
                # carries an active managed_by edge to ANYONE (manager_of_seat's own
                # None-means-genuinely-unmanaged contract), not merely "neither manages
                # the other". That narrower question is exactly what the manager_seat
                # branch immediately below already answers, for the (rarer) case where
                # peer_of_seat itself doesn't hold and a real manager edge exists between
                # the two contested seats. A peer pair where one of them happens to
                # ALSO be managed by some third seat is deliberately NOT this case: that
                # third seat is a real coordinator on record, so this still folds to
                # a human call via the ambiguous branch below rather than short-
                # circuiting to the operator.
                return "operator", None
            return None, (f"peer pair for project {project!r} ({seat_a}, {seat_b}), "
                          "shared ownership, no single coordinator to pick")
        manager_seat = (
            seat_b if await manager_of_seat(pool, seat_a) == seat_b else
            seat_a if await manager_of_seat(pool, seat_b) == seat_a else None)
        if manager_seat is not None:
            return manager_seat, None
        seats = ", ".join(m["seat"] for m in matches)
        return None, f"ambiguous: {len(matches)} seats claim project {project!r} ({seats})"

    if agreement == "governed":
        chosen = next((m for m in matches if "charter" in m["via"]), None)
        if chosen is not None:
            return chosen["seat"], None
        return None, f"governed project {project!r} has no charter-holding seat"

    if agreement == "shared-house":
        manager_seat = out.get("manager")
        if manager_seat:
            return manager_seat, None
        return None, f"shared-house project {project!r} has no manager on record"

    if agreement == "single-match":
        return matches[0]["seat"], None

    if agreement == "no-match":
        return None, f"no seat's charter or pin names project {project!r}"

    seats = ", ".join(m["seat"] for m in matches) if matches else ""
    reason = (f"ambiguous project {project!r} ({seats})" if seats
              else f"no coordinator for project {project!r}")
    return None, reason


NO_SEAT = ("owner was left out: a session's name may not come back, so the promise belongs to "
           "the project, and is recorded as written by you")


async def names_itself_without_a_seat(
    pool: asyncpg.Pool, owner: str | None, caller: str,
) -> bool:
    """An agent that names itself as owner and holds no seat. Such an agent may never come
    back, so its promise is the project's, exactly as if it had left the owner out."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.seats import held_seat

    if (owner or "").strip().lower() not in (caller.lower(), _generation(caller)[0].lower()):
        return False
    return await held_seat(pool, caller) is None


async def resolve_owner_seat(
    pool: asyncpg.Pool, raw: str, *, project: str | None = None,
) -> str | None:
    """THE SHARED OWNER RESOLVER, covering both the write-time laws and this migration:
    one function, not two copies deriving the same three rules twice. This is the ONE
    gap `classify_thread_owner` deliberately left alone, since a bare handle is already
    durable enough for the migration's own purposes and it never needed the resolved
    canonical back, only "leave it alone". An owner is a Seat's own canonical or the
    literal 'operator', nothing else. This resolves everything short of that on entry,
    never guesses past what it can prove:
      - 'operator' -> itself, unchanged (the literal string only; `_OPERATOR_ACTORS`'s
        other sentinels, 'analyst:operator'/'console', identify a CALLER's actor, not a
        thread's owner, and are deliberately not accepted here).
      - `seat:<...>` already active -> itself, confirmed live via `_resolve_active_seat`.
      - `agent:<...>` -> `lineage_head`'s own currently-held seat (a dead generation
        resolves through its lineage to whoever is holding the seat now, not a grave).
      - anything else -> a bare handle, matched CASE-INSENSITIVELY against an active
        Seat's own `handle` property, the exact query `obligation_hygiene.
        resolve_owner_target`'s own rung 0 already uses (a seat's bare handle and a
        project's bare name are indistinguishable strings, so this is checked BEFORE
        any project-name attempt). Deliberately NOT `binding_of_handle` (which also
        requires a currently-active HOLDER): an owner names the ROLE a thread belongs
        to, not who happens to be answering mail for it at this exact instant. A
        briefly-vacant seat is still a valid owner.
      - if the handle match also fails and `project` is given, `_coordinating_seat_for_
        project`: the SAME agreement-classification (governed/shared-house/single-
        match/conflict/no-match) this migration's own owner-normalization already
        trusts, not a second, cheaper re-derivation via a bare governs-edge lookup.
        This can itself answer the literal 'operator' (never a `seat:...` canonical) for
        a peer-governed project with no manager on record, already one of this
        function's own four accepted owner shapes, so nothing downstream needs to
        special-case it.
    None when nothing above resolves: the caller's own job to refuse (the write-time
    gate) or fall back further (this migration's own project-coordinator default),
    never this function's job to guess past its four rules.

    A MALFORMED `agent:<...>` (strings shaped like an agent id that were never one, so
    `lineage_head`/`held_seat` finds nothing) used to return None immediately here,
    never reaching the handle or project rungs a bare string gets: the ONE prefix
    that couldn't fall through. It now falls through same as everything else: no
    seat holds that lineage, so try it as a bare handle, then as a project's
    coordinator, before finally giving up."""
    from src.orchestrator.agents import lineage_head
    from src.orchestrator.seats import _resolve_active_seat, held_seat

    raw = (raw or "").strip()
    if not raw:
        return None
    if raw == "operator":
        return "operator"
    if raw.startswith("seat:"):
        row = await _resolve_active_seat(pool, raw)
        return row["canonical"] if row else None
    if raw.startswith("agent:"):
        head = await lineage_head(pool, raw)
        seat = await held_seat(pool, head)
        if seat is not None:
            return str(seat["seat_id"])
    seat_canon = await pool.fetchval(
        "SELECT o.canonical FROM objects o JOIN current_assertions a ON a.object_id=o.id "
        "WHERE o.type='Seat' AND o.status='active' AND a.name='handle' "
        "AND lower(a.value #>> '{}') = lower($1) LIMIT 1", raw)
    if seat_canon is not None:
        return str(seat_canon)
    if project:
        coord, _reason = await _coordinating_seat_for_project(pool, project)
        if coord is not None:
            return coord
    return None


async def classify_thread_owner(
    pool: asyncpg.Pool, owner: str | None, repo: str | None,
) -> dict[str, Any]:
    """One thread's own owner, classified against the three rewritable shapes. Returns
    `{"class": "ok"|"project_name"|"dead_agent"|"empty", "new_owner": <seat canonical>|
    None, "project": <the project this verdict resolved against, for no-coordinator
    folding>|None, "reason": <why new_owner is None, when class != "ok">|None}`. "ok"
    covers everything already durable or intentionally left alone, never touched."""
    from src.orchestrator.agents import lineage_head
    from src.orchestrator.obligation_hygiene import _project_name_for

    raw = (owner or "").strip()

    if not raw:
        if not repo:
            return {"class": "empty", "new_owner": None, "project": None,
                    "reason": "no repo on this thread, nothing to resolve a coordinator "
                             "from"}
        seat, reason = await _coordinating_seat_for_project(pool, repo)
        return {"class": "empty", "new_owner": seat, "project": repo, "reason": reason}

    if raw.lower() == "operator" or raw.startswith("seat:"):
        return {"class": "ok", "new_owner": None, "project": None, "reason": None}

    if raw.startswith("agent:"):
        # "dead/retired generation" is never read off objects.status, a superseded
        # ancestor can stay status='active' forever (lineage_head's own documented husk
        # gap: false_mint healing never flips it). lineage_head's own forward walk is the
        # one authority for "is this id still the name a live agent answers to."
        head = await lineage_head(pool, raw)
        if head != raw:
            return {"class": "dead_agent", "new_owner": head, "project": None, "reason": None}
        return {"class": "ok", "new_owner": None, "project": None, "reason": None}

    is_seat_handle = await pool.fetchval(
        "SELECT 1 FROM objects o JOIN current_assertions a ON a.object_id=o.id "
        "WHERE o.type='Seat' AND o.status='active' AND a.name='handle' "
        "AND lower(a.value #>> '{}') = lower($1) LIMIT 1", raw)
    if is_seat_handle:
        return {"class": "ok", "new_owner": None, "project": None, "reason": None}

    project_name = await _project_name_for(pool, raw)
    if project_name is not None:
        seat, reason = await _coordinating_seat_for_project(pool, project_name)
        return {"class": "project_name", "new_owner": seat, "project": project_name,
               "reason": reason}

    return {"class": "ok", "new_owner": None, "project": None, "reason": None}


_OPEN_OBLIGATIONS_SQL = """
    SELECT o.id, o.canonical,
        (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id
         AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1)
        AS owner,
        (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id
         AND a.name='repo' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1)
        AS repo
    FROM objects o
    WHERE o.type='Thread' AND o.status='active'
      AND EXISTS (SELECT 1 FROM current_assertions ca WHERE ca.object_id=o.id
                  AND ca.name='kind' AND ca.value #>> '{}' = 'obligation')
      AND EXISTS (SELECT 1 FROM current_assertions ca WHERE ca.object_id=o.id
                  AND ca.name='status' AND ca.value #>> '{}' = 'open')
"""


async def plan_owner_normalization(pool: asyncpg.Pool) -> dict[str, Any]:
    """DRY RUN, never writes. Every open obligation whose owner needs normalizing, plus
    the folded no-coordinator surfacing grouped by project (or, for an empty owner with no
    repo at all, grouped under `None`)."""
    rows = await pool.fetch(_OPEN_OBLIGATIONS_SQL)
    resolved: list[dict[str, Any]] = []
    no_coordinator: dict[str | None, list[dict[str, Any]]] = {}
    for row in rows:
        verdict = await classify_thread_owner(pool, row["owner"], row["repo"])
        if verdict["class"] == "ok":
            continue
        entry = {"id": row["id"], "thread": row["canonical"], "current_owner": row["owner"],
                 "repo": row["repo"], **verdict}
        if verdict["new_owner"] is None:
            no_coordinator.setdefault(verdict["project"], []).append(entry)
        else:
            resolved.append(entry)
    return {
        "resolved": resolved, "no_coordinator": no_coordinator,
        "obligations_scanned": len(rows),
        "resolved_count": len(resolved),
        "no_coordinator_projects": len(no_coordinator),
    }


async def apply_owner_normalization(
    actions: Actions, *, skip_projects: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Applies `plan_owner_normalization`'s own plan: a compensating owner assertion per
    resolved row, and one folded Thread per project with no resolvable coordinator (never
    one per obligation, the desk-is-the-pile failure this exists to avoid). Idempotent
    in RESULT (the winning owner value never drifts on a re-run) though not in ROW COUNT
    (assert_property mints a fresh same-value row at a later observed_at each run:
    "confirmed still true at T2" is real information, assert_property's own documented
    law, never a reason to special-case a skip here).

    `skip_projects` (a known data defect in one project's own peer_of/managed_by edges
    between its two governing seats, which the operator judged that project's own data
    defect to own, not this migration's to touch, so no resolver patch, no --apply on
    it) drops matching entries from BOTH halves before writing/folding anything for them,
    a caller-scoped exclusion, never a change to what the resolver itself concludes.
    `None` (the default) applies the full plan unchanged, exactly as this migration's own
    one-time run and every prior call here already did."""
    from src.orchestrator.capture import open_thread

    now = datetime.now(UTC)
    plan = await plan_owner_normalization(actions.pool)
    skip = skip_projects or frozenset()
    written = []
    for entry in plan["resolved"]:
        if entry["project"] in skip:
            continue
        assert entry["new_owner"] is not None
        await actions.assert_property(
            entry["id"], "owner", entry["new_owner"], MIGRATION_SOURCE, now, _CONF,
            evidence_class=_EC)
        written.append({"thread": entry["thread"], "new_owner": entry["new_owner"]})
    surfaced = []
    for project, entries in plan["no_coordinator"].items():
        if project in skip:
            continue
        label = project or "(no project on record)"
        summary = (f"OWNER NORMALIZATION: no coordinating seat resolves for {label}'s "
                   "open obligations, this migration could not pick one mechanically, "
                   "needs a human call")
        thread_id = await open_thread(
            actions, summary, kind="question", owner="operator", repo=project,
            source=MIGRATION_SOURCE,
            unlinked_because="owner-normalization migration surfacing a gap it "
                             "deliberately refuses to guess at")
        surfaced.append({"project": project, "thread": str(thread_id),
                         "obligation_count": len(entries)})
    return {"written": written, "surfaced": surfaced,
           "obligations_scanned": plan["obligations_scanned"]}
