"""recall(ref): the full, untruncated record for a Thread or Decision named by a short id,
UUID, or summary substring (the truncation recovery path for orient()'s capped summaries).

orient() caps open_threads/recent_decisions summaries to 160 chars in terse mode;
`recall(ref)` is how an agent gets the whole thing back without re-fetching everything via
verbose=True or guessing at it via search(). AUTO-DETECTS type: tries Thread first, then
Decision, since an agent pasting a short id off orient() shouldn't need to know which array
it came from. `kind` disambiguates on the rare collision (two objects sharing an 8-hex-char
UUID prefix) or just skips the extra query.

Composes the same resolution sequence resolve_thread/record_decision already use privately
(`_find_thread`/`_find_decision` in capture.py: UUID -> short-id PREFIX -> summary
substring) rather than duplicating it or widening `resolve_ref` globally: prefix-matching
everywhere risks ambiguity collisions in existing callers never designed for it, so this
stays its own small, focused function.

NOTES AND ADDENDA NOW SURFACE HERE (amend_decision's own docstring once disclosed "recall()
never reads it back" as a real, unfixed gap blocking the AMEND family's merge). This is the
surface a Decision's or Thread's readers already use to get the whole record back, the same
reasoning `_fn_practices` already applied for amend_practice's amendments (folded into
`practices()` as the one live surface every caller already uses), applied here to recall()
instead, since that is Decision/Thread's own equivalent surface, not a listing composition.
annotate_thread's `note:%` rows carried the identical gap (verified: zero callers of
`thread_notes` anywhere outside tests, same as `decision_addenda` before this fix), fixed in
the same pass since both live in this same function, not a second, separate defect worth
leaving half-mended right next to the first.

BEARS_ON'S OWN READ-BACK: a Thread's `bears_on_from` list is every live `answers` edge FROM
a Decision INTO it (mint_bears_on's own edge) - decisions that speak to this row without
having closed it, oldest first. Scoped to recall() only, not orient()'s summary view: this
is a per-object query, appropriate for the one-thread-at-a-time surface, not for a
per-session listing that would multiply it by every open thread on the board.

NARROWS' OWN READ-BACK, same reasoning: a Decision's `narrowed_by` list is every live
`narrows` edge FROM a later Decision INTO it. `mint_narrows` is non-burying by construction,
so nothing about the bounded decision's own record would otherwise show that a later ruling
limited it.

THE CORRECTIVE ANALOG'S OWN READ-BACK: refute_practice/kill_superstition used to write only
a plain `refuted_by`/`killed_by` PROPERTY on the Practice/Superstition they closed, no
reverse-queryable edge at all, so a Decision's own record had nothing to show for what it
fixed. `practices_refuted`/`superstitions_killed` are every live edge of the same name FROM
a Practice/Superstition INTO this Decision, same shape as narrowed_by/bears_on_from."""
from __future__ import annotations

import re
import uuid
from typing import Any

import asyncpg

from src.orchestrator.temporary import is_temporary

_KINDS = ("thread", "decision")

# The migrated-board address form: an old task number like "#42" resolves to the object that
# carries it as `legacy_task_ref`. The one-time import that made those objects (August 2026) has
# been taken out; this reading STAYS, for the objects it left in the graph. A bare decimal, with
# or without the leading '#' mail always writes it with.
_LEGACY_TASK_ID_RE = re.compile(r"^#?(\d+)$")


async def _find_by_legacy_task_ref(
    pool: asyncpg.Pool, task_id: str,
) -> list[tuple[uuid.UUID, str, str | None]]:
    """Every ACTIVE object carrying legacy_task_ref.id == task_id, any store. A bare task
    number is only unique PER STORE (task_sync.py's own binding rule, proven the hard way);
    more than one hit here is a real ambiguity, never resolved by picking the first row."""
    rows = await pool.fetch(
        "SELECT a.object_id, o.type, a.value ->> 'store' AS store "
        "FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "WHERE a.name = 'legacy_task_ref' AND a.value ->> 'id' = $1 AND o.status = 'active'",
        task_id,
    )
    return [(r["object_id"], r["type"], r["store"]) for r in rows]


async def _full_record(pool: asyncpg.Pool, oid: uuid.UUID, otype: str) -> dict[str, Any] | None:
    """Every CURRENT property on one object, winner-per-name, untruncated: None when no
    ACTIVE object of exactly this type exists at that id. `_find_thread`/`_find_decision`
    trust an explicit-UUID-shaped ref as intent WITHOUT checking existence (the standing
    convention, correct for the write functions they were built for); this is where
    recall() actually checks, so a syntactically-valid-but-nonexistent UUID refuses
    honestly instead of returning an empty shell of nulls.

    `note:%`/`addendum:%` properties are EXCLUDED from the flat per-name dump above and
    folded back in as `notes`/`addenda`, an ordered, oldest-first list via `thread_notes`/
    `decision_addenda`, always present (empty list, never an absent key, per this project's
    own convention against a bucket collapsing to silence). Left in the flat dump, each one
    would appear as one more `note:a3f9c012`-shaped key: unordered (SQL sorts by the RANDOM
    `_append_property_name` suffix, not time), untimestamped (this query never selects
    `observed_at`), and undiscoverable unless a reader already knew the prefix to look for,
    functionally unreadable despite being technically present, which is exactly what made
    the original gap easy to miss. `observed_at` is stringified here (`.isoformat()`), not
    left as asyncpg's raw datetime, this dict crosses the MCP wire as this function's own
    caller, and every other datetime bound for that trip in this codebase is stringified at
    its own call site (mcp_server.py has no blanket encoder); `thread_notes`/`decision_
    addenda` keep returning real datetimes for their own direct callers (tests, `lap()`),
    unchanged."""
    canonical = await pool.fetchval(
        "SELECT canonical FROM objects WHERE id=$1 AND type=$2 AND status='active'",
        oid, otype)
    if canonical is None:
        return None
    rows = await pool.fetch(
        "SELECT DISTINCT ON (a.name) a.name, a.value #>> '{}' AS value "
        "FROM current_assertions a WHERE a.object_id=$1 "
        "AND a.name NOT LIKE 'note:%' AND a.name NOT LIKE 'addendum:%' "
        "AND a.name NOT IN ('written_harness', 'written_model') "
        "ORDER BY a.name, a.confidence DESC, a.observed_at DESC, a.id DESC", oid)
    record: dict[str, Any] = {"id": str(oid)[:8], "canonical": canonical, "type": otype,
                              **{r["name"]: r["value"] for r in rows}}
    record["written_by"] = await _written_by(pool, oid)
    from src.orchestrator.compositions import projects_of

    # found by its words it can be any project's: the record says whose it is
    record["project"] = (await projects_of(pool, [oid])).get(str(oid))
    from src.orchestrator import open_format

    mark = (await open_format.imported_marks(pool, [oid])).get(str(oid))
    if mark is not None:  # first in the record: this was read from a file, not decided here
        record = {"from_file": {**mark, "label": open_format.label(mark)}, **record}
    if otype == "Thread":
        from src.orchestrator.capture import thread_notes
        notes = await thread_notes(pool, oid)
        record["notes"] = [{**n, "observed_at": n["observed_at"].isoformat()} for n in notes]
        # BEARS_ON'S OWN READ-BACK: mint_bears_on() mints an `answers` edge from a fresh
        # Decision onto exactly the stale row it speaks to, without closing it, but
        # nothing ever read that edge back onto the thread's own surface, so a reader
        # recalling this row had no way to see "N decisions already speak to this" and
        # could re-measure something already answered (the exact shape most stale board
        # rows turned out to be in an earlier audit). Live edges only (valid_until IS
        # NULL): an unmerge/retraction must not go on citing a row. Shared with
        # obligation_hygiene's own nudge via `thread_answering_decisions`, batched there,
        # one query here too, single-object shape, never two copies of the same SQL free
        # to drift.
        from src.orchestrator.capture import thread_answering_decisions

        record["bears_on_from"] = (await thread_answering_decisions(pool, [oid])).get(oid, [])
    elif otype == "Decision":
        from src.orchestrator.capture import decision_addenda
        addenda = await decision_addenda(pool, oid)
        record["addenda"] = [{**a, "observed_at": a["observed_at"].isoformat()}
                              for a in addenda]
        # NARROWS' OWN READ-BACK: `mint_narrows` is non-burying by construction, the
        # bounded decision's own standing and status are untouched, so nothing about its
        # own record would ever show that a later ruling limited it. The edge existing in
        # the links table is not the fix by itself: a reader who finds this decision and
        # not its bound inherits an overreaching verdict at full authority, the exact
        # failure this edge exists to prevent. Same shape Thread's `bears_on_from` already
        # proves. Live edges only (valid_until IS NULL): an unmerge/retraction must not go
        # on citing a bound that no longer holds.
        narrowers = await pool.fetch(
            "SELECT d.id, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=d.id "
            "  AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "  AS summary "
            "FROM links l JOIN objects d ON d.id=l.from_id AND d.type='Decision' "
            "WHERE l.to_id=$1 AND l.type='narrows' AND l.valid_until IS NULL "
            "ORDER BY d.created_at", oid)
        record["narrowed_by"] = [
            {"id": str(r["id"])[:8], "summary": (r["summary"] or "")[:160]}
            for r in narrowers]
        # THE CORRECTIVE ANALOG'S OWN READ-BACK: refute_practice/kill_superstition used to
        # write only a plain killed_by/refuted_by PROPERTY on the Practice/Superstition
        # they closed, no reverse-queryable edge, so a Decision's own record had nothing
        # to show for what it refuted or killed. Same live-edges-only shape as
        # narrowed_by/bears_on_from (an unmerge/retraction must not go on citing a fix
        # that no longer holds).
        refuted = await pool.fetch(
            "SELECT p.id, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=p.id "
            "  AND a.name='statement' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "  AS statement "
            "FROM links l JOIN objects p ON p.id=l.from_id AND p.type='Practice' "
            "WHERE l.to_id=$1 AND l.type='refuted_by' AND l.valid_until IS NULL "
            "ORDER BY p.created_at", oid)
        record["practices_refuted"] = [
            {"id": str(r["id"])[:8], "statement": (r["statement"] or "")[:160]}
            for r in refuted]
        killed = await pool.fetch(
            "SELECT s.id, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=s.id "
            "  AND a.name='statement' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "  AS statement "
            "FROM links l JOIN objects s ON s.id=l.from_id AND s.type='Superstition' "
            "WHERE l.to_id=$1 AND l.type='killed_by' AND l.valid_until IS NULL "
            "ORDER BY s.created_at", oid)
        record["superstitions_killed"] = [
            {"id": str(r["id"])[:8], "statement": (r["statement"] or "")[:160]}
            for r in killed]
    return record


async def _written_by(pool: asyncpg.Pool, oid: uuid.UUID) -> dict[str, Any]:
    """Who wrote this entry first: the agent, and the program and model it was running.

    The first statement of the summary is the writing; a later correction by someone else
    never takes the credit. Entries carry the program and model themselves (writer.py); one
    from before that takes them from the agent's own record. What nobody recorded is None,
    never a guess."""
    first = await pool.fetchrow(
        "SELECT source_id, observed_at FROM assertions WHERE object_id=$1 AND name='summary' "
        "ORDER BY observed_at, id LIMIT 1", oid)
    if first is None:
        return {"agent": None, "harness": None, "model": None, "at": None}
    found = {(r["type"], r["name"]): r["value"] for r in await pool.fetch(
        "SELECT DISTINCT ON (o.type, a.name) o.type, a.name, a.value #>> '{}' AS value "
        "FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE (o.id=$1 AND a.name IN ('written_harness', 'written_model')) "
        "   OR (o.type='Agent' AND o.canonical=$2 AND a.name IN ('harness', 'model')) "
        "ORDER BY o.type, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC",
        oid, first["source_id"])}
    own = {name: value for (_, name), value in found.items()}
    if str(first["source_id"]).startswith("imported("):
        # a file's claim about its author: never the importer, never an agent of this graph
        return {"agent": None, "harness": None, "model": None,
                "at": first["observed_at"].isoformat()}
    return {"agent": first["source_id"],
            **({"temporary": True} if is_temporary(first["source_id"]) else {}),
            "harness": own.get("written_harness") or own.get("harness"),
            "model": own.get("written_model") or own.get("model"),
            "at": first["observed_at"].isoformat()}


async def recall(pool: asyncpg.Pool, ref: str, *, kind: str | None = None) -> dict[str, Any]:
    """The full, untruncated record for a Thread or Decision. `ref` = a UUID, the 8-char
    short-id prefix orient() already hands you, or a summary substring. `kind`
    ('thread'|'decision') skips auto-detection when you already know which; omitted, tries
    Thread then Decision. Refuses loudly (never guesses) when nothing matches either type,
    or when `kind` itself is not one of the two real values."""
    from src.orchestrator.capture import RefElsewhere, _find_decision, _find_thread

    if kind is not None and kind not in _KINDS:
        return {"error": f"kind must be 'thread' or 'decision', got {kind!r}"}

    legacy_match = _LEGACY_TASK_ID_RE.match(ref.strip())
    if legacy_match:
        hits = await _find_by_legacy_task_ref(pool, legacy_match.group(1))
        if len(hits) > 1:
            stores = sorted({h[2] for h in hits if h[2] is not None})
            return {"error": f"{ref!r} matches legacy_task_ref id={legacy_match.group(1)!r} "
                             f"in {len(hits)} stores {stores}, a bare task number is only "
                             "unique per store; recall never guesses which one you mean"}
        if len(hits) == 1:
            oid, otype, _store = hits[0]
            rec = await _full_record(pool, oid, otype)
            if rec is not None:
                return rec
        # zero hits (or a dangling id with no active object): not migrated, or not this
        # id: fall through to the ordinary resolution sequence unchanged, so a task
        # number like "#42" typed before any migration still resolves via a
        # Thread/Decision that happens to quote it, exactly as it always has.

    tried: list[str] = []
    if kind in (None, "thread"):
        try:
            tid = await _find_thread(pool, ref)
        except RefElsewhere as e:  # words that name promises in more than one project
            return {"error": str(e)}
        rec = await _full_record(pool, tid, "Thread") if tid is not None else None
        if rec is not None:
            return rec
        tried.append("thread")
    if kind in (None, "decision"):
        did = await _find_decision(pool, ref)
        rec = await _full_record(pool, did, "Decision") if did is not None else None
        if rec is not None:
            return rec
        tried.append("decision")
    return {"error": f"no {'/'.join(tried)} matches {ref!r}, recall never guesses; "
                     "try search(query=...) for a broader sweep"}
