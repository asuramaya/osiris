"""Compositions: the composer's primitive, a saved, forkable spec over the graph.

The front end was never a page; it's the *composer*, the place where intent becomes a
composition over neutral primitives. A composition is a small op-tree the substrate
executes. It unifies the *watch* (a saved subscription) and the *lens* (a saved query)
into ONE first-class object, so opinion lives in the composition the USER owns, not
welded into engine code. Compositions are authored from a sentence via the MCP tools;
the substrate runs them; the views render them.

The op set is small and CLOSED, grounded in Palantir's Object Set API + Notion's
rollups, which independently land on the same vocabulary (see docs/COMPOSER.md). Anything
the ops can't express is a Function (a named transform), never a new op.

Ops (neutral, composable, the equivalent of Notion's filter/relation/rollup):
  {"op":"subject"}                                 -> the object you're looking at
  {"op":"select","object_type":?,"where":[...],"status":?,"subject_link":?,"scope":?}
       -> objects matching conditions (.filter). `status` is opt-in:
       omitted = active-only (the historical default, byte-identical); "any" lifts the
       filter; an explicit list narrows to exactly those. `subject_link` is opt-in:
       `{"link_type":?,"direction":in|out}` narrows to
       the one-hop neighborhood of the RUNTIME subject via that link (same "in"/"out"
       convention as `traverse`/`_rollup`), inert (old behavior, byte-identical)
       whenever the key is absent OR no subject is bound, so an unfiltered composition
       like `browse`'s own default run is untouched; only a subject-bound run (e.g. a
       `bind_subject` row_action's drill-in) narrows. `scope` (added later to extend the
       Browse tab cutover with "types"/"status") is opt-in:
       `{"case_id":?,"project":?,"q":?,"types":[...]?,
       "status":?,"exclude_types":?,"cursor":{"before_created_at":?,"before_id":?},
       "limit":?}`, delegates to `list_objects_scoped`, the SAME function /objects' own
       REST route calls (one definition, not a second copy) for case/project scoping
       (multi-repo, case-insensitive), word-order-proof search, a multi-select type
       filter (`types`), an extra status equality narrowing (`status`, layered on top of
       the historical "not a terminal status" rule, never replacing it), exclude_types,
       and keyset pagination.
       Absent = untouched, byte-identical. When present it supersedes `canonical_prefix`
       (ignored, no equivalent) and `status` (list_objects_scoped's own historical "not a
       terminal status" rule wins instead) on that ONE row-fetch step; `subject_link`
       still composes as a post-filter either way.
  {"op":"traverse","from":N,"direction":,"hops":}  -> objects N hops away (.searchAround)
  {"op":"collect","from":N,"properties":[],"transform":?} -> the values of those props
  {"op":"subtract","left":N,"right":N}             -> values in left not in right (.subtract)
  {"op":"union","sets":[N,...]}                     -> combine sets (.union)
  {"op":"intersect","sets":[N,...]}                 -> objects/values in ALL sets (.intersect)
  {"op":"aggregate","from":N,"group_by":[],"metric":{...}} -> group + a metric (.groupBy / rollup)
  {"op":"table","from":N,"columns":[...],"row_action":?} -> one ROW per object, columns = a
       property, a rollup-over-a-link (Notion's database+rollups / Palantir's object-set+
       per-object aggregate), OR a registered Function's own field. column = {"name":,
       "property":P} | {"name":,"rollup":{"direction":in|out|both,"link_type":?,
       "object_type":?,"of":count|first|max|min|sum|avg,"property":?}} | {"name":,
       "function":{"name":<fn>,"args":{},"field":F}} | {"name":,"name_fallback":
       {"strip_prefix":?,"field":"name"|"unnamed"}}. `first` = Notion's show-original
       (pluck a single relation's value, incl. an object column like `canonical`, how a
       linked commit/entity is named). `property:"name"` resolves through resolve_label's
       rule/chain tiers, TYPE-NEUTRAL, the same chain
       /objects itself uses, returning the raw canonical (unstripped) on the canonical
       tier for every composition alike. `name_fallback` is the opt-in SIBLING for a
       composition with its OWN naming policy (e.g. the projects composition's rule to
       never show a bare repo canonical): `strip_prefix` trims a canonical-tier
       fallback, `field:"unnamed"` picks the honest boolean off the same resolve_label
       call instead of the display text, one call, two fields, never baked into the
       shared property path itself. `function` is for real domain logic no property/rollup
       can express (triage's bucket
       classification), called ONCE per distinct (name, args) across the whole table,
       matched back to each row by the Function's own "id" field; an object absent from
       the Function's output degrades that column to None, never a crash. `row_action`
       (the write leg) declares a CONTROL every row
       carries, not a column:
       {"action":<name>,"args":{<argname>:{"property":P}}}, resolved per-row into a private
       `_action` key the renderer turns into a button; the op-tree only ever DECLARES the
       shape, `/act`'s own registry is what enforces which actions/args are real.
       `bind_subject:true` is a second,
       mutually-exclusive mode from `args` above: the row's OWN OBJECT becomes the
       target composition's bound subject (`_action:{"action":,"subject":<id>}`), for
       a "run:<name>" target that's an op-tree, not a registered Function, so there's
       nothing to call via /compositions/run-spec's {"op":"function"} wrapping; the
       client instead calls the NORMAL /compositions/<name>/run with this subject,
       exactly as picking a subject by hand already does for "project"/"family"/
       "portfolio". Use `args` for a Function target, `bind_subject` for an op-tree one.
  {"op":"order","from":N,"by":?,"dir":}            -> rank a set/rows (.orderBy)
  {"op":"take","from":N,"n":K}                      -> top-N (.take)
  {"op":"sections","sections":[{"title":,"body":N},...]} -> stack named sub-compositions into
       one titled read-model (Notion's page-of-blocks). Each body is its own op-tree; the
       result is {title: rendered-items}. This is what a "briefing"/"dossier" IS: a page of
       compositions, not bespoke code.
  {"op":"group","from":N,"by":P,"body":N,"sequence":?}  -> one section PER DISTINCT VALUE of
       property P (a DYNAMIC `sections`, titles come from the data, not the spec). `body`
       is evaluated once per partition; {"op":"these"} inside it means "this partition's
       members," so `body` may itself be another `group`, arc->status->owner IS three of
       these nested, nothing more. Capped at
       MAX_GROUP_DEPTH so nesting stays closed, not open-ended.
       `sequence` imposes a caller-given order on the
       partition TITLES, distinct from `order`, which sorts rows/objects by a DERIVED
       property value, never a caller-literal key sequence. Listed titles render first, in
       that order (one absent from the data just doesn't appear, never an error); any
       title NOT in the sequence appends after, alphabetically, so an unanticipated value
       is visible, never dropped. Independent per nesting level: an outer and inner
       `group` may each carry their own `sequence` or none.
  {"op":"these"}                                    -> the nearest enclosing `group`'s own
       partition (empty outside one), {"op":"subject"}'s sibling for a group body.
  {"op":"function","name":,"args":{},"row_action":?,"row_actions":?} -> a registered
       Function (the escape hatch). When its own output is row-shaped (following an earlier
       data->rows reclassification), `row_action` works exactly as `table`'s own,
       SIMPLER, even: a Function's row is already a plain
       dict, so args resolve via `row.get(property)` directly, no `_props` indirection. The
       client (table() recognizing a lone `_action` as a control, a click-delegate POSTing
       to /act) was browser-verified against live-desk's own resolve
       button. An action named `"run:<function>"` is NAVIGATION rather than a write: the
       client dispatches a DOM event instead of POSTing, the page shell runs the named
       Function via /compositions/run-spec and shows its Result
       (see `mail_overview`'s own row_action for the motivating case).
       `row_actions` (plural) is for a row that affords
       MORE than one verb: a list of {label,action,args}, producing `_actions:[...]` on the
       row. Its own arg templates add `{"literal":v}` alongside `{"property":p}` (exactly
       one of the two, or the composer refuses loudly, see `_row_action_arg`'s own
       docstring). The client renders `_actions` as N buttons, same click delegate, same /act
       round trip per button as the singular form. A Function
       may also embed `_actions`/`_action` directly on rows it returns, without this node-level
       declaration, when a saved composition can't express the shape. Two distinct reasons seen
       so far, not one: `desk_project` (two row kinds in one list, needing two different action
       shapes, see its own docstring) and `_fn_echoes` (the node-level grammar
       decorates a Function's OWN top-level rows, but echoes' top level is a dict wrapping a
       nested list, nothing for it to hook). Two Functions hitting embedding for the SAME
       reason would be the signal to promote that reason to a real op; these are two different
       reasons, so it isn't, yet (see `_fn_echoes`'s own docstring).

The old `discrepancy` read-model is just one composition (opinion left the engine):
  subtract( collect(location, country) over traverse(subject, 2 hops),
            collect(home-props, country) over subject )

There is deliberately NO generic `join`: relating two sets is `intersect` (set algebra)
or `traverse` (a link), and fuzzy matching (screening) is a Function. Caps (Palantir's,
load-tested): `traverse` ≤ 3 hops, `aggregate` ≤ 3 group_by dimensions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

from src.ontology.labels import (
    disambiguate_labels,
    fetch_label_props,
    resolve_label,
    summary_sql,
)
from src.ontology.resolution import screen_network
from src.orchestrator.agents import _generation
from src.orchestrator.automatic import (
    called,
    closed_note_sql,
    closed_sql,
    is_program,
    machine_handoff_sql,
    not_a_notice_sql,
)
from src.orchestrator.coinvest import coinvestment_ties
from src.orchestrator.discrepancy import _HOME_PROPS, country_of
from src.orchestrator.filing import FOR_ALL
from src.orchestrator.frontier import subject_report
from src.orchestrator.line_title import line_title
from src.orchestrator.monitor import match_condition
from src.orchestrator.neighborhoods import NEIGHBORHOOD, neighborhoods_of
from src.orchestrator.seats import _OPERATOR_ACTORS

logger = logging.getLogger("osiris.compositions")

# Named pure transforms a `collect` op may apply to a value. Kept tiny and neutral.
# `country` is the only domain helper, shared with the (soon-vestigial) discrepancy code.
_TRANSFORMS: dict[str, Any] = {
    "identity": lambda v: v,
    "country": country_of,
    "lower": lambda v: v.lower() if isinstance(v, str) else v,
}

# Functions: the escape hatch (Palantir's exact split: a small closed op set + arbitrary
# registered logic for anything the ops can't express). A read-model whose precision lives
# in domain logic (merge-aware cluster resolution, a platform-degree filter, multi-signal
# fuzzy matching) is a FUNCTION, not a worse pure-op rewrite. Registering it here lets a
# forkable composition REFERENCE it ({"op":"function","name":...}), so the opinion leaves
# engine code and becomes a named, listable, swappable artifact the user owns, without
# losing a drop of the analytics. The subject passed to `run_composition` is the function's
# anchor (an entity for coinvest/screen; a case for subject_report).
Function = Callable[[asyncpg.Pool, uuid.UUID | None, dict[str, Any]], Awaitable[Any]]


async def _fn_coinvest(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    assert subject is not None  # the op guard requires a subject for this Function
    return await coinvestment_ties(
        pool, subject,
        limit=int(args.get("limit", 25)), platform_degree=int(args.get("platform_degree", 12)),
    )


async def _fn_subject_report(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    assert subject is not None
    return await subject_report(pool, subject)  # `subject` is the case id here


async def _fn_screen(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    assert subject is not None
    return await screen_network(pool, subject, min_len=int(args.get("min_len", 5)))


# NB: `briefing` was a hand-written Function (three SQL queries). It is GONE: it decomposed
# into a `sections` op-tree (see BRIEFING below): each section is a pure select→table, so the
# "where am I?" read-model is now a composition the user owns, not bespoke code. This is the
# canonical proof that a "briefing"/"dossier" is a PAGE OF COMPOSITIONS, never a coded page.

_CANON_MAX_HITS = 12
_CANON_SNIPPET = 500


def _canon_sections(body: str) -> list[tuple[str, str]]:
    """Split a markdown reference into (heading, text) sections by `## ` headers. Text before
    the first `##` (minus the H1) is the '(overview)' section. Pure."""
    parts = re.split(r"^##\s+(.+)$", body, flags=re.M)
    out: list[tuple[str, str]] = []
    intro = re.sub(r"^#\s+.+$", "", parts[0], count=1, flags=re.M).strip()
    if intro:
        out.append(("(overview)", intro))
    for i in range(1, len(parts), 2):
        out.append((parts[i].strip(), parts[i + 1].strip() if i + 1 < len(parts) else ""))
    return out


def _trim(text: str) -> str:
    return text[:_CANON_SNIPPET] + ("…" if len(text) > _CANON_SNIPPET else "")


# evidence grades → rank weights for fn_search: search inherits the SAME epistemics as every
# other read surface. A deliberate ruling outranks a mined echo at equal textual relevance.
_GRADE_W = ("CASE a.evidence_class WHEN 'self_declared' THEN 1.0 "
            "WHEN 'authoritative_api' THEN 0.95 WHEN 'corroborated' THEN 0.9 "
            "WHEN 'direct_observation' THEN 0.8 WHEN 'derived' THEN 0.5 "
            "ELSE 0.35 END")

# THE INDEXED FIELDS (migration 0037): must match
# ix_assertions_fts's partial predicate exactly, or the planner falls off the index. Long
# excluded 'statement': the corresponding field has never been searchable since it
# shipped (a latent gap this build heals alongside making Practice findable).
_FTS_FIELDS = "'name','summary','rationale','statement'"


async def projects_of(pool: asyncpg.Pool, ids: Sequence[Any]) -> dict[str, str]:
    """The project each record is filed under, by record id ("a, b" when it is in two); one that
    is filed nowhere is absent."""
    return {str(r["from_id"]): r["names"] for r in await pool.fetch(
        "SELECT l.from_id, string_agg(DISTINCT regexp_replace(p.canonical, '^repo:', ''), ', ') "
        "  AS names FROM links l "
        "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' AND p.status='active' "
        "WHERE l.type='in_repo' AND l.from_id = ANY($1::uuid[]) "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "GROUP BY l.from_id", list(ids))}


async def _name_projects(
    pool: asyncpg.Pool, hits: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Search looks through every project, so each hit says whose it is: a reader took another
    project's record for its own."""
    names = await projects_of(pool, [h["id"] for h in hits]) if hits else {}
    return [{**h, "project": names[h["id"]]} if h["id"] in names else h for h in hits]


def _fuse_ranked(
    lex: list[dict[str, Any]], sem: list[dict[str, Any]], limit: int, *, k: int = 60,
) -> list[dict[str, Any]]:
    """Reciprocal-rank fusion of the lexical and semantic hit lists. Scale-free (an FTS
    rank product and a cosine share no axis; their POSITIONS do). One row per object: a
    hit found by both routes keeps the lexical row (its snippet is a real headline) and is
    marked via='both'. Pure, so the fusion policy is trivially testable."""
    scores: dict[str, float] = {}
    meta: dict[str, dict[str, Any]] = {}
    for pos, h in enumerate(lex):
        scores[h["id"]] = scores.get(h["id"], 0.0) + 1.0 / (k + pos + 1)
        meta.setdefault(h["id"], h)
    for pos, h in enumerate(sem):
        scores[h["id"]] = scores.get(h["id"], 0.0) + 1.0 / (k + pos + 1)
        if h["id"] in meta:
            meta[h["id"]]["via"] = "both"
        else:
            meta[h["id"]] = h
    out = sorted(meta.values(), key=lambda h: -scores[h["id"]])[:limit]
    for h in out:
        h["rank"] = round(scores[h["id"]], 6)
    return out


# python-side grade weights for the semantic route (the SQL route uses _GRADE_W, same table)
_GRADE_W_PY = {"self_declared": 1.0, "authoritative_api": 0.95, "corroborated": 0.9,
               "direct_observation": 0.8, "derived": 0.5}


# ═══════════ THE REFLECTION ACL: house-scoped memories ═══════════
# A Reflection is a memory lived with the operator's agents, not work knowledge: readable
# within its OWN HOUSE and by the operator, opaque to other houses. Decisions, threads,
# canon, tensions, blind spots stay fleet-readable; cross-repo recall is the product. The
# boundary is reflections ONLY. Enforcement lives at the READ LENSES (this module is where
# every discovery read converges): the record itself stays append-only and whole. An ACL
# is a lens, never a delete. The caller rides a ContextVar so the recursive op evaluator
# (select, and any op stacked over it) inherits it without threading a parameter through
# every branch; run_spec sets it, _fn_search/_fn_lap fall back to it.

_ACL_CALLER: ContextVar[str | None] = ContextVar("_ACL_CALLER", default=None)


async def _caller_house(pool: asyncpg.Pool, caller: str | None) -> str | None:
    """The house a caller reads reflections as: a SECURITY-RELEVANT read (this gates
    cross-house reflection visibility). Returns '*' for the operator's own
    surfaces (`seats._OPERATOR_ACTORS`, the ONE definition of "this actor is the
    operator's own hand", shared with derive_house's house-anchor check and mintseat's
    cross-house-mint guard; a second, locally-drifted copy here once excluded
    'analyst:operator', the API layer's own attribution string for the human's triage
    clicks), None for an anonymous caller (reads NO reflections: an
    unmounted caller has no house), else the caller's seat house, falling back to its
    project label (most projects are their own house). `held_seat`'s `house` is DERIVED,
    this inherits that fix for free, no query of its own.

    This '*' cross-house omniscience is genuinely adjacent to multi-operator scoping, but
    the design for per-operator desks/visibility is intentionally out of scope here and
    left for a separate, later change, not silently forgotten."""
    if caller in _OPERATOR_ACTORS:
        return "*"
    if not caller:
        return None
    from src.orchestrator.agents import house_of
    from src.orchestrator.seats import held_seat
    bound = await held_seat(pool, caller)
    if bound and bound.get("house"):
        return str(bound["house"])
    return await house_of(pool, caller)


async def _visible_reflections(
    pool: asyncpg.Pool, ids: list[uuid.UUID], caller: str | None
) -> set[uuid.UUID]:
    """Which of these Reflection ids this caller may read: those whose in_repo project
    matches the caller's house (a reflection filed with no house inherits its home
    project's house; one filed with NO project at all is operator-only,
    the conservative default)."""
    if not ids:
        return set()
    house = await _caller_house(pool, caller)
    if house == "*":
        return set(ids)
    if house is None:
        return set()
    rows = await pool.fetch(
        "SELECT DISTINCT l.from_id AS id FROM links l JOIN objects p ON p.id = l.to_id "
        "WHERE l.from_id = ANY($1::uuid[]) AND l.type='in_repo' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND lower(regexp_replace(p.canonical, '^repo:', '')) = lower($2)",
        ids, house)
    return {r["id"] for r in rows}


async def _hide_foreign_reflections(
    pool: asyncpg.Pool, hits: list[dict[str, Any]], caller: str | None
) -> list[dict[str, Any]]:
    """Drop Reflection hits outside the caller's house from a search result, silently
    (a boundary that names what it hides has already leaked that it exists)."""
    refl = [uuid.UUID(h["id"]) for h in hits if h.get("type") == "Reflection"]
    if not refl:
        return hits
    ok = {str(i) for i in await _visible_reflections(pool, refl, caller)}
    return [h for h in hits if h.get("type") != "Reflection" or h["id"] in ok]


async def _attach_labels(pool: asyncpg.Pool, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Search hits carry `field`/`snippet`, WHERE the query matched, but never what to
    CALL the object, which is exactly the reported bug (a hex hash where a sentence
    belongs, e.g. `practice:b1eb7520e783`).
    One batched fetch of each hit's LABEL_CHAIN-candidate properties (the same winning-
    value tie-break as everywhere else: confidence DESC, observed_at DESC, id DESC), resolved
    through the single canonical `resolve_label`, then `disambiguate_labels` across
    THIS result set so two hits that would otherwise truncate identically stay
    distinguishable. Adds `label`/`label_source` (resolve_label's own fields) and
    `display_label` (disambiguated, truncated) to each hit; never raises: a hit with
    nothing resolvable just keeps its canonical, same as before this existed."""
    if not hits:
        return hits
    ids = [uuid.UUID(h["id"]) for h in hits]
    by_uuid = await fetch_label_props(pool, ids)
    props_by_id = {str(k): v for k, v in by_uuid.items()}
    for h in hits:
        res = resolve_label(h["type"], props_by_id.get(h["id"], {}), h["canonical"])
        h["label"], h["label_source"] = res.label, res.source
    disp = disambiguate_labels([(h["id"], h["label"], h["canonical"]) for h in hits])
    for h in hits:
        h["display_label"] = disp[h["id"]]
    return hits


_ID_TOKEN_OUTER = re.compile(r"[0-9a-f][0-9a-f-]{5,35}")
_ID_TOKEN_HEX = re.compile(r"[0-9a-f]{6,32}")


def _is_id_token(word: str) -> bool:
    """A bare hex fragment (6-32 hex chars, dashes allowed) is a RULING/THREAD ID quoted
    by its prefix, never ordinary vocabulary (no real word fullmatches this). Pure, so
    both the whole-query and embedded-token cases share one definition of 'looks like an
    id'."""
    w = word.lower()
    return bool(_ID_TOKEN_OUTER.fullmatch(w) and _ID_TOKEN_HEX.fullmatch(w.replace("-", "")))


async def _fn_search(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """search v2: ONE engine, FOUR routes, one fused
    answer. Lexical resolution order: strict FTS (websearch AND) -> OR-relaxation (any-term bags) ->
    TRIGRAM (pg_trgm word_similarity: every query word must fuzzily appear, the typo route).
    Beside it, the SEMANTIC route: local static embeddings (semantics.py) cosine over the
    vector index, so meaning matches where words don't. Routes fuse by reciprocal rank
    (positions, not incomparable scores); grade x recency weight both sides. A deliberate
    ruling outranks a mined echo at equal relevance in EVERY route. Every hit carries
    TESTIMONY (field, source, grade, when, snippet, via) and every call lands in search_log
    with which routes answered (relaxed / fuzzy / semantic), the quality telemetry this
    engine is judged by.

    MEASURED (30 vague questions written by another model, run once; words route, first five):
    a record's score is the SUM of its summary and rationale scores, the any-word route also
    runs beside a strict hit, hand-off notes weigh half: 1 -> 9 of 30 for +3 percent of time."""
    q = str(args.get("q", "")).strip()[:300]  # a 50KB paste is not a query
    # STEP LAPS: where a slow search spends its time (it runs inside send, record_decision and
    # record_practice too, so one slow step is paid by all of them). Logged only past 1 s.
    laps: dict[str, int] = {}
    mark = [time.monotonic()]
    began = mark[0]

    def lap(step: str) -> None:
        now = time.monotonic()
        laps[step] = round((now - mark[0]) * 1000)
        mark[0] = now

    limit = max(1, min(int(args.get("limit") or 15), 50))  # a negative limit is a PG error
    # GRAPH SCOPE (Phase 2): restrict search to a project, agent lineage, or subgraph
    scope_project = str(args.get("project") or "").strip() or None
    scope_lineage = str(args.get("lineage") or "").strip() or None
    scope_depth = max(0, int(args.get("max_depth") or 0))
    # the caller identifies itself in args (the MCP tool, the console bar); a composition
    # embedding search inherits run_spec's caller via the ACL contextvar
    caller = str(args.get("caller") or "") or _ACL_CALLER.get()
    if not q:
        return {"hits": [], "note": "pass q: words, phrases, or \"quoted phrases\""}
    # THE ID ROUTE: a hex TOKEN is a RULING/THREAD ID,
    # not vocabulary. A caller may quote it as the OBJECT's uuid prefix (dd27f61f...) or as
    # its CANONICAL short hash (thread:23423ff856ab, the typical quoting habit),
    # alone or embedded in a longer query ('dd27f61f succession torch'). Look it up by
    # prefix against BOTH forms, wherever the token sits in the query, and answer directly,
    # testimony included.
    words = [w for w in q.split() if w]
    id_candidates = list(dict.fromkeys(w.lower() for w in words if _is_id_token(w)))
    id_hits: list[dict[str, Any]] = []
    if id_candidates:
        idrows = await pool.fetch(
            "SELECT DISTINCT ON (o.id) o.id, o.type, o.canonical, a.value #>> '{}' AS text, "
            " a.source_id, a.evidence_class, a.observed_at "
            "FROM objects o LEFT JOIN current_assertions a ON a.object_id = o.id "
            " AND a.name IN ('summary','name') "
            "WHERE o.status = 'active' AND o.type <> 'Postponement' AND EXISTS ("
            "  SELECT 1 FROM unnest($1::text[]) AS frag "
            "  WHERE o.id::text LIKE frag || '%' "
            "     OR regexp_replace(o.canonical, '^[^:]+:', '') LIKE frag || '%') "
            "ORDER BY o.id, a.confidence DESC, a.observed_at DESC, a.id DESC "
            "LIMIT $2", id_candidates, min(20, 5 * len(id_candidates)))
        if idrows:
            id_hits = [
                {"id": str(r["id"]), "type": r["type"], "canonical": r["canonical"],
                 "field": "id", "snippet": (r["text"] or r["canonical"])[:160],
                 **({"source": r["source_id"], "grade": r["evidence_class"],
                     "when": r["observed_at"].isoformat()} if r["source_id"] else {}),
                 "rank": 1.0, "via": "id"}
                for r in idrows]
            # the id route is still a read lens: knowing a reflection's id is not a key
            id_hits = await _name_projects(
                pool, await _hide_foreign_reflections(pool, id_hits, caller))
    if len(words) == 1 and id_hits:
        # the WHOLE query is one id token: answer directly, the legacy shape unchanged.
        # This is the MOST likely path to hit the reported bug (someone pastes a bare
        # hash to search it); label it same as the merged-hits path below.
        id_hits = await _attach_labels(pool, id_hits)
        await pool.execute(
            "INSERT INTO search_log (query, caller, hits, top_rank, relaxed) "
            "VALUES ($1,$2,$3,1.0,false)", q, caller, len(id_hits))
        return {"hits": id_hits, "q": q, "note": "id-fragment lookup (prefix match)"}
    # an id token embedded in a longer query falls through here: the FTS ladder below
    # still runs on the FULL query (never regress the pure-FTS path) and id_hits merge in
    # ABOVE the fused text hits further down.
    # stopword-only / punctuation-only queries parse to an EMPTY tsquery: zero hits by
    # construction, not a recall failure. Returning early keeps them OUT of the misses log
    # (they would poison the exact telemetry the embeddings tripwire reads), UNLESS an id
    # token already answered part of the query, in which case that answer stands and the
    # (harmlessly empty) FTS leg below just contributes nothing further.
    if not id_hits and not await pool.fetchval(
            "SELECT websearch_to_tsquery('english', $1)::text", q):
        return {"hits": [], "q": q,
                "note": "query is all stopwords/punctuation: nothing to match (not logged)"}
    # rank inside `cand`, headline ONLY the surviving rows (`top`); ts_headline is the
    # expensive part and a broad query can match thousands of candidates. ts_rank
    # normalization 1 divides by 1+log(doc length) so a long rationale can't outrank a
    # short summary on term frequency alone.
    lap("id_route")
    # THE SCOPE INSIDE THE SEARCH: "only this project" and "only these kinds" narrow what each route
    # may match, so the limit is spent on records that count. Cut after the fusing (as it was), half
    # of the first fifteen hits could belong to other projects and the answer came back short.
    allowed = await _allowed_ids(pool, scope_project, scope_lineage, args.get("types"))
    _SQL = (
        "WITH handoffs AS MATERIALIZED (SELECT DISTINCT object_id FROM assertions_hot "
        "  WHERE is_current AND name = 'is_handoff' AND left(value #>> '{}', 200) = 'true'), "
        "taken AS MATERIALIZED (SELECT DISTINCT object_id FROM assertions_hot "
        "  WHERE is_current AND name = 'is_handoff' AND left(value #>> '{}', 200) = 'false'), "
        "tq AS (SELECT websearch_to_tsquery('english', $1) AS v), "
        "cand AS ("
        "  SELECT DISTINCT ON (o.id) o.id, o.type, o.canonical, a.name AS field, "
        "   a.value #>> '{}' AS text, a.source_id, a.evidence_class, a.observed_at, "
        "   (ts_rank(to_tsvector('english', a.value #>> '{}'), tq.v, 1) * " + _GRADE_W + " * "
        "    (CASE WHEN hh.object_id IS NULL THEN 1.0 ELSE 0.5 END) * "
        "    (1.0 / (1.0 + EXTRACT(epoch FROM (now() - a.observed_at)) / 7776000.0)))::real "
        "     AS rank "
        "  FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "   AND o.status = 'active' "
        "   LEFT JOIN handoffs hh ON hh.object_id = o.id, tq "
        "  WHERE a.name IN (" + _FTS_FIELDS + ") "
        "    AND ($3::uuid[] IS NULL OR o.id = ANY($3)) "
        "    AND to_tsvector('english', a.value #>> '{}') @@ tq.v "
        "  ORDER BY o.id, rank DESC), "
        # a hand-off already taken on is history, its content was carried on: it is SHOWN below
        # everything else that matches. The cut is by rank alone: a rule that lives only in a
        # retired hand-off must not drop out of the answer, the tier decides the order, never
        # whether it is there
        "top AS (SELECT cand.*, (tk.object_id IS NOT NULL) AS taken FROM cand "
        "  LEFT JOIN taken tk ON tk.object_id = cand.id "
        "  ORDER BY cand.rank DESC, cand.id LIMIT $2) "
        "SELECT top.*, ts_headline('english', top.text, tq.v, "
        "         'MaxWords=20, MinWords=8, MaxFragments=1') AS snippet "
        "FROM top, tq ORDER BY top.taken, top.rank DESC, top.id")
    rows = await pool.fetch(_SQL, q, limit, allowed)
    lap("fts")
    relaxed = fuzzy = typo_timed_out = False
    # explicit syntax (quotes, OR, minus) means the asker KNEW the language: no route
    # behind this one may second-guess it (the OR-relaxation's law, inherited by trigram)
    # (`words` was already split off `q` by the id route above; q is unchanged since)
    plain_bag = ('"' not in q and " or " not in q.lower()
                 and not any(w.startswith("-") for w in words))  # a leading '-' is NOT
    # syntax; an inner hyphen (hands-free, a-sibling) is just a word
    also = _clean_also(args.get("also"), words) if plain_bag else []
    # the answer an agent or the console reads counts near-equal records once; the callers that
    # look for an earlier record of their own (prior art, recall) must see every one
    collapse = bool(args.get("collapse"))
    weak_ids: set[Any] = set()  # hits that match only SOME of the words, below a strict hit
    if len(rows) < limit and (len(words) > 1 or also) and plain_bag:
        # PROGRESSIVE RELAXATION: websearch
        # semantics AND every term, so a keyword BAG ('Ada background skills experience
        # projects') needs all of them in ONE document, zero by construction, and the
        # docstring promises bags work. When strict-AND finds nothing and the query is a
        # plain multi-word bag, retry as ANY-term, RARITY-WEIGHTED:
        # plain ts_rank over an OR query ranked flat, so a common word ('set') outranked
        # a distinctive one ('HTL') on every bag. Each candidate now scores the SUMMED
        # idf of the words it matches: one rare word beats three ubiquitous ones, and a
        # word in every document contributes exactly zero.
        # `also`: other words for the same thing, written by whoever asks (nearly always a
        # model that has read the tool's description). They join the any-word route at a
        # lower weight than the question's own words; strict hits and id hits still lead.
        or_q = " OR ".join([*words, *also])
        if await pool.fetchval(
                "SELECT websearch_to_tsquery('english', $1)::text", or_q):
            own = [w.lower() for w in words]
            more = await pool.fetch(
                _RELAX_SQL, [*own, *also], or_q, limit * 2 if collapse else limit,
                [1.0] * len(own) + [_ALSO_W] * len(also), allowed)
            had_strict = bool(rows)
            have = {r["id"] for r in rows}  # strict hits (every word) lead, then the rest
            rest = [r for r in more if r["id"] not in have]
            if had_strict:
                # a clear hit brings at most five weaker ones along (an agent pays for each),
                # and they are marked so nobody takes one of them for a match of every word
                rest = rest[:_WEAK_AFTER_STRICT]
                weak_ids = {r["id"] for r in rest}
            rows = list(rows) + rest
            relaxed = bool(more) and not had_strict  # the log's "survived only on the fallback"
    lap("relax")
    alike: dict[Any, tuple[int, list[str]]] = {}
    if collapse:
        rows, alike = await _collapse_alike(pool, list(rows))
    rows = _cut_keeping_one_taken(list(rows), limit)
    if not rows and plain_bag:
        # THE TRIGRAM ROUTE: a misspelled word survives no tsquery,
        # 'compositon' matches nothing lexically forever. word_similarity is strict-AND
        # with typo tolerance: EVERY query word must fuzzily appear somewhere in the text.
        # Last lexical rung: full-scan word_similarity is fine at this corpus size and
        # only runs when both exact routes missed.
        trgm_words = [w.lower() for w in re.findall(r"[a-z0-9][a-z0-9-]{2,}", q.lower())]
        if trgm_words:
            rows, typo_timed_out = await _trigram_rows(pool, trgm_words, limit, allowed)
            fuzzy = bool(rows)
    lap("trigram")
    lex_hits = [
        {"id": str(r["id"]), "type": r["type"], "canonical": r["canonical"],
         "field": r["field"], "snippet": r["snippet"], "source": r["source_id"],
         "grade": r["evidence_class"], "when": r["observed_at"].isoformat(),
         "rank": round(float(r["rank"]), 6), "via": "fuzzy" if fuzzy else "lexical",
         **({"match": "some of the words"} if r["id"] in weak_ids else {}),
         **({"more_like_it": f"and {alike[r['id']][0]} more like it: "
            + ", ".join(alike[r['id']][1]) + (" ..." if alike[r['id']][0] > _ALIKE_NAMED else "")}
           if r["id"] in alike else {})}
        for r in rows
    ]
    # THE SEMANTIC ROUTE runs beside the lexical resolution order, never instead of it: meaning
    # matches where words don't ('model downgrade' -> the warm-swap rulings). Closed (no
    # embedder / empty index / any error) it contributes nothing and costs nothing.
    sem_hits = await _semantic_hits(pool, q, limit, allowed)
    lap("semantic")
    hits = _fuse_ranked(lex_hits, sem_hits, limit)
    if id_hits:
        # an id token embedded in the query found an exact match: it leads, the fused
        # textual/semantic hits follow beneath it, deduped so nothing appears twice
        seen_ids = {h["id"] for h in id_hits}
        hits = id_hits + [h for h in hits if h["id"] not in seen_ids]
        hits = hits[:limit]
    # the house boundary: every route's rows converge here, one filter covers
    # strict, relaxed, trigram and semantic alike (id_hits were already filtered when
    # computed, so re-filtering here is a no-op for them and real work for the rest)
    hits = await _hide_foreign_reflections(pool, hits, caller)
    lap("reflections")
    hits = await _name_projects(pool, await _attach_labels(pool, hits))
    lap("labels")
    semantic = any(h["via"] in ("semantic", "both") for h in hits)
    # a superseded decision must not read as live testimony (the supersedes verb):
    # one batched lookup marks such hits, still findable, honestly flagged
    if hits:
        buried = {str(r["object_id"]): r["v"] for r in await pool.fetch(
            "SELECT DISTINCT ON (object_id) object_id, value #>> '{}' AS v "
            "FROM current_assertions WHERE name='superseded_by' "
            "AND object_id = ANY($1::uuid[]) "
            "ORDER BY object_id, confidence DESC, observed_at DESC, id DESC",
            [h["id"] for h in hits]) if (r["v"] or "").strip()}
        for h in hits:
            if h["id"] in buried:
                h["superseded"] = f"by decision {buried[h['id']][:8]}: read the successor"
        # a refuted Practice must stay findable ('a half-
        # remembered refuted lesson is exactly what must remain findable'), unlike a
        # superseded Decision it is NEVER hidden or buried, only flagged, same batched
        # shape as the supersedes lookup above
        refuted = {str(r["object_id"]): r["v"] for r in await pool.fetch(
            "SELECT DISTINCT ON (object_id) object_id, value #>> '{}' AS v "
            "FROM current_assertions WHERE name='refuted_by' "
            "AND object_id = ANY($1::uuid[]) "
            "ORDER BY object_id, confidence DESC, observed_at DESC, id DESC",
            [h["id"] for h in hits]) if (r["v"] or "").strip()}
        for h in hits:
            if h["id"] in refuted:
                h["refuted"] = (f"by decision {refuted[h['id']][:8]}: a dead lesson, "
                                "not standing law")
        # a scope-narrowed decision must not read as unbounded testimony either, unlike
        # supersedes/refutes this is a real EDGE (`narrows`), not a
        # property, and non-burying by construction: the hit stays fully live and ranked
        # on its own merits, only flagged. Same batched shape, one lookup on the links
        # table instead of current_assertions.
        narrowed = {str(r["to_id"]): r["from_id"] for r in await pool.fetch(
            "SELECT DISTINCT ON (to_id) to_id, from_id FROM links "
            "WHERE type='narrows' AND valid_until IS NULL AND to_id = ANY($1::uuid[]) "
            "ORDER BY to_id, created_at DESC",
            [h["id"] for h in hits])}
        for h in hits:
            if h["id"] in narrowed:
                h["scope_limited_by"] = (f"decision {str(narrowed[h['id']])[:8]}: "
                                         "read it for the boundary")

    lap("flags")
    # GRAPH SCOPE FILTER (Phase 2): hit-set filtering by project and/or lineage scope
    if (scope_project or scope_lineage) and hits:
        filters = []
        sparams: list[Any] = []
        if scope_project:
            # RESOLVE BY NAME-OR-CANONICAL (the rename cascade
            # verb): a renamed project's OLD label must still scope search, the same
            # `_resolve_repo` law every other project reference already follows,
            # never a literal `repo:<scope_project>` canonical match that goes blind
            # the moment a rename changes only the `name` property.
            from src.orchestrator.capture import _resolve_repo
            scope_project_id = await _resolve_repo(pool, scope_project)
            filters.append("EXISTS (SELECT 1 FROM links l2 JOIN objects p2 ON p2.id=l2.to_id "
                           "WHERE l2.from_id=o.id AND l2.type='in_repo' "
                           "AND (l2.valid_until IS NULL OR l2.valid_until > now()) "
                           "AND p2.id=$1 AND p2.status='active')")
            sparams.append(scope_project_id)
        if scope_lineage:
            p = len(sparams) + 1
            filters.append("EXISTS (SELECT 1 FROM current_assertions sa "
                           "WHERE sa.object_id=o.id AND sa.name='source_id' "
                           "AND sa.value #>> '{}' LIKE $" + str(p) + " || '%')")
            sparams.append(scope_lineage)
        scope_sql = " AND ".join(filters)
        hit_ids = [h["id"] for h in hits]
        pid = len(sparams) + 1
        keep = await pool.fetch(
            "SELECT o.id FROM objects o WHERE o.id = ANY($" + str(pid) + ") AND " + scope_sql,
            *sparams, hit_ids)
        keep_set = {str(r["id"]) for r in keep}
        hits = [h for h in hits if h["id"] in keep_set]
        # Neighborhood expansion when max_depth > 0
        if scope_depth > 0 and hits:
            visited = set(h["id"] for h in hits)
            frontier = list(visited)
            for _ in range(scope_depth):
                if not frontier:
                    break
                neighbors = await pool.fetch(
                    "SELECT l.from_id, l.to_id FROM links l "
                    "WHERE (l.from_id = ANY($1) OR l.to_id = ANY($1)) "
                    "AND l.type IN ('in_repo', 'succeeded_from', 'spawned_by', 'acts_for')",
                    frontier)
                frontier = []
                for row in neighbors:
                    for c in (str(row["from_id"]), str(row["to_id"])):
                        if c not in visited:
                            visited.add(c)
                            frontier.append(c)
            for h in hits:
                h["neighborhood_size"] = len(visited) - 1

    lap("scope")
    await pool.execute(
        "INSERT INTO search_log (query, caller, hits, top_rank, relaxed, fuzzy, semantic) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7)",
        q, caller, len(hits), (hits[0]["rank"] if hits else None), relaxed, fuzzy, semantic)
    # opportunistic retention: telemetry keeps 90 days (indexed delete, usually 0 rows)
    await pool.execute(
        "DELETE FROM search_log WHERE searched_at < now() - interval '90 days'")
    lap("log")
    if time.monotonic() - began > 1.0:
        logger.info("search %.1fs; steps (ms): %s", time.monotonic() - began,
                    ", ".join(f"{k}={v}" for k, v in sorted(laps.items(), key=lambda kv: -kv[1])))
    return {"hits": hits, "q": q,
            **({"note": "strict match (ALL terms) found nothing: these hits match ANY term, "
                        "best-covered first"} if relaxed and not fuzzy else {}),
            **({"note": "exact matches found nothing: these are spelling-tolerant "
                        "(trigram) matches"} if fuzzy else {}),
            **({"note": _no_hits_note()} if not hits else {}),
            **({"note": "typo search timed out; try fewer or exact words"}
               if typo_timed_out else {})}


def _no_hits_note() -> str:
    """Why nothing was found, in one sentence. An install without the search model finds by the
    words themselves only, and says so with the command that adds the rest."""
    from src.missing import full_command
    from src.orchestrator import semantics

    embedder = semantics.resolve_embedder()
    if embedder is None:
        return ("no hits for these words. This install finds only the words themselves, not what "
                f"they mean; add searching by meaning with `{full_command()}`.")
    if isinstance(embedder, semantics.Model2VecEmbedder) and \
            semantics.local_model_dir(embedder.model) is None:
        from src.missing import meaning_not_ready

        return "no hits for these words. " + meaning_not_ready()
    return "no hits: logged, the zero-hit rate is watched"


# THE RARITY-WEIGHTED RELAXATION: the ANY-term retry's rank is the sum
# of ln(N/df) over the query words each candidate matches. df is computed against the same
# corpus the route searches, in the same statement, through the FTS expression index (the
# earlier form rebuilt to_tsvector for all ~74k indexed rows on every call, 3.4 to 5.3 s
# measured 2026-10-29; fetching only the rows that match ANY word is 1 to 2.5 s with the
# same top ranks; this leg only runs when strict-AND found nothing). Stopwords parse to
# empty tsqueries and drop out; a word present in EVERY document scores ln(1)=0 by construction. The
# snippet still headlines with the OR query, and grade x recency weigh exactly as the
# strict route does.
#
# THE PAIRS FORM (measured 2026-11-11 on the live graph): the form above this one still took 3.5
# to 15 s on a long query (a 300 character decision summary as prior art, 25,000 candidate
# rows), almost all of it parsing each candidate's text into a tsvector to test it against
# every word. Asking the index which rows match each word instead returns the same pairs
# without reading any text: 0.1 to 0.5 s on 14 queries, 91.6 s in total before and 4.0 s
# after, identical top rows. It also removed a latent defect: a row the OR query matched but no
# single word's own query matched scored NULL, and NULL sorts first under DESC, so such a
# query returned fifteen unranked rows (and float(None) then failed the whole search).
#
# `n AS MATERIALIZED` IS LOAD-BEARING (measured, not stylistic): `n` is a single-row count
# referenced only inside SubPlan 3's per-candidate rank calc, so PG's once-referenced-CTE
# heuristic auto-inlines it, re-executing count(*) FROM corpus per candidate row instead of
# once. Live EXPLAIN ANALYZE: 397s total, 332s of it this one CTE re-scanning corpus 20,003
# times (213M temp-read buffers). The per-row to_tsvector() build (`corpus`) and `df` cost
# A word found in more than this share of the records is common: it tells little about which record
# is meant. With this many telling words in the question, a record that matches only one common word
# stands below the records that match more.
_COMMON_SHARE = 0.02
_TELLING_WORDS = 5

# under 4s combined: real at scale, but not this query's actual villain.
_RELAX_SQL = (
    # `$4` is a weight per word: 1.0 for the question's own words, less for `also` words.
    "WITH handoffs AS MATERIALIZED (SELECT DISTINCT object_id FROM assertions_hot "
    "  WHERE is_current AND name = 'is_handoff' AND left(value #>> '{}', 200) = 'true'), "
    "taken AS MATERIALIZED (SELECT DISTINCT object_id FROM assertions_hot "
    "  WHERE is_current AND name = 'is_handoff' AND left(value #>> '{}', 200) = 'false'), "
    "words AS (SELECT lower(u.w) AS w, max(u.wt) AS wt "
    "  FROM unnest($1::text[], $4::float8[]) AS u(w, wt) GROUP BY 1), "
    "n AS MATERIALIZED (SELECT count(*)::float + 1 AS total FROM current_assertions a "
    "  JOIN objects o ON o.id = a.object_id AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ")), "
    "tq AS MATERIALIZED (SELECT w.w, plainto_tsquery('english', w.w) AS q FROM words w), "
    # which rows match which query word: one scan of the FTS expression index per word, so no
    # row's text is parsed again to find out (the form this replaced built a tsvector for every
    # row matching ANY word, 20 to 30 thousand of them, then tested each against every word)
    "pairs AS MATERIALIZED (SELECT x.*, tq.w FROM tq, LATERAL ("
    "  SELECT a.id AS aid, o.id AS oid, o.type, o.canonical, a.name AS field, a.source_id, "
    "   a.evidence_class, a.observed_at, " + _GRADE_W + " AS gw "
    "  FROM current_assertions a JOIN objects o ON o.id = a.object_id "
    "   AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ") "
    "    AND ($5::uuid[] IS NULL OR o.id = ANY($5)) "
    "    AND to_tsvector('english', a.value #>> '{}') @@ tq.q) x), "
    # df is the same count the old form took, now read off the pairs
    "df AS (SELECT w, count(*) + 1 AS d FROM pairs GROUP BY w), "
    # one score per FIELD of a record: the summed idf of its words, each times its weight, times
    # grade, recency, and one half for a hand-off note (it digests everything, so it matches
    # almost any question; still found)
    "scored AS (SELECT p.aid, p.oid, p.type, p.canonical, p.field, p.source_id, "
    "   p.evidence_class, p.observed_at, "
    "   (sum(ln(n.total / df.d) * ww.wt) * p.gw "
    "    * (CASE WHEN hh.object_id IS NULL THEN 1.0 ELSE 0.5 END) * "
    "    (1.0 / (1.0 + EXTRACT(epoch FROM (now() - p.observed_at)) / 7776000.0)))::real "
    "     AS rank "
    "  FROM pairs p LEFT JOIN handoffs hh ON hh.object_id = p.oid "
    "   JOIN df ON df.w = p.w JOIN words ww ON ww.w = p.w, n "
    "  GROUP BY p.aid, p.oid, p.type, p.canonical, p.field, p.source_id, "
    "   p.evidence_class, p.observed_at, p.gw, hh.object_id), "
    # one row per record: its best field leads (its text is the snippet) and its score is the
    # SUM over its fields, since a record's words and a question's words are spread over both
    "cand AS (SELECT DISTINCT ON (oid) aid, oid, type, canonical, field, source_id, "
    "   evidence_class, observed_at, (sum(rank) OVER (PARTITION BY oid))::real AS rank "
    "  FROM scored ORDER BY oid, scored.rank DESC), "
    # three things stand below the rest, in this order: a hand-off already taken on (history, its
    # content was carried on; it still counts for the cut, only its place is last), and, when
    # the question has five or more telling words, a record that matches ONE of them only if
    # that one is a common word (so a single "done" or "list" cannot lift a record into the
    # first five)
    "mk AS (SELECT p.oid, count(DISTINCT p.w) AS k, "
    "   bool_and(df.d / n.total > " + str(_COMMON_SHARE) + ") AS commonly "
    "  FROM pairs p JOIN df ON df.w = p.w, n GROUP BY p.oid), "
    "tw AS (SELECT count(*) AS c FROM tq WHERE q::text <> ''), "
    "top AS (SELECT cand.*, (tk.object_id IS NOT NULL) AS taken, "
    "   (tw.c >= " + str(_TELLING_WORDS) + " AND mk.k = 1 AND mk.commonly) AS lone "
    "  FROM cand JOIN mk ON mk.oid = cand.oid LEFT JOIN taken tk ON tk.object_id = cand.oid, tw "
    "  ORDER BY lone, cand.rank DESC, cand.oid LIMIT $3) "
    # the text is read only for the rows that survive, to headline them
    "SELECT top.oid AS id, top.type, top.canonical, top.field, a.value #>> '{}' AS text, "
    "  top.source_id, top.evidence_class, top.observed_at, top.rank, top.taken, "
    "  ts_headline('english', a.value #>> '{}', websearch_to_tsquery('english', $2), "
    "   'MaxWords=20, MinWords=8, MaxFragments=1') AS snippet "
    "FROM top JOIN current_assertions a ON a.id = top.aid ORDER BY top.taken, top.lone, "
    "top.rank DESC, top.oid")


# RECORDS THAT SAY THE SAME COUNT ONCE. Thirty handoffs of one shape ("the list command is done; its
# tests were read", "the stats command is done; ...") would fill the answer, each costing the reader
# what the others cost. Only what is history or routine is counted together on likeness: a hand-off
# already taken on, and a mined record (graded DERIVED), when their words are 70 percent the same,
# numbers left out. Everything else (decisions, open hand-offs, promises) counts together only when
# the words are the same, numbers and order included, and the project is the same: two rules that
# differ by one word ("never delete", "always delete") are both in force and both shown. The one
# that stands is the newest, and what it stands for is named by id, so a reader can open them.
_ALIKE_SHARE = 0.7
_ALIKE_MIN_WORDS = 3
_ALIKE_WORD = re.compile(r"[a-z]{2,}")
_ALIKE_NAMED = 5
_PLAIN = re.compile(r"[^\w\s]")


def _cut_keeping_one_taken(rows: list[Any], limit: int) -> list[Any]:
    """The first `limit` rows. A hand-off taken on stands last, so the plain cut would always drop
    it, and a rule that lives only in a retired hand-off would go missing from the answer: when the
    cut holds none, the best one beyond it takes the last place."""
    cut = rows[:limit]
    try:
        if limit < 2 or any(r["taken"] for r in cut):
            return cut
        late = next((r for r in rows[limit:] if r["taken"]), None)
    except (KeyError, TypeError):
        return cut
    if late is not None:
        cut[-1] = late
    return cut


def _same_words(text: str) -> str:
    """The words as written, in order and with numbers, with case, punctuation and spacing gone."""
    return " ".join(_PLAIN.sub("", text.lower()).split())


async def _collapse_alike(
    pool: asyncpg.Pool, rows: list[Any],
) -> tuple[list[Any], dict[Any, tuple[int, list[str]]]]:
    """(rows with each group reduced to one, {id of the one standing: (how many it stands for,
    short ids of up to five of them)}). A group stands where its first member stood, as the
    newest of those graded like that member."""
    try:
        for r in rows:
            r["text"], r["taken"], r["type"], r["evidence_class"]
    except (KeyError, TypeError):
        return list(rows), {}
    groups: list[list[int]] = []
    near: list[tuple[Any, frozenset[str], int]] = []
    plain: list[int] = []
    for i, r in enumerate(rows):
        if not (r["taken"] or r["evidence_class"] == "derived"):
            plain.append(i)
            continue
        words = frozenset(_ALIKE_WORD.findall(str(r["text"] or "").lower()))
        for kind, seen, gi in near:
            if (kind == r["type"] and len(words) >= _ALIKE_MIN_WORDS
                    and len(seen) >= _ALIKE_MIN_WORDS
                    and len(words & seen) / len(words | seen) >= _ALIKE_SHARE):
                groups[gi].append(i)
                break
        else:
            near.append((r["type"], words, len(groups)))
            groups.append([i])
    texts = {i: (rows[i]["type"], _same_words(str(rows[i]["text"] or ""))) for i in plain}
    count = Counter(texts.values())
    twins = [rows[i]["id"] for i in plain if count[texts[i]] > 1]
    where = await projects_of(pool, twins) if twins else {}
    placed: dict[Any, int] = {}
    for i in plain:
        key = (texts[i], where.get(str(rows[i]["id"])) if count[texts[i]] > 1 else i)
        if key in placed:
            groups[placed[key]].append(i)
        else:
            placed[key] = len(groups)
            groups.append([i])
    out: list[Any] = []
    more: dict[Any, tuple[int, list[str]]] = {}
    for g in sorted(groups, key=min):
        members = [rows[i] for i in g]
        stands = max((m for m in members if m["evidence_class"] == members[0]["evidence_class"]),
                     key=lambda m: m["observed_at"])
        out.append(stands)
        if len(members) > 1:
            left = [m for m in members if m is not stands]
            more[stands["id"]] = (len(left), [str(m["id"])[:8] for m in left[:_ALIKE_NAMED]])
    return out, more


# THE ASKER'S OTHER WORDS. A ranking cannot find a word that is not in the record, but whoever
# asks can say what else it might have been called. Each carries this share of a question word.
_ALSO_W = 0.4
_WEAK_AFTER_STRICT = 5
_ALSO_MAX = 12


def _clean_also(raw: Any, own: list[str]) -> list[str]:
    """The `also` words: plain words, lower case, at most twelve, none already in the question."""
    if not isinstance(raw, list | tuple):
        return []
    mine = {w.lower() for w in own}
    out: list[str] = []
    for item in raw:
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]{1,29}", str(item)):
            t = tok.lower()
            if t not in mine and t not in out:
                out.append(t)
    return out[:_ALSO_MAX]


# THE TYPO ROUTE'S TIME BUDGET: the spelling-tolerant leg scans every searchable row with
# word_similarity (about 59 microseconds a row, 75,000 rows, a whole pass per word), so a word that
# matches nothing held a connection for 5 to 12 s. No index helps a real typo (a trigram index
# returned a fifth of the rows as candidates), so the leg gets a budget instead: past it the
# statement is cancelled, the search returns the hits it already has and says why.
_TYPO_BUDGET_MS = 3000


async def _trigram_rows(
    pool: asyncpg.Pool, words: list[str], limit: int, allowed: list[uuid.UUID] | None = None,
) -> tuple[list[Any], bool]:
    """(rows, timed_out). The statement runs in its own transaction with a local
    statement_timeout, so the budget touches nothing else the search does."""
    try:
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(f"SET LOCAL statement_timeout = {int(_TYPO_BUDGET_MS)}")
            return list(await conn.fetch(_TRGM_SQL, words, limit, allowed)), False
    except asyncpg.QueryCanceledError:
        return [], True


_TRGM_SQL = (
    "WITH words AS (SELECT unnest($1::text[]) AS w), "
    "cand AS ("
    "  SELECT DISTINCT ON (o.id) o.id, o.type, o.canonical, a.name AS field, "
    "   a.value #>> '{}' AS text, a.source_id, a.evidence_class, a.observed_at, "
    "   ((SELECT avg(word_similarity(words.w, a.value #>> '{}')) FROM words) * "
    + _GRADE_W + " * "
    "    (1.0 / (1.0 + EXTRACT(epoch FROM (now() - a.observed_at)) / 7776000.0)))::real "
    "     AS rank "
    "  FROM current_assertions a JOIN objects o ON o.id = a.object_id "
    "   AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ") "
    "    AND ($3::uuid[] IS NULL OR o.id = ANY($3)) "
    "    AND (SELECT min(word_similarity(words.w, a.value #>> '{}')) FROM words) > 0.4 "
    "  ORDER BY o.id, rank DESC), "
    "top AS (SELECT * FROM cand ORDER BY rank DESC, id LIMIT $2) "
    "SELECT top.*, left(top.text, 160) AS snippet FROM top ORDER BY top.rank DESC, top.id")


async def _allowed_ids(
    pool: asyncpg.Pool, project: str | None, lineage: str | None, types: Any,
) -> list[uuid.UUID] | None:
    """The records a scoped search may match (a project, a lineage, some kinds), or None when it
    is not scoped. One read; each route then matches inside it."""
    kinds = [t.strip() for t in (types.split(",") if isinstance(types, str) else types or [])
             if str(t).strip()]
    if not (project or lineage or kinds):
        return None
    where: list[str] = ["o.status = 'active'"]
    params: list[Any] = []
    if kinds:
        params.append(kinds)
        where.append(f"o.type = ANY(${len(params)}::text[])")
    if project:
        from src.orchestrator.capture import _resolve_repo

        params.append(await _resolve_repo(pool, project))
        where.append("EXISTS (SELECT 1 FROM links l2 JOIN objects p2 ON p2.id = l2.to_id "
                     "WHERE l2.from_id = o.id AND l2.type = 'in_repo' "
                     "AND (l2.valid_until IS NULL OR l2.valid_until > now()) "
                     f"AND p2.id = ${len(params)} AND p2.status = 'active')")
    if lineage:
        params.append(lineage)
        where.append("EXISTS (SELECT 1 FROM current_assertions sa WHERE sa.object_id = o.id "
                     "AND sa.name = 'source_id' "
                     f"AND sa.value #>> '{{}}' LIKE ${len(params)} || '%')")
    rows = await pool.fetch("SELECT o.id FROM objects o WHERE " + " AND ".join(where), *params)
    return [r["id"] for r in rows]


async def _semantic_hits(
    pool: asyncpg.Pool, q: str, limit: int, allowed: list[uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    """The semantic route's hit list, testimony included: cosine candidates hydrated with
    the winner assertion behind each (object, field), ordered cos x grade x recency,
    the same epistemics as the SQL routes, applied python-side. [] when the route is closed."""
    from src.orchestrator import semantics

    embedder = semantics.resolve_embedder()
    if embedder is None:
        return []
    # scoped: look further down the list, then keep what is inside the scope
    cands = await semantics.semantic_candidates(
        pool, embedder, q, k=limit * 2 if allowed is None else max(limit * 2, 400))
    if allowed is not None:
        inside = set(allowed)
        cands = [c for c in cands if c["object_id"] in inside][:limit * 2]
    if not cands:
        return []
    rows = await pool.fetch(
        "SELECT DISTINCT ON (o.id, a.name) o.id, o.type, o.canonical, a.name AS field, "
        " a.value #>> '{}' AS text, a.source_id, a.evidence_class, a.observed_at "
        "FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "JOIN unnest($1::uuid[], $2::text[]) AS want(oid, fld) "
        "  ON want.oid = o.id AND want.fld = a.name "
        "WHERE o.status = 'active' "
        "ORDER BY o.id, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC",
        [c["object_id"] for c in cands], [c["field"] for c in cands])
    by_key = {(r["id"], r["field"]): r for r in rows}
    out: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for c in cands:
        r = by_key.get((c["object_id"], c["field"]))
        if r is None:
            continue  # the index lags the graph by one backfill: skip, never invent
        age_days = max(0.0, (now - r["observed_at"]).total_seconds() / 86400.0)
        w = (c["cos"] * _GRADE_W_PY.get(r["evidence_class"], 0.35)
             * (1.0 / (1.0 + age_days / 90.0)))
        out.append(
            {"id": str(r["id"]), "type": r["type"], "canonical": r["canonical"],
             "field": r["field"], "snippet": (r["text"] or "")[:160],
             "source": r["source_id"], "grade": r["evidence_class"],
             "when": r["observed_at"].isoformat(), "rank": round(w, 6), "via": "semantic"})
    out.sort(key=lambda h: -h["rank"])
    seen: set[str] = set()  # one row per object, best field wins (mirrors DISTINCT ON o.id)
    deduped = []
    for h in out:
        if h["id"] not in seen:
            seen.add(h["id"])
            deduped.append(h)
    return deduped


async def _fn_reference_catalog(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any],
) -> Any:
    """The type catalog osiris SHIPS: object/link types, straight from schema.py's static
    declared manifest. Deliberately NOT catalog.py's live,
    accretive one: `ensure_type`'s stub-minting must never touch what this reads,
    an agent correctly using the accretion path can never turn this
    composition, or the REFERENCE.md doc `docs_compiler.py` renders from the SAME manifest,
    into something that changed underneath them. Ignores `pool`/`subject` entirely: the data
    is pool-free by the same ruling that makes the doc pool-free."""
    from src.ontology.schema import catalog

    return catalog()


async def _fn_canon(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """Consult the design canon: Palantir/Notion's models + Osiris's own docs, ingested as
    `Reference` objects (src/ingest/reference.py). 'Cite, don't re-derive': given a query (a
    topic, a `grounds` module path, or a design word), return the matching canon SECTIONS
    ranked, each with its source + the module it grounds. Empty query -> the canon index (one
    overview row per reference). Subject-FREE: it answers a design question, not an entity;
    this is what a designer (human or Claude, via `consult_canon`) calls BEFORE re-deriving a
    problem Palantir/Notion already solved (the closed op set, aggregation caps, the kinetic
    write path, the renderer's view rules)."""
    q = str(args.get("q", "")).strip().lower()
    scope = str(args.get("project", "") or "").strip().lower()
    refs = await pool.fetch(
        "SELECT o.canonical AS canonical, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS title, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='vendor' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS vendor, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='topic' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS topic, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='grounds' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS grounds, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='source_url' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS source, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='body' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS body "
        "FROM objects o WHERE o.type='Reference' AND o.status='active'"
    )
    # scope: the shared design canon (vendor-tagged) is visible to everyone; UNVENDORED project
    # history (ref:<project>-*) is visible only to its OWN project: a caller never bleeds another
    # repo's memory. Unscoped (no project) searches everything, as before.
    if scope:
        pref = f"ref:{scope}-"
        refs = [r for r in refs if r["vendor"] or (r["canonical"] or "").startswith(pref)]
    if not q:  # the index: one overview row per reference, ordered by vendor then title
        index = []
        for r in sorted(refs, key=lambda x: (x["vendor"] or "", x["title"] or "")):
            secs = _canon_sections(r["body"] or "")
            index.append({"reference": r["title"], "vendor": r["vendor"],
                          "grounds": r["grounds"], "source": r["source"],
                          "text": _trim(secs[0][1]) if secs else ""})
        return {"Design canon: Palantir · Notion · own docs": index}
    # rank by how many QUERY TERMS hit (meta > heading > body), NOT a whole-string match: a
    # natural multi-word query (e.g. migrated project history recall) matched nothing contiguously
    # and returned empty, silently breaking the migration's promised bounded-query recall path.
    terms = [t for t in re.split(r"[^a-z0-9_]+", q) if len(t) >= 3] or [q]
    hits: list[tuple[int, dict[str, Any]]] = []
    for r in refs:
        meta = " ".join(
            filter(None, [r["title"], r["topic"], r["vendor"], r["grounds"]])).lower()
        for heading, text in _canon_sections(r["body"] or ""):
            head, txt = heading.lower(), text.lower()
            score = sum((3 if t in meta else 0) + (2 if t in head else 0)
                        + (1 if t in txt else 0) for t in terms)
            if q in head or q in txt:  # exact contiguous phrase is a strong precision signal
                score += 4
            if score <= 0:
                continue
            hits.append((score, {
                "reference": r["title"], "vendor": r["vendor"], "grounds": r["grounds"],
                "section": heading, "source": r["source"], "text": _trim(text),
            }))
    hits.sort(key=lambda h: h[0], reverse=True)
    return {f'Canon: "{q}"': [h[1] for h in hits[:_CANON_MAX_HITS]]}


# NB: `decisions` was a hand-written Function (a SQL query joining decided_in → commit). It is
# GONE: it decomposed into DECISION_LOG (a `sections` op-tree): select Decision (summary-present)
# → table with `of:"first"` rollups plucking the decided_in commit's canonical + date → order.
# The show-original rollup is what made this possible without abusing max(). A kind filter is now
# a `where` on the select the user forks in, not a bespoke arg.


# config roles where two repos' files SHOULD agree in CONTENT (legal/config), unlike prose
# (readme/changelog/contributing) which are expected to differ, so the drift audit skips prose.
_CONFIG_ROLES = frozenset(
    {"license", "gitignore", "editorconfig", "makefile", "ci", "manifest", "dockerfile"})


async def _family_repos(pool: asyncpg.Pool, args: dict[str, Any]) -> dict[uuid.UUID, str]:
    """Repos in scope for a family audit: those with an ingested file tree, optionally filtered
    to `args.repos`. Returns {repo_id: name}; a family needs ≥2 (caller guards)."""
    want = {str(w).lower() for w in (args.get("repos") or [])}
    repos = await pool.fetch(
        "SELECT o.id, (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name "
        "FROM objects o WHERE o.type='SoftwareProject' AND o.status='active'")
    have_files = {r["repo"] for r in await pool.fetch(
        "SELECT DISTINCT l.to_id AS repo FROM links l "
        "JOIN objects f ON f.id=l.from_id AND f.type='File' WHERE l.type='in_repo' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())")}
    return {r["id"]: r["name"] for r in repos
            if r["name"] and r["id"] in have_files and (not want or r["name"].lower() in want)}


async def _fn_family(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """Family consistency audit: make a set of similar repos a real FAMILY by auditing what
    drifted across them. Compares repos by file ROLE (license/readme/ci/manifest/...): for each
    role, which repos have it and which LACK it. A role present in some-but-not-all is an
    inconsistency (a missing license, a CI one repo skipped). Subject-free; `args.repos` scopes
    the family (default: every repo whose tree is ingested). CANDIDATE-GATED: blocks by role,
    never all-files-all-pairs, so it holds as the family grows. (Presence audit; content drift
    is `family_drift`.)"""
    rmap = await _family_repos(pool, args)
    if len(rmap) < 2:
        return {"Family consistency": [{"note": "need ≥2 repos with ingested file trees"}]}
    pairs = await pool.fetch(
        "SELECT DISTINCT l.to_id AS repo, a.value #>> '{}' AS role "
        "FROM links l JOIN objects f ON f.id=l.from_id AND f.type='File' "
        "JOIN current_assertions a ON a.object_id=f.id AND a.name='role' "
        "WHERE l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND l.to_id = ANY($1::uuid[])", list(rmap))
    role_repos: dict[str, set[uuid.UUID]] = {}
    for p in pairs:
        role_repos.setdefault(p["role"], set()).add(p["repo"])
    everyone = set(rmap)
    rows = []
    for role in role_repos:
        missing = everyone - role_repos[role]
        rows.append({"role": role,
                     "have": ", ".join(sorted(rmap[i] for i in role_repos[role])),
                     "missing": ", ".join(sorted(rmap[i] for i in missing)) or "-",
                     "consistent": not missing})
    rows.sort(key=lambda r: (r["consistent"], r["role"]))   # inconsistencies (the findings) first
    return {f"Family consistency: {len(rmap)} repos ({', '.join(sorted(rmap.values()))})": rows}


async def _fn_family_drift(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """Content-drift audit: the deeper layer over the presence audit. For the files a family
    SHARES, do they AGREE? License TYPE across the family (MIT in one repo, Apache in another is
    a real inconsistency), and config files (gitignore/ci/editorconfig/makefile/manifest/
    dockerfile) byte-identical or diverged. Prose roles (readme/changelog/contributing) are
    EXPECTED to differ, so they're excluded. Reads pre-computed hashes/license-types from the
    graph (content stays in git). Role-blocked, so it scales like the presence audit."""
    rmap = await _family_repos(pool, args)
    if len(rmap) < 2:
        return {"Family content drift": [{"note": "need ≥2 repos with ingested file trees"}]}
    rows = await pool.fetch(
        "SELECT l.to_id AS repo, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=f.id AND a.name='role' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS role, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=f.id AND a.name='content_hash' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS h, "
        " (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=f.id AND a.name='license_type' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS lt "
        "FROM links l JOIN objects f ON f.id=l.from_id AND f.type='File' "
        "WHERE l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND l.to_id = ANY($1::uuid[])", list(rmap))
    # role -> repo -> [hashes]; a repo may have several files of one role (e.g. CI workflows),
    # so its signature is all of them combined, then signatures compare across repos.
    sigs: dict[str, dict[uuid.UUID, list[str]]] = {}
    ltypes: dict[uuid.UUID, set[str]] = {}
    for r in rows:
        if r["role"] in _CONFIG_ROLES and r["h"]:
            sigs.setdefault(r["role"], {}).setdefault(r["repo"], []).append(r["h"])
            if r["role"] == "license" and r["lt"]:
                ltypes.setdefault(r["repo"], set()).add(r["lt"])
    out = []
    for role, per in sigs.items():
        if len(per) < 2:               # only one repo has it → presence audit's job, not drift
            continue
        if role == "license":
            types = {rmap[rid]: "/".join(sorted(ltypes.get(rid) or {"unknown"})) for rid in per}
            drift = len(set(types.values())) > 1
            detail = ", ".join(f"{r}: {t}" for r, t in sorted(types.items()))
        else:
            signatures = {rid: "|".join(sorted(hs)) for rid, hs in per.items()}
            distinct = len(set(signatures.values()))
            drift = distinct > 1
            repos_l = ", ".join(sorted(rmap[rid] for rid in per))
            detail = (f"{distinct} distinct versions across {repos_l}" if drift
                      else f"identical across {repos_l}")
        out.append({"role": role, "drift": drift, "detail": detail})
    out.sort(key=lambda x: (not x["drift"], x["role"]))       # drift (the findings) first
    return {f"Family content drift: {len(rmap)} repos": out}


async def _fn_project(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """One project's scope: its recent commits, decisions, and file roles, as lists. The drill
    from the project browser (`projects`). The subject is the repo (focus it, or pass
    `args.repo` = the name). Volume as lists, never a graph."""
    repo = subject
    if repo is None and args.get("repo"):
        repo = await pool.fetchval(
            "SELECT o.id FROM objects o JOIN current_assertions a ON a.object_id=o.id "
            "WHERE o.type='SoftwareProject' AND a.name='name' AND a.value #>> '{}'=$1 LIMIT 1",
            str(args["repo"]))
    if repo is None:
        return {"Project": [{"note": "focus a repo, or pass args.repo = its name"}]}
    name = await pool.fetchval(
        "SELECT value #>> '{}' FROM current_assertions WHERE object_id=$1 AND name='name' "
        "ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1",
        repo) or "(project)"
    commits = await pool.fetch(
        "SELECT (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=c.id "
        "        AND a.name='summary' "
        "        ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS summary, "
        " (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=c.id "
        "        AND a.name='authored_date' "
        "        ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS date "
        "FROM links l JOIN objects c ON c.id=l.from_id AND c.type='Commit' "
        "WHERE l.to_id=$1 AND l.type='in_repo' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "ORDER BY date DESC NULLS LAST LIMIT 15", repo)
    # THE UNCITED RULING: a Decision's OWN
    # in_repo edge (record_decision(repo=...) mints one via link_repo, at birth) used to
    # count for nothing here, only a decided_in citation to a commit that is itself
    # in_repo did. A ruling filed under a repo but naming no commit sha (the common case,
    # most of a session's own rulings, including several that named THIS gap) was invisible
    # in its own project's decision browser. UNION, not replace: the commit-derived path
    # still finds decisions whose OWN in_repo edge is missing but whose cited commit's
    # isn't (a real, if rarer, shape); the direct path now also finds decisions with no
    # commit citation at all.
    decisions = await pool.fetch(
        "WITH qualifying AS ("
        "  SELECT DISTINCT d.id FROM objects d "
        "  JOIN links dl ON dl.from_id=d.id AND dl.type='decided_in' "
        "  JOIN links rl ON rl.from_id=dl.to_id AND rl.type='in_repo' AND rl.to_id=$1 "
        "  AND (rl.valid_until IS NULL OR rl.valid_until > now()) "
        "  WHERE d.type='Decision' "
        "  UNION "
        "  SELECT DISTINCT d.id FROM objects d "
        "  JOIN links l ON l.from_id=d.id AND l.type='in_repo' AND l.to_id=$1 "
        "  AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "  WHERE d.type='Decision'"
        ") "
        "SELECT "
        " (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=q.id "
        "  AND a.name='summary' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS summary, "
        " (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=q.id "
        "  AND a.name='kind' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind "
        "FROM qualifying q "
        "WHERE NOT EXISTS (SELECT 1 FROM current_assertions i WHERE i.object_id=q.id "
        "  AND i.name='imported_from') LIMIT 20", repo)
    roles = await pool.fetch(
        "SELECT DISTINCT (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=f.id "
        "        AND a.name='role' "
        "        ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS role "
        "FROM links l JOIN objects f ON f.id=l.from_id AND f.type='File' "
        "WHERE l.to_id=$1 AND l.type='in_repo' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", repo)
    role_list = sorted(r["role"] for r in roles if r["role"])
    return {
        f"{name}: recent commits": [
            {"when": (c["date"] or "")[:10], "commit": c["summary"]}
            for c in commits if c["summary"]],
        f"{name}: decisions": [
            {"kind": d["kind"], "decision": d["summary"]} for d in decisions if d["summary"]],
        f"file roles for {name}": [{"roles": ", ".join(role_list) or "-"}],
    }


async def _fn_project_worktrees(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """WORKTREE NESTING: every live Worktree's own name+branch, grouped by its parent
    SoftwareProject's id via `worktree_of`, the old /projects route's own nested sub-
    rows (a worktree is never a project of its own), now a
    Function-backed column (table's own "function" column mechanism) rather
    than a bespoke client-side join. Subject-free: the projects composition wants every
    project's worktrees in one read, batched, same discipline every other function-column
    call already follows.

    FRONTEND FOLLOW-UP, NOT BUILT HERE (flagged, not silently absorbed): the generic
    table() renderer already shows a nested list-of-dicts column as flattened prose
    (_flatVal, a fix ensuring neither render_composition nor osiris.js's table()
    recurse into a nested list/dict CELL value), real information, not lost, but
    not the indented sub-row treatment the old hardcoded page had. That needs its own
    change to the shared, frozen table() renderer, used by every composition in the
    system, too wide a blast radius to fold into this backend piece."""
    rows = await pool.fetch(
        "SELECT p.id AS project_id, w.canonical, "
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=w.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name, "
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=w.id AND a.name='branch' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS branch "
        "FROM links l "
        "JOIN objects w ON w.id=l.from_id AND w.type='Worktree' AND w.status='active' "
        "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
        "WHERE l.type='worktree_of' AND (l.valid_until IS NULL OR l.valid_until > now())"
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault(str(r["project_id"]), []).append(
            {"name": r["name"] or r["canonical"], "branch": r["branch"]})
    return [{"id": pid, "worktrees": wts} for pid, wts in grouped.items()]


_WORD = re.compile(r"[a-z][a-z0-9_+]{3,}")   # a term ≥4 chars, the derivation's unit
_EXT = re.compile(r"\.([a-z0-9]{1,6})$")     # a file extension


async def _fn_portfolio(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The developer's project portfolio, DERIVED: for each ingested repo: its STACK (top file
    types), what it's ABOUT (the terms DISTINCTIVE to it), and its size. The substrate half of
    cross-repo cognition: it gathers the candidate signal deterministically; NAMING the shared
    primitive that recurs across repos is a judgment left to the lens (Claude on the MCP) or the
    tripwire (a small model on the cron): gather here, judge there.

    'Distinctive' = LOW document-frequency (a term in ≤ ~a third of repos), which is the whole
    trick: the terms every repo shares are generic noise ('config', 'test', 'while'); the signal
    is in the rare terms that name a repo ('cgroup'/'metered' → a throttle; 'miracast'/'airplay'
    → a cast receiver). So generic words fall out FOR FREE with no stoplist, the same 'never
    the whole flat corpus, only the distinctive bounded set' law the resolver uses. Subject-free;
    `args.repos` scopes it, `args.terms` caps the per-repo term count (default 10)."""
    want = {str(w).lower() for w in (args.get("repos") or [])}
    rmap = {r["id"]: r["name"] for r in await pool.fetch(
        "SELECT o.id, (SELECT value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name "
        "FROM objects o WHERE o.type='SoftwareProject' AND o.status='active'")
        if r["name"] and (not want or r["name"].lower() in want)}
    if not rmap:
        return {"Portfolio": [{"note": "no ingested repos"}]}

    exts: dict[uuid.UUID, Counter[str]] = {rid: Counter() for rid in rmap}
    for r in await pool.fetch(
        "SELECT l.to_id AS repo, o.canonical FROM links l "
        "JOIN objects o ON o.id=l.from_id AND o.type='File' "
        "WHERE l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND l.to_id = ANY($1::uuid[])", list(rmap)):
        m = _EXT.search((r["canonical"] or "").lower())
        if m and r["repo"] in exts:
            exts[r["repo"]][m.group(1)] += 1

    tf: dict[uuid.UUID, Counter[str]] = {rid: Counter() for rid in rmap}
    ncommits: Counter[uuid.UUID] = Counter()
    for r in await pool.fetch(
        "SELECT l.to_id AS repo, "
        " (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "  AND a.name='summary' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS s, "
        " (SELECT value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "  AND a.name='rationale' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS r "
        "FROM links l JOIN objects o ON o.id=l.from_id AND o.type='Commit' "
        "WHERE l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND l.to_id = ANY($1::uuid[])", list(rmap)):
        if r["repo"] not in tf:
            continue
        ncommits[r["repo"]] += 1
        for t in set(_WORD.findall(f"{r['s'] or ''} {r['r'] or ''}".lower())):
            tf[r["repo"]][t] += 1

    docfreq: Counter[str] = Counter()
    for c in tf.values():
        docfreq.update(c.keys())
    cutoff = max(2, round(len(rmap) * 0.35))     # distinctive: in ≤ ~a third of repos
    cap = max(1, int(args.get("terms", 10)))

    rows = []
    for rid, name in rmap.items():
        distinctive = sorted(
            (t for t in tf[rid] if docfreq[t] <= cutoff and tf[rid][t] >= 2),
            key=lambda t: (docfreq[t], -tf[rid][t]))       # rarest-across-repos first
        rows.append({
            "repo": name,
            "stack": ", ".join(e for e, _ in exts[rid].most_common(4)) or "-",
            "about": ", ".join(distinctive[:cap]) or "-",
            "commits": ncommits[rid],
        })
    rows.sort(key=lambda x: -x["commits"])
    return {f"Portfolio: {len(rmap)} repos": rows}


# The digest reads the pulse LOG on demand, so its liveness verdict is re-derived every time
# you look: the loop can die (the daemon stops) without the dead-man's-switch dying with it.
# A newest-pulse older than this ⇒ the heartbeat is DEAD, surfaced as the lead row.
_PULSE_STALE = timedelta(minutes=45)
# Default window: aggregate findings across the last 24h of pulses, ANCHORED at the most recent
# one (so a stale/dead loop still shows what changed before it stopped), not just the single
# last tick. Bounded so a fast `--watch` loop can't return thousands of rows.
_PULSE_WINDOW = timedelta(hours=24)
_PULSE_CAP = 200
_PULSE_TITLE = "Pulse: what changed while you were away"


def _ago(delta: timedelta) -> str:
    """A compact human age: 'under a minute' / 'N minutes' / 'N hours' / 'N days'."""
    mins = max(0, int(delta.total_seconds())) // 60
    if mins < 1:
        return "under a minute"
    if mins < 60:
        return f"{mins} minute{'s' if mins != 1 else ''}"
    hours = mins // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    days = hours // 24
    return f"{days} day{'s' if days != 1 else ''}"


def _pulse_now(args: dict[str, Any]) -> datetime:
    """'Now' for the staleness verdict: overridable (a datetime or ISO string) so tests can
    freeze it; production reads the wall clock ON EACH LOOK (that IS the dead-man's-switch)."""
    v = args.get("now")
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    if isinstance(v, str):
        try:
            d = datetime.fromisoformat(v)
            return d if d.tzinfo else d.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


async def _fn_pulse(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The heartbeat digest: what the off-the-clock loop (src/orchestrator/pulse.py) found
    while you were away, aggregated across a real WINDOW of pulses (newest first), not just the
    last tick. (The old bug: `LIMIT 1` read only the newest pulse, so a quiet last tick lied
    'no pulse yet' with a full log, and a loop that DIED with its daemon looked like one that
    never ran.) It ALWAYS leads with a heartbeat-status row derived ON READ: a newest pulse
    older than ~45 min ⇒ the loop is DEAD. The lens re-checks liveness every look, so it can't
    die with the daemon (the dead-man's-switch). `args.last` overrides the window to the last N
    pulses; default = the last 24h of pulses (bounded)."""
    override = args.get("last")
    cap = max(1, int(override)) if override is not None else _PULSE_CAP
    rows = await pool.fetch(
        "SELECT ran_at, synced, findings FROM dev_pulses ORDER BY id DESC LIMIT $1", cap)
    if not rows:                                    # the loop has NEVER run: keep the how-to row
        return {_PULSE_TITLE: [
            {"finding": "no pulse yet: run `python -m src.orchestrator.pulse`",
             "when": "-", "synced": "-"}]}

    last_ran = rows[0]["ran_at"]
    age = _pulse_now(args) - last_ran
    if age > _PULSE_STALE:                          # DEAD: lead with the dead-since row
        status = {"finding": f"heartbeat DEAD: no pulse since {str(last_ran)[:19]} "
                             f"({_ago(age)} ago); the loop is not running",
                  "when": str(last_ran)[:19], "synced": "-"}
    else:
        status = {"finding": f"heartbeat alive: last pulse {_ago(age)} ago",
                  "when": str(last_ran)[:19], "synced": "-"}

    # explicit `last` ⇒ exactly those N pulses; else the last 24h anchored at the newest pulse.
    window = rows if override is not None else [
        r for r in rows if r["ran_at"] >= last_ran - _PULSE_WINDOW]
    findings: list[dict[str, Any]] = []
    for r in window:
        for finding in (_coerce(r["findings"]) or []):
            findings.append({"finding": finding, "when": str(r["ran_at"])[:19],
                             "synced": ", ".join(_coerce(r["synced"]) or []) or "-"})
    if not findings:                                # pulses ran, nothing changed in the window
        findings = [{"finding": f"quiet: no changes across {len(window)} pulse"
                                f"{'s' if len(window) != 1 else ''} since "
                                f"{str(window[-1]['ran_at'])[:19]}",
                     "when": str(last_ran)[:19], "synced": "-"}]
    return {_PULSE_TITLE: [status, *findings]}


async def resolve_ref(pool: asyncpg.Pool, ref: str) -> uuid.UUID | None:
    """Accept a UUID, a short-id PREFIX, an exact canonical, or a name; resolve to an object
    id. Name matching tries exact first (most-described wins), then substring (shortest name
    wins, closest to the query). ONE definition shared by the server's tools and the
    composition functions, so the console and an agent always resolve the same words to the
    same object.

    The short-id leg (every id a composition row hands out must
    feed straight back in) mirrors capture._find_thread/_find_decision's own convention
    exactly (same regex, same order, one object type wider: this resolves ANY type, not
    just Thread/Decision): a `table`/Function-sourced row's own "id" column IS this 8-char
    prefix (`_col_value`'s special case), and dossier()/focus_object() previously had no way
    to resolve it at all; only recall() (via _find_thread/_find_decision) could. Verified
    live before this fix: dossier("3e96c10e") returned "no object", though recall() resolved
    the identical ref cleanly."""
    try:
        return uuid.UUID(ref)
    except ValueError:
        pass
    short = (ref or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", short):
        oid = await pool.fetchval(
            "SELECT id FROM objects WHERE status='active' AND id::text LIKE $1 || '%' LIMIT 1",
            short)
        if oid is not None:
            return uuid.UUID(str(oid))
    oid = await pool.fetchval(
        "SELECT id FROM objects WHERE canonical=$1 AND status='active' LIMIT 1", ref)
    if oid is not None:
        return uuid.UUID(str(oid))
    # A RETIRED CANONICAL (object_aliases, a rename migrated it) names the
    # SAME object: console/dossier/inspect resolve the old spelling forever. `alias_hit`
    # is how a caller reports `resolved_via_alias`.
    oid = await pool.fetchval(
        "SELECT o.id FROM object_aliases al JOIN objects o ON o.id=al.object_id "
        "WHERE al.alias=$1 AND o.status='active' AND o.canonical <> al.alias LIMIT 1", ref)
    if oid is not None:
        return uuid.UUID(str(oid))
    # A FLEET HANDLE (e.g. "myagent") must resolve to the REAL agent, never a harness sidechain
    # artifact that happens to share the substring. Found live: dossier("myagent") returned
    # "myagent I.1", a spawned_by
    # visitor object, ahead of agent:seat-af50a33e, the real body, reachable only by
    # following that artifact's OWN spawned_by edge. agents.resolve_seat is the already-
    # correct, battle-tested resolver mail routing uses for exactly this: it explicitly
    # excludes spawned_by visitors (a spawn wearing a handle is a leak, resolving mail into
    # it buries the message in a sidechain nobody resumes, per its own docstring) and, among
    # real candidates, a live seat always wins and the latest generation outranks its
    # ancestor. Tried before the generic name-matching legs below, which have no concept of
    # "visitor" at all and would happily match the shorter, ILIKE-friendliest sidechain label.
    from src.actions.core import Actions
    from src.orchestrator.agents import resolve_seat
    from src.orchestrator.seats import seat_holder_ineligible

    # THE SAME GUARD send()/doors() USE:
    # a name whose unique seat has only ineligible holders would otherwise fall to
    # resolve_seat's un-seated-lineage fallback and confidently resolve a dossier/focus_
    # object lookup to some OTHER, older, unmarked generation. Falls through to the
    # generic name-matching legs below rather than refusing outright, this resolver has
    # other real legs left to try, unlike a pure address-resolution route.
    if await seat_holder_ineligible(pool, ref) is None:
        seat = await resolve_seat(Actions(pool), ref)
        if seat.get("agent"):
            oid = await pool.fetchval(
                "SELECT id FROM objects WHERE canonical=$1 AND type='Agent'", seat["agent"])
            if oid is not None:
                return uuid.UUID(str(oid))
    for predicate, order in (
        ("lower(a.value #>> '{}') = lower($1)",
         "(SELECT count(*) FROM current_assertions x WHERE x.object_id=a.object_id) DESC"),
        ("a.value #>> '{}' ILIKE '%'||$1||'%'",
         "length(a.value #>> '{}') ASC"),
    ):
        row = await pool.fetchval(
            "SELECT a.object_id FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id AND o.status='active' "
            f"WHERE a.name='name' AND {predicate} ORDER BY {order} LIMIT 1",
            ref,
        )
        if row is not None:
            return uuid.UUID(str(row))
    return None


_LAP_CELL = 200  # a timeline cell shows enough to recognize the assertion, not the essay


def _cell(v: str | None) -> str:
    s = v or ""
    return s[:_LAP_CELL] + ("…" if len(s) > _LAP_CELL else "")


async def _fn_lap(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """The LAP LENS: ONE object's full provenance timeline.
    Every assertion (with its supersession fate), every link (both directions, retractions
    marked), every kernel event, in observed order, each carrying source + grade +
    confidence. search answers WHAT the graph knows; lap answers HOW IT CAME TO KNOW IT,
    the Palantir half of the knowledge layer. Pure SQL, no LLM. `ref` = uuid | canonical |
    name (a uuid also reaches merged/retired corpses, the timeline is exactly where you
    autopsy them); `limit` keeps the newest N entries and REPORTS what it dropped."""
    ref = str(args.get("ref") or "").strip()
    oid = (await resolve_ref(pool, ref)) if ref else subject
    if oid is None:
        return {"note": (f"nothing matches {ref!r}" if ref else
                         "pass ref=<uuid|canonical|name> (or focus a subject): "
                         "lap answers for ONE object")}
    head = await pool.fetchrow(
        "SELECT id, type, canonical, status, merged_into, created_at "
        "FROM objects WHERE id=$1", oid)
    if head is None:
        return {"note": f"no object {oid}"}
    # the house boundary: lap is the deepest read lens of all, it serves the
    # BODY. A foreign house's reflection answers exactly like a missing object (a boundary
    # that names what it hides has already leaked that it exists).
    if head["type"] == "Reflection":
        caller = str(args.get("caller") or "") or _ACL_CALLER.get()
        if oid not in await _visible_reflections(pool, [oid], caller):
            return {"note": (f"nothing matches {ref!r}" if ref else f"no object {oid}")}
    limit = max(1, min(int(args.get("limit") or 200), 1000))
    a_rows = await pool.fetch(
        "SELECT a.name, a.value #>> '{}' AS v, a.source_id, a.evidence_class, a.confidence, "
        " a.observed_at, EXISTS(SELECT 1 FROM assertions s WHERE s.supersedes=a.id) AS dead "
        "FROM assertions a WHERE a.object_id=$1 ORDER BY a.observed_at, a.id", oid)
    l_rows = await pool.fetch(
        "SELECT l.type, l.source_id, l.evidence_class, l.first_seen, l.valid_until, "
        " CASE WHEN l.from_id=$1 THEN 'out' ELSE 'in' END AS dir, o.canonical AS other "
        "FROM links l JOIN objects o "
        " ON o.id = CASE WHEN l.from_id=$1 THEN l.to_id ELSE l.from_id END "
        "WHERE l.from_id=$1 OR l.to_id=$1 ORDER BY l.first_seen, l.id", oid)
    e_rows = await pool.fetch(
        "SELECT event_type, actor, related_id, created_at, "
        " (object_id <> $1) AS witnessed "  # an event RECORDED elsewhere that names this object
        "FROM object_events WHERE object_id=$1 OR related_id=$1 "
        "ORDER BY created_at, id", oid)
    timeline: list[dict[str, Any]] = []
    for a in a_rows:
        timeline.append({"at": a["observed_at"].isoformat(), "kind": "assert",
                         "field": a["name"], "value": _cell(a["v"]),
                         "source": a["source_id"], "grade": a["evidence_class"],
                         "confidence": round(float(a["confidence"]), 3),
                         **({"superseded": True} if a["dead"] else {})})
    for ln in l_rows:
        timeline.append({"at": ln["first_seen"].isoformat(), "kind": f"link-{ln['dir']}",
                         "link": ln["type"], "other": ln["other"],
                         "source": ln["source_id"], "grade": ln["evidence_class"],
                         **({"retracted_at": ln["valid_until"].isoformat()}
                            if ln["valid_until"] is not None else {})})
    for ev in e_rows:
        timeline.append({"at": ev["created_at"].isoformat(), "kind": "event",
                         "event": ev["event_type"], "actor": ev["actor"],
                         **({"related": str(ev["related_id"])} if ev["related_id"] else {}),
                         **({"witnessed": True} if ev["witnessed"] else {})})
    timeline.sort(key=lambda e: str(e["at"]))
    dropped = max(0, len(timeline) - limit)
    believes = {r["name"]: _cell(r["v"]) for r in await pool.fetch(
        "SELECT name, value #>> '{}' AS v FROM winning_props(ARRAY[$1]::uuid[])", oid)}
    return {
        "object": {"id": str(head["id"]), "type": head["type"],
                   "canonical": head["canonical"], "status": head["status"],
                   **({"merged_into": str(head["merged_into"])}
                      if head["merged_into"] else {}),
                   "born": head["created_at"].isoformat()},
        "believes": believes,
        "timeline": timeline[-limit:],
        "counts": {"assertions": len(a_rows), "links": len(l_rows), "events": len(e_rows),
                   "superseded": sum(1 for a in a_rows if a["dead"])},
        **({"note": f"newest {limit} of {len(timeline)} entries shown "
                    f"({dropped} older dropped, raise limit to see them)"} if dropped else {}),
    }




async def _fn_echoes(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """The collapsed pile, listable: open threads the LENS ranks off the
    wall, miner echoes no mind has ever touched (not one self_declared assertion, AT ANY AGE)
    plus judged questions (kind='question'). Their status is OPEN and stays open: untouched is
    a fact about readers, never a resolution. Oldest first: triage drains from the bottom.
    `args.repo` scopes to one project; report-only.

    Each row carries `_actions` (replacing index.html's own bespoke checkbox+
    bulk-triage bar) embedded directly here rather than declared via the composition's own
    `row_actions` node-level grammar, NOT desk_project's reason (mixed row shapes one
    declaration can't express uniformly): every echo row is the same shape and gets the
    same three verbs. The reason here is structural: this Function's own TOP-LEVEL return is
    a dict (`{"echoes": [...], "count": ..., ...}`, kind='data'), not a bare list[dict]
    (kind='rows'), the node-level grammar decorates a Function's OWN output rows, and a
    dict has none to decorate; only the nested `echoes` list does. A second, distinct
    boundary condition from the same ruling that shaped desk_project, flagged here so it
    doesn't have to be rediscovered."""
    repo = str(args.get("repo") or "").strip()
    limit = max(1, min(int(args.get("limit") or 100), 500))
    rows = await pool.fetch(
        "SELECT o.id, o.created_at, "
        " (SELECT p.canonical FROM links l JOIN objects p ON p.id=l.to_id "
        "   WHERE l.from_id=o.id AND l.type='in_repo' "
        "   AND (l.valid_until IS NULL OR l.valid_until > now()) LIMIT 1) AS project, "
        f" {summary_sql()} AS summary, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='kind' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind, "
        # THE ROT CANDIDATE'S EVIDENCE (closure-miner): a later
        # commit that looks like it did this. It is a QUESTION, never a verdict, it rides the
        # pile so the human can confirm a whole tree in one sitting instead of re-deriving each.
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='rot_candidate' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS probably_done, "
        " NOT EXISTS (SELECT 1 FROM assertions sa WHERE sa.object_id=o.id "
        "   AND sa.evidence_class='self_declared') AS untouched "
        "FROM objects o "
        "WHERE o.type='Thread' AND o.merged_into IS NULL AND o.status='active' "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "ORDER BY o.created_at ASC LIMIT 3000")
    echoes = []
    for r in rows:
        if not r["summary"]:
            continue
        if repo and (r["project"] or "").removeprefix("repo:") != repo.removeprefix("repo:"):
            continue
        # A DECLARED duty never hides: declaring TOUCHES the thread. A guess folds into the
        # pile IMMEDIATELY: no freshness week (see the scoped lens below for why the "loud week"
        # is exactly what let the pile grow). A ROT CANDIDATE rides the pile whatever its age,
        # it carries EVIDENCE, which is the entire point of it.
        if r["kind"] == "question" or r["probably_done"] or bool(r["untouched"]):
            eid = str(r["id"])[:8]
            echoes.append({
                "id": eid, "born": r["created_at"].date().isoformat(),
                "project": (r["project"] or "").removeprefix("repo:") or None,
                "kind": r["kind"], "summary": r["summary"][:200],
                **({"probably_done": r["probably_done"]} if r["probably_done"] else {}),
                # per-row triage (row_actions, not a bulk-select toolbar: this
                # Function's own `verbs` field below already documented "triage with
                # testimony, never bulk writes" before the UI ever caught up to it). Same
                # ACTION_VERBS/`_find_thread` short-id resolution proven live for desk's
                # debt rows; `eid` is the same 8-char truncated form.
                "_actions": [
                    {"label": "resolve", "action": "resolve_thread",
                     "args": {"ref": eid, "because": "operator: resolved from the echo pile"}},
                    {"label": "adopt", "action": "reclassify_thread",
                     "args": {"ref": eid, "kind": "obligation"}},
                    {"label": "question", "action": "reclassify_thread",
                     "args": {"ref": eid, "kind": "question"}},
                ]})
    # evidence first: these are the ones a human can actually settle in one glance
    echoes.sort(key=lambda e: (0 if e.get("probably_done") else 1, e["born"]))
    return {
        "echoes": echoes[:limit],
        "count": len(echoes),
        "with_evidence": sum(1 for e in echoes if e.get("probably_done")),
        **({"note": f"showing oldest {limit} of {len(echoes)}"} if len(echoes) > limit else {}),
        "verbs": ("triage with testimony, never bulk writes: reclassify_thread(id, "
                  "kind='obligation') to adopt · resolve_thread(id, because=…) when done/moot "
                  "· reclassify_thread(id, kind='question') for a question that is not work"),
    }


_LINT_CAP = 50  # findings LISTED per check; totals are always reported, no silent caps
_SEVERITY_RANK = {"error": 0, "warn": 1, "info": 2}
# Every check _fn_lint runs, in the exact order it runs them: the could-not-evaluate net
# walks this list against `counts` to name which checks never
# reached land() when one check's own query breaks partway through, rather than either the
# whole call crashing (losing every OTHER check's real findings too) or a broken check
# silently reading as counts[check]==0 (indistinguishable from a genuinely clean pass).
_LINT_CHECK_NAMES = [
    "contradiction", "status-regression", "laundering", "lineage-cycle", "lineage-dangling",
    "dangling-succeeded_from",
    "orphan-heir", "succeeded-from-mismatch", "retired-live", "false-mint", "false-mint-live",
    "merged-with-live-successor", "orphan-link", "stale-obligation", "rot-candidate",
    "rot-candidate-unscoped", "edgeless-closure-growth", "attribution", "phantom-twin",
    "parallel-lives", "duplicate-works-in", "peer-silent", "held-past-deadline",
    "stale-off-head-link", "stale-current-flag", "kindless-open-thread",
    "unresolvable-owner", "zero-recipient-dm", "orphan", "untraceable-output",
    "contested-summary", "unverified-citation", "project-identity", "seat-holders",
]


def _unavailable(reason: str) -> dict[str, Any]:
    """THE RESERVED UNAVAILABLE MARKER:
    a PARTIAL failure, one field of an otherwise-normal row/result genuinely could not be
    computed (an exception, a dependency down), needs a shape a programmatic reader can
    tell apart from real data by STRUCTURE, never by sniffing human-readable text for the
    word "unavailable" (which a real value could legitimately contain). Mirrors the
    `_action`/`_actions` row-control convention this same file already uses: a reserved
    leading-underscore key, checked by KEY not by content. osiris.js's table()/_txt() strip
    this shape wherever it appears (top-level or nested in a cell) and render a distinct
    dimmed marker instead of flattening it as if it were real nested JSON, see osiris.js's
    own `_UNAVAILABLE_KEY`. Distinct from the fleet-wide `{"error": ...}` refusal idiom
    (a deliberate validation refusal, a different concept this helper never touches),
    reserved for genuinely couldn't-evaluate cases, the ones today's `except Exception`
    sites raise."""
    return {"_unavailable": reason}

# THE RATCHET: resolved-with-no-
# closure-edge must never increase. Armable now, not just measurable, because all three
# sanctioned closing paths mint an edge unconditionally: capture.py's resolve_thread/
# record_decision (Phase 1a, commit 23c5991), close_by_commits' strong verdict (commit
# 0a629f6), and _resolve_own_threads no longer writes status at all (same commit). Growth
# past this ceiling can only mean a bypass: raw SQL, a new writer nobody gated, or a
# healed/invalidated closure edge with the property left resolved. Fleet-wide baseline
# measured live 2026-08-01 (read-only query, DSN port 5601): 949. Lower this constant the
# moment a deliberate historical backfill lands and reduces the real count; never raise it
# to chase a violation; a ratchet that moves to match the pile it was built to catch is not
# a ratchet.
EDGELESS_CLOSURE_CEILING = 949


async def _fn_census(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """THE SMALLEST ENTRY POINT: a small, growable set of read-only
    population counts the standing tooling had no verb for; three obligations were stuck
    on a direct-DB-script workaround (a real house-law violation: raw SQL against the
    kernel is a defect report, never a shortcut) purely because nothing on the MCP surface
    could answer them. `kind` selects which count; unrecognized kinds report the valid set
    rather than guessing.

    kind='seat_property_contradictions': SEAT PROPERTIES holding
    contradicting live values are a population first identified as uncounted, the same
    shape as a contradicting `governs` EDGE, but on a plain property, never invalidated,
    only outvoted by a later assertion. Every (seat, property) pair with more than one
    currently-live distinct value, fleet-wide.

    kind='cohort': an adoption instrument's own cohort-aged
    connectivity figures. Delegates to `adoption_meter` rather than
    re-deriving its SQL a second time; this entry point exists so a session with no direct DB
    access can still read it, not to replace the module that computes it.

    NOT a project's tree walk: that obligation needs an actual ingest
    pass (close_by_commits against a live git tree), not a population count, a
    genuinely different shape of work this entry point does not attempt to cover."""
    kind = args.get("kind")
    if kind == "seat_property_contradictions":
        rows = await pool.fetch(
            "SELECT o.canonical, a.name, count(DISTINCT a.value) AS distinct_values, "
            "array_agg(DISTINCT a.value #>> '{}') AS values "
            "FROM current_assertions a "
            "JOIN objects o ON o.id = a.object_id AND o.type = 'Seat' "
            "GROUP BY o.canonical, a.name "
            "HAVING count(DISTINCT a.value) > 1 "
            "ORDER BY o.canonical, a.name")
        active_seats = await pool.fetchval(
            "SELECT count(*) FROM objects WHERE type='Seat' AND status='active'")
        return {
            "kind": kind, "active_seats": active_seats, "contradicting_pairs": len(rows),
            "rows": [{"seat": r["canonical"], "property": r["name"],
                     "distinct_values": r["distinct_values"], "values": r["values"]}
                    for r in rows],
        }
    if kind == "cohort":
        from src.orchestrator.adoption_meter import adoption_meter
        meter = await adoption_meter(pool)
        return {"kind": kind, "cohorts": meter.get("cohorts", {})}
    return {"error": f"unknown census kind {kind!r}: pass one of: "
                     "'seat_property_contradictions', 'cohort'"}


async def orphan_census(pool: asyncpg.Pool) -> dict[str, Any]:
    """THE ORPHAN LAWS, item 1: every ACTIVE
    object with NO LIVE LINK AT ALL, neither incoming nor outgoing, grouped by type,
    Type nodes excluded (a Type is a taxonomy entry, never meant to carry an edge of its
    own), with how many already carry a durable `derivation_abstained_<link_type>`
    record (capture.py's `derive_or_abstain`) counted alongside the raw total. An
    ACKNOWLEDGED disconnection (a mind or a miner tried to link it, found nothing, and
    said so on the record) is a materially different fact from one nobody has ever
    looked at. Shared by graph_lint's own 'orphan' check and preflight's weekly line,
    one derivation, never two drifting copies of the same query.

    A RESOLVED ABSTENTION IS NOT A LIVE ONE: `derive_or_
    abstain`'s later successful mint supersedes a live abstention with a `resolved:
    true` marker via `supersede_assertion`, the same `NOT (value ? 'resolved')`
    predicate `backfill_lineage_repo_links` already checks for the identical stale-
    abstention-retirement case, reused here rather than re-derived a third time.
    Excluded from `abstained` so a since-answered abstention never masquerades as a
    live one.

    DIFFERENT POPULATION FROM `orphan-link` (this same module's own INFO-grade check):
    that one counts LINKS touching a non-active object (consolidation debt under
    resolve-on-read); this counts OBJECTS with no link touching them at all, a
    reachability question, not a status one. A merged/retired object can carry
    orphan-link findings forever and never appear here; an active object with a real
    live edge never appears here even if that edge's OTHER end is long since merged
    away.

    THE Agent BUCKET DEFLATES VISIT-CLASS OUT OF ITS OWN COUNT (read-side
    adoption): a visit-class doorbell ring is exactly the shape most likely to be
    orphaned (a one-shot registration nobody ever linked to anything), so this check's
    own by_type['Agent'] was the worst-case surface for that pattern. visit sub-counts
    alongside count, same shared predicate as fleet()'s agent_classes and greatfold.py's
    fold_census (vitals.py's one authority) - only the Agent bucket gets it, never a
    zero-value key on a type it makes no sense for."""
    from src.orchestrator.vitals import _VISIT_SQL

    rows = await pool.fetch(
        f"SELECT o.id, o.canonical, o.type, "
        " EXISTS (SELECT 1 FROM current_assertions ca WHERE ca.object_id=o.id "
        "   AND ca.name LIKE 'derivation_abstained_%' AND NOT (ca.value ? 'resolved')) "
        "   AS abstained, "
        f" {_VISIT_SQL} AS visit "
        "FROM objects o "
        "WHERE o.status='active' AND o.type <> 'Type' "
        "AND NOT EXISTS (SELECT 1 FROM links l WHERE (l.from_id=o.id OR l.to_id=o.id) "
        "  AND (l.valid_until IS NULL OR l.valid_until > now())) "
        "ORDER BY o.type, o.canonical")
    by_type: dict[str, dict[str, int]] = {}
    for r in rows:
        bucket = by_type.setdefault(r["type"], {"count": 0, "abstained": 0})
        bucket["count"] += 1
        if r["abstained"]:
            bucket["abstained"] += 1
        if r["type"] == "Agent" and r["visit"]:
            bucket["visit"] = bucket.get("visit", 0) + 1
    return {
        "rows": [{"id": r["id"], "canonical": r["canonical"], "type": r["type"],
                 "abstained": bool(r["abstained"])} for r in rows],
        "by_type": by_type,
        "total": len(rows),
        "abstained_total": sum(1 for r in rows if r["abstained"]),
    }


async def project_identity_census(pool: asyncpg.Pool) -> dict[str, Any]:
    """PROJECT IDENTITY DRIFT'S OWN LINT: two populations, the same disease from either end.

    STUB COLLISIONS: an active SoftwareProject with ZERO live INBOUND links (nothing
    `in_repo`/`works_in`/`governs` it, the mint-time resolve-by-name fixes this same
    ruling built elsewhere exist precisely so nothing NEW joins this population) whose
    own name or canonical matches ANOTHER active project's name or canonical. The live
    specimens were both exactly this: an empty
    stub sitting beside the real, already-referenced object under a DIFFERENT canonical
    (repo:xxit/repo:bytebye) that had simply been renamed since the stub minted. This
    census is for what already happened before this ruling's other fixes landed:
    a fold, not a migration entry point, is the intended repair (merge_project onto the live
    survivor), so this only ever flags, never writes.

    NAME NOT SINGULAR: an active SoftwareProject carrying more than one
    simultaneously-current `name` assertion (the same contradiction
    shape as elsewhere, on this one property specifically: `count(DISTINCT value)`, never a raw
    row count, so redundant agreement across sources never falsely counts). The exact
    population `migrate_project_name_singular`'s own dry run reports, surfaced here
    too so a fleet-wide lint pass catches it without a separate invocation."""
    stubs = await pool.fetch(
        "SELECT o.id, o.canonical, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='name' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS name "
        "FROM objects o WHERE o.type='SoftwareProject' AND o.status='active' "
        "AND NOT EXISTS (SELECT 1 FROM links l WHERE l.to_id=o.id "
        "  AND (l.valid_until IS NULL OR l.valid_until > now()))")

    stub_collisions: list[dict[str, Any]] = []
    for s in stubs:
        candidates = {s["canonical"].removeprefix("repo:")}
        if s["name"]:
            candidates.add(s["name"])
        collider = None
        for label in candidates:
            oid = await pool.fetchval(
                "SELECT o.id FROM objects o WHERE o.type='SoftwareProject' "
                "AND o.status='active' AND o.id<>$1 AND ("
                "  lower(o.canonical) = lower($2) OR EXISTS ("
                "    SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
                "    AND a.name='name' AND lower(a.value #>> '{}') = lower($3)))",
                s["id"], f"repo:{label}", label)
            if oid is not None:
                collider = await pool.fetchval(
                    "SELECT canonical FROM objects WHERE id=$1", oid)
                break
        if collider:
            stub_collisions.append({
                "canonical": s["canonical"], "name": s["name"], "collides_with": collider,
            })

    dupes = await pool.fetch(
        "SELECT o.canonical, array_agg(DISTINCT a.value #>> '{}') AS names "
        "FROM objects o JOIN current_assertions a ON a.object_id=o.id AND a.name='name' "
        "WHERE o.type='SoftwareProject' AND o.status='active' "
        "GROUP BY o.canonical HAVING count(DISTINCT a.value #>> '{}') > 1")
    not_singular = [{"canonical": r["canonical"], "names": sorted(r["names"])} for r in dupes]

    # ALIAS HYGIENE (a rename migrates the canonical): an alias is the
    # RETIRED spelling of one object and must never be a second identity. Flagged when a
    # retired canonical is (a) the LIVE canonical of a DIFFERENT active object (two
    # objects answering to one string, the alias would shadow or be shadowed), or (b)
    # the current `name` of a different active object (an alias posing as a second name).
    alias_rows = await pool.fetch(
        "SELECT al.alias, al.object_id, o.canonical AS owner FROM object_aliases al "
        "JOIN objects o ON o.id=al.object_id WHERE al.type='SoftwareProject'")
    alias_conflicts: list[dict[str, Any]] = []
    for r in alias_rows:
        bare = str(r["alias"]).removeprefix("repo:")
        squat = await pool.fetchval(
            "SELECT o.canonical FROM objects o WHERE o.type='SoftwareProject' "
            "AND o.status='active' AND o.id<>$1 AND (o.canonical=$2 OR EXISTS ("
            "  SELECT 1 FROM current_assertions a WHERE a.object_id=o.id AND a.name='name' "
            "  AND a.value #>> '{}' = $3))", r["object_id"], r["alias"], bare)
        if squat:
            alias_conflicts.append({"alias": r["alias"], "owner": r["owner"],
                                    "conflicts_with": squat})

    return {"stub_collisions": stub_collisions, "not_singular": not_singular,
            "alias_conflicts": alias_conflicts}


async def seat_holder_census(pool: asyncpg.Pool) -> dict[str, Any]:
    """`osiris lint --check seat-holders`: every ACTIVE seat's
    CURRENT holder, checked against the two red flags the live specimen actually showed,
    neither auto-healed here, this only ever flags.

    BORROWED: the holder id is actually a DIFFERENT agent's own live job_dir slug
    (`mounts.borrowed_job_dir_owner`, the same fingerprint `_bind_before_spawn`'s
    fallback guard and `rehold_seat`'s own new guard already refuse at write time; this
    census is what catches an edge that reached this shape through some OTHER route,
    written before either guard existed or through one this fix doesn't yet cover).

    UNPROVENANCED: the holder carries no real identity story of its own, never
    minted (`minted_because`), never named (`handle`), never succeeded anything
    (`succeeded_from`). Reported as a WARN, not proof of corruption: a genuine
    pre-Seat-object holder (older than the Seat-object convention) can legitimately
    have none of these and still be exactly who the seat's own `holds` edge says. This
    surfaces it for a human's eyes, the same conservative "flag, verify, never auto-
    fold" discipline every other census in this module already holds itself to.

    CAPTURED: the holder is a dead stranger and the seat's real lineage was seen within a
    week (`seats.seat_capture`, which also carries the exact rehold command). Checked
    first, since a captured seat's holder would otherwise read as merely unprovenanced."""
    from src.orchestrator.mounts import borrowed_job_dir_owner

    rows = await pool.fetch(
        "SELECT s.canonical AS seat, hf.canonical AS holder "
        "FROM links hl "
        "JOIN objects s ON s.id=hl.to_id AND s.type='Seat' AND s.status='active' "
        "JOIN objects hf ON hf.id=hl.from_id AND hf.type='Agent' "
        "WHERE hl.type='holds' AND (hl.valid_until IS NULL OR hl.valid_until > now())")
    from src.orchestrator.seats import seat_capture

    borrowed: list[dict[str, Any]] = []
    unprovenanced: list[dict[str, Any]] = []
    captured: list[dict[str, Any]] = []
    for r in rows:
        cap = await seat_capture(pool, r["seat"])
        if cap is not None:
            captured.append({"seat": r["seat"], **cap})
            continue
        owner = await borrowed_job_dir_owner(pool, r["holder"])
        if owner is not None:
            borrowed.append({"seat": r["seat"], "holder": r["holder"], "borrowed_from": owner})
            continue
        has_provenance = await pool.fetchval(
            "SELECT 1 FROM current_assertions a JOIN objects o ON o.id=a.object_id "
            "WHERE o.canonical=$1 AND a.name IN ('minted_because', 'handle', 'succeeded_from') "
            "LIMIT 1", r["holder"])
        if not has_provenance:
            unprovenanced.append({"seat": r["seat"], "holder": r["holder"]})
    return {"borrowed": borrowed, "unprovenanced": unprovenanced, "captured": captured}


async def traceability_census(pool: asyncpg.Pool) -> dict[str, Any]:
    """THE TRACEABILITY INVARIANT: the acceptance test for THE WORK-LINEAGE build:
    every ACTIVE Artifact or
    Commit (the traceable "output" class) must trace to its RUN, its PLAN/OBJECTIVE, its
    SOURCE, and its EVALUATOR. Four legs, each satisfied by a real live edge OR a live
    (non-resolved) `derivation_abstained_<link_type>`/`unlinked_because` confession.
    Unlike `orphan_census` above (where a confession only ANNOTATES an otherwise-still-
    orphaned row), here a confession genuinely SATISFIES its own leg: acceptance is zero
    rows after confession, meaning a fully-confessed output
    disappears from this census entirely, the same way `_enforce_required_links`
    (capture.py) treats `unlinked_because=` as satisfying its gate outright, not as a
    flagged-but-still-failing state.

    THE FOUR LEGS:
      run      - an incoming `produced` edge from some Agent generation, or a
                 confession on THIS object under `derivation_abstained_produced`.
      plan     - the PRODUCING RUN's own outgoing `authorized_by` edge to a Decision or
                 Thread, or a confession on THAT RUN (not this object) under
                 `derivation_abstained_authorized_by`. With no producing run at all
                 (the `run` leg itself missing), `plan` is unconditionally missing too,
                 there is no run whose plan could ever be checked or confessed.
      source   - an outgoing `derived_from` edge from this object, or a confession under
                 `derivation_abstained_derived_from`.
      evaluator - an outgoing `evaluated_by` edge from this object, or a confession under
                 `derivation_abstained_evaluated_by`.

    A RESOLVED CONFESSION DOES NOT SATISFY A LEG (same predicate established
    for `orphan_census`): `derive_or_abstain`'s later successful
    mint supersedes a live abstention with a `resolved: true` marker meaning "answered
    elsewhere". The leg's own real edge is what must exist now, never the stale marker
    on trust. `NOT (value ? 'resolved')` gates every confession check below, exactly as
    it gates `orphan_census`'s own `abstained` flag.

    A row is included ONLY when at least one leg is genuinely missing (neither a live
    edge nor a live confession); `missing_legs` names which; `confessed_legs` names any
    OTHER leg that IS missing-by-edge but explained by a live confession (informational:
    it does not block the row, since a confessed leg is already satisfied. This exists
    so a reader can see partial acknowledgement, e.g. run+plan+evaluator all confessed
    but source genuinely unexamined, distinct from a row where nothing has ever been
    looked at). Shared by graph_lint's own 'untraceable-output' check and preflight's
    weekly line, one derivation, never two drifting copies of the same four-leg query."""
    outputs = await pool.fetch(
        "SELECT o.id, o.canonical, o.type FROM objects o "
        "WHERE o.status='active' AND o.type IN ('Artifact', 'Commit') "
        "ORDER BY o.type, o.canonical")
    if not outputs:
        return {"rows": [], "by_type": {}, "total": 0}

    ids = [r["id"] for r in outputs]
    run_rows = await pool.fetch(
        "SELECT DISTINCT ON (l.to_id) l.to_id AS artifact_id, l.from_id AS run_id "
        "FROM links l WHERE l.to_id = ANY($1::uuid[]) AND l.type='produced' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "ORDER BY l.to_id, l.created_at DESC",
        ids)
    run_of: dict[Any, Any] = {r["artifact_id"]: r["run_id"] for r in run_rows}
    run_ids = [rid for rid in run_of.values() if rid is not None]

    async def _confessed(object_ids: list[Any], link_type: str) -> set[Any]:
        if not object_ids:
            return set()
        rows = await pool.fetch(
            "SELECT DISTINCT ca.object_id FROM current_assertions ca "
            "WHERE ca.object_id = ANY($1::uuid[]) "
            "AND ca.name = $2 AND NOT (ca.value ? 'resolved')",
            object_ids, f"derivation_abstained_{link_type}")
        return {r["object_id"] for r in rows}

    async def _edged_from(object_ids: list[Any], link_type: str) -> set[Any]:
        if not object_ids:
            return set()
        rows = await pool.fetch(
            "SELECT DISTINCT l.from_id FROM links l "
            "WHERE l.from_id = ANY($1::uuid[]) AND l.type=$2 "
            "AND (l.valid_until IS NULL OR l.valid_until > now())",
            object_ids, link_type)
        return {r["from_id"] for r in rows}

    run_confessed = await _confessed(ids, "produced")
    plan_edged = await _edged_from(run_ids, "authorized_by")
    plan_confessed = await _confessed(run_ids, "authorized_by")
    source_edged = await _edged_from(ids, "derived_from")
    source_confessed = await _confessed(ids, "derived_from")
    evaluator_edged = await _edged_from(ids, "evaluated_by")
    evaluator_confessed = await _confessed(ids, "evaluated_by")

    rows_out: list[dict[str, Any]] = []
    by_type: dict[str, dict[str, int]] = {}
    for r in outputs:
        oid, run_id = r["id"], run_of.get(r["id"])
        missing: list[str] = []
        confessed_legs: list[str] = []

        if run_id is not None:
            pass  # run leg satisfied by a real edge
        elif oid in run_confessed:
            confessed_legs.append("run")
        else:
            missing.append("run")

        if run_id is None:
            missing.append("plan")  # no run at all: nothing to check or confess
        elif run_id in plan_edged:
            pass
        elif run_id in plan_confessed:
            confessed_legs.append("plan")
        else:
            missing.append("plan")

        if oid in source_edged:
            pass
        elif oid in source_confessed:
            confessed_legs.append("source")
        else:
            missing.append("source")

        if oid in evaluator_edged:
            pass
        elif oid in evaluator_confessed:
            confessed_legs.append("evaluator")
        else:
            missing.append("evaluator")

        if missing:
            rows_out.append({"id": oid, "canonical": r["canonical"], "type": r["type"],
                             "missing_legs": missing, "confessed_legs": confessed_legs})
            bucket = by_type.setdefault(r["type"], {"count": 0})
            bucket["count"] += 1

    return {"rows": rows_out, "by_type": by_type, "total": len(rows_out)}


async def contested_summary_audit(pool: asyncpg.Pool) -> dict[str, Any]:
    """FIX (e): the fleet-wide number
    the report itself asked for: "an audit for 'threads whose newest note post-dates
    the summary' would size it fleet-wide in one query." Every ACTIVE Thread where
    `CONTESTED_SQL` (capture.py, the one shared definition fixes (b)/(c)/(d) all import)
    holds. Shared by graph_lint's own 'contested-summary' check and any caller that just
    wants the number, one derivation, never two drifting copies of the same query."""
    from src.orchestrator.capture import CONTESTED_SQL

    rows = await pool.fetch(
        f"SELECT o.id, o.canonical FROM objects o "
        f"WHERE o.status='active' AND o.type='Thread' AND {CONTESTED_SQL} "
        "ORDER BY o.canonical")
    return {"rows": [{"id": r["id"], "canonical": r["canonical"]} for r in rows],
           "total": len(rows)}


async def citation_verification_census(pool: asyncpg.Pool) -> dict[str, Any]:
    """CITATION SHAPE's own acceptance test: every LIVE `cites` edge targeting an
    Agent (a transcript citation,
    `mint_transcript_citation`'s own shape, never a prose-derived `cites` edge,
    which structurally never targets Agent, see `_resolve_cited_object`) re-verified
    against the soul store's own hash chain, one derivation shared by graph_lint's
    'unverified-citation' check and any other reader (following the same
    precedent as elsewhere: never two drifting copies of the same query)."""
    from src.orchestrator.capture import _verify_transcript_line
    from src.orchestrator.dossier import _jsonb

    rows = await pool.fetch(
        "SELECT l.from_id, l.to_id, l.properties, o.canonical AS agent_canonical "
        "FROM links l JOIN objects o ON o.id = l.to_id "
        "WHERE l.type='cites' AND o.type='Agent' AND o.status='active' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())")
    findings: list[dict[str, Any]] = []
    for r in rows:
        props = _jsonb(r["properties"])
        line_idx = props.get("line_idx")
        if line_idx is None:
            continue  # a non-transcript `cites` edge to an Agent: not this population
        session = await pool.fetchval(
            "SELECT a.value #>> '{}' FROM current_assertions a "
            "WHERE a.object_id=$1 AND a.name='session'", r["to_id"])
        if not session:
            findings.append({"from_id": str(r["from_id"]), "agent": r["agent_canonical"],
                             "line_idx": line_idx,
                             "reason": "cited Agent no longer carries a session property"})
            continue
        v = await _verify_transcript_line(pool, "claude-code", str(session), line_idx)
        if not v["verified"] or v["line_hash"] != props.get("line_hash"):
            findings.append({"from_id": str(r["from_id"]), "agent": r["agent_canonical"],
                             "line_idx": line_idx,
                             "reason": v.get("reason")
                             or "stored line_hash no longer matches the store"})
    return {"rows": findings, "total": len(findings)}


async def grounds_law_measure(pool: asyncpg.Pool, *, days: int = 30) -> dict[str, Any]:
    """PROVENANCE PIECE 3(c), THE GROUNDS-LAW MEASURE: MEASURE ONLY, no enforcement anywhere.
    Over the last `days` of
    fact writes, count what a hypothetical grounds law would have refused, by writer and
    by channel, so the operator sets the ceremony threshold from data rather than a guess.

    A write (an `assertions` row) is REFUSED iff NONE of five signals hold:
      observation - `backed_by_observation` is a per-AGENT property (credence.py's own
                    `_looked_map`), resolved off the WRITER's Agent object, not per-write.
      grounds     - a live `grounded_by` link from the written object (the real link type
                    `record_decision`'s own `grounds=` mints, capture.py's
                    `_REQUIRED_LINK_KIND_TABLE`).
      cites       - a live `cites` link from the written object.
      refs        - no distinct `refs` link type exists anywhere in the schema; the closest
                    real thing is a live link from the written object to a `Reference`
                    object, so that stands in for "refs" here.
      read-set    - a `session_reads` row for this writer (`agent_id` = the assertion's
                    `source_id`) at `read_at < assertions.created_at`, any prior read
                    counts, no window, matching `stamp_possible_upstream`'s own convention.

    Population is `assertions` (not `current_assertions`, a same-source supersession
    inside the window would silently drop an earlier write that still happened), scoped by
    `created_at` (wall-clock write time) over the last `days`.

    "BY ENTRY POINT": assertions carry no per-write entry-point column; entry-point/channel
    instrumentation (`READ_DOORS`/`stamp_read`) is wired only for reads, at the MCP dispatch layer.
    The one channel-shaped signal that DOES exist per-write is the writer's own `source_id` prefix
    (`agent:`/`analyst:`/`miner:`/...), following the "provenance BY
    CHANNEL, not by text" principle, so that prefix stands in for "entry point" here.
    `by_writer` is exact; `by_channel` is this substitution, named so a reader can tell
    the two apart."""
    since = f"now() - interval '{int(days)} days'"
    pop = await pool.fetch(
        f"SELECT a.id, a.object_id, a.source_id, a.created_at FROM assertions a "
        f"WHERE a.created_at >= {since}")
    if not pop:
        return {"total": 0, "refused": 0, "by_writer": {}, "by_channel": {}, "days": days}

    writers = {r["source_id"] for r in pop}
    obj_ids = list({r["object_id"] for r in pop})

    looked_rows = await pool.fetch(
        "SELECT o.canonical AS src, ca.value AS looked FROM objects o "
        "JOIN current_assertions ca ON ca.object_id = o.id AND ca.name = 'backed_by_observation' "
        "WHERE o.type = 'Agent' AND o.canonical = ANY($1::text[])", list(writers))
    looked = {r["src"]: bool(r["looked"]) for r in looked_rows}

    grounded_rows = await pool.fetch(
        "SELECT DISTINCT l.from_id FROM links l "
        "WHERE l.type IN ('grounded_by', 'cites') AND l.from_id = ANY($1::uuid[]) "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", obj_ids)
    grounded_or_cited = {r["from_id"] for r in grounded_rows}

    ref_rows = await pool.fetch(
        "SELECT DISTINCT l.from_id FROM links l JOIN objects o ON o.id = l.to_id "
        "WHERE o.type = 'Reference' AND l.from_id = ANY($1::uuid[]) "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", obj_ids)
    refed = {r["from_id"] for r in ref_rows}

    read_rows = await pool.fetch(
        "SELECT DISTINCT sr.agent_id FROM session_reads sr WHERE sr.agent_id = ANY($1::text[])",
        list(writers))
    ever_read_writers = {r["agent_id"] for r in read_rows}
    # per-writer earliest read is enough to decide most rows; correlate exactly for the
    # writers who both wrote and read in-window, avoiding a per-row correlated subquery
    # for everyone else.
    read_before: dict[tuple[str, uuid.UUID], bool] = {}
    if ever_read_writers:
        pair_rows = await pool.fetch(
            "SELECT a.source_id, a.object_id, "
            "EXISTS(SELECT 1 FROM session_reads sr WHERE sr.agent_id = a.source_id "
            "AND sr.read_at < a.created_at) AS has_read "
            f"FROM assertions a WHERE a.created_at >= {since} "
            "AND a.source_id = ANY($1::text[])", list(ever_read_writers))
        read_before = {(r["source_id"], r["object_id"]): r["has_read"] for r in pair_rows}

    by_writer: dict[str, dict[str, int]] = {}
    by_channel: dict[str, dict[str, int]] = {}
    refused_total = 0
    for r in pop:
        writer, oid = r["source_id"], r["object_id"]
        has_signal = (
            looked.get(writer, False)
            or oid in grounded_or_cited
            or oid in refed
            or read_before.get((writer, oid), False)
        )
        refused = not has_signal
        channel = writer.split(":", 1)[0] if ":" in writer else writer
        wb = by_writer.setdefault(writer, {"total": 0, "refused": 0})
        wb["total"] += 1
        cb = by_channel.setdefault(channel, {"total": 0, "refused": 0})
        cb["total"] += 1
        if refused:
            refused_total += 1
            wb["refused"] += 1
            cb["refused"] += 1

    return {"total": len(pop), "refused": refused_total, "by_writer": by_writer,
            "by_channel": by_channel, "days": days}


async def _fn_lint(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """GRAPH LINT: the knowledge layer's immune system. Audits
    the graph ITSELF: report-only, pure SQL + credence, no LLM, and NO WRITES (a
    lint that healed would be a loop pathology; findings are testimony for a mind to judge).
    Many checks, each born from a lived bug: CONTRADICTION (near-tie multi-source winners
    on one NON-lifecycle fact, surfaced, never resolved), STATUS-REGRESSION (error: three
    genuine open-vs-resolved disagreement shapes: an 'open' newer than
    another source's 'resolved'; a never-flipped current 'open' with resolve evidence dated
    after it and no later reopen; an exact-timestamp tie between the two values; normal
    transitions stay silent throughout),
    LAUNDERING (an agent carrying a fact above its origin grade, via credence_props, the
    mandated read path for grade-is-the-message), LINEAGE (succeeded_by cycles / dangling
    heir pointers / heirs without ancestry / retired-yet-live agents / healed false mints),
    ORPHAN-LINK (info-grade: historical edges on non-active objects, expected under
    resolve-on-read, metered as consolidation debt, merge markers excluded),
    STALE-OBLIGATION (open duties older than `stale_days`, duties rot silently),
    ROT-CANDIDATE (info: open threads whose repo's later commits share their vocabulary:
    'probably resolved, confirm?' dealt to a mind's triage verbs, never auto-resolved),
    ROT-CANDIDATE-UNSCOPED (info: how many open threads have no in_repo edge at all and so
    cannot be evaluated by the check above, a declared boundary, not a defect),
    EDGELESS-CLOSURE-GROWTH (error: fleet-wide resolved-with-no-closure-edge past
    EDGELESS_CLOSURE_CEILING, the standing ratchet; every sanctioned closing path mints an
    edge unconditionally now, so growth here can only mean a bypass),
    ATTRIBUTION (writes from agent ids the graph never registered, the impersonation
    class, made a standing tripwire), PHANTOM-TWIN (an anonymous un-spawned agent mounted
    at a Seat's office beside a different holder lineage, a resumed identity wearing a second
    row; the one identity degradation that must never be silent), PULSE-ONLY-LIVENESS
    (info: a non-Claude-harness agent whose liveness reads entirely off a self-reported
    pulse, never a census-verified body;
    named so the population riding the weaker signal stays visible, never a defect),
    PARALLEL-LIVES (a
    generation minted while a different entry point of its own lineage held a live pulse, the
    predecessor was not dead; reads the parallel_pulse_door stamp mint_heir writes at
    the mint), DUPLICATE-WORKS-IN (a currently-LIVE agent carrying more
    than one simultaneously-live works_in edge, orient() itself never resolves project
    through this edge, but the repo= default and the pin self-heal vote both abstain
    instead of resolving one; invalidate_works_in is the repair, this only counts, per
    the standing rule that a reconciler with no trigger is worse than
    none), PEER-SILENT (warn: an active peer_of pair with no direct mail between either
    side's holders in `stale_days`, a mechanical proxy for the fiduciary-disclosure duty;
    testimony that a pair has gone quiet, never proof a
    finding was actually withheld), HELD-PAST-DEADLINE (warn: a hold_action() thread still
    open past its own time-box, the mutual HOLD's auto-escalation half
    built as a lint check rather than a new daemon; testimony a mind takes to the
    operator's desk, never lint's own push), KINDLESS-OPEN-THREAD (warn: an open Thread
    with no `kind` at all, a write-time law refuses this going forward;
    this is the standing audit for anything that slipped past it), UNRESOLVABLE-OWNER
    (warn: an open Thread's `owner` that resolves to neither an active Seat nor
    'operator' via `resolve_owner_seat`, the same function a later migration backfills the
    existing stock with), ZERO-RECIPIENT-DM (warn: a DM (fleet_messages.to_agent IS NOT
    NULL) with no message_recipients row at all,
    nobody was ever registered to read it; a project broadcast is excluded,
    since every agent in the project is its own implicit recipient), ORPHAN (warn: an
    active object (Type nodes excluded) with NO live link at all, neither incoming nor
    outgoing; a DIFFERENT population from
    orphan-link's own edges-on-non-active-objects, this is a reachability question over
    active objects. `orphan_by_type`/`orphan_abstained_total`, alongside the usual
    findings/counts, carry the by-type rollup, an object already carrying a durable
    `derivation_abstained_*` record names an ACKNOWLEDGED disconnection, distinct from
    one nobody has ever examined; `orphan_census` is the shared derivation preflight's
    own weekly line reads too, never a second copy), CONTESTED-SUMMARY (warn: an active
    Thread whose newest note post-dates its own last summary correction, a headline the
    fleet has already disproved on the record but not yet fixed;
    `contested_summary_audit` is the shared
    query this check and `CONTESTED_SQL` (capture.py) both anchor on, never a second
    derivation of "which summary wins, and is it stale"), UNTRACEABLE-OUTPUT (warn: an
    active Artifact or Commit missing at least one of the traceability invariant's four
    legs (run/plan/source/evaluator) after confession; `untraceable_by_type` carries
    the by-type rollup
    alongside the usual findings/counts; a leg satisfied only by a RESOLVED confession
    still counts as missing (the same `NOT (value ? 'resolved')` discipline `orphan`'s
    own abstained flag uses), `traceability_census` is the shared derivation preflight's
    own weekly line reads too, never a second copy).

    `check`/`limit`/`offset`: every check hard-caps its
    LISTED findings at `_LINT_CAP` (50) regardless. A prior audit needed the full 19
    contradiction rows and full 24 false-mint rows and could only get them by hand-writing
    _fn_lint's own SQL again. Pass `check` (one of the `check` values a finding/`counts` key
    carries, e.g. 'false-mint') to list ONLY that check's findings, with `limit`/`offset`
    paginating its FULL row set instead of the 50-cap (default: uncapped, all of it, in one
    page); a named check is ALWAYS fetched to its true total, however large (orphan-link
    used to silently self-truncate its fetch at 5000 rows regardless
    of the real population, so an offset past that point returned an empty page while still
    reporting a positive remainder; fixed. Every check's own full row set is now genuinely
    reachable, matching this paragraph's own promise). Every OTHER check still just reports
    its `counts` total; unfiltered calls are BYTE-IDENTICAL to before this existed
    (`check=None` is a complete no-op).

    `severity`/`counts_by_severity`: `counts` alone mixes
    info-grade metered history (orphan-link) with warn/error-grade damage in one flat list.
    Trusting it at face value overstated this graph's real debt by 54x, live. `severity` maps
    each check name to its grade (info/warn/error); `counts_by_severity` is the one-glance
    rollup, read that before `counts` when the question is how much of this actually
    matters.

    `could_not_evaluate`: every check's
    own query runs inside ONE shared try/except around the whole check sequence. If any
    check's query breaks partway through, every check that already landed keeps its real
    findings, and every check that never reached `land()` (that one plus every check still
    to come, in run order) is named here with the exception as its reason, present ONLY
    when non-empty. A check absent from `could_not_evaluate` and reading `counts[check]==0`
    in `clean` is a genuinely clean pass, no longer structurally indistinguishable from a
    check whose query silently broke."""
    stale_days = max(1, min(int(args.get("stale_days") or 14), 365))
    eps = float(args.get("eps") or 0.05)          # "near-tie" on the confidence axis
    live_secs = int(args.get("live_secs") or 900)  # a mount seen this recently is LIVE
    check_filter = str(args.get("check") or "").strip() or None
    raw_limit = args.get("limit")
    page_limit = max(1, min(int(raw_limit), 5000)) if raw_limit is not None else None
    page_offset = max(0, int(args.get("offset") or 0))
    findings: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    severity_by_check: dict[str, str] = {}
    could_not_evaluate: dict[str, str] = {}
    # defaults for state the checks below fill in as they run: a check-isolating
    # try/except means an EARLIER check's exception must never strand the epilogue
    # (the final return) without these; a check that runs for real overwrites them.
    now = datetime.now(UTC)
    orphan_census_result: dict[str, Any] = {"by_type": {}, "abstained_total": 0}
    traceability_census_result: dict[str, Any] = {"by_type": {}}

    # STEP TIMINGS: the time spent since the previous check landed, i.e. the SQL and Python that
    # produced this check, so a slow lint says where its minutes go. Work shared by several
    # checks (the Agent lineage fetch) lands on the FIRST check that uses it. Always logged (one
    # line, the slowest steps first); returned as `timings_ms` only when asked (`timings=true`,
    # composition level: the MCP tool's contract is size-capped and does not carry the switch).
    want_timings = bool(args.get("timings"))
    timings_ms: dict[str, int] = {}
    lap = [time.monotonic()]
    started = lap[0]

    def land(check: str, severity: str, rows: list[dict[str, Any]]) -> None:
        mark = time.monotonic()
        timings_ms[check] = round((mark - lap[0]) * 1000)
        lap[0] = mark
        counts[check] = len(rows)
        severity_by_check[check] = severity
        if check_filter is not None:
            if check != check_filter:
                return  # per-check filter: every OTHER check's rows are never listed
            page = rows[page_offset:]
            listed = page if page_limit is None else page[:page_limit]
        else:
            listed = rows[:_LINT_CAP]
        for r in listed:
            findings.append({"check": check, "severity": severity, **r})

    try:
        # CONTRADICTION: same (object, field), different values from different sources, the top
        # two winners within eps of each other: the grade-then-recency resolver is deciding this
        # fact on a coin flip. Surface the tie; resolving it is a mind's job (tension audit).
        # The LIFECYCLE FAMILY is EXCLUDED: `status` because open->resolved from another hand is
        # the state machine working, not a war (the first live lint flagged 23 of these; zero
        # were real), and `resolved_in`/`resolved_because` because two sources both writing them
        # means two hands BOTH closed the thread, a same-status double-resolution is
        # CORROBORATION, two witnesses attesting one fact from their own vantages: keep both
        # witnesses, never pick one to
        # satisfy the lint. The family's one true failure mode, a close being overridden,
        # gets its own check below (status-regression).
        #
        # `is_handoff` JOINS THE LIFECYCLE FAMILY: record_decision/settle stamp is_handoff='true' at
        # confidence 0.9 (mcp_server.py's `settle` handler); `_retire_stale_handoffs`/
        # `_retire_handoff_backlog` retire an OLDER marker within
        # the SAME lineage by asserting is_handoff='false' at the SAME fixed 0.9 confidence, a
        # deliberate supersession, not a second source disagreeing. Measured against the live
        # graph (script-verified via the same ranked-CTE this check runs): of 295
        # is_handoff findings, ALL 295 had the 'false' winner's observed_at strictly later than
        # the 'true' rival's, and ALL 295 were the false-over-true retirement direction, zero
        # cases of the reverse (a stale 'false' overridden by a later 'true'), zero cases of a
        # tie. The resolver was never wrong; this check's confidence-only heuristic just can't
        # tell a designed two-state lifecycle (true at mint, false at retirement, same confidence
        # both times) from a live dispute, exactly the class `status` was already excluded for.
        # No dedicated regression check is added: the reverse direction has never been observed,
        # so there is nothing yet to guard against (build one if it ever is).
        #
        # TWO MORE EXCLUSIONS:
        # (1) NON-ACTIVE SUBJECTS: a merged/historical/archived object's internal coin-flips
        # are history, not live ambiguity: nothing in the read-path (lineage_head resolves
        # merged_into before ever touching a loser's own properties) ever surfaces them, so
        # flagging them is the same "cry wolf" class the orphan-link check already excludes for
        # the same reason. (2) SUCCEEDED_BY VS AN EMPTY DEBOUNCE/HEAL GUESS: seam-debounce and
        # husk-heal both write succeeded_by='' at debounce/heal time as a "no successor seen
        # yet" placeholder, WRITTEN BEFORE the real answer exists; once a real generation
        # self-declares succeeded_from back at the predecessor, the guess is permanently stale
        # but NEVER a live dispute (walked and verified live: lineage_head's walk continues
        # through the winner regardless of whether it later gets healed as false_mint itself,
        # so this is resolver noise from a known automated observer, not a
        # coin-flip a mind needs to referee). THIS EXCLUSION IS NARROW ON PURPOSE:
        # `phantom-fold` ALSO writes succeeded_by='' but is
        # DELIBERATELY LEFT OUT of the IN-list below, because its mechanism is the opposite of
        # seam-debounce/husk-heal's: it RETRACTS an already-declared successor later proven a
        # zero-turn phantom (atomic with false_mint/retired/retired_by), landing AFTER the real
        # declaration by up to fold_existing_zero_turn_phantoms's own 15-minute sweep window,
        # not before it. That retraction is legitimate lifecycle noise in the general case
        # (measured 22/24 self-consistent), but a hand-reversed fold that never restores the
        # pointer is a genuine live defect the lint SHOULD keep surfacing; silently folding
        # phantom-fold into this exclusion would have hidden exactly that specimen
        # (a repaired lineage defect on one agent generation). Do not generalize this comment's
        # reasoning to any other blank-writing source without checking which mechanism it is.
        # rn=1 vs rn=2 ALONE used to miss a rank-3+ rival hiding behind an agreeing top-2 (the
        # auditor's completeness gap: confirmed on
        # repo:bytebye/name: 19 rows sat invisible at rn=3+ purely because rn=1 and rn=2
        # happened to already agree).
        # `per_value` collapses every source's row to ONE best row per DISTINCT VALUE first
        # (same confidence/observed_at tiebreak the ranking already used), so two corroborating
        # sources on the winning value can no longer occupy both of the compared slots and hide
        # a genuinely different value sitting one rank deeper. `ranked` then compares the winner
        # against EVERY other distinct value (r.rn>1), not just the row immediately below it,
        # the RESOLVER's own supersession is untouched by this (it still serves the single
        # current-winning assertion exactly as before); only the AUDITOR's coverage widens.
        con = await pool.fetch(
            "WITH multi AS (SELECT object_id, name FROM current_assertions "
            "  WHERE name NOT IN ('status', 'resolved_in', 'resolved_because', 'is_handoff') "
            "  GROUP BY object_id, name HAVING count(DISTINCT source_id) > 1), "
            "per_value AS (SELECT DISTINCT ON (ca.object_id, ca.name, ca.value #>> '{}') "
            "  ca.object_id, ca.name, ca.value #>> '{}' AS v, ca.source_id, ca.confidence, "
            "  ca.observed_at, ca.id "
            "  FROM current_assertions ca JOIN multi USING (object_id, name) "
            "  ORDER BY ca.object_id, ca.name, ca.value #>> '{}', "
            "    ca.confidence DESC, ca.observed_at DESC, ca.id DESC), "
            "ranked AS (SELECT *, row_number() OVER (PARTITION BY object_id, name "
            "    ORDER BY confidence DESC, observed_at DESC, id DESC) AS rn "
            "  FROM per_value) "
            "SELECT o.canonical, w.name AS field, w.v AS winner, w.source_id AS winner_source, "
            "  w.confidence AS winner_conf, r.v AS rival, r.source_id AS rival_source, "
            "  r.confidence AS rival_conf "
            "FROM ranked w JOIN ranked r ON r.object_id=w.object_id AND r.name=w.name "
            "  AND w.rn=1 AND r.rn>1 "
            "JOIN objects o ON o.id=w.object_id "
            "WHERE w.v IS DISTINCT FROM r.v AND w.source_id <> r.source_id "
            "  AND w.confidence - r.confidence <= $1 "
            "  AND o.status = 'active' "
            "  AND NOT (w.name = 'succeeded_by' AND r.v = '' "
            "    AND r.source_id IN ('seam-debounce', 'husk-heal')) "
            "ORDER BY o.canonical, w.name", eps)
        land("contradiction", "warn", [
            {"subject": r["canonical"], "field": r["field"],
             "detail": f"'{_cell(r['winner'])}' ({r['winner_source']}, "
                       f"{round(float(r['winner_conf']), 3)}) wins over "
                       f"'{_cell(r['rival'])}' ({r['rival_source']}, "
                       f"{round(float(r['rival_conf']), 3)}) by ≤{eps}: a coin-flip winner"}
            for r in con])

        # STATUS-REGRESSION: the lifecycle property's real failure modes: a normal
        # open->resolved transition is STILL
        # never flagged, only a genuine open-vs-resolved disagreement is. Three distinct
        # shapes, unioned into one check:
        #   (1) THE ORIGINAL: an 'open' NEWER than a different source's 'resolved' at
        #       comparable confidence: a deliberate close overridden by recency (the
        #       miner-re-opens-what-a-session-resolved class).
        #   (2) THE NEVER-FLIPPED (713 specimens found on a fleet-wide check): a
        #       current status='open'
        #       assertion whose thread ALSO carries resolved_because/resolved_in evidence dated
        #       AFTER it: a close happened and the flag never flipped (the supersession-leak
        #       shape assert_singular_property now prevents going forward, but historical rows
        #       still carry it, and any write path assert_singular_property doesn't cover could
        #       still produce a fresh one). Silent when a LATER status assertion (any source) or
        #       a LATER annotate note exists past the resolve: either is a legitimate, on-the-
        #       record reopen, not a leak.
        #   (3) THE EXACT TIE: two different sources asserting 'open' and 'resolved' at the
        #       identical observed_at: the winner-picker's own confidence/recency tiebreak has
        #       nothing left to break the tie on, so this is reported rather than silently
        #       coin-flipped.
        reg = await pool.fetch(
            "WITH s AS (SELECT ca.object_id, ca.value #>> '{}' AS v, ca.source_id, "
            "  ca.confidence, ca.observed_at "
            "  FROM current_assertions ca JOIN objects o ON o.id=ca.object_id "
            "  WHERE ca.name='status' AND o.type='Thread' AND o.status='active') "
            "SELECT o.canonical, op.source_id AS reopener, op.observed_at AS reopened_at, "
            "  re.source_id AS resolver, "
            "  (SELECT value #>> '{}' FROM current_assertions WHERE object_id=op.object_id "
            "    AND name='summary' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) AS summary "
            "FROM s op JOIN s re ON re.object_id=op.object_id "
            "JOIN objects o ON o.id=op.object_id "
            "WHERE op.v='open' AND re.v='resolved' AND op.observed_at > re.observed_at "
            "  AND op.source_id <> re.source_id AND op.confidence >= re.confidence - $1 "
            "ORDER BY op.observed_at", eps)
        findings_reg = [
            {"subject": r["canonical"],
             "detail": f"re-opened by {r['reopener']} AFTER {r['resolver']} resolved it "
                       f"({str(r['reopened_at'])[:19]}): a deliberate close is being overridden "
                       f"by recency: {_cell(r['summary'])}"}
            for r in reg]
        seen_regression = {r["canonical"] for r in reg}

        # THE WINNER, not merely "an open row exists" (double-resolution's own corroboration
        # shape: an old open superseded in spirit by two later, genuine resolves from
        # different sources, must stay silent; only when 'open' actually WINS the standard
        # confidence-then-recency ranking among ALL current status rows is there a live leak).
        never_flipped = await pool.fetch(
            "WITH winner AS (SELECT DISTINCT ON (ca.object_id) ca.object_id, "
            "  ca.value #>> '{}' AS status, ca.observed_at AS win_at "
            "  FROM current_assertions ca JOIN objects o ON o.id=ca.object_id "
            "  WHERE ca.name='status' AND o.type='Thread' AND o.status='active' "
            "  ORDER BY ca.object_id, ca.confidence DESC, ca.observed_at DESC, ca.id DESC), "
            "resolve_evidence AS (SELECT object_id, max(observed_at) AS resolved_at "
            "  FROM current_assertions WHERE name IN ('resolved_because', 'resolved_in') "
            "  GROUP BY object_id) "
            "SELECT o.canonical, w.win_at AS open_at, re.resolved_at "
            "FROM winner w JOIN resolve_evidence re ON re.object_id = w.object_id "
            "JOIN objects o ON o.id = w.object_id "
            "WHERE w.status = 'open' AND re.resolved_at > w.win_at "
            "  AND NOT EXISTS (SELECT 1 FROM current_assertions later "
            "    WHERE later.object_id = w.object_id AND later.name = 'status' "
            "      AND later.observed_at > re.resolved_at) "
            "  AND NOT EXISTS (SELECT 1 FROM current_assertions note "
            "    WHERE note.object_id = w.object_id AND note.name LIKE 'note:%' "
            "      AND note.observed_at > re.resolved_at)")
        for r in never_flipped:
            if r["canonical"] in seen_regression:
                continue
            seen_regression.add(r["canonical"])
            findings_reg.append({
                "subject": r["canonical"],
                "detail": f"status reads 'open' ({str(r['open_at'])[:19]}) but resolved_because/"
                          f"resolved_in evidence dated {str(r['resolved_at'])[:19]} shows a close "
                          "happened and the flag never flipped, never reopened since"})

        exact_tie = await pool.fetch(
            "SELECT o.canonical, a.observed_at, a.v AS a_val, a.source_id AS a_source, "
            "  b.v AS b_val, b.source_id AS b_source "
            "FROM (SELECT object_id, value #>> '{}' AS v, source_id, observed_at "
            "  FROM current_assertions WHERE name='status') a "
            "JOIN (SELECT object_id, value #>> '{}' AS v, source_id, observed_at "
            "  FROM current_assertions WHERE name='status') b "
            "  ON a.object_id=b.object_id AND a.observed_at=b.observed_at "
            "  AND a.source_id < b.source_id "
            "JOIN objects o ON o.id=a.object_id "
            "WHERE o.type='Thread' AND o.status='active' "
            "  AND ((a.v='open' AND b.v='resolved') OR (a.v='resolved' AND b.v='open'))")
        for r in exact_tie:
            if r["canonical"] in seen_regression:
                continue
            seen_regression.add(r["canonical"])
            findings_reg.append({
                "subject": r["canonical"],
                "detail": f"{r['a_source']} says '{r['a_val']}' and {r['b_source']} says "
                          f"'{r['b_val']}' at the IDENTICAL timestamp "
                          f"({str(r['observed_at'])[:19]}): the winner-picker's own "
                          "confidence/recency tiebreak has nothing left to break the tie on"})
        land("status-regression", "error", findings_reg)

        # LAUNDERING: through credence_props, the module whose own invariant demands every
        # grade-is-the-message read path route through it. Candidates: only co-asserted objects
        # (same fact, >1 source); the lineage discipline is meaningless on a single voice.
        cand_rows = await pool.fetch(
            "SELECT object_id, max(observed_at) AS latest FROM current_assertions "
            "WHERE (object_id, name) IN (SELECT object_id, name FROM current_assertions "
            "  GROUP BY object_id, name HAVING count(DISTINCT source_id) > 1) "
            "GROUP BY object_id ORDER BY latest DESC LIMIT 500")
        laundering: list[dict[str, Any]] = []
        if cand_rows:
            from src.actions.core import Actions
            from src.orchestrator.credence import credence_props

            oids = [r["object_id"] for r in cand_rows]
            names = {r["id"]: r["canonical"] for r in await pool.fetch(
                "SELECT id, canonical FROM objects WHERE id = ANY($1::uuid[])", oids)}
            cred = await credence_props(Actions(pool), oids)
            laundering = [
                {"subject": names.get(uuid.UUID(w.object_id), w.object_id), "field": w.name,
                 "detail": f"{', '.join(w.laundering)} carried this fact above its origin "
                           f"grade (winner: {w.source_id})"}
                for w in cred.winners if w.laundering]
        land("laundering", "warn", laundering)

        # LINEAGE: the succession invariants the identity layer lives by.
        # THE WALK COVERS EVERY GENERATION THE GRAPH EVER REGISTERED, whatever its status:
        # lineage_head deliberately walks THROUGH inactive generations (a historical middle is
        # ancestry, not absence), and a lint that loads active-only diverged from that law:
        # four bases whose -ii heirs had been archived read as 'dangling' for two sessions
        # (every flagged edge pointed at a real, historical object).
        # `canons` (active-only) still scopes the OTHER checks below; only the walk widened.
        ag_rows = await pool.fetch(
            "SELECT id, canonical, status FROM objects WHERE type='Agent'")
        ag_ids = [r["id"] for r in ag_rows]
        canon_of = {r["id"]: r["canonical"] for r in ag_rows}
        known = set(canon_of.values())
        canons = {r["canonical"] for r in ag_rows if r["status"] == "active"}
        props: dict[str, dict[str, str]] = {}
        if ag_ids:
            for r in await pool.fetch(
                    "SELECT object_id, name, value #>> '{}' AS v "
                    "FROM winning_props($1::uuid[]) "
                    "WHERE name IN ('succeeded_by','succeeded_from','retired','false_mint')",
                    ag_ids):
                props.setdefault(canon_of[r["object_id"]], {})[r["name"]] = r["v"] or ""
        succ_by = {c: p["succeeded_by"] for c, p in props.items() if p.get("succeeded_by")}
        cycles: list[dict[str, Any]] = []
        dangling: list[dict[str, Any]] = []
        seen_cycles: set[frozenset[str]] = set()
        seen_dangling: set[str] = set()
        for start in succ_by:
            walk = [start]
            walked = {start}
            while (nxt := succ_by.get(walk[-1])) is not None:
                if nxt not in known:
                    if walk[-1] not in seen_dangling:
                        seen_dangling.add(walk[-1])
                        dangling.append({"subject": walk[-1],
                                         "detail": f"succeeded_by points at {nxt!r}, "
                                                   "which no Agent object of any status "
                                                   "carries: a pointer into the void"})
                    break
                if nxt in walked:
                    members = frozenset(walk[walk.index(nxt):])
                    if members not in seen_cycles:
                        seen_cycles.add(members)
                        cycles.append({"subject": nxt,
                                       "detail": "succession cycle: "
                                                 + " → ".join(walk[walk.index(nxt):] + [nxt])})
                    break
                walk.append(nxt)
                walked.add(nxt)
        land("lineage-cycle", "error", cycles)
        land("lineage-dangling", "error", dangling)

        # DANGLING-SUCCEEDED_FROM:
        # the walk above only follows `succeeded_by` FORWARD (an ancestor's own pointer to
        # ITS successor); `succeeded_from` (an heir's own pointer to ITS ancestor) was never
        # checked in the reverse direction, so a `succeeded_from` value naming a canonical no
        # Agent object of any status carries slipped past every existing lineage check. Same
        # "pointer into the void" failure mode as `lineage-dangling`, same `known` set built
        # above (every registered Agent canonical, any status), just the other direction,
        # and no chain to walk (`succeeded_from` names exactly one ancestor, never a further
        # pointer to follow).
        #
        # SCOPE NOTE (measurement discipline): `succeeded_from` is ALSO a real graph LINK TYPE
        # (compositions.py's neighborhood-expansion query above, `l.type IN (..., 'succeeded_
        # from', ...)`), stored in parallel with this same-named property. A prior attempt to
        # cross-validate the LINK against the PROPERTY got an inconclusive "format mismatch
        # (text vs raw UUID)" rather than a clean agree/disagree count, and this build could
        # not re-measure that population live (no DB reachable from the worktree this was
        # built in) to build it correctly. Deliberately NOT built here: guessing at a link/
        # property cross-validation query without a live measurement to verify it against
        # risks a confidently-wrong population claim. This check covers only the property-
        # side reverse-direction gap, which reuses already-proven logic (`known`, `props`)
        # and needs no new live measurement to trust. The link-side cross-validation remains
        # a distinct, still-open follow-up; flag it fresh rather than build it blind.
        succ_from = {c: p["succeeded_from"] for c, p in props.items() if p.get("succeeded_from")}
        land("dangling-succeeded_from", "error", [
            {"subject": c, "detail": f"succeeded_from points at {anc!r}, which no Agent "
                                     "object of any status carries: a pointer into the void"}
            for c, anc in sorted(succ_from.items()) if anc not in known])

        land("orphan-heir", "warn", [
            {"subject": c, "detail": "a generation suffix with no succeeded_from: an heir "
                                     "with no recorded ancestor"}
            for c in sorted(canons)
            if _generation(c)[1] > 1 and not props.get(c, {}).get("succeeded_from")])

        # SUCCEEDED-FROM-MISMATCH: every check in this family reads succeeded_by FORWARD; none
        # had ever cross-checked an heir's own succeeded_from pointer against that SAME
        # ancestor's own succeeded_by, the exact blindness that hid a live lineage break for
        # twelve days (six existing checks all looking the other way down the same relation).
        # Pure Python comparison over `props`/`succ_by`, already loaded above for the forward
        # walk, no new query.
        #
        # NOT A CLEAN DAMAGE SIGNAL: measured population was 660 active agents carrying
        # succeeded_from, of which 41 disagree; 40 of those are the EXPECTED case (the named
        # ancestor's own succeeded_by was never asserted, or was phantom-folded blank, see
        # the false-mint/'phantom-fold' source name above) rather than naming someone else;
        # 1 is a genuinely different name, an already-cleared parallel-lives fork; current
        # unrepaired live mismatches: zero. That 40-vs-1 split IS code-derivable, an absent/
        # blank ancestor succeeded_by is architecturally different from one naming a THIRD
        # party, so both shapes land under warn (a candidate for a human's glance, same
        # tier as orphan-heir/merged-with-live-successor, never error: this is a structural
        # possibility, not a proven-impossible state), but each finding's own `detail` names
        # which shape it is rather than flattening them into one undifferentiated claim.
        land("succeeded-from-mismatch", "warn", [
            {"subject": c,
             "detail": (
                 f"succeeded_from names {a!r} as ancestor, but {a!r}'s own succeeded_by "
                 + (f"names {succ_by[a]!r} instead: a real disagreement, not an absence"
                    if succ_by.get(a) else
                    ("no Agent object of any status carries that canonical at all"
                     if a not in known else
                     "was never asserted (or was phantom-folded blank)")
                    + ": the expected/benign shape, still worth a "
                      "glance, never an alarm"))}
            for c in sorted(canons)
            if (a := props.get(c, {}).get("succeeded_from"))
            and succ_by.get(a) != c])

        live = {r["agent_id"] for r in await pool.fetch(
            "SELECT DISTINCT agent_id FROM agent_mounts "
            "WHERE last_seen > now() - make_interval(secs => $1)", live_secs)}
        land("retired-live", "error", [
            {"subject": c, "detail": "carries a winning retired=true yet holds a LIVE mount: "
                                     "a closed name is being worn"}
            for c in sorted(canons)
            if props.get(c, {}).get("retired") == "true" and c in live])
        land("false-mint", "info", [
            {"subject": c, "detail": "a healed false mint (compensating events): expected to "
                                     "be retired; listed so the healing stays visible"}
            for c in sorted(canons) if props.get(c, {}).get("false_mint") == "true"])
        # A NAMED, DISTINCT check from "retired-live" above (which fires for any deliberate
        # retirement racing a slow mount-row cleanup, a different and much less alarming
        # shape): a generation SPECIFICALLY false_mint (never a plain deliberate close) with
        # a live mount is the exact zero-turn phantom-fold blindness that the occupancy fix
        # (is_occupied_by_a_live_body) now guards against going forward; this check is the
        # retrospective net for anything that slips through anyway, or that was folded before
        # that fix shipped. `live` (agent_mounts freshness) is a cheaper, coarser signal than
        # registry_census's own harness-confirmed check; a real false positive here is still
        # worth a human's glance, never worth silently trusting agent_mounts alone for a
        # repair decision.
        land("false-mint-live", "error", [
            {"subject": c, "detail": "carries false_mint=true yet holds a LIVE mount: a "
                                     "genuinely live body may be wearing a phantom-folded "
                                     "face; reinstate_generation is the repair door"}
            for c in sorted(canons)
            if props.get(c, {}).get("false_mint") == "true" and c in live])

        # MERGED-WITH-LIVE-SUCCESSOR: a merge says "this label and its target are the same
        # mind"; a real succeeded_by says "this mind's story continues at THAT label instead".
        # A MERGED object still carrying a winning succeeded_by that names a currently ACTIVE
        # object claims both at once, and the two claims can point at different places (one
        # real mis-merge specimen: an object's own succeeded_by named a real, distinct, still-
        # onward-succeeding identity, while the merge had folded it into a label seven real
        # generations later in that SAME chain). A CANDIDATE, not a verdict, same discipline
        # as orphan-heir/retired-live above: a healthy merge whose target ALSO happens to
        # carry an unrelated succeeded_by fires here too (an intermediate chain link pointing
        # at a just-repaired ancestor, harmless); every hit is worth a human's glance via
        # unmerge(), never an auto-repair.
        status_of = {r["canonical"]: r["status"] for r in ag_rows}
        land("merged-with-live-successor", "warn", [
            {"subject": c,
             "detail": f"status=merged yet its own succeeded_by names "
                       f"{props[c]['succeeded_by']!r}, which is currently ACTIVE (the mis-merge "
                       "shape): review before trusting the fold, unmerge() is "
                       "the repair door if the successor's chain is real and independent"}
            for c in sorted(status_of)
            if status_of[c] == "merged" and props.get(c, {}).get("succeeded_by")
            and status_of.get(props[c]["succeeded_by"]) == "active"])

        # PULSE-ONLY-LIVENESS: graph_lint gains a 'pulse-only-liveness' count so the
        # population this guard covers is always readable. A non-Claude harness's
        # `is_occupied_by_a_live_body` (agents.py) can NEVER be confirmed by the Claude-only
        # census (`registry_census`'s `matched` set shells out to `claude agents --json` and
        # verifies a claude binary); every such agent's liveness rides ENTIRELY on its own
        # self-reported pulse instead (`mounts.pulse_mount`, the harness-neutral MCP tool).
        # INFO-grade, not damage: this names the population whose liveness signal is
        # structurally weaker (self-report, never census-verified), so it stays visible
        # rather than indistinguishable from an ordinary Claude session once it reads live.
        # Pure SQL, same 5-minute freshness window `registry_census`'s own `pulse_live` uses
        # (a live process census is not available inside this report-only function).
        land("pulse-only-liveness", "info", [
            {"subject": r["agent_id"],
             "detail": "this agent's own harness is not claude-code: its liveness reads "
                       "ENTIRELY off a self-reported pulse (mounts.pulse_mount), never a "
                       "census-verified body; listed so the population relying on the "
                       "weaker signal stays visible"}
            for r in await pool.fetch(
                "SELECT o.canonical AS agent_id FROM agent_mounts m "
                "JOIN objects o ON o.type='Agent' AND o.canonical=m.agent_id "
                "  AND o.status='active' "
                "WHERE COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
                "  WHERE a.object_id=o.id AND a.name='harness' "
                "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1), '') "
                "  NOT IN ('', 'claude-code') "
                "AND m.last_seen > now() - interval '5 minutes' "
                "ORDER BY o.canonical")])

        # ORPHAN-LINK: FKs make truly dangling links impossible, and the kernel's merge is
        # resolve-on-read BY DESIGN (assertions and links are never rewritten, provenance
        # survives; the loser's same_as pointing at the winner IS the merge marker). So
        # edges on non-active objects are HISTORY, not errors: this check is an INFO-grade
        # consolidation-debt meter (a consolidation-debt queue), with the merge markers
        # themselves excluded, flagging the merge mechanism as damage taught the first
        # live run to cry wolf 159 times.
        _ORPHAN_WHERE = (
            "FROM links l JOIN objects fo ON fo.id=l.from_id JOIN objects t ON t.id=l.to_id "
            "WHERE (l.valid_until IS NULL OR l.valid_until > now()) "
            "  AND (fo.status <> 'active' OR t.status <> 'active') "
            "  AND NOT (l.type = 'same_as' AND fo.merged_into IS NOT DISTINCT FROM l.to_id)")
        orphan_total = await pool.fetchval(f"SELECT count(*) {_ORPHAN_WHERE}")
        # this check's own SQL pre-limits to _LINT_CAP (unlike every other check, which fetches
        # its FULL row set and only caps at land()'s own display layer), a genuine, justified
        # optimization for the DEFAULT unfiltered call, where only _LINT_CAP rows are ever
        # displayed regardless of the real population.
        #
        # THE BUG THIS REPLACED: when the check IS explicitly named, land()'s own offset/limit
        # slicing assumes it received the FULL row set to slice in Python, exactly what every
        # OTHER check already does. This fetch used to hard-cap at min(page_offset + page_
        # limit, 5000) regardless of how large the real population was, so any offset landing
        # past what actually got fetched sliced against a too-short list and silently
        # returned [], while `counts`/`remaining` (built from the independent COUNT(*) below)
        # kept reporting a genuine positive remainder. Blindness rendered as silence, never a
        # refusal, proven live against a 10,637-row population, reproduced in
        # tests/test_lap_lint.py at 5,010 rows. Fetching exactly `orphan_total` rows when the
        # check is named matches the function's own documented contract ("paginating its FULL
        # row set... default: uncapped, all of it"), the same promise every sibling check
        # already keeps unconditionally.
        orphan_fetch = orphan_total if check_filter == "orphan-link" else _LINT_CAP
        orphans = await pool.fetch(
            "SELECT l.type, fo.canonical AS from_c, fo.status AS from_s, "
            f" t.canonical AS to_c, t.status AS to_s {_ORPHAN_WHERE} "
            "ORDER BY l.last_seen DESC LIMIT $1", orphan_fetch)
        land("orphan-link", "info", [
            {"subject": f"{r['from_c']} -{r['type']}-> {r['to_c']}",
             "detail": "historical edge on a non-active object ("
                       + ", ".join(f"{c} is {s}" for c, s in
                                   ((r["from_c"], r["from_s"]), (r["to_c"], r["to_s"]))
                                   if s != "active")
                       + "), expected under resolve-on-read; the count meters consolidation "
                         "debt, not damage"}
            for r in orphans])
        counts["orphan-link"] = int(orphan_total)

        # STALE-OBLIGATION: a duty nobody resolved or resolved-away; age from birth, honestly
        # crude (the graph has no per-thread activity clock yet).
        th = await pool.fetch(
            "SELECT o.id, o.created_at, "
            " (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "   AND name='status' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) AS st, "
            " (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "   AND name='kind' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) AS kind, "
            " (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "   AND name='summary' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) AS summary "
            "FROM objects o WHERE o.type='Thread' AND o.status='active' "
            "  AND o.created_at < now() - make_interval(days => $1)", stale_days)
        now = datetime.now(UTC)
        land("stale-obligation", "warn", [
            {"subject": str(r["id"]), "age_days": (now - r["created_at"]).days,
             "detail": f"open obligation, {(now - r['created_at']).days}d old: "
                       f"{_cell(r['summary'])}"}
            for r in sorted(th, key=lambda r: r["created_at"])
            if r["st"] == "open" and r["kind"] == "obligation"])

        # ROT-CANDIDATE (info): an open thread whose repo's COMMITS, landed AFTER the
        # thread's last movement, share its distinctive vocabulary: the work probably
        # happened and nobody testified. Report-only: the finding surfaces the thread for
        # someone's triage verbs; the status change stays testimony, never lint's.
        from src.ingest.mined import distinctive_terms

        open_th = await pool.fetch(
            "SELECT o.id, p.canonical AS repo, "
            " (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "   AND name='summary' ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1) "
            "   AS summary, "
            " (SELECT max(a.observed_at) FROM assertions a WHERE a.object_id=o.id) AS moved "
            "FROM objects o JOIN links l ON l.from_id=o.id AND l.type='in_repo' "
            "AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
            "WHERE o.type='Thread' AND o.status='active' "
            "AND (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "  AND name='status' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) = 'open' "
            "ORDER BY moved ASC LIMIT 200")
        rot: list[dict[str, Any]] = []
        repos = {r["repo"] for r in open_th if r["summary"]}
        commits: dict[str, list[Any]] = {}
        for repo in repos:
            commits[repo] = await pool.fetch(
                "SELECT o.canonical, o.created_at, "
                " (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
                "   AND name='summary' ORDER BY confidence DESC, observed_at DESC, "
                "id DESC LIMIT 1) "
                "   AS summary "
                "FROM objects o JOIN links l ON l.from_id=o.id AND l.type='in_repo' "
                "AND (l.valid_until IS NULL OR l.valid_until > now()) "
                "JOIN objects p ON p.id=l.to_id AND p.canonical=$1 "
                "WHERE o.type='Commit' AND o.status='active' "
                "ORDER BY o.created_at DESC LIMIT 300", repo)
        for r in open_th:
            if not r["summary"]:
                continue
            want = distinctive_terms(r["summary"])
            if len(want) < 4:
                continue  # a thin summary matches everything; never deal it on weak evidence
            for c in commits.get(r["repo"], ()):
                if r["moved"] and c["created_at"] <= r["moved"]:
                    continue  # only commits NEWER than the thread's last movement testify
                got = distinctive_terms(c["summary"] or "")
                shared = want & got
                if len(shared) >= 3 and len(shared) >= 0.4 * len(want):
                    rot.append({
                        "subject": str(r["id"]),
                        "detail": f"probably resolved, confirm? open thread "
                                  f"'{_cell(r['summary'])}', later commit {c['canonical']} "
                                  f"shares its vocabulary ({', '.join(sorted(shared)[:5])}); "
                                  "if truly done: resolve_thread with the commit as the "
                                  "because; your judgment is the testimony"})
                    break
        land("rot-candidate", "info", rot)

        # ROT-CANDIDATE-UNSCOPED (info): the check above INNER JOINs in_repo, structurally,
        # not by oversight: a thread's "did a later commit do this" verdict needs THAT repo's
        # commits to compare against, and a repo-less thread has no commit corpus to be
        # compared to. There is no signal to compensate with (open_thread_wall's union-by-
        # owner doesn't apply here, owner names a MIND, not a commit history). So the fix is
        # declaring the boundary, not compensating for it: a single fleet-wide count of open
        # threads this check structurally cannot evaluate, the same shape close_by_commits.
        # unreachable_no_repo and dispose.orphans() already use.
        unscoped = await pool.fetchval(
            "SELECT count(*) FROM objects o WHERE o.type='Thread' AND o.status='active' "
            "AND (SELECT value #>> '{}' FROM current_assertions WHERE object_id=o.id "
            "  AND name='status' ORDER BY confidence DESC, observed_at DESC, "
            "id DESC LIMIT 1) = 'open' "
            "AND NOT EXISTS (SELECT 1 FROM links l WHERE l.from_id=o.id AND l.type='in_repo' "
            "  AND (l.valid_until IS NULL OR l.valid_until > now()))")
        land("rot-candidate-unscoped", "info", [
            {"subject": "fleet", "count": int(unscoped),
             "detail": f"{unscoped} open thread(s) have no in_repo edge at all: the "
                       "rot-candidate check above cannot evaluate them (no repo, no commit "
                       "corpus to compare against); not a defect, a structural blind spot "
                       "this check is now honest about"}] if unscoped else [])

        # EDGELESS-CLOSURE-GROWTH (a ratchet): resolved-with-no-closure-edge (resolved_by/
        # answers/closed_by, valid_until open) must never grow past EDGELESS_CLOSURE_CEILING;
        # every sanctioned closing path now mints an edge unconditionally, so growth can only
        # mean a bypass. Fleet-wide by design (unlike most checks here this ignores `subject`/
        # project scope on purpose, a bypass in one repo is exactly as much a defect as one in
        # another, and the ceiling itself was measured fleet-wide). One finding, never a per-
        # thread list, that's enumerate_threads' job, not lint's; this check answers "did the
        # leak reopen," nothing more granular.
        edgeless = await pool.fetchval(
            "SELECT count(*) FROM objects o WHERE o.type='Thread' AND o.status='active' "
            "AND o.merged_into IS NULL AND COALESCE((SELECT a.value #>> '{}' FROM "
            "current_assertions a WHERE a.object_id=o.id AND a.name='status' "
            "ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1), 'open') = 'resolved' "
            "AND NOT EXISTS (SELECT 1 FROM links l WHERE l.from_id=o.id "
            "  AND l.type IN ('resolved_by', 'closed_by') AND l.valid_until IS NULL) "
            "AND NOT EXISTS (SELECT 1 FROM links l WHERE l.to_id=o.id "
            "  AND l.type='answers' AND l.valid_until IS NULL)")
        land("edgeless-closure-growth", "error", [
            {"subject": "fleet", "count": int(edgeless), "ceiling": EDGELESS_CLOSURE_CEILING,
             "detail": f"resolved-with-no-closure-edge grew to {edgeless}, past the ceiling of "
                       f"{EDGELESS_CLOSURE_CEILING}: every sanctioned closing path mints an "
                       "edge unconditionally now, so this can only mean a bypass: raw SQL, an "
                       "unguarded new writer, or a closure edge healed while status stayed "
                       "resolved"}
        ] if edgeless > EDGELESS_CLOSURE_CEILING else [])

        # ATTRIBUTION: writes stamped from an agent id that was never registered as an Agent,
        # the impersonation class, as a standing tripwire, not a one-off hunt.
        # THE MATCH SEES THROUGH AN ANNOTATION: a writer may suffix its id with a parenthetical
        # provenance note, 'agent:<id> (relaying a ruling...)', and a batch of relay writes
        # once read as an unregistered impersonator for two sessions because an exact string
        # match couldn't see past that suffix. The id is judged; the note rides along.
        ghosts = await pool.fetch(
            "SELECT w.source_id, count(*) AS writes, max(w.at) AS last FROM ("
            "  SELECT source_id, observed_at AS at FROM assertions "
            "   WHERE source_id LIKE 'agent:%' "
            "  UNION ALL SELECT source_id, first_seen FROM links "
            "   WHERE source_id LIKE 'agent:%') w "
            "WHERE NOT EXISTS (SELECT 1 FROM objects o "
            "  WHERE o.type='Agent' AND o.canonical = split_part(w.source_id, ' (', 1)) "
            "GROUP BY w.source_id ORDER BY count(*) DESC")
        land("attribution", "error", [
            {"subject": r["source_id"], "writes": int(r["writes"]),
             "detail": f"{r['writes']} write(s) from an agent id the graph never registered "
                       f"(last {r['last'].isoformat()[:19]}): who wore this face?"}
            for r in ghosts])

        # PHANTOM-TWIN: an ANONYMOUS, un-spawned, un-seated agent mounted at a cwd that is
        # some Seat's anchor (an office, single-occupant by design) while the seat's holder
        # is a different lineage. The bridged-resume path mints exactly this shape when its
        # receipts are missing: the same identity wearing a second registry row. Adoption
        # cures the cases with evidence; this tripwire makes the evidence-less remainder
        # LOUD, the one degradation that touches identity must never be silent. Flag, never
        # guess (blind adoption-by-location was a past bug class; seating is deliberate or
        # it is nothing).
        twins = await pool.fetch(
            "SELECT m.agent_id AS suspect, m.cwd AS office, s.canonical AS seat, "
            "  h.canonical AS holder, m.last_seen "
            "FROM agent_mounts m "
            "JOIN current_assertions a ON a.name='anchor_cwd' AND a.value #>> '{}' = m.cwd "
            "JOIN objects s ON s.id=a.object_id AND s.type='Seat' "
            "JOIN links l ON l.to_id=s.id AND l.type='holds' "
            "  AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "JOIN objects h ON h.id=l.from_id AND h.type='Agent' "
            "WHERE m.seat_id IS NULL "
            "AND substring(m.agent_id from '^agent:[0-9a-f]{8}') "
            "  <> substring(h.canonical from '^agent:[0-9a-f]{8}') "
            "AND NOT EXISTS (SELECT 1 FROM current_assertions ha "
            "  JOIN objects ao ON ao.id=ha.object_id "
            "  WHERE ha.name='handle' AND ao.canonical = m.agent_id) "
            "AND NOT EXISTS (SELECT 1 FROM links sp "
            "  JOIN objects so ON so.id=sp.from_id "
            "  WHERE sp.type='spawned_by' AND so.canonical = m.agent_id)")
        land("phantom-twin", "warn", [
            {"subject": r["suspect"], "office": r["office"], "seat": r["seat"],
             "detail": f"anonymous agent {r['suspect']} mounted at {r['holder']}'s office "
                       f"({r['seat']}, last seen "
                       f"{r['last_seen'].isoformat()[:19] if r['last_seen'] else 'never'}): "
                       "likely the same soul wearing a second row (a bridged resume without "
                       "its records). Verify and heal by hand; never auto-merge"}
            for r in twins])

        # PARALLEL-LIVES: a generation whose MINT captured a live pulse on a DIFFERENT
        # instance of its own lineage: the predecessor was not dead when the heir was
        # crowned (one specimen: two later generations were each minted while an earlier
        # generation still worked; each would have tripped this within a minute). The
        # evidence is the `parallel_pulse_door` stamp mint_heir writes AT the mint, mount
        # rows are hot state and the pulse is gone by lint time, so the stamp is the only
        # witness. Testimony for review; the seam may still have been real (verify), never
        # auto-fold.
        par = await pool.fetch(
            "SELECT o.canonical AS heir, "
            "  max(p.value #>> '{}') FILTER (WHERE p.name='parallel_pulse_door') AS door, "
            "  max(p.value #>> '{}') FILTER (WHERE p.name='predecessor_last_seen') AS pulse_at, "
            "  max(p.value #>> '{}') FILTER (WHERE p.name='minted_because') AS because "
            "FROM objects o JOIN current_assertions p ON p.object_id=o.id "
            "WHERE o.type='Agent' AND o.status='active' "
            "AND p.name IN ('parallel_pulse_door','predecessor_last_seen','minted_because') "
            "GROUP BY o.canonical "
            "HAVING max(p.value #>> '{}') FILTER (WHERE p.name='parallel_pulse_door') "
            "  IS NOT NULL")
        land("parallel-lives", "warn", [
            {"subject": r["heir"],
             "detail": f"{r['heir']} was minted ({r['because'] or 'unknown seam'}) while "
                       f"door {r['door']} of its own lineage held a live pulse (predecessor "
                       f"last seen {r['pulse_at'] or '?'}), a parallel life: the "
                       "predecessor was not dead. Verify the seam; fold by hand if false"}
            for r in par])

        # DUPLICATE-WORKS-IN: a LIVE agent carrying more than one simultaneously-live
        # works_in edge. THIS DOES NOT MEAN orient() can resolve the wrong project: measured
        # directly, a seated agent's project comes from seat -> derive_house (governs/
        # charter), an unseated one from cwd pin/basename; NEITHER reads works_in at all. The
        # two live readers that DO consult a single agent's own works_in for an answer
        # (lineage_works_in's repo= default, offices.py's pin self-heal vote) already abstain
        # to None the instant they see 2+ distinct projects, by construction, a duplicate can
        # never feed either one a wrong single answer. The real, measured cost is narrower:
        # an honest repo= abstention where a default could otherwise have resolved, and an
        # inflated agent_count in ledger-style reports. (Historical scope note unchanged:
        # measured live, 41 agents fleet-wide carried the shape, but only currently-LIVE
        # agents are flagged here, a dead
        # generation's leftover duplicate feeds neither consumer above for anyone; that larger
        # historical count is a separate, still-open concern, not this check's.) Scoped to
        # `live_secs`, the SAME liveness window phantom-twin already uses, not a second
        # definition of "live". Testimony only: this counts, it never judges which edge is
        # the stale one; invalidate_works_in is the repair, a human names the target.
        dup = await pool.fetch(
            "WITH live_agents AS (SELECT DISTINCT agent_id FROM agent_mounts "
            "  WHERE last_seen > now() - make_interval(secs => $1)) "
            "SELECT o.canonical AS agent, "
            "  array_agg(DISTINCT p.canonical ORDER BY p.canonical) AS projects, "
            "  count(DISTINCT l.to_id) AS n "
            "FROM links l "
            "JOIN objects o ON o.id=l.from_id AND o.type='Agent' AND o.status='active' "
            "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
            "JOIN live_agents la ON la.agent_id=o.canonical "
            "WHERE l.type='works_in' AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "GROUP BY o.canonical HAVING count(DISTINCT l.to_id) > 1 "
            "ORDER BY o.canonical", live_secs)
        land("duplicate-works-in", "warn", [
            {"subject": r["agent"],
             "detail": f"{r['agent']} is live right now and carries {r['n']} simultaneously-"
                       f"live works_in edges ({', '.join(r['projects'])}); orient() itself "
                       "does not resolve project through this edge (seat->derive_house or "
                       "cwd pin/basename instead), but lineage_works_in's repo= default and "
                       "offices.py's pin self-heal vote both abstain here instead of resolving "
                       "one. Name the stale one and invalidate_works_in it; this check only "
                       "counts, it never guesses which"}
            for r in dup])

        # PEER-SILENT: the fiduciary-disclosure duty ("surface in-scope findings and risks to
        # your peer proactively, silence is a violation") is prose only; nothing in this
        # function measured it. A true "was every in-scope finding disclosed" check needs a
        # disclosure marker that does not exist yet; this is the honest, mechanical proxy
        # available from EXISTING conventions alone (reuse, not new machinery): has this pair
        # exchanged ANY direct mail at all, recently? An active peer_of pair where no DM has
        # passed between either side's holders in `stale_days` (or ever) is flagged, not
        # proof a finding was withheld, but the coarse tripwire that "silence is a violation"
        # calls for. Matches EVERY agent that has EVER held either seat (the same `holds`
        # edge `held_seat`/`resolve_seat` read elsewhere), not just the current generation,
        # so a mid-reign swap on either side never produces a false silence. Counts a DM
        # addressed directly agent-to-agent OR to either seat's own address
        # (`to_agent='seat:...'`); deliberately does NOT count project broadcasts, a peer
        # bond is a private duty, and crediting a broadcast neither peer need have read would
        # hide real silence.
        peer_silence = await pool.fetch(
            "WITH active_peers AS ("
            "  SELECT oa.canonical AS seat_a, ob.canonical AS seat_b, oa.id AS seat_a_id, "
            "    ob.id AS seat_b_id, l.properties->>'because' AS because, "
            "    l.first_seen AS peered_since "
            "  FROM links l JOIN objects oa ON oa.id=l.from_id JOIN objects ob ON ob.id=l.to_id "
            "  WHERE l.type='peer_of' AND (l.valid_until IS NULL OR l.valid_until > now())), "
            "holders_a AS (SELECT ap.seat_a AS seat, f.canonical AS agent FROM active_peers ap "
            "  JOIN links hl ON hl.to_id=ap.seat_a_id AND hl.type='holds' "
            "  JOIN objects f ON f.id=hl.from_id), "
            "holders_b AS (SELECT ap.seat_b AS seat, f.canonical AS agent FROM active_peers ap "
            "  JOIN links hl ON hl.to_id=ap.seat_b_id AND hl.type='holds' "
            "  JOIN objects f ON f.id=hl.from_id) "
            "SELECT ap.seat_a, ap.seat_b, ap.because, ap.peered_since, "
            "  MAX(m.created_at) AS last_contact "
            "FROM active_peers ap "
            "LEFT JOIN holders_a ha ON ha.seat=ap.seat_a "
            "LEFT JOIN holders_b hb ON hb.seat=ap.seat_b "
            "LEFT JOIN fleet_messages m "
            "  ON (m.from_agent=ha.agent AND (m.to_agent=hb.agent OR m.to_agent=ap.seat_b)) "
            "  OR (m.from_agent=hb.agent AND (m.to_agent=ha.agent OR m.to_agent=ap.seat_a)) "
            "GROUP BY ap.seat_a, ap.seat_b, ap.because, ap.peered_since "
            "HAVING MAX(m.created_at) IS NULL "
            "  OR MAX(m.created_at) < now() - make_interval(days => $1) "
            "ORDER BY ap.peered_since", stale_days)
        land("peer-silent", "warn", [
            {"subject": f"{r['seat_a']} <-> {r['seat_b']}",
             "detail": f"peered since {r['peered_since'].isoformat()} ({r['because']!r}): "
                       + (f"last direct mail between them was {r['last_contact'].isoformat()}"
                          if r["last_contact"] is not None
                          else "no direct mail between them has ever been seen")
                       + f", past the {stale_days}-day disclosure window. A proxy for the "
                         "fiduciary-disclosure duty, not proof either peer "
                         "withheld a finding: testimony for an agent to judge, same as every "
                         "other check here"}
            for r in peer_silence])

        # HELD-PAST-DEADLINE: the mutual HOLD's auto-escalation-to-the-operator half, built
        # as a LINT check rather than a new daemon, matching a size precedent: match the
        # instrument to the base rate, a periodic read over durable state is exactly
        # graph_lint's own shape, and this reuses the SAME function extended, no new
        # machinery. A hold_action() thread (severity='hold') still open past its own
        # hold_deadline is flagged, this is testimony ONLY, same as every other check: the
        # actual push-to-the-operator act stays a human's (or a later caller's) own move,
        # never lint's.
        held_past_deadline = await pool.fetch(
            "SELECT o.id, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='hold_holder' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
            "   LIMIT 1) AS holder, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='hold_held' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
            "   LIMIT 1) AS held, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='hold_act' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
            "   LIMIT 1) AS act, "
            " (SELECT (a.value #>> '{}')::timestamptz FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='hold_deadline' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS deadline "
            "FROM objects o "
            "WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
            "  AND (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "    AND a.name='severity' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "    = 'hold' "
            "  AND (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "    AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "    = 'open' "
            "  AND (SELECT (a.value #>> '{}')::timestamptz FROM current_assertions a "
            "    WHERE a.object_id=o.id AND a.name='hold_deadline' "
            "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) < now() "
            "ORDER BY (SELECT (a.value #>> '{}')::timestamptz FROM current_assertions a "
            "  WHERE a.object_id=o.id AND a.name='hold_deadline' "
            "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) ASC")
        land("held-past-deadline", "warn", [
            {"subject": f"{r['holder']} holding {r['held']}'s act ({r['act']})",
             "detail": f"time-boxed hold expired {r['deadline'].isoformat()} with no "
                       "resolve_thread call yet: the spec's auto-escalation-to-the-operator "
                       "half, unbuilt as a push, surfaces here instead: this is where an agent "
                       "(or a future caller reading this check) takes it to the operator's "
                       "desk, not lint's own act"}
            for r in held_past_deadline])

        # STALE-OFF-HEAD-LINK (recurrence detection): the write-side fix (mint_heir/
        # fold_agent invalidating a predecessor's works_in/governs onto its heir) closed the
        # LEAK; backfill_agent_project_links repairs the historical debt it left behind (906
        # measured at the time, down to 2 by the time this check was written), but nothing
        # watched for the CLASS recurring (a future mint path this fix never reached, or a
        # regression in it). Same enumeration backfill_agent_project_links itself uses, an
        # Agent that is NOT its lineage's living_head yet still carries a live works_in/
        # governs edge, read-only here; the repair stays that verb's own job, this only
        # counts.
        from src.orchestrator.folds import living_heads

        off_head_rows = await pool.fetch(
            "SELECT DISTINCT f.canonical AS agent, f.status AS status, p.canonical AS project "
            "FROM links l "
            "JOIN objects f ON f.id=l.from_id AND f.type='Agent' "
            "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' "
            "WHERE l.type IN ('works_in','governs') "
            "AND (l.valid_until IS NULL OR l.valid_until > now())")
        off_head_bases = {_generation(str(r["agent"]))[0] for r in off_head_rows}
        # ONE bulk resolution (identical to living_head per base, which cost ~160 s live: five
        # queries per generation walked, per base)
        off_head_of: dict[str, str] = await living_heads(pool, sorted(off_head_bases))
        stale_links = [r for r in off_head_rows
                       if str(r["agent"]) != off_head_of[_generation(str(r["agent"]))[0]]]
        land("stale-off-head-link", "warn", [
            {"subject": r["agent"],
             "detail": f"{r['agent']} ({r['status']}) still carries a live works_in/governs "
                       f"edge to {r['project']} though "
                       f"{off_head_of[_generation(str(r['agent']))[0]]} is this lineage's "
                       "living head now: backfill_agent_project_links is the repair; this "
                       "only counts (a recurrence tripwire)"}
            for r in stale_links])

        # STALE-CURRENT-FLAG (recurrence detection): the SAME anomaly `stale_current_flags`'s
        # own read route surfaces (an assertion still carrying `is_current=true` though a real
        # `supersedes` FK already points at it from another row), folded into the standing
        # lint wall so a future session finds this without knowing to call that route by name.
        # NOT a live write-path bug (verified: both of assert_property's supersession paths,
        # actions/core.py:265-269 same-source and :346-349 cross-source, flip
        # `is_current=false` on the superseded row in the SAME transaction as the write,
        # unconditionally); the live population (123,914 at last count) is migration-0047
        # backfill debt (pre-existing rows the migration's own backfill never reached), not
        # ongoing accrual. Still `warn`, not `info`: one specimen proved this actively BLOCKS
        # retire_assertion/reconcile_seat_identity on an affected object, a live consequence
        # orphan-link's own historical debt never has. repair_stale_current_flags is the
        # batched backfill; this only counts. Same pre-limited-fetch shape as orphan-link:
        # the population is five figures, so the DEFAULT unfiltered call fetches only
        # `_LINT_CAP` rows (matching what land() would ever display anyway); a call naming
        # check='stale-current-flag' fetches its true, full total instead, land()'s own
        # counts[check]=len(rows) must see the FULL row set to report honestly, never the
        # pre-limited sample.
        stale_flag_total = await pool.fetchval(
            "SELECT count(*) FROM assertions a JOIN assertions s ON s.supersedes = a.id "
            "WHERE a.is_current")
        stale_flag_fetch = stale_flag_total if check_filter == "stale-current-flag" else _LINT_CAP
        stale_flags = await pool.fetch(
            "SELECT a.id AS stale_id, a.object_id, a.name "
            "FROM assertions a JOIN assertions s ON s.supersedes = a.id "
            "WHERE a.is_current ORDER BY a.observed_at ASC LIMIT $1", stale_flag_fetch)
        land("stale-current-flag", "warn", [
            {"subject": str(r["object_id"]),
             "detail": f"assertion {r['stale_id']} ({r['name']}) on {r['object_id']} still "
                       "reads is_current=true though a real supersedes FK already points at "
                       "it: repair_stale_current_flags is the batched repair; this only "
                       "counts (a recurrence tripwire)"}
            for r in stale_flags])
        counts["stale-current-flag"] = int(stale_flag_total or 0)

        # KINDLESS-OPEN-THREAD (write-time classification laws): an open Thread with no
        # `kind` at all. The write-time refusal (open_thread's own MCP tool) stops this
        # going forward; this is the standing audit that catches anything that slipped past
        # it (an internal caller, a pre-law row migration 0060 hasn't reached yet). Never a
        # REPAIR: reclassify_thread is the human's own act.
        kindless = await pool.fetch(
            "SELECT o.canonical, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "   AS summary "
            "FROM objects o "
            "WHERE o.type='Thread' AND o.status='active' "
            "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='status' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
            "  AND NOT EXISTS (SELECT 1 FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='kind')")
        land("kindless-open-thread", "warn", [
            {"subject": r["canonical"],
             "detail": f"open with no kind at all: {(r['summary'] or '')[:120]!r}; "
                       "reclassify_thread(kind=...) is the fix, never a silent default"}
            for r in kindless])

        # UNRESOLVABLE-OWNER (same classification law's other half): an open Thread's
        # `owner` that resolves to neither an active Seat nor the literal 'operator', a
        # bare handle nobody holds, a dead agent id, a project name with no chartered
        # coordinator. `resolve_owner_seat` is the SAME function migration 0060 uses to
        # backfill the existing stock, so a row this check clears is a row the migration
        # would also have accepted.
        from src.orchestrator.owner_normalization import resolve_owner_seat

        owned = await pool.fetch(
            "SELECT o.canonical, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "   AS owner "
            "FROM objects o "
            "WHERE o.type='Thread' AND o.status='active' "
            "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='status' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
            "  AND EXISTS (SELECT 1 FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='owner')")
        bad_owner: list[dict[str, Any]] = []
        for r in owned:
            owner_val = r["owner"]
            if not owner_val:
                continue
            if await resolve_owner_seat(pool, owner_val) is None:
                bad_owner.append({
                    "subject": r["canonical"],
                    "detail": f"owner {owner_val!r} resolves to no active seat or "
                             "'operator': a bare handle nobody holds, a dead agent id, "
                             "or a project with no chartered coordinator seat",
                })
        land("unresolvable-owner", "warn", bad_owner)

        # ZERO-RECIPIENT-DM (fleet-hygiene follow-up: "add a read-only graph_lint audit for
        # 'DMs with zero recipient rows'"): a DM (fleet_messages.to_agent IS NOT NULL) with
        # NO message_recipients row at all, nobody was ever registered to read it, the exact
        # silent-loss shape a prior fix addressed ONE cause of (a seat's own
        # agent:seat-<hex> placeholder resolving to a dead lineage instead of the seat). A
        # project BROADCAST (to_agent IS NULL) is excluded: every agent in the project is
        # its own implicit recipient, so a broadcast legitimately mints no
        # message_recipients row until someone actually reads it; only a DM's own to_agent
        # promises a specific reader. Read-only census, never a repair, resending is a
        # human's own act, same doctrine every other check in this function holds to.
        # `zero_recipient_dm_rows` (mailbox.py) is the ONE place this query lives; the
        # mechanical backlog closer (scripts/close_zero_recipient_dm_backlog.py) acts on
        # the identical rows this check itself reports, never a second query that could
        # drift.
        from src.orchestrator.mailbox import zero_recipient_dm_rows

        zero_recip = await zero_recipient_dm_rows(pool)
        land("zero-recipient-dm", "warn", [
            {"subject": r["to_agent"],
             "detail": f"DM #{r['id']} from {r['from_agent']} to {r['to_agent']} "
                       f"({r['created_at'].isoformat()}) has NO message_recipients row: "
                       "nobody was ever registered to read it; resend by handle if it "
                       "still matters"}
            for r in zero_recip])

        # ORPHAN: every active object with no live link at all, Type nodes excluded, an
        # ACKNOWLEDGED disconnection (a live `derivation_abstained_*` record) named on each
        # finding rather than left indistinguishable from one nobody has ever looked at.
        # `orphan_by_type`/`orphan_abstained_total` carry the by-type rollup this check's
        # own findings can't (one row per OBJECT, same shape every other check here already
        # uses), the exact numbers preflight's own weekly line reads, one derivation shared,
        # not two.
        orphan_census_result = await orphan_census(pool)
        land("orphan", "warn", [
            {"subject": r["canonical"],
             "detail": f"type={r['type']}, no live link at all" + (
                 " (a derivation_abstained record already explains this: expected, not "
                 "unexamined)" if r["abstained"] else ": never linked, never abstained; "
                 "genuinely unexamined")}
            for r in orphan_census_result["rows"]])

        # UNTRACEABLE-OUTPUT: every active Artifact/Commit missing at least one of the
        # traceability invariant's four legs (run/plan/source/evaluator) after confession.
        # "acceptance is zero rows after confession" is this check's own stated acceptance
        # test. `missing_legs` names what still blocks it; `confessed_legs` names any OTHER
        # leg already explained.
        traceability_census_result = await traceability_census(pool)
        land("untraceable-output", "warn", [
            {"subject": r["canonical"],
             "detail": f"type={r['type']}, missing: {', '.join(r['missing_legs'])}" + (
                 f" (already confessed: {', '.join(r['confessed_legs'])})"
                 if r["confessed_legs"] else "")}
            for r in traceability_census_result["rows"]])

        # CONTESTED-SUMMARY: every active Thread whose newest note post-dates its own last
        # summary touch, a false headline the fleet has already disproved but not yet
        # corrected on the record.
        contested = await contested_summary_audit(pool)
        land("contested-summary", "warn", [
            {"subject": r["canonical"],
             "detail": "a note newer than this thread's own last summary correction "
                       "disputes it: correct_summary or annotate(corrected_summary=) to "
                       "clear it"}
            for r in contested["rows"]])

        # UNVERIFIED-CITATION (citation-shape acceptance test): a transcript citation whose
        # stored line_hash no longer verifies against the soul store's own chain means
        # either tampering or a broken pointer, both a genuine integrity failure, error-
        # severity like attribution/lineage-cycle, never a mere warn.
        citation_result = await citation_verification_census(pool)
        land("unverified-citation", "error", [
            {"subject": r["agent"],
             "detail": f"citing object {r['from_id']} line {r['line_idx']}: "
                       f"{r['reason']}"}
            for r in citation_result["rows"]])

        # PROJECT-IDENTITY (project identity drift). See project_identity_census's own
        # docstring for both halves.
        identity_result = await project_identity_census(pool)
        land("project-identity", "warn", [
            {"subject": r["canonical"],
             "detail": f"empty stub (name={r['name']!r}, no live inbound link) shares "
                       f"its own name/canonical with {r['collides_with']}: likely the "
                       "same project split across a rename; verify and merge_project "
                       "onto the live survivor, never auto-fold"}
            for r in identity_result["stub_collisions"]
        ] + [
            {"subject": r["canonical"],
             "detail": f"{len(r['names'])} competing current `name` values: "
                       f"{', '.join(r['names'])}: migrate_project_name_singular "
                       "collapses this, newest/highest-confidence wins"}
            for r in identity_result["not_singular"]
        ] + [
            {"subject": r["alias"],
             "detail": f"retired canonical of {r['owner']} is also live on "
                       f"{r['conflicts_with']}: an alias must name exactly one object; "
                       "fold or rename the squatter, never treat the alias as a second name"}
            for r in identity_result["alias_conflicts"]])

        # SEAT-HOLDERS: a seat whose recorded holder was actually another identity's
        # borrowed slug. See seat_holder_census's own docstring for both halves.
        holder_result = await seat_holder_census(pool)
        land("seat-holders", "warn", [
            {"subject": r["seat"],
             "detail": f"held by {r['holder']}, a dead stranger, while its real lineage "
                       f"{r['real_lineage']} was seen this week; put it back with: "
                       f"{r['command']}"}
            for r in holder_result["captured"]
        ] + [
            {"subject": r["seat"],
             "detail": f"holder {r['holder']} is not a real identity: it is "
                       f"{r['borrowed_from']}'s own live job_dir slug, borrowed. "
                       "rehold_seat(seat_id, agent_id=<the seat's real lineage>, "
                       "because='...') corrects it; never auto-fold"}
            for r in holder_result["borrowed"]
        ] + [
            {"subject": r["seat"],
             "detail": f"holder {r['holder']} carries no provenance of its own (never "
                       "minted, never named, never succeeded anything): may be a "
                       "genuine pre-Seat-object holder, or the same borrowed-id shape "
                       "through a door this check's own fingerprint didn't catch; "
                       "verify by hand"}
            for r in holder_result["unprovenanced"]])
    except Exception as exc:  # noqa: BLE001 - isolate ONE broken check from every
        # other: a genuinely distinct could-not-evaluate state rather than the whole
        # lint call crashing and losing every check's findings, or a broken check
        # silently reading as counts[check]==0 (a clean pass). Every check already
        # landed before the exception keeps its real findings; every check that
        # never reached land() is named here instead of just vanishing from the
        # response.
        reason = f"{type(exc).__name__}: {exc}"
        for _check_name in _LINT_CHECK_NAMES:
            if _check_name not in counts:
                could_not_evaluate[_check_name] = reason

    logger.info("graph_lint %.1fs; slowest steps (ms): %s", time.monotonic() - started,
              ", ".join(f"{k}={v}" for k, v in sorted(timings_ms.items(),
                                                       key=lambda kv: -kv[1])[:10]))
    findings.sort(key=lambda f: (_SEVERITY_RANK.get(str(f["severity"]), 9), str(f["check"])))
    if check_filter is not None:
        # a per-check ask paginates ONE check's full set, "capped" now names how much of
        # THAT check's own total is still beyond this page, never the other checks (they
        # were never listed at all, so their own counts need no remaining-count noise)
        total = counts.get(check_filter, 0)
        remaining = total - page_offset - len(findings)
        capped = {check_filter: remaining} if remaining > 0 else {}
        note = (f"showing {len(findings)} of {total} for check={check_filter!r} "
                f"(offset={page_offset}), {remaining} more; raise limit/offset for the "
                "rest") if remaining > 0 else None
    else:
        capped = {c: n - _LINT_CAP for c, n in counts.items() if n > _LINT_CAP}
        note = ("some checks list only their first "
                f"{_LINT_CAP} findings; counts hold the true totals") if capped else None
    # SEVERITY, ADDED: `counts` alone flattened info-class metered history (orphan-link:
    # thousands, expected under
    # resolve-on-read) into the same undifferentiated list as warn/error-class damage
    # (contradiction, attribution, ...), a reader trusting `counts` at face value can
    # overstate this graph's real debt by an order of magnitude (measured live: 54x).
    # `severity` (per-check, non-breaking: `counts` itself keeps its original int-valued
    # shape for every existing caller) lets a reader segment the two without memorizing this
    # function's own docstring; `counts_by_severity` is the one-glance rollup that directly
    # answers the question the flattening obscured: "how much of this is really damage."
    counts_by_severity: dict[str, int] = {}
    for c, n in counts.items():
        counts_by_severity[severity_by_check.get(c, "unknown")] = (
            counts_by_severity.get(severity_by_check.get(c, "unknown"), 0) + n)
    return {
        "findings": findings,
        "counts": counts,
        "severity": severity_by_check,
        "counts_by_severity": counts_by_severity,
        "clean": sorted(c for c, n in counts.items() if n == 0),
        **({"could_not_evaluate": could_not_evaluate} if could_not_evaluate else {}),
        **({"capped": capped, "note": note} if capped else {}),
        **({"timings_ms": timings_ms} if want_timings else {}),
        "orphan_by_type": orphan_census_result["by_type"],
        "orphan_abstained_total": orphan_census_result["abstained_total"],
        "untraceable_by_type": traceability_census_result["by_type"],
        "ran_at": now.isoformat(),
        "discipline": "report-only: the lint never writes (rule #7); "
                      "findings are testimony, not verdicts",
    }


# ── THE ONE OPEN-THREAD RANKING RULE ─────────────────────────────────────────────────────
# The console's briefing used to render the RAW open-thread select, 919 rows, 92% of them
# low-signal echoes nobody ever touched, while orient() had the graded ranking logic all
# along. That logic now lives HERE, and mcp_server imports it: one ranking rule, every view.

ORIENT_OPEN_THREADS = 25


async def owner_lineage_roots(
    pool: asyncpg.Pool, owners: set[str],
) -> dict[str, str]:
    """Resolve every DISTINCT agent-shaped owner's TRUE lineage root the SAME way
    `lineage_root`'s own succeeded_from edge walk does, never `_generation()`'s string
    parse, which strips only the LAST `-<roman>` segment and is blind to a multi-hop id
    like `agent:x-g40-g40-vii` (measured live: 18 of 71 distinct open-thread owners
    disagreed, EVERY one a real lineage the string parse split into false-separate roots,
    the same shape applied one layer up to `rank_open_threads`'s own `whose_move`).

    ONE BULK FETCH, NOT N SEQUENTIAL WALKS (measured live: calling `lineage_root` once per
    owner against a real 76-generation-deep lineage cost ~1.8s for just 13 distinct owners,
    ~137ms/owner, each independently re-walking a chain most of them share most of).
    `lineage_root` itself stays untouched and correct for a single lookup; this is a
    SEPARATE bulk path for the same underlying data, one query for the WHOLE
    succeeded_from adjacency map (bounded by however many Agent objects have ever
    asserted it, hundreds, not the thousands orient()'s own hot path needs to fear), same
    belief resolution `_succeeded_from_of` uses (DISTINCT ON, confidence DESC/observed_at
    DESC) so it can never disagree with a single-owner `lineage_root` call reading the
    identical data. Every owner's chain then walks IN MEMORY, memoizing every node's own
    root across ALL owners in this one call, a 76-hop chain shared by 13 owners costs one
    real walk, not thirteen. Same 100-iteration cycle guard as `lineage_root`; a chain
    that doesn't terminate within it is confessed (left OUT of the returned map, same as
    any other unresolved owner) rather than risking a bad root.

    Batched ONCE per caller here, never per row: `rank_open_threads` itself stays pure and
    synchronous; every bit of I/O this needs happens before it's called, matching a
    standing ban on a fleet-wide hot-path slowdown for a ranking nicety. A value that
    isn't agent-shaped ('operator', a project name, blank) is skipped, it was never
    lineage-comparable to begin with, and `rank_open_threads` falls back to its own
    string-parse for anything missing from the returned map (a genuinely unresolved
    lookup degrades to the OLD behavior, never a crash or a silent mis-rank to
    'nobody's')."""
    candidates = {o for o in owners if o and o.startswith("agent:")}
    if not candidates:
        return {}
    edges = {
        r["canonical"]: r["predecessor"]
        for r in await pool.fetch(
            "SELECT DISTINCT ON (o.canonical) o.canonical, "
            "a.value #>> '{}' AS predecessor FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id WHERE a.name='succeeded_from' "
            "ORDER BY o.canonical, a.confidence DESC, a.observed_at DESC, a.id DESC")
    }
    resolved: dict[str, str] = {}  # memoized per-node root, shared across every owner

    def walk(start: str) -> str | None:
        chain: list[str] = []
        cur = start
        for _ in range(200):
            if cur in resolved:
                root = resolved[cur]
                break
            nxt = edges.get(cur)
            if nxt is None:
                root = cur
                break
            chain.append(cur)
            cur = nxt
        else:
            return None  # cycle/too-deep: confessed by absence, never a guessed root
        for node in chain:
            resolved[node] = root
        return root

    out: dict[str, str] = {}
    for o in candidates:
        root = walk(o)
        if root is not None:
            out[o] = root
    return out


async def reader_identity_set(
    pool: asyncpg.Pool, *, agent_id: str | None, project: str | None,
) -> frozenset[str]:
    """ONE AUTHORITY for the `me` set `rank_open_threads` ranks against: orient() and
    automount()/whisper each used to hand-roll `{agent_id, project}`, never the seat's own
    HANDLE. A charter obligation filed `owner='<handle>'` (the natural way to say "whose
    move is this" for a self-declaring seat, under a self-service ownership model) never
    ranked as MINE under either caller: a bare handle matches neither an agent id nor a
    project name, so a seat's own evidenced-but-undeclared charter sat on its wall ranked
    no differently from someone else's business. Two identical copies of this gap were the
    bug, not a missing feature in `rank_open_threads` itself; this closes both at once
    rather than patching each caller separately.

    Resolves the seat via `held_seat` (lineage-aware, the same "who am I" lookup mount/
    orient already use) and folds its handle in alongside agent_id/project, never a
    second, independently-drifting handle lookup. Silent on any resolution failure (an
    unbound identity, a transient pool error): the reader still gets its base set, exactly
    the fail-open law every whisper/orient path already holds to."""
    base = frozenset(x for x in (agent_id, project) if x)
    if not agent_id:
        return base
    try:
        from src.orchestrator.seats import held_seat
        seat = await held_seat(pool, agent_id)
    except Exception:  # noqa: BLE001 - the reader's own identity set must never crash on this
        seat = None
    handle = seat.get("handle") if seat else None
    return base | {handle} if handle else base


def rank_open_threads(
    rows: list[dict[str, Any]], me: frozenset[str] = frozenset(),
    owner_roots: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Rank open threads for display and cap. Obligations, DUTIES an action minted, float
    above ordinary threads. WITHIN each kind group, ownership orders for the READER (`me` =
    the caller's agent id + project; the console passes {'operator'}): MINE TO ACT first,
    someone else's claims next, 'waiting on the human' last. Ownership matching is LINEAGE-
    AWARE: an obligation owned by an earlier or later generation of the same agent lineage
    (agent:foo-iii vs agent:foo-iv, post-compaction succession) still ranks as mine, the
    compositions layer had never inherited the `_generation()` treatment held_seat/
    manager_of_seat already carry.

    `owner_roots` (optional, from `owner_lineage_roots` above): the EDGE-WALKED root for
    each distinct owner/`me` value this caller already resolved, precomputed once. Every
    lookup here prefers it; a value absent from the map (the caller didn't precompute it,
    or it isn't agent-shaped) falls back to the old `_generation()` string parse, this
    function stays callable exactly as before for anyone who doesn't have a pool handy,
    degrading gracefully rather than refusing. Still entirely synchronous and Pure.

    A BARE SEAT HANDLE MATCHES CASE-INSENSITIVELY: `owner='<handle>'` is the natural way to
    file "whose move is this" for a seat rather than its current agent:id, but a handle's
    stored casing follows whatever claim_name happened to type; nobody should have to know
    a seat's exact capitalization for their own obligation to rank as theirs. Exact-match
    stays the FIRST, fast check (agent:/operator lineage roots already need it precise); a
    lowercase fallback only fires when that misses, so this never weakens the agent-lineage
    matching above, only forgives a casing mismatch on a plain name.

    WITHIN each (kind, ownership) band, RELEVANCE OBSERVED, NOT DECLARED: `last_touched`
    (the freshest self_declared `observed_at` a caller of `open_thread_wall` hands in)
    breaks the tie, not raw creation order. A thread minted months ago and re-annotated
    yesterday answers "annotated recently vs. abandoned" directly and outranks one merely
    minted yesterday and never touched since; a thread's `last_touched` is never absent on
    a genuine wall row (an untouched thread is an echo, never a wall entry, per
    `open_thread_wall`'s own split). `arc` is the last tie-break, grouping, not priority:
    no arc in the closed taxonomy outranks another, so it never overrides an observed
    signal, only orders otherwise-identical ties so same-arc threads sit together on a
    capped page. Input order is the final fallback, Python's sort is stable."""
    owner_roots = owner_roots or {}

    def root_of(a: str) -> str:
        return owner_roots.get(a) or _generation(a)[0]

    me_roots = frozenset(root_of(m) for m in me)
    me_lower = frozenset(m.lower() for m in me)
    never = datetime.min.replace(tzinfo=UTC)
    latest = datetime.max.replace(tzinfo=UTC)

    def whose_move(r: dict[str, Any]) -> int:
        owner = (r.get("owner") or "").strip()
        if not owner or owner in me or root_of(owner) in me_roots or owner.lower() in me_lower:
            return 0  # mine to act (unowned = anyone who reads it may act)
        return 2 if owner == "operator" else 1

    def touched_at(r: dict[str, Any]) -> datetime:
        v = r.get("last_touched")
        return v if isinstance(v, datetime) else never

    summ = [r for r in rows if r.get("summary")]
    ranked = sorted(summ, key=lambda r: (
        r.get("kind") != "obligation", whose_move(r),
        latest - touched_at(r),        # ascending on this = most-recently-touched first
        r.get("arc") or ""))
    shown = ranked[:ORIENT_OPEN_THREADS]
    return shown, len(ranked) - len(shown)


# A HALTED project's work is not the fleet's debt (the operator halts a program BY NAME, it is
# on the record, testimony, not a guess). Its threads are real yield on a PAUSED tree: not
# garbage, so never swept; not debt, so never counted. 333 of them were inflating every number
# in the system (257 in one, 78 in another). Resume the project and they all come back, this is
# a display lens, not a data change.
_NOT_HALTED = (
    "NOT EXISTS (SELECT 1 FROM links hl JOIN objects hp ON hp.id=hl.to_id "
    "  JOIN current_assertions ha ON ha.object_id=hp.id AND ha.name='lifecycle' "
    "  WHERE hl.from_id=o.id AND hl.type='in_repo' AND hp.type='SoftwareProject' "
    "    AND (hl.valid_until IS NULL OR hl.valid_until > now()) "
    "    AND ha.value #>> '{}' = 'halted')"
)

# THE CORRECTED SUMMARY WINS BY DEFAULT: "a reader must get the corrected text by
# default... orient()/roadmap must surface the corrected summary, not the original with a
# footnote". `corrected_summary`
# (correct_thread_summary, capture.py) is never touched by open_thread's own dedup key, so a
# reader here needs the WINNING one of the two, not the original alone, same COALESCE shape
# everywhere a wall/roadmap query selects `summary` for display. `summary` itself stays
# reachable too (recall(ref) already surfaces both, unchanged since an earlier build stage).
_SUMMARY_DISPLAY_SQL = (
    "COALESCE("
    "(SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
    " AND a.name='corrected_summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
    "a.id DESC LIMIT 1), "
    "(SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
    " AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1))"
)

async def open_thread_wall(
    pool: asyncpg.Pool, proj: uuid.UUID,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One project's open threads, SPLIT: (wall, echoes). An ECHO is a thread nobody has
    ever touched, not one self_declared assertion in its whole history, that is either
    kind='question' or older than the freshness window. Its status stays OPEN in the record
    (untouched does not mean resolved); only the display lens stops surfacing it. Rows
    carry the 8-char short id so triage verbs can name their target directly.

    `arc` and `last_touched` ride along for `rank_open_threads` (RELEVANCE OBSERVED, NOT
    DECLARED): `last_touched` is the freshest self_declared `observed_at` on the object,
    the same authoritative clock `current_assertions` itself resolves "current" by, a
    thread re-annotated last week outranks one merely minted yesterday and never touched
    again. `untouched` already proves this is never null for a WALL row (an untouched
    thread is an echo, not a wall entry).

    `contested` is present and True on any row whose newest note post-dates its own last
    summary correction: a reader sees the disagreement here, on the wall, before deciding
    whether to open it."""
    from src.orchestrator.capture import CONTESTED_SQL

    rows = await pool.fetch(
        "SELECT o.id, o.created_at, "
        f" {_SUMMARY_DISPLAY_SQL} AS summary, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='kind' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='owner' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS owner, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='arc' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS arc, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='is_handoff' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS is_handoff, "
        " (SELECT max(sa.observed_at) FROM assertions sa WHERE sa.object_id=o.id "
        "   AND sa.evidence_class='self_declared' AND sa.name<>'headline') AS last_touched, "
        " NOT EXISTS (SELECT 1 FROM assertions sa WHERE sa.object_id=o.id "
        "   AND sa.evidence_class='self_declared') AS untouched, "
        f" {CONTESTED_SQL} AS contested "
        "FROM objects o JOIN links l ON l.from_id=o.id AND l.type='in_repo' AND l.to_id=$1 "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "WHERE o.type='Thread' AND o.merged_into IS NULL AND o.status='active' "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "ORDER BY o.created_at DESC LIMIT 400", proj)
    # THE UNFILED OWNER MATCH: a thread opened without repo= carries no in_repo link, so
    # the join above can never see it. In one repro, a succession handoff thread hid from
    # the successor's own orient() while its owner named the manager seat the whole time,
    # and the successor's first instinct was to regex the transcript. Owner already means
    # "whose move it is": an unfiled open thread whose owner IS this project (by name, or
    # an agent mounted in it) belongs on its wall.
    pname = await pool.fetchval(
        "SELECT replace(canonical, 'repo:', '') FROM objects WHERE id=$1", proj)
    if pname:
        seen = {r["id"] for r in rows}
        unfiled = await pool.fetch(
            "SELECT o.id, o.created_at, "
            f" {_SUMMARY_DISPLAY_SQL} AS summary, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='kind' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='owner' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS owner, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='arc' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS arc, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "   AND a.name='is_handoff' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS is_handoff, "
            " (SELECT max(sa.observed_at) FROM assertions sa WHERE sa.object_id=o.id "
            "   AND sa.evidence_class='self_declared' AND sa.name<>'headline') AS last_touched, "
            " NOT EXISTS (SELECT 1 FROM assertions sa WHERE sa.object_id=o.id "
            "   AND sa.evidence_class='self_declared') AS untouched, "
            f" {CONTESTED_SQL} AS contested "
            "FROM objects o "
            "WHERE o.type='Thread' AND o.merged_into IS NULL AND o.status='active' "
            "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='status' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
            "  AND NOT EXISTS (SELECT 1 FROM links fl WHERE fl.from_id=o.id "
            "   AND fl.type='in_repo' "
            "   AND (fl.valid_until IS NULL OR fl.valid_until > now())) "
            "  AND (COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='owner' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'') = $1 "
            "   OR COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
            "   WHERE a.object_id=o.id AND a.name='owner' "
            "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'') IN ("
            "   SELECT o2.canonical FROM objects o2 "
            "     JOIN current_assertions pa ON pa.object_id=o2.id AND pa.name='project' "
            "     WHERE o2.type='Agent' AND o2.status='active' "
            "     AND pa.value #>> '{}' = $1)) "
            "ORDER BY o.created_at DESC LIMIT 100", str(pname))
        rows = list(rows) + [r for r in unfiled if r["id"] not in seen]
    wall: list[dict[str, Any]] = []
    echoes: list[dict[str, Any]] = []
    for r in rows:
        if not r["summary"]:
            continue
        # kind/owner render only when DECLARED (no null-key noise): an absent kind means no
        # one, and no mechanical rule, ever said what this is.
        item: dict[str, Any] = {"id": str(r["id"])[:8], "summary": r["summary"]}
        if r["kind"]:
            item["kind"] = r["kind"]
        if r["owner"]:  # whose move it is, absent means anyone's
            item["owner"] = r["owner"]
        # ARC IS OSIRIS-ONLY VOCABULARY: the write gate never strips a legacy off-scope
        # arc a pre-gate write left on a non-osiris thread (additive, never a strip), so
        # this READ surface must not show one either. capture.ARCS names osiris's own
        # roadmap taxonomy only.
        if r["arc"] and pname == "osiris":
            item["arc"] = r["arc"]
        if r["is_handoff"]:  # orient()'s own _cap_text reads this to exempt
            item["is_handoff"] = r["is_handoff"]  # a handoff record from the 160-char cap
        if r["contested"]:  # a newer note disputes this summary
            item["contested"] = True
        # THE MINER MAY NOTICE, BUT MUST NEVER OBLIGE.
        #
        # An UNTOUCHED thread is one nobody has ever laid a self_declared assertion on:
        # nobody opened it, nobody claimed it, nobody so much as triaged it. It exists
        # because an LLM read a conversation and inferred that somebody, somewhere, owes
        # work. That is a SUGGESTION, and it was riding the wall with the full authority
        # of a declaration.
        #
        # It used to get a "loud week" before folding. That window is exactly what let the
        # pile grow: the miner mints faster than seven days, so the wall was permanently
        # full of fresh guesses. 908 of the fleet's 1067 open threads (85%) are untouched
        # miner inferences; ONE PAUSED PROJECT was showing 181 of them.
        #
        # So: a guess does not get a week. It goes to the `echoes` pile immediately, where
        # it is COUNTED and one click away (land on counts, walk in). The wall now shows
        # only what a human touched. Nothing is deleted, nothing is hidden, the record
        # keeps every thread open until testimony says otherwise (untouched does not mean
        # resolved). It simply stops being presented as though someone had promised it.
        is_echo = r["kind"] == "question" or bool(r["untouched"])
        if is_echo:
            echoes.append({**item, "born": r["created_at"].date().isoformat(),
                           **({} if r["untouched"] else {"asked": True})})
        else:
            # untouched -> echo above means a WALL row always has a real touch
            wall.append({**item, "last_touched": r["last_touched"]})
    echoes.reverse()  # oldest first: triage drains from the bottom of the pile
    return wall, echoes


async def _fn_wall(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """THE WALL as a composition: what is GENUINELY unresolved, graded. With a subject
    (a SoftwareProject), that project's wall exactly as orient renders it: obligations
    first, owner-banded, echo pile counted, capped. WITHOUT a subject, the fleet ROLLUP:
    per-project counts + the top obligations across the whole graph, never 900 raw rows
    (one earlier console rendering showed 919 'unresolved'; 850 were untouched miner
    echoes)."""
    me_arg = args.get("me")
    me = frozenset(me_arg) if isinstance(me_arg, list | tuple | set) else frozenset()
    if subject is not None:
        wall, echoes = await open_thread_wall(pool, subject)
        owner_roots = await owner_lineage_roots(
            pool, {str(o) for r in wall if (o := r.get("owner"))} | me)
        shown, more = rank_open_threads(wall, me, owner_roots)
        return {"wall": shown, "more_on_wall": more,
                "echo_pile": {"count": len(echoes),
                              "note": "untouched miner echoes + judged questions: the "
                                      "record keeps them open; triage them in the echoes "
                                      "lens (adopt / question / resolve)"},
                "note": "the graded wall: one law with orient(): obligations first, "
                        "yours-to-act before others' claims before waiting-on-the-human"}
    # same partition per project: open = wall + pile, and `obligations` counts only DECLARED
    # duties (a miner-guessed obligation nobody touched is a guess, not a debt)
    projects = [dict(r) for r in await pool.fetch(
        "SELECT p.canonical AS project, count(*) AS open, "
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM assertions sa "
        "     WHERE sa.object_id=o.id AND sa.evidence_class='self_declared') "
        "   AND (SELECT a.value #>> '{}' FROM current_assertions a "
        "     WHERE a.object_id=o.id AND a.name='kind' "
        "     ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) = 'obligation') "
        "   AS obligations, "
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM assertions sa "
        "   WHERE sa.object_id=o.id AND sa.evidence_class='self_declared')) AS wall, "
        " count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM assertions sa "
        "   WHERE sa.object_id=o.id AND sa.evidence_class='self_declared')) AS pile "
        "FROM objects o JOIN links l ON l.from_id=o.id AND l.type='in_repo' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "JOIN objects p ON p.id=l.to_id AND p.type='SoftwareProject' AND p.status='active' "
        "  AND NOT EXISTS (SELECT 1 FROM current_assertions ha WHERE ha.object_id=p.id "
        "    AND ha.name='lifecycle' AND ha.value #>> '{}' = 'halted') "
        "WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "GROUP BY p.canonical ORDER BY count(*) DESC LIMIT 30")]
    # the fleet's TOP OF WALL: obligations (a duty never hides) plus any thread a human
    # actually TOUCHED, never the untouched echo mass; repo-less threads included (a
    # deliberate open_thread with no repo must still surface where it was promised to)
    top_rows = [dict(r) for r in await pool.fetch(
        "SELECT str_id AS id, summary, kind, owner, arc, last_touched, project FROM ("
        " SELECT substr(o.id::text, 1, 8) AS str_id, o.created_at, "
        f" {_SUMMARY_DISPLAY_SQL} AS summary, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='kind' "
        "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='owner' "
        "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS owner, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='arc' "
        "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS arc, "
        "  (SELECT max(sa2.observed_at) FROM assertions sa2 WHERE sa2.object_id=o.id "
        "    AND sa2.evidence_class='self_declared' AND sa2.name<>'headline') AS last_touched, "
        "  (SELECT p.canonical FROM links l JOIN objects p ON p.id=l.to_id "
        "    WHERE l.from_id=o.id AND l.type='in_repo' "
        "    AND (l.valid_until IS NULL OR l.valid_until > now()) LIMIT 1) AS project, "
        "  EXISTS (SELECT 1 FROM assertions sa WHERE sa.object_id=o.id "
        "    AND sa.evidence_class='self_declared') AS touched "
        " FROM objects o "
        " WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
        "   AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "    WHERE a.object_id=o.id AND a.name='status' "
        "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        " ORDER BY o.created_at DESC LIMIT 400) t "
        # ONE RULE, THREE LENSES. This predicate, the fleet pile above, and the scoped wall
        # below must agree or the numbers cannot add up, and a real production report once
        # caught them disagreeing ("1051 open, 334 obligations, 951 pile: this doesn't add
        # up"). A thread rides the wall IFF A HUMAN TOUCHED IT. A guessed obligation used
        # to get a week's grace here; the miner mints faster than a week, so the grace WAS
        # the pile.
        "WHERE t.summary IS NOT NULL AND t.touched")]
    owner_roots = await owner_lineage_roots(
        pool, {str(o) for r in top_rows if (o := r.get("owner"))} | me)
    shown, more = rank_open_threads(top_rows, me, owner_roots)
    # totals over the WHOLE record: a repo-less thread must count even though the
    # per-project breakdown can't file it
    # THE NUMBERS MUST ADD UP: an earlier report claimed "1051 open, 334 obligations, 951
    # pile, this doesn't add up, the numbers are absurd", and it was right; they never
    # could have.
    #
    # These were THREE OVERLAPPING CUTS of one set, stacked as if they were three SLICES of
    # it: `open` was the whole, `obligations` cut it by KIND, `pile` cut it by TOUCHED-
    # NESS, and an obligation can sit in the pile, so 381 + 951 = 1332 > 1114. Any reader
    # who tried to reconcile them was doing arithmetic on a category error.
    #
    # Now they PARTITION: open = wall + pile, exactly, always. And `obligations` is
    # reported as what it actually is, a SUBSET OF THE WALL, and only the DECLARED ones.
    # Of 381 threads carrying kind='obligation', 259 were the MINER's guess that somebody
    # owed something and nobody ever touched them. Counting those as duties inflated the
    # fleet's debt threefold. The real number is 122. (Same law, one more altitude: the
    # miner may notice, but never oblige.)
    trow = await pool.fetchrow(
        "SELECT count(*) AS open, "
        " count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM assertions sa "
        "   WHERE sa.object_id=o.id AND sa.evidence_class='self_declared')) AS pile, "
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM assertions sa "
        "     WHERE sa.object_id=o.id AND sa.evidence_class='self_declared') "
        "   AND (SELECT a.value #>> '{}' FROM current_assertions a "
        "     WHERE a.object_id=o.id AND a.name='kind' "
        "     ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) = 'obligation') "
        "   AS obligations, "
        " count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM assertions sa "
        "     WHERE sa.object_id=o.id AND sa.evidence_class='self_declared') "
        "   AND (SELECT a.value #>> '{}' FROM current_assertions a "
        "     WHERE a.object_id=o.id AND a.name='kind' "
        "     ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) = 'obligation') "
        "   AS guessed_obligations "
        "FROM objects o "
        "WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "  AND " + _NOT_HALTED)
    halted = await pool.fetchval(
        "SELECT count(*) FROM objects o "
        "WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "  AND NOT " + _NOT_HALTED)
    # UNFILED (from the same in_repo-scoping audit as ROT-CANDIDATE-UNSCOPED above):
    # `projects` above INNER JOINs in_repo, structurally, a per-project GROUP BY has
    # nowhere to file a thread with no project at all. `totals.open` already counts it
    # correctly (the comment at the top of this block always has); what was missing was
    # saying so IN THE RECEIPT. This is the root cause of a number quoted at the operator
    # more than once without anyone knowing why: summing `projects[].open` will always
    # undercount `totals.open` by exactly this.
    unfiled = await pool.fetchval(
        "SELECT count(*) FROM objects o "
        "WHERE o.type='Thread' AND o.status='active' AND o.merged_into IS NULL "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "   WHERE a.object_id=o.id AND a.name='status' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "  AND NOT EXISTS (SELECT 1 FROM links l WHERE l.from_id=o.id AND l.type='in_repo' "
        "    AND (l.valid_until IS NULL OR l.valid_until > now()))")
    totals = {
        "open": trow["open"],
        "wall": trow["open"] - trow["pile"],   # a human touched it: open = wall + pile, exactly
        "pile": trow["pile"],
        "obligations": trow["obligations"],    # DECLARED duties, a subset of `wall`
        "guessed_obligations": trow["guessed_obligations"],  # the miner's, sitting in the pile
        "halted": halted,   # real yield on programs the operator killed BY NAME, not debt
        "unfiled": unfiled,  # counted in `open`, absent from every `projects[]` row: no
                              # in_repo edge to file it under; not garbage, just homeless
        "reads": "open = wall + pile, over LIVE projects only. `obligations` are DECLARED duties "
                 "and are a subset of `wall`, never add them to anything. `halted` is work on "
                 "programs the operator stopped: not garbage (never swept), not debt (never "
                 "counted); resume the project and it returns. `unfiled` is threads with no "
                 "in_repo edge at all: counted in `open`, but structurally absent from every "
                 "`projects[]` row, so summing that list will always undercount `open` by "
                 "exactly this many.",
    }
    return {"totals": totals, "projects": projects,
            "top_of_wall": shown, "more_on_wall": more,
            "note": "the fleet wall: the graded top (declared duties + threads an agent touched), "
                    "never the raw scroll. `pile` is untouched miner echoes (no agent has read "
                    "them); `guessed_obligations` are duties the MINER inferred and nobody "
                    "confirmed, they are NOT debt. Focus a project to see its own graded wall."}


async def _fn_roadmap_open(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The OPEN half of the migrated roadmap: the one piece that stays a Function rather
    than a pure op-tree, and deliberately so: echo-filtering (`open_thread_wall`'s
    exclusion of untouched miner guesses) inspects EVIDENCE PROVENANCE across a thread's
    whole assertion history, which `select`'s property-only `where` cannot express, real
    domain logic, exactly what a Function is for. This is no longer a dead-end leaf:
    returning a flat, arc/owner-tagged list lets the composition's own `group by=arc` then
    `group by=owner` do the nesting via the op-tree, the SAME shape
    `_roadmap_status_group` already uses for resolved/retracted, instead of hand-rolling
    it here in Python. This is the discipline the migration is proving: real judgment (the
    echo-filter) stays a Function, pure layout stays ops.

    `rank_open_threads`'s own cap (ORIENT_OPEN_THREADS) was silently dropping the tail, a
    "no silent caps" violation caught live: the open section showed a subset of a
    project's real open threads with no line saying so. `_fn_wall` (this function's own
    sibling) already reports its `more` honestly, but as a DICT sidecar key, not available
    here, since this Function must stay list-shaped for `group` to consume it. So the
    honesty rides IN the list instead: one synthetic trailing row, arc/owner-tagged
    distinctly (never a real ARCS value or a real owner) so it forms its own visible,
    clearly-labeled bucket rather than hiding inside real data, "a count line in the
    section," the generic renderer needing zero special-case code to show it."""
    from src.orchestrator.roadmap import _arc_map

    assert subject is not None  # the op guard requires a subject (the project)
    wall, _echoes = await open_thread_wall(pool, subject)
    ranked, more = rank_open_threads(wall)
    # ARC IS OSIRIS-ONLY VOCABULARY: only look up (and so only ever show) a real arc value
    # when this roadmap's own subject IS osiris, a client project's roadmap must never
    # surface a legacy off-scope arc a pre-gate write left behind (additive, never a strip
    # on the write side).
    pname = await pool.fetchval(
        "SELECT replace(canonical, 'repo:', '') FROM objects WHERE id=$1", subject)
    arcs = (await _arc_map(pool, [str(t["id"])[:8] for t in ranked])
            if pname == "osiris" else {})
    items = [{"id": str(t["id"])[:8], "summary": t["summary"], "kind": t.get("kind"),
             "arc": arcs.get(str(t["id"])[:8]) or "unsorted",
             "owner": t.get("owner") or "unowned"} for t in ranked]
    if more:
        items.append({
            "id": None, "kind": None,
            "summary": f"{more} more open thread{'s' if more != 1 else ''} not shown here "
                       f"(ranked lower); narrow the query or ask for a wider view",
            "arc": "(more)", "owner": "(more)",
        })
    return items


async def _fn_desk_decisions(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The 'decisions-awaiting-a-call' leg of live-desk: a Function, not a pure op:
    `fleet_messages` (the operator's desk) isn't part of the object graph
    `select`/`traverse` operate over at all, so this can't be expressed as ops
    regardless of how the property-matching vocabulary grows. Wraps the SAME thread-lead,
    undismissed predicate every other desk count already uses (`mailbox._DESK_BRIEF_ROW`),
    narrowed to `desk_kind='decision'`, "a call only they can make," per `send()`'s own
    docstring for that triage value."""
    from src.orchestrator.mailbox import _DESK_BRIEF_ROW, OPERATOR_ADDR

    q = ("SELECT m.id, m.from_agent, m.from_project, m.body, m.created_at FROM fleet_messages m "
         "WHERE " + _DESK_BRIEF_ROW + " AND m.desk_kind='decision' "
         "ORDER BY m.created_at DESC").replace("$op", "$1")
    rows = await pool.fetch(q, OPERATOR_ADDR)
    # THE WRITE LEG: a Function's output is Python-native, so its own `_action` is
    # attached directly here, no `row_action` templating applies to a Function (that's
    # `table`'s own mechanism, over object properties this isn't).
    return [{"id": str(r["id"]), "from": r["from_agent"], "project": r["from_project"],
             "summary": r["body"][:200], "when": str(r["created_at"]),
             "_action": {"action": "settle", "args": {"ids": [r["id"]]}}} for r in rows]


async def _fn_practices(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The practices composition: surface-scoped, ON-DEMAND only ('orient stays lean:
    surfacing on write-collision + on-demand composition only'). Never wired into orient's
    ambient payload. `surface` narrows to one domain vocabulary (BlindSpot's own scoping,
    e.g. 'deploy', 'succession'); omitted, every active Practice. `confirmed` is the live
    `witnesses` link count, DERIVED, never a stored scalar (an incremented counter could
    desync from what it counts; a link COUNT cannot). A refuted Practice still lists,
    flagged, never hidden. `amendments`, every narrowing `amend_practice` has added,
    oldest first, folded in HERE: this is the ONE live surface every caller already uses
    to read a practice's current guidance, so an amendment that isn't visible here isn't
    visible anywhere a reader would think to look. A Decision's own addenda followed the
    identical reasoning onto its own equivalent surface, `recall()`, rather than here: a
    Decision has no standing "current guidance" listing the way Practices do;
    recall(kind='decision') is the read that already exists for "give me the whole
    record."

    `recent=True`: orders by `last_touch` DESC (the newest observed_at across EVERY
    assertion on the practice, amendments included) instead of the default `confirmed
    DESC`, the default ranking systematically hides exactly the practices most in need of
    a second look, since a freshly-created or freshly-amended practice is by construction
    the least-confirmed. Default unchanged; `recent` is purely an alternate ordering,
    never a filter.

    `id`: a single practice by id, bypassing BOTH `surface` and the ranked window
    entirely, the shape `amend_practice`'s own receipt uses so a write is never invisible
    on its own receipt regardless of where the row would otherwise rank."""
    surface = str(args.get("surface") or "").strip() or None
    limit = max(1, min(int(args.get("limit") or 50), 200))
    recent = bool(args.get("recent"))
    raw_id = str(args.get("id") or "").strip() or None
    practice_id = uuid.UUID(raw_id) if raw_id else None
    order_clause = "last_touch DESC NULLS LAST" if recent else "confirmed DESC, statement ASC"
    rows = await pool.fetch(
        "WITH p AS ("
        "  SELECT o.id, "
        "   (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='statement' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) "
        "     AS statement, "
        "   (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='failure_prevented' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC "
        "    LIMIT 1) AS failure_prevented, "
        "   (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='surface' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) "
        "     AS surface, "
        "   (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='refuted_by' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) "
        "     AS refuted_by, "
        "   (SELECT count(*) FROM links l WHERE l.from_id=o.id AND l.type='witnesses') "
        "     AS confirmed, "
        "   (SELECT array_agg(a.value #>> '{}' ORDER BY a.observed_at ASC) "
        "    FROM current_assertions a WHERE a.object_id=o.id AND a.name LIKE 'amendment:%') "
        "     AS amendments, "
        "   (SELECT max(a.observed_at) FROM current_assertions a WHERE a.object_id=o.id) "
        "     AS last_touch "
        "  FROM objects o WHERE o.type='Practice' AND o.status='active') "
        "SELECT * FROM p WHERE ($1::text IS NULL OR surface = $1) "
        "  AND ($3::uuid IS NULL OR id = $3) "
        f"ORDER BY {order_clause} LIMIT $2",
        surface, limit, practice_id)
    return [
        {"id": str(r["id"]), "statement": r["statement"],
         "failure_prevented": r["failure_prevented"], "surface": r["surface"],
         "confirmed": r["confirmed"],
         "last_touch": r["last_touch"].isoformat() if r["last_touch"] else None,
         **({"refuted_by": r["refuted_by"]} if r["refuted_by"] else {}),
         **({"amendments": list(r["amendments"])} if r["amendments"] else {})}
        for r in rows
    ]


async def _fn_fleet_live_agents(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The fleet strip's ranked half: a Function, not a pure op: liveness/seatedness
    aren't stored graph properties, they're derived at read time from agent_mounts
    (last_seen freshness, the fold-by-soul, the visitor-gate discriminator against
    phantom bg-pty rows), exactly the class of read chrome.fleet_data already does and
    this wraps rather than re-derives, same discipline as desk_decisions wrapping
    mailbox's own predicate instead of re-deriving it.

    RANKED, NOT THE WALL: only live, seated co-agents on ONE project (`args.project`,
    default 'osiris', this graph's own control surface), never the full roster the plain
    "fleet" composition already renders unranked. A flat list[dict] (a prior function-op
    reclassification hands this to the generic table for free, no Composition op, no view
    type, nothing in osiris.js).

    A FAILED READ RETURNS `{"error": ...}`, NEVER A FAKE ROW (the composition contract's
    own missing channel): a `list[dict]` return here is kind="rows" at `_eval`'s own
    function-op reclassification, the SAME shape as real data, a sentinel row embedded in
    it (the old `[{"agent": "...unavailable", ...}]`) was structurally identical to a
    genuine agent named that. A bare `{"error": ...}` dict falls through to kind="data"
    instead, the SAME distinguishable shape every ordinary MCP tool already uses on
    failure, not a second vocabulary, and osiris.js's renderData still shows it as a
    legible chip, just no longer indistinguishable from a real row to a programmatic
    reader of run_composition's own JSON."""
    from src.api.chrome import fleet_data

    project = str(args.get("project") or "osiris")
    try:
        data = await fleet_data(pool)
    except Exception:  # noqa: BLE001 - a fleet read that fails is UNAVAILABLE, never a
        # silent empty table (degrade honestly, renderer-independent):
        # {"error": ...} is kind="data", not a fake row
        return {"error": "fleet data unavailable"}
    live = [m for m in data["mounts"]
            if m.get("live") and m.get("seated") and m.get("project") == project]
    return [{"agent": m.get("seat") or m.get("agent_id") or "?",
             "project": m.get("project") or "?",
             "model": str(m.get("model") or "?").removeprefix("claude-")} for m in live]


async def _fn_fleet_pulse_line(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The fleet strip's one-line pulse, the SAME string orient() already shows every
    seat (mounts.fleet_pulse), never re-derived. Deliberately a bare string, not a dict: a
    short scalar Function result renders as a header chip (osiris.js renderData), no
    section of its own needed. NOT named 'pulse', that name is held by the unrelated
    dev_pulses/off-the-clock-loop heartbeat digest."""
    from src.orchestrator.mounts import fleet_pulse

    try:
        return await fleet_pulse(pool)
    except Exception:  # noqa: BLE001 - see _fn_fleet_live_agents: unavailable, not silent.
        # {"error": ...} (a dict) is distinguishable from the success string by TYPE alone,
        # not merely by re-reading the failure string's own wording
        return {"error": "fleet pulse unavailable"}


def _fleet_age(secs: float | None) -> str:
    """A short, human age string, independent of chrome.py's own private `_age()` (this
    Function's output is consumed primarily by osiris.js, not chrome's older renderer; no
    need to import a leading-underscore symbol across the module boundary for a two-line
    format)."""
    if secs is None:
        return "?"
    s = float(secs)
    if s < 60:
        return f"{int(s)}s ago"
    if s < 3600:
        return f"{int(s // 60)}m ago"
    if s < 86400:
        return f"{int(s // 3600)}h ago"
    return f"{int(s // 86400)}d ago"


def _fleet_door_line(d: dict[str, Any]) -> str:
    key = d.get("session_key") or ""
    when = _fleet_age(d.get("age_secs"))
    if key.startswith("view-of:"):
        return f"tab→{key.removeprefix('view-of:')} {when}"
    if key.startswith("resume-of:"):
        return f"resume→{key.removeprefix('resume-of:')} {when}"
    sid = (d.get("job_dir") or "").rsplit("/", 1)[-1] or "?"
    return f"session {sid} {when}"


def _fleet_doors_summary(doors: list[dict[str, Any]]) -> str | None:
    """FLATTENED, not omitted: 'N doors (label, label...)', capped at 4 labels so an
    identity with many doors still reads as one line, not an essay. None (never a bare 0
    or an empty string) when there is nothing to say, the field itself is absent from the
    row rather than a hollow value, same 'a missing field beats a decoded repr' law the
    docstring below states for the row as a whole."""
    if not doors:
        return None
    labels = [_fleet_door_line(d) for d in doors[:4]]
    more = f", +{len(doors) - 4} more" if len(doors) > 4 else ""
    return f"{len(doors)} door{'s' if len(doors) != 1 else ''} ({', '.join(labels)}{more})"


def _fleet_ancestors_summary(ancestors: list[dict[str, Any]]) -> str | None:
    """Same law: a readable sentence or nothing, never a repr. Only the FRESHEST past life
    is named, the rest are counted, not listed, mirroring render_fleet's own economy
    (head line + a count) rather than dumping every generation into one cell."""
    if not ancestors:
        return None

    def _age_key(a: dict[str, Any]) -> float:
        v = a.get("age_secs")
        return float(v) if v is not None else float("inf")

    freshest = min(ancestors, key=_age_key)
    name = freshest.get("seat") or "?"
    when = _fleet_age(freshest.get("age_secs"))
    if len(ancestors) == 1:
        return f"1 earlier life: {name}, {when}"
    return f"{len(ancestors)} earlier lives, most recent {name} {when}"


async def _fn_fleet_live(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """/fleet's full-fidelity port: ADDITIVE ONLY: /fleet's route is NOT deleted yet, this
    lands beside it so the two can be compared live before anything retires ("nothing is
    deleted before its replacement exists" now means at PARITY, not merely present). Wraps
    chrome.fleet_data verbatim, same discipline as fleet_live_agents/mail_overview, never
    re-derives the soul-fold, only reshapes its already-full-fidelity output for the
    generic renderer.

    UNLIKE fleet_live_agents (RANKED: one project, live+seated only), this is the FULL
    roster, every project, every identity the mount registry currently knows, live or
    not, because full fidelity was the ask (neither the plain "fleet" table nor the strip
    reproduces soul-folding, the wake ledger, the hourly wake budget, the visitor split,
    or the cross-project view; this Function is where all five actually live).

    THE FLATTENING ("genuinely readable... exactly as sketched"): neither
    render_composition nor osiris.js's table() recurse into a nested list/dict CELL
    value, a raw `doors=[{...}]` would render as an undecoded repr, worse than not
    showing it. `doors`/`ancestors` become short prose summaries instead (_fleet_doors_summary/
    _fleet_ancestors_summary), present when there's something to say, ABSENT (never a
    hollow value) when there isn't. Nothing is silently dropped: every field either renders
    readably or is omitted and named here, not decided quietly at build time."""
    from src.api.chrome import fleet_data
    from src.orchestrator.settings_service import settings_with_overlay

    try:
        st = await settings_with_overlay(pool)
        data = await fleet_data(pool, wake_budget=st.osiris_wake_hourly_budget)
    except Exception:  # noqa: BLE001 - see fleet_live_agents: unavailable, never a silent
        # empty table (degrade honestly, renderer-independent). "error" replaces the WHOLE
        # dict rather than hiding in "pulse": every other key
        # (roster/unreconciled/wake_ledger) is equally unavailable here, so a partial dict
        # claiming only "pulse" failed would itself be a lie
        return {"error": "fleet data unavailable"}
    mounts = data["mounts"]
    named = [m for m in mounts if m.get("seat")]
    anon = [m for m in mounts if not m.get("seat")]
    live_n = sum(1 for m in mounts if m["live"] and m.get("seated", True))
    vis_n = sum(1 for m in mounts if m["live"] and not m.get("seated", True))
    budget = f'/{data["wake_budget"]}' if data.get("wake_budget") else ""
    pulse = (
        f"{live_n} live"
        + (f" · {vis_n} visitor{'s' if vis_n != 1 else ''}" if vis_n else "")
        + f" · {len(named)} soul{'s' if len(named) != 1 else ''}"
        + (f" · {len(anon)} unreconciled" if anon else "")
        + f" · wakes {data['wakes_hour']}{budget}/h"
    )

    def _row(m: dict[str, Any]) -> dict[str, Any]:
        row: dict[str, Any] = {
            "seat": m.get("seat") or m.get("agent_id") or "?",
            "project": m.get("project") or "?",
            "model": str(m.get("model") or "?").removeprefix("claude-"),
            "live": bool(m.get("live")),
            "age": _fleet_age(m.get("age_secs")),
        }
        doors = _fleet_doors_summary(m.get("doors") or [])
        if doors:
            row["doors"] = doors
        ancestors = _fleet_ancestors_summary(m.get("ancestors") or [])
        if ancestors:
            row["ancestors"] = ancestors
        return row

    wake_ledger = [
        {"when": str(w["woke_at"])[:16], "project": w.get("to_project") or "?",
         "mode": w.get("mode") or "?", "by": w.get("from_agent") or "?",
         "message_id": w.get("message_id")}
        for w in data["wakes"]
    ]
    return {
        "pulse": pulse,
        "roster": [_row(m) for m in named],
        "unreconciled": [_row(m) for m in anon],
        "wake_ledger": wake_ledger,
    }


async def _fn_mail_overview(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """/mail's port: a Function, not a pure op: soul-folding (resolving each
    '@agent:...'/'@seat:...' lane through living_head, nesting agent mailboxes under
    their project) needs imperative per-row async lookups the op-tree has no primitive
    for. Wraps chrome.mail_overview verbatim, never re-derives the fold. A flat list[dict]
    (one row per project's group chat OR per soul, `chrome.py`'s own shape unchanged), a
    prior reclassification hands it to the generic table for free, same ride
    fleet_live_agents already took."""
    from src.api.chrome import mail_overview

    try:
        groups = await mail_overview(pool)
    except Exception:  # noqa: BLE001 - a mail read that fails is UNAVAILABLE, never a
        # silent empty table (the same degrade-honestly law fleet_live_agents follows).
        # {"error": ...} is kind="data", not a fake row
        return {"error": "mail data unavailable"}
    rows: list[dict[str, Any]] = []
    for g in groups:
        room = g.get("room")
        if room:
            rows.append({"box": room["box"], "msgs": room["msgs"],
                         "unsettled": room["unsettled"]})
        for s in g["souls"]:
            rows.append({"box": s.get("soul") or s["box"], "msgs": s["msgs"],
                         "unsettled": s["unsettled"]})
    return rows


async def _fn_mail_threads(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """One mailbox's threads: `box` rides as `args.box`, not a subject: a mailbox is a
    project name or a synthetic '@agent:.../@seat:...' string, never a graph object's
    UUID the composer's own subject resolution expects. Wraps chrome.mail_threads
    verbatim. Flat list[dict], same free ride to the generic table.

    KNOWN GAP, flagged not hidden: `render_mail_box` shows every message's full body inline
    (a per-thread <details> expansion); this row carries only the latest message's snippet
    (a table cell that held every body would just be a stringified JSON blob, not a rendered
    list, the generic table has no nested-table primitive). Per-message detail is real
    information this port does not preserve 1:1, a known and documented limitation, not
    silently dropped."""
    from src.api.chrome import mail_threads

    box = str(args.get("box") or "").strip()
    if not box:
        return [{"thread": "no box given: pass args.box (a project name or "
                           "'@agent:...'/'@seat:...')", "between": "-", "msgs": "-"}]
    try:
        threads = await mail_threads(pool, box)
    except Exception:  # noqa: BLE001 - see _fn_mail_overview: unavailable, not silent.
        # {"error": ...} is kind="data", not a fake row
        return {"error": "mail data unavailable"}
    return [{"thread": t["thread"], "between": ", ".join(t["between"]),
             "msgs": len(t["msgs"]), "unsettled": t["unsettled"],
             "latest": t["msgs"][-1]["body"][:160] if t["msgs"] else ""} for t in threads]


async def _fn_overhead(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """/overhead's port: a Function, not a pure op: TWO independent data sources
    (TranscriptStore's harness-cost accounting, TelemetryStore's retained-events
    forensics) that chrome.py's route already reads separately and lays out on one page;
    this Function makes that same composition once, in Python, a `sections` op-tree
    calling two Functions would hit TranscriptStore.overhead_fleet twice for what is one
    query. Wraps overhead_fleet/summary verbatim, never re-derives either accounting.

    ONE dict, three keys: `totals` (a scalar-valued dict, renders as a header-chip group),
    `top_sessions` (flat list[dict], a prior reclassification hands it to the generic
    table), `telemetry` (a scalar-valued dict, same free ride as totals, present as a
    one-line note instead of a missing key when TelemetryStore hasn't eaten a file yet:
    its own docstring says absence must never read as a zero-row pretence).

    KNOWN GAP, flagged not hidden: chrome.py's `_fmt_tok`/`_size_cell` compress numbers
    ("1.2M", bytes-vs-tokens chosen per row) for the eye; the generic renderer has no
    per-column formatter, so top_sessions carries the raw ints instead. Content, not a
    decoded blob, a presentation nuance, the same call roadmap's auto-default and fleet's
    doors/ancestors flattening already made, not data this port owes."""
    from src.ingest.telemetry import TelemetryStore
    from src.ingest.transcript_store import TranscriptStore

    try:
        data = await TranscriptStore(pool).overhead_fleet(top=20)
    except Exception:  # noqa: BLE001 - a read that fails is UNAVAILABLE, never a silent
        # empty section (the same degrade-honestly law fleet_live_agents follows). "error"
        # replaces the WHOLE dict rather than hiding in "totals": top_sessions/telemetry
        # are equally unavailable when this read itself failed
        return {"error": "overhead data unavailable"}
    top_sessions = [
        {"session": s["anchor_sid"], "project": s.get("project") or "?",
         "total_tokens": s["total_tokens"], "bytes": s["bytes"],
         "hidden_pct": s["hidden_pct"], "multiplier": s["multiplier"],
         "cache_read_pct": s["cache_read_pct"], "channel_files": s["channel_files"],
         "reminders": s["reminders"], "compactions": s["compactions"]}
        for s in data["top"]
    ]
    out: dict[str, Any] = {"totals": data["totals"], "top_sessions": top_sessions}
    try:
        telemetry = await TelemetryStore(pool).summary()
    except Exception:  # noqa: BLE001 - see above: unavailable, not silent. A PARTIAL
        # failure (totals/top_sessions above are fine), so this nests the reserved
        # unavailable marker on just this sub-field rather than discarding real data the
        # way the outer except does (the marker itself replaced a plain {"error": ...},
        # which was structurally indistinguishable from a real field of that shape to a
        # programmatic reader)
        out["telemetry"] = _unavailable("retained-telemetry data unavailable")
    else:
        out["telemetry"] = (
            telemetry if telemetry is not None
            # a confirmed, genuinely-empty store: NOT the same claim as "error" above,
            # and left as a plain string on purpose: this is a checked fact, not a gap
            else "nothing retained yet: the store hasn't eaten a telemetry file")
    return out


async def _fn_desk_overview(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """/desk's landing page: the ROSTER, never the contents (the whole point of this shape
    is landing on COUNTS so the fleet's backlog doesn't show on one scroll, see
    read_desk's own docstring). Wraps read_desk verbatim, never re-derives which project
    owes what. One row per project, counts and rot-age only; drill into one with
    desk_project(args.project), the same two-step shape mail_overview/mail_threads
    already took.

    THE WRITE SIDE IS ON desk_project, NOT HERE: this Function stays read-only, and not
    because the client can't render it (it can): the ROSTER is COUNTS, never individual
    debts (see the docstring above), so there is no per-debt row here to attach a control
    to. `by_project` carries counts only, exactly what render_desk's own roster table
    shows before its own click-to-walk-in."""
    from src.orchestrator.mailbox import read_desk

    try:
        desk = await read_desk(pool)
    except Exception:  # noqa: BLE001 - a desk read that fails is UNAVAILABLE, never a
        # silent empty roster (the same degrade-honestly law fleet_live_agents follows).
        # "error" replaces the WHOLE dict rather than hiding in "owed": letters/by_project
        # are equally unavailable when this read itself failed
        return {"error": "desk data unavailable"}
    projects = [
        {"project": p["project"], "debts": len(p.get("debts") or []),
         "asks": len(p.get("asks") or []), "critical": bool(p.get("critical")),
         "oldest": _fleet_age(p.get("oldest_secs"))}
        for p in (desk.get("by_project") or [])
    ]
    out: dict[str, Any] = {"owed": desk["owed"], "letters": desk["letters"],
                            "by_project": projects}
    guesses = (desk.get("miner_guesses") or {}).get("threads") or []
    if guesses:
        out["miner_guesses"] = [
            {"id": t["id"], "project": t["project"], "summary": t["summary"]}
            for t in guesses]
    dimmed = desk.get("dimmed") or []
    if dimmed:
        out["dimmed"] = [
            {"project": d.get("project") or "?", "headline": d.get("headline") or "",
             "moot": d.get("moot") or ""}
            for d in dimmed]
    return out


async def _fn_desk_project(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """One project's desk, walked into: `project` rides as `args.project`, not a subject:
    a project name here is the same free-text string mail_threads's `args.box` already
    established, never a graph object's UUID the composer's own subject resolution
    expects. Wraps read_desk verbatim; the debts + asks render_desk_project shows before
    its own action buttons, flattened to one row each.

    THE WRITE SIDE IS HERE NOW, measured fresh against chrome.py's own
    `_verbs`/`_settle`, not assumed from an earlier description (this Function's own
    prior docstring said "four verbs" as if every row carried all four; reading the
    source showed a DEBT row carries three, done/not mine/later, and an ASK row carries a
    different one, settle. Two shapes, not four options on one row).

    `_actions`/`_action` are embedded DIRECTLY on each row by this Function's own Python,
    NOT declared via the `row_actions`/`row_action` NODE-level grammar `_eval`'s
    `function` op reads: that grammar is for a SAVED composition to attach a control
    without touching a Function's code (mail_overview's own row_action is exactly that).
    desk_project has no saved composition to declare it on (same args.project constraint
    mail_threads has), and its ONE list mixes two row kinds needing DIFFERENT actions,
    something a single node-level declaration, applied uniformly to every row, cannot
    express. A Function is "the escape hatch" for exactly this: domain logic even the
    declarative layer can't reach.

    Every write verb resolves through the SAME /act registry (actions.ACTION_VERBS)
    chrome.py itself routes through, resolve_thread/assign_thread/defer_thread (chrome's
    /threads/triage, same capture.py calls, same source="analyst:operator") and settle
    (chrome's /desk/settle, same ack_messages call). Same effect, same attribution, a
    different route to get there, verified by reading both call chains, not assumed
    identical from the names."""
    from src.orchestrator.mailbox import read_desk

    project = str(args.get("project") or "").strip()
    if not project:
        return [{"debt": "no project given: pass args.project", "kind": "-"}]
    try:
        desk = await read_desk(pool)
    except Exception:  # noqa: BLE001 - see desk_overview: unavailable, not silent.
        # {"error": ...} is kind="data", not a fake row
        return {"error": "desk data unavailable"}
    p = next((x for x in (desk.get("by_project") or []) if x["project"] == project), None)
    if p is None:
        return [{"debt": f"nothing owed to {project}: cleared, or never was", "kind": "-"}]
    because_not_mine = f"operator: not mine, {project} owns this"
    rows = [
        {"debt": t["summary"], "kind": t.get("kind") or "-", "id": t["id"],
         "_actions": [
             {"label": "done", "action": "resolve_thread",
              "args": {"ref": t["id"], "because": "operator: done"}},
             {"label": "not mine", "action": "assign_thread",
              "args": {"ref": t["id"], "owner": project, "because": because_not_mine}},
             {"label": "later", "action": "defer_thread",
              "args": {"ref": t["id"], "days": 30, "because": "operator: not now"}},
         ]}
        for t in (p.get("debts") or [])
    ]
    rows += [
        {"debt": (m.get("body") or "")[:160], "kind": "ask",
         "from": m.get("from_project") or "?", "id": m["id"],
         "_action": {"action": "settle", "args": {"ids": [m["id"]]}}}
        for m in (p.get("asks") or [])
    ]
    return rows


# TRIAGE AS A PRIMITIVE ("the user never debugs the machinery"): a prior investigation ran
# eight hand-written SQL scripts through a shell to judge the object set, none of it
# reusable. `objects`/`links` carry no `updated_at` column (confirmed against the live
# schema), so "last touched" is always DERIVED, never a stored fact, the same three-source
# GREATEST every mode below shares.
_TRIAGE_LINK_CTE = """
WITH live_links AS (
    SELECT from_id AS obj_id, GREATEST(first_seen, last_seen, created_at) AS touch
    FROM links WHERE valid_until IS NULL OR valid_until > now()
    UNION ALL
    SELECT to_id AS obj_id, GREATEST(first_seen, last_seen, created_at)
    FROM links WHERE valid_until IS NULL OR valid_until > now()
),
link_stats AS (
    SELECT obj_id, count(*) AS link_count, max(touch) AS last_link_touch
    FROM live_links GROUP BY obj_id
),
assertion_stats AS (
    SELECT object_id, max(observed_at) AS last_assertion
    FROM current_assertions GROUP BY object_id
)
"""

# THE SAME TWO STATS, FOR ONE TYPE: buckets mode only reads link_stats and assertion_stats
# for the objects of the type it was asked about, but the shared form above aggregates every
# live link and every current assertion in the graph first (about 340 ms live for the 60
# SoftwareProject rows roster() needs). This form takes the target objects first and aggregates
# only the links and assertions that touch them: the same numbers for those objects.
_TRIAGE_LINK_CTE_FOR_TYPE = """
WITH target AS MATERIALIZED (
    SELECT id FROM objects WHERE type = $1 AND status = $2
),
live_links AS (
    SELECT from_id AS obj_id, GREATEST(first_seen, last_seen, created_at) AS touch
    FROM links WHERE (valid_until IS NULL OR valid_until > now())
      AND from_id IN (SELECT id FROM target)
    UNION ALL
    SELECT to_id AS obj_id, GREATEST(first_seen, last_seen, created_at)
    FROM links WHERE (valid_until IS NULL OR valid_until > now())
      AND to_id IN (SELECT id FROM target)
),
link_stats AS (
    SELECT obj_id, count(*) AS link_count, max(touch) AS last_link_touch
    FROM live_links GROUP BY obj_id
),
assertion_stats AS (
    SELECT object_id, max(observed_at) AS last_assertion
    FROM current_assertions WHERE object_id IN (SELECT id FROM target) GROUP BY object_id
)
"""

_TRIAGE_BUCKET_PRIORITY = {
    "duplicate_suspect": 0, "bulk_import": 1, "orphan": 2, "hub": 3, "stale": 4, "thin": 5,
    "normal": 6,
    # the catalog's own gap surface (object_type='Type' only, see _triage_type_gaps),
    # ranked ahead of "normal" so a described-and-labeled Type never crowds out a real gap
    "undescribed": -2, "no_label_rule": -1,
    # a LIVE epistemic conflict on a specific property outranks every generic
    # connectivity bucket, including duplicate_suspect: a naming collision is a
    # structural SUSPICION, a contradicted property is a confirmed disagreement already
    # sitting in the data.
    "contradicted": -3,
}


async def _fn_triage(pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]) -> Any:
    """TRIAGE AS A PRIMITIVE. TWO MODES, one Function (`args.mode`, default "census"),
    this pair IS the left-hand type browser sketched by the operator: census is the left
    pane (types + counts + health), buckets is the middle pane (one type's objects,
    triage-labeled). Build once, surface twice; the LABEL half (how a row DISPLAYS
    beyond its raw canonical) is still being designed and
    deliberately NOT touched here: no labeling scheme is invented in this Function; it
    reads `canonical` raw and leaves a clean seam for whatever the label rule becomes.

    CENSUS: one row per (type, status): `n` (count), `orphans` (zero live links), `thin`
    (1-2 live links), `median_links`/`max_links` (live link count distribution), `born`
    (earliest `created_at` in the group), `last_touch` (latest of: any member's
    `created_at`, any member's most recent assertion, any live link touching a member).

    BUCKETS: requires `args.object_type` (a note naming every real type is returned when
    it's missing or unknown, never a silent empty page); optional `args.status` (default
    "active"), `args.stale_days` (default 30, clamped 1-365), `args.cohort_min` (default 3,
    clamped 2-50, see `bulk_import` below), `args.limit`/`args.offset` (default 200/0,
    capped 2000, the no-silent-caps law: CENSUS already carries the true `n` per type,
    this is the browse/page surface, not the count of record). One row per object, ONE
    bucket each by priority (an object can meet more than one definition; the most
    actionable wins): `contradicted` (this object has a property with more than one
    DISTINCT live value from different sources, neither superseding the other;
    `current_assertions` already holds disagreement by design, this bucket is the first
    thing that NAMES it, ranked above every other bucket here since a confirmed epistemic
    conflict outranks a structural suspicion, the row also carries `contradicted_on`, the
    sorted list of property names in conflict) > `duplicate_suspect` (another object of
    the SAME type+status shares its basename, the canonical's last path segment, or the
    text after its first ':', case-folded; catches File-path collisions and scheme-prefix
    near-dupes alike) > `bulk_import` (`args.cohort_min` or more objects born in the same
    calendar second, sharing an IDENTICAL live-link fingerprint, same types AND same
    counts per type, not just the same total; the machine-detectable signature of one
    script's insert loop, distinct from every other bucket here since it names WHY an
    object looks the way it does rather than just how it's currently connected) >
    `orphan` (zero live links) > `hub` (live link count at or above the type's OWN 95th
    percentile, floor 10, self-normalizing per type rather than one global number, since
    e.g. SoftwareProject's own median can run past 80 while sparser types sit near 1) >
    `stale` (linked, but untouched longer than `stale_days`) > `thin` (1-2 live links) >
    `normal` (none of the above, BUCKETS lists every object in scope, not only flagged
    ones, so it doubles as a plain browse of the type).

    `contradicted` MARKS, it never RESOLVES: no value is dropped or ranked into a winner
    here, only named as contested, same discipline `entity_dossier`'s own `agreement`
    field follows for a single entity's own property list (dossier.py). This bucket is
    the fleet/project-wide discovery half: which OBJECTS have at least one contradicted
    property, without already knowing which one to look at.

    THE CATALOG'S OWN GAP SURFACE ("your triage Function IS the surface these gaps
    should appear on, do not build a second instrument"): `args.object_type='Type'`
    routes to a DIFFERENT bucket set, since the generic connectivity buckets above are
    meaningless for Type rows (a Type doesn't participate in `links` the way an ordinary
    object does, every one of them would trivially bucket `orphan` and tell a reader
    nothing). Two gaps instead: `undescribed` (blank/missing `description`, a stub
    nobody has explained yet, exactly what accretion mints) > `no_label_rule` (kind=
    'object' only, a link type has no field of its own to label; blank/missing
    `label_field`) > `normal` (both present). Same pagination/status/no-silent-caps
    contract as the generic path.

    Read-only, no writes, same rule graph_lint runs on (a triage that healed would be a
    loop pathology, findings are testimony for a human's own triage verbs, not an
    auto-apply)."""
    mode = str(args.get("mode") or "census").strip().lower()
    if mode == "buckets":
        return await _triage_buckets(pool, args)
    if mode != "census":
        return [{"note": f"unknown mode {mode!r}: use 'census' or 'buckets'"}]
    rows = await pool.fetch(_TRIAGE_LINK_CTE + """
        SELECT o.type, o.status, count(*) AS n,
               count(*) FILTER (WHERE COALESCE(ls.link_count,0) = 0) AS orphans,
               count(*) FILTER (WHERE COALESCE(ls.link_count,0) BETWEEN 1 AND 2) AS thin,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY COALESCE(ls.link_count,0))
                   AS median_links,
               max(COALESCE(ls.link_count,0)) AS max_links,
               min(o.created_at) AS born,
               max(GREATEST(o.created_at, ast.last_assertion, ls.last_link_touch))
                   AS last_touch
        FROM objects o
        LEFT JOIN link_stats ls ON ls.obj_id = o.id
        LEFT JOIN assertion_stats ast ON ast.object_id = o.id
        GROUP BY o.type, o.status
        ORDER BY o.type, o.status
    """)
    return [
        {"type": r["type"], "status": r["status"], "n": r["n"], "orphans": r["orphans"],
         "thin": r["thin"], "median_links": float(r["median_links"] or 0),
         "max_links": r["max_links"], "born": r["born"].isoformat(),
         "last_touch": r["last_touch"].isoformat()}
        for r in rows
    ]


async def _triage_buckets(pool: asyncpg.Pool, args: dict[str, Any]) -> Any:
    """BUCKETS half of `_fn_triage`, split out so the mode dispatch above stays readable;
    never called directly by a composition/MCP caller (that's `_fn_triage`'s job)."""
    object_type = str(args.get("object_type") or "").strip()
    known = bool(object_type) and await pool.fetchval(
        "SELECT 1 FROM objects WHERE type=$1 LIMIT 1", object_type)
    if not known:
        types = await pool.fetch("SELECT DISTINCT type FROM objects ORDER BY type")
        note = ("buckets mode requires args.object_type" if not object_type
                else f"no objects of type {object_type!r}")
        return [{"note": note, "valid_types": ", ".join(r["type"] for r in types)}]
    status = str(args.get("status") or "active").strip()
    raw_limit = args.get("limit")
    limit = max(1, min(int(raw_limit), 2000)) if raw_limit is not None else 200
    offset = max(0, int(args.get("offset") or 0))
    if object_type == "Type":
        return await _triage_type_gaps(pool, status, limit, offset)
    stale_days = max(1, min(int(args.get("stale_days") or 30), 365))
    cohort_min = max(2, min(int(args.get("cohort_min") or 3), 50))
    rows = await pool.fetch(_TRIAGE_LINK_CTE_FOR_TYPE + """
        , per_object AS (
            SELECT o.id, o.canonical, o.created_at,
                   COALESCE(ls.link_count, 0) AS link_count,
                   GREATEST(o.created_at, ast.last_assertion, ls.last_link_touch)
                       AS last_touch,
                   lower(CASE
                       WHEN o.canonical LIKE '%/%'
                           THEN regexp_replace(o.canonical, '^.*/', '')
                       WHEN o.canonical LIKE '%:%'
                           THEN regexp_replace(o.canonical, '^[^:]*:', '')
                       ELSE o.canonical END) AS basename
            FROM objects o
            LEFT JOIN link_stats ls ON ls.obj_id = o.id
            LEFT JOIN assertion_stats ast ON ast.object_id = o.id
            WHERE o.type = $1 AND o.status = $2
        ),
        -- a percentile is an ORDERED-SET aggregate: postgres refuses it as a window
        -- function (`OVER` unsupported), so the 95th percentile is its own single-row
        -- CTE, cross-joined back in, rather than computed inline per row.
        stats AS (
            SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY link_count) AS p95_links
            FROM per_object
        ),
        basename_counts AS (
            SELECT basename, count(*) AS n FROM per_object GROUP BY basename
        ),
        -- BULK IMPORT: a per-object FINGERPRINT of its live link shape ("dir:type:count"
        -- pairs, e.g. "in:informs:17") so two objects with the SAME shape (not just the
        -- same total count) can be told apart from two objects that coincidentally have
        -- equal link counts of different kinds.
        link_shape_counts AS (
            SELECT o.id AS obj_id,
                   (CASE WHEN l.from_id=o.id THEN 'out' ELSE 'in' END || ':' || l.type)
                       AS dir_type,
                   count(*) AS cnt
            FROM objects o
            JOIN links l ON (l.from_id=o.id OR l.to_id=o.id)
                AND (l.valid_until IS NULL OR l.valid_until > now())
            WHERE o.type = $1 AND o.status = $2
            GROUP BY o.id, dir_type
        ),
        link_shapes AS (
            SELECT obj_id, string_agg(dir_type || ':' || cnt, ',' ORDER BY dir_type)
                       AS fingerprint
            FROM link_shape_counts GROUP BY obj_id
        ),
        -- the cohort key: born in the SAME calendar second (a single script's insert loop,
        -- not a coincidence spread across a session) AND an identical link-shape fingerprint.
        -- `cohort_min` objects or more sharing both is the bulk-import signature; a zero-link
        -- object has no fingerprint to cohort on and is never counted here (that's `orphan`'s
        -- job, not this one's).
        cohorts AS (
            SELECT p.id AS obj_id, date_trunc('second', p.created_at) AS born_bucket,
                   ls2.fingerprint
            FROM per_object p JOIN link_shapes ls2 ON ls2.obj_id = p.id
        ),
        cohort_counts AS (
            SELECT born_bucket, fingerprint, count(*) AS n
            FROM cohorts GROUP BY born_bucket, fingerprint
            HAVING count(*) >= $4
        ),
        -- CONTRADICTION: current_assertions already coexists two sources' DIFFERING
        -- values on the same property (nobody superseded either), the storage layer
        -- holds it correctly, but nothing NAMED it. Grouping on (object_id, name) and
        -- requiring >1 DISTINCT value
        -- is sufficient to prove genuine multi-source disagreement without checking
        -- source_id explicitly: within-source supersession already collapses a single
        -- source's own repeated assertion to one live row, so two live rows on the same
        -- name can only come from two different sources. Deliberately NOT excluding
        -- name/tag here (unlike entity_dossier's own property listing, which routes those
        -- through resolve_label for display), a contradicted identity property is exactly
        -- the kind of conflict this bucket exists to surface, not hide.
        contradicted_props AS (
            SELECT ca.object_id, ca.name
            FROM current_assertions ca
            JOIN per_object p2 ON p2.id = ca.object_id
            GROUP BY ca.object_id, ca.name
            HAVING count(DISTINCT (ca.value #>> '{}')) > 1
        ),
        contradicted_objs AS (
            SELECT object_id, array_agg(DISTINCT name ORDER BY name) AS props
            FROM contradicted_props GROUP BY object_id
        )
        SELECT p.id, p.canonical, p.created_at AS born, p.last_touch, p.link_count,
               cont.props AS contradicted_on,
               CASE
                 WHEN cont.props IS NOT NULL THEN 'contradicted'
                 WHEN bc.n > 1 THEN 'duplicate_suspect'
                 WHEN cc.n IS NOT NULL THEN 'bulk_import'
                 WHEN p.link_count = 0 THEN 'orphan'
                 WHEN p.link_count >= GREATEST(10, s.p95_links) THEN 'hub'
                 WHEN p.last_touch < now() - make_interval(days => $3) THEN 'stale'
                 WHEN p.link_count BETWEEN 1 AND 2 THEN 'thin'
                 ELSE 'normal'
               END AS bucket
        FROM per_object p
        JOIN basename_counts bc ON bc.basename = p.basename
        CROSS JOIN stats s
        LEFT JOIN cohorts co ON co.obj_id = p.id
        LEFT JOIN cohort_counts cc
            ON cc.born_bucket = co.born_bucket AND cc.fingerprint = co.fingerprint
        LEFT JOIN contradicted_objs cont ON cont.object_id = p.id
        ORDER BY p.canonical
    """, object_type, status, stale_days, cohort_min)
    bucketed = sorted(rows, key=lambda r: (_TRIAGE_BUCKET_PRIORITY[r["bucket"]], r["canonical"]))
    page = bucketed[offset:offset + limit]
    listed = [
        {"id": str(r["id"]), "canonical": r["canonical"], "bucket": r["bucket"],
         **({"contradicted_on": list(r["contradicted_on"])} if r["contradicted_on"] else {}),
         "links": r["link_count"], "born": r["born"].isoformat(),
         "last_touch": r["last_touch"].isoformat()}
        for r in page
    ]
    return listed or [{"note": f"no {status} objects of type {object_type!r}"}]


async def _triage_type_gaps(
    pool: asyncpg.Pool, status: str, limit: int, offset: int,
) -> Any:
    """THE CATALOG'S OWN GAP SURFACE: `_triage_buckets`' object_type='Type' branch. Type
    rows don't participate in `links` the way ordinary objects do (a declared type's
    domain/range/schemes are properties, not graph edges), so the generic connectivity
    buckets (orphan/hub/stale/thin) would trivially label every Type 'orphan' and say
    nothing real, this reads the Type's OWN fields instead: `undescribed` (blank/missing
    `description`, exactly what a bare accretion mints) and `no_label_rule` (kind=
    'object' only, a link type has no field of its own to label; blank/missing
    `label_field`), else `normal`. Same pagination/no-silent-caps contract as the generic
    path; never called directly (`_triage_buckets` is the one dispatch point, same
    discipline as that function's own docstring).

    `contradicted` (a follow-up deliberately scoped out at build time): the generic
    path's own bucket (this file, `contradicted_props`/`contradicted_objs`, GROUP BY
    (object_id, name) HAVING count(DISTINCT value) > 1 over ALL properties) is a
    SEPARATE branch from this one, so a live multi-source disagreement on a Type's own
    kind/description/label_field never surfaced here, a Type row could carry two
    sources' differing `description` and this check would just read whichever won by
    confidence/recency, the same silent-collapse other objects were also named for.
    Scoped to exactly these three fields (unlike the generic bucket's all-properties
    scan) since they are the only ones this function's own bucket logic reads; ranks
    ABOVE undescribed/no_label_rule (same priority tier the generic path's own
    `contradicted` sits at, `_TRIAGE_BUCKET_PRIORITY`), a Type in live disagreement about
    its OWN description is a worse state than one that simply has none."""
    rows = await pool.fetch("""
        WITH per_type AS (
            SELECT o.id, o.canonical, o.created_at AS born,
                   (SELECT a.value #>> '{}' FROM current_assertions a
                    WHERE a.object_id = o.id AND a.name = 'kind'
                    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS kind,
                   (SELECT a.value #>> '{}' FROM current_assertions a
                    WHERE a.object_id = o.id AND a.name = 'description'
                    ORDER BY a.confidence DESC, a.observed_at DESC,
                    a.id DESC LIMIT 1) AS description,
                   (SELECT a.value #>> '{}' FROM current_assertions a
                    WHERE a.object_id = o.id AND a.name = 'label_field'
                    ORDER BY a.confidence DESC, a.observed_at DESC,
                    a.id DESC LIMIT 1) AS label_field,
                   GREATEST(o.created_at, (SELECT max(a.observed_at) FROM current_assertions a
                                           WHERE a.object_id = o.id)) AS last_touch
            FROM objects o
            WHERE o.type = 'Type' AND o.status = $1
        ),
        contradicted_props AS (
            SELECT ca.object_id, ca.name
            FROM current_assertions ca
            JOIN per_type pt ON pt.id = ca.object_id
            WHERE ca.name IN ('kind', 'description', 'label_field')
            GROUP BY ca.object_id, ca.name
            HAVING count(DISTINCT (ca.value #>> '{}')) > 1
        ),
        contradicted_objs AS (
            SELECT object_id, array_agg(DISTINCT name ORDER BY name) AS props
            FROM contradicted_props GROUP BY object_id
        )
        SELECT pt.id, pt.canonical, pt.born, pt.last_touch, pt.kind,
               cont.props AS contradicted_on,
               CASE
                 WHEN cont.props IS NOT NULL THEN 'contradicted'
                 WHEN pt.description IS NULL OR btrim(pt.description) = '' THEN 'undescribed'
                 WHEN pt.kind = 'object'
                      AND (pt.label_field IS NULL OR btrim(pt.label_field) = '')
                     THEN 'no_label_rule'
                 ELSE 'normal'
               END AS bucket
        FROM per_type pt
        LEFT JOIN contradicted_objs cont ON cont.object_id = pt.id
        ORDER BY pt.canonical
    """, status)
    bucketed = sorted(rows, key=lambda r: (_TRIAGE_BUCKET_PRIORITY[r["bucket"]], r["canonical"]))
    page = bucketed[offset:offset + limit]
    listed = [
        {"id": str(r["id"]), "canonical": r["canonical"], "bucket": r["bucket"],
         **({"contradicted_on": list(r["contradicted_on"])} if r["contradicted_on"] else {}),
         "kind": r["kind"], "born": r["born"].isoformat(),
         "last_touch": r["last_touch"].isoformat()}
        for r in page
    ]
    return listed or [{"note": f"no {status} Type objects"}]


# The commit that landed on this timestamp is the moment resolve_thread() started minting
# `closed_by` unconditionally. A resolved_edgeless thread's status observed before this is
# old debt (`pre_fix_sediment`); at or after it, the fallback should have fired and didn't,
# `post_fix_regression`, a live alarm, not history.
_PHASE_1A_FIX_AT = datetime(2026, 8, 1, 3, 41, 38, tzinfo=UTC)


async def _fn_closure_health(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """THE FOUR NUMBERS AS A STANDING SURFACE. Answers, per project or fleet-wide, ONE
    question this house could previously only get by commissioning an archaeology dig by
    hand, twice, 16 hours apart: is thread closure held together by STRUCTURE (a
    traversable edge) or by MEMORY (a property nobody re-checks)? Composes
    `thread_closure_status` (thread_closure.py) rather than re-deriving its UNION, the
    exact staleness gap this report tripped over TWICE already (once because a migration
    wasn't deployed yet when the number was first hand-run, once because a hand-rolled
    query drifted from the real view) closes at the source by never hand-rolling it a
    third time.

    FIVE BUCKETS, MUTUALLY EXCLUSIVE AND EXHAUSTIVE BY CONSTRUCTION, every active Thread
    in scope lands in exactly one, checked in this order:
      1. `retracted_or_no_status`: `property_status` is anything other than 'open'/
         'resolved' (including NULL). Kept STRUCTURALLY SEPARATE from `open_both`, never
         folded in: 93% of this graph's task population under this bucket is absence, not
         conflict, a different disease with a different cure.
      2. `disagree`: a closure edge exists AND `property_status='open'`. Returned as a
         LIST OF IDS, never auto-resolved: its whole value is that it FLAGS a genuine
         conflict for a human to look at (same law `_fn_lint`'s contradiction check and
         fold_project's refuse-rather-than-destroy already follow), and collapsing it to
         a count would throw away the one piece of information a reader can actually act
         on.
      3. `closed_by_topology`: an edge exists and there's no disagreement. Ground truth
         positive (thread_closure_status's own law). Broken down by `strength` (from
         `thread_closure_status` itself, not re-derived): `strong` (`resolved_by`/
         `answers`, artifact- or ruling-backed) vs `weak` (`closed_by`, self-attested,
         WHO closed it rather than WHAT). A citation that DOES resolve gets `strong`; a
         citation that does NOT resolve still lands here, `weak`, via the unconditional
         Phase 1a fallback, a real, findable closure that nonetheless names no specific
         commit or decision. Distinct from BOTH `resolved_edgeless` axes below, and it is
         the one that bit this very report.
      4. `resolved_edgeless`: no edge, `property_status='resolved'`. THE ROT METRIC: a
         closure that depends on a citation happening to resolve into a graph object is
         remembered, not structural. See below for its own sub-split.
      5. `open_both`: no edge, `property_status='open'`. Genuinely, unambiguously open.

    `resolved_edgeless` SUB-SPLIT, an enforcement-possibility map turning one number into
    a work order with two piles: for each edgeless-resolved thread, re-run the EXACT
    resolution capture.resolve_thread's own artifact path uses (`capture._find_artifact`,
    imported rather than re-implemented) against its `resolved_artifact` property, if it
    has one.
      - `commit_closeable`: a `resolved_artifact` exists AND it resolves to a real graph
        object RIGHT NOW (it may not have when the thread was originally closed, the
        graph keeps growing). A backfill pass could mint the missing edge mechanically,
        no human needed.
      - `needs_human`: everything else: no instrument, mechanical or otherwise, can close
        this without a person supplying or confirming evidence.
      Named separately within that, because it is NOT the same axis: `cited` (a
      `resolved_artifact` property exists, someone DID point at evidence when they
      closed it) vs `uncited` (no such property, the close was pure prose, `because`
      only, nothing to even attempt resolving). `commit_closeable` is always a subset of
      `cited`; `needs_human` = `uncited` + the `cited` rows whose artifact still doesn't
      resolve to anything.

    A THIRD, ORTHOGONAL SUB-SPLIT on `resolved_edgeless`: `pre_fix_sediment` (the
    thread's `status` assertion was observed before `_PHASE_1A_FIX_AT`, the moment
    resolve_thread started minting `closed_by` unconditionally) vs `post_fix_regression`
    (observed at or after it). Measured live at build time: `pre_fix_sediment` was 100%
    of the osiris-scoped 383, `post_fix_regression` was 0, the fix is holding. This is
    now a MECHANICAL WATCH on that fact rather than a claim someone has to re-verify by
    hand: `post_fix_regression` should read zero forever, and any nonzero reading is a
    live alarm that something new is bypassing the fallback, not a report card on the
    past.

    `repo` (a project name, string) scopes the read; the subject, if focused, wins over
    `args.repo`; neither given = fleet-wide, matching `enumerate_threads`'s own
    convention. The echoed `"repo"` field in the return value NAMES WHAT ACTUALLY RAN,
    re-read from the resolved `repo` id itself, not from `args.get("repo")` alone:
    `run_composition('closure-health', subject='osiris')` resolves `subject` to a real id
    BEFORE this Function ever sees it, so echoing raw `args` reported `null` on a call
    that had in fact scoped correctly, the same shape as a resolve_thread receipt bug
    found the same night, another specimen of an honest act with a dishonest account.
    Genuinely fleet-wide (neither subject nor args.repo given) echoes the literal string
    `"*fleet*"`, never `null`, a dropped argument and a deliberate fleet-wide scope are
    different facts and must not render identically.
    Deliberately NOT folded into `_fn_lint`'s EDGELESS-CLOSURE-GROWTH ratchet, that stays
    a narrow, fast, fleet-wide ceiling check (a single aggregate number, tripwire-
    shaped); this is a separate, richer, per-project, addressable surface the ratchet
    could eventually read from instead of duplicating. Read-only, no writes, same as
    every other rung-2 Function here."""
    from src.orchestrator.capture import _find_artifact
    from src.orchestrator.thread_closure import closure_buckets

    repo = subject
    if repo is None and args.get("repo"):
        repo_name = str(args["repo"]).strip()
        repo = await pool.fetchval(
            "SELECT o.id FROM objects o JOIN current_assertions a ON a.object_id=o.id "
            "WHERE o.type='SoftwareProject' AND a.name='name' AND a.value #>> '{}'=$1 LIMIT 1",
            repo_name)
        if repo is None:
            return {"note": f"no SoftwareProject named {repo_name!r}"}

    repo_label: str = "*fleet*"
    if repo is not None:
        repo_label = await pool.fetchval(
            "SELECT value #>> '{}' FROM current_assertions WHERE object_id=$1 AND name='name' "
            "ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1", repo) or str(repo)

    buckets = await closure_buckets(pool, repo=repo)
    retracted_or_no_status = buckets["retracted_or_no_status"]
    disagree = buckets["disagree"]
    closed_by_topology = buckets["closed_by_topology"]
    resolved_edgeless = buckets["resolved_edgeless"]
    open_both = buckets["open_both"]

    edgeless_ids = [r["thread_id"] for r in resolved_edgeless]
    artifact_rows = await pool.fetch(
        "SELECT object_id, value #>> '{}' AS resolved_artifact FROM current_assertions "
        "WHERE object_id = ANY($1::uuid[]) AND name = 'resolved_artifact'",
        edgeless_ids) if edgeless_ids else []
    artifact_by_id = {r["object_id"]: r["resolved_artifact"] for r in artifact_rows}
    commit_closeable = 0
    cited_but_unresolved = 0
    for tid in edgeless_ids:
        artifact = artifact_by_id.get(tid)
        if artifact is None:
            continue
        if await _find_artifact(pool, artifact) is not None:
            commit_closeable += 1
        else:
            cited_but_unresolved += 1
    uncited = len(edgeless_ids) - commit_closeable - cited_but_unresolved

    status_at_rows = await pool.fetch(
        "SELECT DISTINCT ON (object_id) object_id, observed_at FROM current_assertions "
        "WHERE object_id = ANY($1::uuid[]) AND name = 'status' "
        "ORDER BY object_id, confidence DESC, observed_at DESC, id DESC",
        edgeless_ids) if edgeless_ids else []
    status_at_by_id = {r["object_id"]: r["observed_at"] for r in status_at_rows}
    post_fix_regression = sum(
        1 for tid in edgeless_ids
        if status_at_by_id.get(tid) and status_at_by_id[tid] >= _PHASE_1A_FIX_AT)
    pre_fix_sediment = len(edgeless_ids) - post_fix_regression

    closed_strong = sum(1 for r in closed_by_topology if r["strength"] == "strong")
    closed_weak = sum(1 for r in closed_by_topology if r["strength"] == "weak")

    return {
        "repo": repo_label,
        "total": buckets["total"],
        "retracted_or_no_status": len(retracted_or_no_status),
        "disagree": [str(r["thread_id"])[:8] for r in disagree],
        "closed_by_topology": {
            "total": len(closed_by_topology),
            "strong": closed_strong,
            "weak": closed_weak,
        },
        "resolved_edgeless": {
            "total": len(resolved_edgeless),
            "commit_closeable": commit_closeable,
            "needs_human": len(edgeless_ids) - commit_closeable,
            "cited": commit_closeable + cited_but_unresolved,
            "uncited": uncited,
            "pre_fix_sediment": pre_fix_sediment,
            "post_fix_regression": post_fix_regression,
        },
        "open_both": len(open_both),
    }


async def _fn_obligation_backlog(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """THE BACKLOG BAND, piece 1: the ONE read this house's obligation-crunch tools
    should all point at, so `backlog()`'s per-project view, a fleet-wide `--fleet`
    widening, and the operator desk's weekly line are three renders of the same numbers
    rather than three hand-rolled queries drifting apart. Composes
    `digest._open_obligation_rows` (the raw query `_obligation_pressure` already ran),
    never re-derives the WHERE clause a third time.

    Two views over the SAME open-obligation population:
      `by_project`: verbatim `_obligation_pressure`'s own rows (project, open, target,
        past_window, oldest_owners), unchanged shape, existing callers (`backlog()`,
        `render_desk_text`) keep working against it untouched.
      `by_seat`: the NEW axis this composition adds: every open obligation's `owner`
        resolved against the live roster's own seat ids/handles (case-insensitive, the
        same two spellings `owner_refs` in stophook_logic.py already treats as the same
        seat), grouped by the resolved seat, oldest three owned as `{id, summary}` refs.
        Sorted by `open` descending, then by handle, the heaviest-carrying seat first.
      `unowned`: count of rows with no owner property at all.
      `operator_owned`: count of rows literally owned by `mailbox.OPERATOR_ADDR`
        ("operator"), a LEGAL literal owner (peer-governed and operator-owned rows are a
        real, expected population), never counted as a miss.
      `literal_owner`: every OTHER owner string that matches NO live roster seat (a name
        once real since retired, or a hand-typed value that was never a seat ref to begin
        with), as a NAMED list `[{"owner": name, "count": n}, ...]` sorted heaviest first,
        a bare count told nobody which name to chase; distinct from `unowned` (a filing
        gap of a DIFFERENT shape: wrong reference, not no reference) and from
        `operator_owned` (legal, not a gap at all).

    `fleet_total` is the flat open count across every project, the single number a
    weekly digest line needs beside `by_seat`'s top-N. Read-only, no writes, same as
    every other Function here."""
    from src.actions.core import Actions
    from src.orchestrator.digest import _obligation_pressure, _open_obligation_rows
    from src.orchestrator.mailbox import OPERATOR_ADDR
    from src.orchestrator.seats import roster as _roster

    actions = Actions(pool)
    by_project = await _obligation_pressure(actions)
    rows = await _open_obligation_rows(actions)
    ros = await _roster(pool)
    seat_names: dict[str, str] = {}
    for r in ros.get("seats", []):
        display = r.get("handle") or str(r.get("seat") or "")
        if r.get("seat"):
            seat_names[str(r["seat"]).lower()] = display
        if r.get("handle"):
            seat_names[str(r["handle"]).lower()] = display

    now = datetime.now(UTC)
    by_seat: dict[str, list[dict[str, Any]]] = {}
    literal_counts: dict[str, int] = {}
    unowned = operator_owned = 0
    for r in rows:
        owner = (r["owner"] or "").strip()
        if not owner:
            unowned += 1
            continue
        if owner.lower() == OPERATOR_ADDR:
            operator_owned += 1
            continue
        seat = seat_names.get(owner.lower())
        if seat is None:
            literal_counts[owner] = literal_counts.get(owner, 0) + 1
            continue
        by_seat.setdefault(seat, []).append(r)

    seat_rows: list[dict[str, Any]] = []
    for seat, items in by_seat.items():
        items = sorted(items, key=lambda r: r["created_at"])
        past_window = sum(
            1 for it in items
            if it["stale_after"] and datetime.fromisoformat(it["stale_after"]) <= now)
        oldest = [{"id": str(it["id"])[:8], "summary": it["summary"],
                   **({"contested": True} if it.get("contested") else {})}
                 for it in items[:3]]
        seat_rows.append({"seat": seat, "open": len(items), "past_window": past_window,
                          "oldest": oldest})
    seat_rows.sort(key=lambda r: (-r["open"], r["seat"]))

    literal_owner = [{"owner": owner, "count": count}
                     for owner, count in sorted(literal_counts.items(),
                                                key=lambda kv: (-kv[1], kv[0]))]

    return {
        "by_project": by_project,
        "by_seat": seat_rows,
        "unowned": unowned,
        "operator_owned": operator_owned,
        "literal_owner": literal_owner,
        "fleet_total": len(rows),
    }


_BACKUP_TIMER_UNITS: list[tuple[str, str]] = [
    ("osiris-backup.timer", "full copies of the database, daily"),
    ("osiris-wal-pull.timer", "changes copied to the vault, every 15 minutes"),
    ("osiris-base-backup.timer", "base copies of the database, weekly"),
    ("osiris-prune-manifest.timer", "clearing old copies: the list of what would go (mailed)"),
    ("osiris-prune-apply.timer", "clearing old copies: removes them if the list is clear"),
    ("osiris-preflight.timer", "the weekly check before backups, with a trial restore"),
]


def _backup_vault_path(args: dict[str, Any]) -> Path:
    import os

    if args.get("vault"):
        return Path(str(args["vault"]))
    return Path(os.environ.get("OSIRIS_VAULT", str(Path.home() / "osiris-vault")))


def _backup_backups_path(args: dict[str, Any]) -> Path:
    if args.get("backups"):
        return Path(str(args["backups"]))
    return Path.home() / "code" / "osiris" / "backups"


def _backup_deploy_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "deploy"


def _backup_timer_calendar(unit: str) -> str | None:
    """The unit's own `OnCalendar=` line, read straight off the shipped `deploy/<unit>`
    file, the SAME file `osiris deploy`'s own install step reinstalls the live timer
    from (scripts/install_prune_timers.sh), so this is the schedule that's actually
    running, not a second guess at it. None when the file doesn't exist or carries no
    such line (never a fabricated schedule)."""
    path = _backup_deploy_dir() / unit
    try:
        text = path.read_text()
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("OnCalendar="):
            return line.removeprefix("OnCalendar=")
    return None


def _vault_the_units_use(unit_dir: Path | None = None) -> str | None:
    """The vault the INSTALLED backup unit names (its `OSIRIS_VAULT` line), read only;
    None when the unit carries none, so the scripts' own default (`~/osiris-vault`)
    stands. A setting moves a unit only at the next deploy: this is what runs now."""
    unit_dir = unit_dir or Path.home() / ".config" / "systemd" / "user"
    try:
        text = (unit_dir / "osiris-backup.service").read_text()
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip().removeprefix("Environment=").strip('"')
        if line.startswith("OSIRIS_VAULT="):
            return line.removeprefix("OSIRIS_VAULT=").replace("%%", "%")
    return None


def _vault_in_use_words(configured: str | None, in_use: str | None) -> str | None:
    """One plain sentence when the settings name a vault the installed units do not
    use yet; nothing when they agree or nothing is configured."""
    if not configured:
        return None
    shipped = str(Path.home() / "osiris-vault")
    now = in_use or shipped
    if Path(now) == Path(configured):
        return None
    return (f"The vault is set to {configured}, but the backup timers still work in {now}"
            ": they change at the next deploy. Nothing is moved.")


async def _backup_timer_live_state(unit: str) -> dict[str, Any]:
    """Best-effort LIVE last/next-run off `systemctl --user show`, UNAVAILABLE, not
    fabricated, the moment this isn't running on a box with that unit installed (CI, a
    dev worktree, systemd absent entirely): same "unavailable, not silent" law
    `_fn_fleet_live_agents` already holds, an empty dict rather than a raised
    exception or a fake timestamp."""
    from src.orchestrator import programs

    try:
        out = await programs.printed(
            "systemctl", "--user", "show", unit,
            "-p", "LastTriggerUSec", "-p", "NextElapseUSecRealtime", "-p", "ActiveState",
            limit=5.0)
    except (OSError, TimeoutError):
        return {}
    fields: dict[str, str] = {}
    for line in out.decode().splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            fields[k] = v
    out_state: dict[str, Any] = {}
    if fields.get("ActiveState"):
        out_state["active_state"] = fields["ActiveState"]
    last = fields.get("LastTriggerUSec")
    if last and last not in ("n/a", "0"):
        out_state["last_trigger"] = last
    nxt = fields.get("NextElapseUSecRealtime")
    if nxt and nxt not in ("n/a", "0"):
        out_state["next_elapse"] = nxt
    return out_state


async def _fn_backup_status(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """THE BACKUP PANEL'S READ HALF: a Function, not an op-tree, an earlier scope report
    found this whole domain has no graph object to `select` over at all; every fact here
    is a live process/filesystem read (dumps, base backups, WAL segments, the ladder's
    own manifest-mail state, disk headroom, the 5 systemd timers), never a
    `winning_props` assertion. Every section wraps an EXISTING definition rather than
    re-deriving it, `_compute_plans`/`find_clear_manifest` are osiris_prune_ladder.py's
    own scan-and-plan step (the same one --manifest/--apply-if-clear run), `has_room` is
    osiris_disk_guard.py's own margin check, so a panel reading this can never drift
    from what the timers actually do. Read-only, no writes, the write path is its own
    piece.

    Each section degrades independently ({"error": ...}, `_fn_fleet_live_agents`'s own
    law: unavailable, not silent, never a fake row) so one missing directory or a
    systemd-less box (CI, a dev worktree) still returns every OTHER section intact,
    `args.vault`/`args.backups` are optional overrides (str paths) a test points at a
    tmp_path instead of the real production paths, the same opt-in-args discipline
    `select`'s own `scope` uses.

    THE SETTINGS LAYER's OWN SETTINGS (backup_settings.py) are folded in read-only here:
    `schedule` stays the LIVE shipped value (what's actually running, off the
    deploy/*.timer file); `configured_schedule` is the operator's own written override,
    if any, None until deploy's own timer-install step regenerates the unit from it, so
    a caller can tell "set" from "took effect" instead of the two being silently
    conflated."""
    from datetime import UTC as _UTC
    from datetime import datetime as _datetime

    from scripts.osiris_disk_guard import has_room
    from scripts.osiris_prune_ladder import _compute_plans, find_clear_manifest, plan_prune

    from src.orchestrator.backup_settings import get_backup_settings

    try:
        settings = await get_backup_settings(pool) if pool is not None else None
    except Exception:  # noqa: BLE001 - configured overrides are a nice-to-have on top of
        # the live reads below, never a reason to blank the whole panel
        settings = None

    vault = Path(str(settings["vault_path"])) if (settings and settings.get("vault_path")
                                                   and not args.get("vault")) \
        else _backup_vault_path(args)
    backups_dir = _backup_backups_path(args)
    sched_overrides = (settings or {}).get("timer_schedules", {}) or {}

    now = _datetime.now(_UTC)

    timers: list[dict[str, Any]] = []
    for unit, label in _BACKUP_TIMER_UNITS:
        row: dict[str, Any] = {"unit": unit, "label": label,
                               "schedule": _backup_timer_calendar(unit),
                               "configured_schedule": sched_overrides.get(unit)}
        row.update(await _backup_timer_live_state(unit))
        timers.append(row)

    # THE NIGHTLY RUNS THAT DID NOT HAPPEN ON TIME: the box sleeps, a timer catches up when it
    # wakes and a worker job is simply lost; this says which, from each job's own last run.
    try:
        from src.orchestrator.missed_runs import section as missed_section

        extra_timers: list[dict[str, Any]] = []
        for unit, label in (("osiris-cleanup.timer", "the daily clean-up of old files"),
                            ("osiris-pg-autotune.timer", "the daily tuning of the database"),
                            ("osiris-pitr-drill.timer", "the weekly trial restore of the database"),
                            ("osiris-envelope-check.timer", "the daily check of the vault keys")):
            extra_timers.append({"unit": unit, "label": label,
                                 "schedule": _backup_timer_calendar(unit),
                                 **(await _backup_timer_live_state(unit))})
        missed_out: dict[str, Any] = await missed_section(
            pool, timers + extra_timers, now=_datetime.now().astimezone())
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        missed_out = {"error": f"missed-run check unavailable: {type(exc).__name__}"}

    try:
        plans, chain_plan, wal_plan, legacy_plan = _compute_plans(backups_dir, vault)
        dumps = plans["vault"]["keep"] + plans["vault"]["remove"]
        basebackups = (plans["vault/basebackups"]["keep"]
                       + plans["vault/basebackups"]["remove"])
        newest_dump = max(dumps, key=lambda f: f.when) if dumps else None
        newest_base = max(basebackups, key=lambda f: f.when) if basebackups else None
        vault_section: dict[str, Any] = {
            "dumps": {"count": len(dumps),
                      "newest_at": newest_dump.when.isoformat() if newest_dump else None,
                      "newest_size_bytes": newest_dump.size_bytes if newest_dump else None},
            "base_backups": {"count": len(basebackups),
                             "newest_at": newest_base.when.isoformat() if newest_base else None},
            # files whose name stamp the clock does not back: the prune ladder never removes them
            "held_files": [f"{Path(f.path).name}: {f.held}" for f in dumps + basebackups
                           if f.held],
            "wal_segments_kept": len(wal_plan["keep"]),
            "wal_segments_prunable": len(wal_plan["remove"]),
        }
    except Exception:  # noqa: BLE001 - a missing/unreadable vault is UNAVAILABLE, not a
        # crash that blanks every other section (disk/manifest/timers stay independent)
        vault_section = {"error": f"vault scan unavailable ({vault})"}
        newest_dump = None
    _pending = _vault_in_use_words((settings or {}).get("vault_path"), _vault_the_units_use())
    if _pending:
        vault_section["not_in_use_yet"] = _pending

    try:
        free = __import__("shutil").disk_usage(vault).free
        disk_section: dict[str, Any] = {"free_bytes": free, "free_gb": round(free / 1024**3, 2)}
        if newest_dump is not None:
            disk_section["last_dump_size_bytes"] = newest_dump.size_bytes
            disk_section["headroom_ok"] = has_room(free, newest_dump.size_bytes)
    except Exception:  # noqa: BLE001 - see vault_section above
        disk_section = {"error": f"disk usage unavailable ({vault})"}

    try:
        # the ladder's own tier windows are Python default-argument constants today
        # (per an earlier scope report's finding), read straight off `plan_prune`'s
        # signature rather than a second, hand-copied set of numbers that could drift
        # from them.
        import inspect

        params = inspect.signature(plan_prune).parameters
        ladder_section: dict[str, Any] = {
            "hot_window_hours": params["hot_window"].default.total_seconds() / 3600,
            "daily_window_days": params["daily_window"].default.days,
            "weekly_window_days": params["weekly_window"].default.days,
            "configurable": False,  # a future settings piece's job, not yet a
                                     # written setting anywhere
        }
    except Exception:  # noqa: BLE001
        ladder_section = {"error": "ladder tiers unavailable"}

    try:
        manifest_id, manifest_reason = await find_clear_manifest()
        manifest_section: dict[str, Any] = {"clear_to_apply": manifest_id is not None,
                                            "reason": manifest_reason}
    except Exception:  # noqa: BLE001 - a DB hiccup here must not blank the rest of the panel
        manifest_section = {"error": "manifest state unavailable"}

    # THE OPPORTUNISTIC OFFLOAD RUNNER wired this up for real: `offload_targets`
    # (backup_settings.py, presence already computed per-target above) merged with
    # `offload_runner.offload_receipts()`'s own local receipt file
    # (last_successful_offload/last_attempt_at/last_error per target name), a live
    # filesystem read, same as every other section of this Function, never a
    # settings write. `offbox_repositories` stays for one release
    # (backup_settings.py's own deprecation note) but is no longer this section's
    # primary field.
    try:
        from src.orchestrator.offload_runner import offload_receipts, recent_attempts

        receipts = offload_receipts()
        attempts = recent_attempts(limit=5)
    except Exception:  # noqa: BLE001 - see vault_section above: unavailable, never a crash
        receipts = {}
        attempts = []
    offload_targets = list((settings or {}).get("offload_targets", []) or [])
    try:
        from src.orchestrator.settings_service import settings_with_overlay

        offload_stale_days = int(
            (await settings_with_overlay(pool)).osiris_offload_stale_days) if pool else 7
    except Exception:  # noqa: BLE001 - the limit is display only: fall back to the default
        offload_stale_days = 7
    from src.orchestrator.offload_staleness import annotate_target

    for t in offload_targets:
        if isinstance(t, dict) and isinstance(t.get("name"), str):
            t.update(receipts.get(t["name"], {}))
            t.update(annotate_target(t, now=now, stale_days=offload_stale_days))
    offbox_section = {
        "wired": True,
        "offload_targets": offload_targets,
        # backups that finished but could not read some files (restic exit 3): kept visible here
        # until a later backup comes through clean
        # the newest few restic attempts, newest first (the receipts hold only the latest state)
        "recent_attempts": attempts,
        "warnings": [f"{t['name']}: {t['last_note']}" for t in offload_targets
                     if isinstance(t, dict) and t.get("last_note") and t.get("name")],
        "repositories": (settings or {}).get("offbox_repositories", []) or [],
    }
    # The weekly point-in-time restore drill has its own timer; report what systemd says about
    # it (the same live read the backup timers use), not a constant. No receipt is persisted.
    pitr_unit = "osiris-pitr-drill.timer"
    pitr_live = await _backup_timer_live_state(pitr_unit)
    try:
        from scripts.osiris_pitr_drill import read_result as _pitr_result

        pitr_result = _pitr_result()
    except Exception:  # noqa: BLE001 - one section never blanks the panel
        pitr_result = None
    pitr_section: dict[str, Any] = {
        "wired_to_a_timer": pitr_live.get("active_state") == "active",
        "unit": pitr_unit,
        "schedule": _backup_timer_calendar(pitr_unit),
        **pitr_live,
        "last_result": pitr_result,
        "note": (
            "scripts/osiris_pitr_drill.py runs from its weekly timer"
            + ("" if pitr_live else "; timer state unreadable here (no systemd)")
            + ("; its last result is saved" if pitr_result
               else "; no result saved yet (it is saved after the next weekly run)")),
    }

    # THE KEY ENVELOPE: who the vault key is sealed to, when each recipient last proved it opens
    # it, and the envelope's own structural check. Read-only: nothing is opened or touched.
    try:
        from src.ingest.soul_envelope import envelope_check, envelope_recipients
        from src.orchestrator.envelope_drill import envelope_section

        envelope_out: dict[str, Any] = envelope_section(
            envelope_recipients, envelope_check, now=now)
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        envelope_out = {"error": f"envelope status unavailable: {type(exc).__name__}"}

    # WHAT IS WAITING ONLY ON THE OPERATOR BEING PHYSICALLY THERE (osiris at-home): read-only.
    try:
        import asyncio as _asyncio

        from src.orchestrator import at_home

        home = await _asyncio.to_thread(
            at_home.checklist, await at_home.real_sources(pool))
        at_home_out: dict[str, Any] = {
            "pending": home["pending"], "done": home["done"],
            "items": [{k: i[k] for k in ("key", "title", "status", "why", "command")}
                      for i in home["items"]]}
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        at_home_out = {"error": f"at-home list unavailable: {type(exc).__name__}"}

    # WHAT CAN BE RESTORED, AND FROM WHEN (osiris repo-thin has the map; this never touches the NAS)
    try:
        from src.orchestrator import restore_points

        points_out: dict[str, Any] = await restore_points.live_status(pool, now=now)
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        points_out = {"error": f"restore points unavailable: {type(exc).__name__}"}

    # BACKUP FILES THE LOCAL PRUNE IS KEEPING BECAUSE THE NAS HAS NOT CONFIRMED THEM (read-only)
    try:
        from src.orchestrator import offload_confirm

        held_state = offload_confirm.read_held()
        prune_hold: dict[str, Any] = {
            "waiting": bool(held_state and held_state.get("files")),
            "text": offload_confirm.describe_held(held_state) or
                    "nothing is being kept back for the NAS", "state": held_state}
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        prune_hold = {"error": f"prune hold unavailable: {type(exc).__name__}"}

    # THE DISK/WAL BRAKE: whether the bulk-rewrite jobs are paused right now, and why
    try:
        from src.orchestrator.disk_brake import brake_state

        brake_section: dict[str, Any] = (
            await brake_state(pool) if pool is not None else {"error": "no database"})
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        brake_section = {"error": f"disk/WAL brake unreadable: {exc}"}

    try:
        from src.orchestrator.db_compaction import compaction_status

        compaction_section: dict[str, Any] = (
            await compaction_status(pool) if pool is not None else {"error": "no database"})
    except Exception as exc:  # noqa: BLE001 - one section never blanks the panel
        compaction_section = {"error": f"compaction status unavailable: {exc}"}

    return {
        "as_of": now.isoformat(),
        "timers": timers,
        "vault": vault_section,
        "disk": disk_section,
        "storage_brake": brake_section,
        "compaction": compaction_section,
        "ladder": ladder_section,
        "prune_manifest": manifest_section,
        "pitr_drill": pitr_section,
        "missed_runs": missed_out,
        "envelope": envelope_out,
        "at_home": at_home_out,
        "prune_hold": prune_hold,
        "restore_points": points_out,
        "offbox": offbox_section,
    }


async def _fn_upstream_readers(
    pool: asyncpg.Pool, subject: uuid.UUID | None, args: dict[str, Any]
) -> Any:
    """The upstream-centric read: the cross-object half nothing else covers.
    `credence.upstream_sets` answers "what did this source read before writing?", per
    source. This is the reverse: given `subject` (any object a read-set could have
    pointed at, a Message, a URL-keyed external-source object, or any ordinary object),
    every fact whose writer minted a `possible_upstream` edge naming `subject`, grouped
    by the writing object: "who could plausibly trace to this, and what did they go on
    to assert?"

    This reuses the existing generic composition mechanism (no bespoke MCP tool or REST
    route): seeded as the saved composition `upstream-readers` (DEFAULT_COMPOSITIONS
    below), so `POST /compositions/upstream-readers/run` (body `{"subject": "<id>"}`)
    and MCP `composition(action='run', name='upstream-readers', subject='<id>')` both
    already exist and both call the same `run_composition`. REST and MCP never call each
    other, the same rule every composition here follows, satisfied by the composition
    substrate itself rather than a new one. The "who else read this upstream" UI
    expansion from a property row reuses this identical Function against whichever
    upstream id(s) that row's own source appears in (already fetched client-side via the
    dossier's own `upstream_sets` data), so no separate backend surface is needed.

    `possible_upstream` is overbroad by design (see provenance.py's own docstring: it is
    used only to withhold independence, never to grant it). An edge here means "could
    plausibly trace", never a claim that this exact fact used that exact read; the
    `door`/`read_at` per fact are the edge's own stamped context, not proof of use."""
    if subject is None:
        return {"error": "upstream-readers needs a subject: the upstream object id"}
    rows = await pool.fetch(
        "SELECT ca.object_id, ca.name, ca.value #>> '{}' AS value, ca.source_id, "
        "       ca.confidence, ca.observed_at, "
        "       l.properties->>'door' AS door, l.properties->>'read_at' AS read_at "
        "FROM links l "
        "JOIN current_assertions ca ON ca.object_id = l.from_id AND ca.source_id = l.source_id "
        "WHERE l.to_id = $1 AND l.type = 'possible_upstream' "
        "ORDER BY ca.object_id, ca.name",
        subject,
    )
    if not rows:
        return []
    obj_ids = list({r["object_id"] for r in rows})
    obj_meta = {
        r["id"]: r
        for r in await pool.fetch(
            "SELECT id, type, canonical FROM objects WHERE id = ANY($1::uuid[])", obj_ids)
    }
    label_props = await fetch_label_props(pool, obj_ids)
    groups: dict[uuid.UUID, dict[str, Any]] = {}
    for r in rows:
        oid = r["object_id"]
        if oid not in groups:
            meta = obj_meta.get(oid)
            groups[oid] = {
                # The full id, not the usual 8-char short id (the table-row convention
                # feeds dossier()/recall(), which accept a short id). This Function's
                # own consumer is the "who else read this" UI click-through, which
                # fetches /objects/{id} directly and needs the real uuid.
                "id": str(oid),
                "canonical": meta["canonical"] if meta else None,
                "name": (resolve_label(meta["type"], label_props.get(oid, {}),
                                       meta["canonical"]).label if meta else str(oid)),
                "facts": [],
            }
        groups[oid]["facts"].append({
            "name": r["name"], "value": r["value"], "source_id": r["source_id"],
            "confidence": float(r["confidence"]) if r["confidence"] is not None else None,
            "observed_at": r["observed_at"].isoformat() if r["observed_at"] else None,
            "door": r["door"], "read_at": r["read_at"],
        })
    return list(groups.values())


async def _fn_search_marked(pool: asyncpg.Pool, subject: uuid.UUID | None,
                            args: dict[str, Any]) -> Any:
    """search, with `from_file` on every hit whose record was read from a file: the one place
    the CLI, the MCP tool and the console search all pass through."""
    out = await _fn_search(pool, subject, args)
    hits = out.get("hits") if isinstance(out, dict) else None
    if hits:
        from src.orchestrator import open_format

        marks = await open_format.imported_marks(pool, [h["id"] for h in hits if h.get("id")])
        for h in hits:
            m = marks.get(str(h.get("id")))
            if m is not None:
                h["from_file"] = {**m, "label": open_format.label(m)}
    return out


_FUNCTIONS: dict[str, Function] = {
    "backup_status": _fn_backup_status,
    "upstream_readers": _fn_upstream_readers,
    "coinvest": _fn_coinvest,
    "subject_report": _fn_subject_report,
    "screen_network": _fn_screen,
    "canon": _fn_canon,
    "search": _fn_search_marked,
    "family": _fn_family,
    "family_drift": _fn_family_drift,
    "portfolio": _fn_portfolio,
    "pulse": _fn_pulse,
    "project": _fn_project,
    "project_worktrees": _fn_project_worktrees,
    "lap": _fn_lap,
    "lint": _fn_lint,
    "roadmap_open": _fn_roadmap_open,
    "desk_decisions": _fn_desk_decisions,
    "echoes": _fn_echoes,
    "wall": _fn_wall,
    "practices": _fn_practices,
    "fleet_live_agents": _fn_fleet_live_agents,
    "fleet_pulse_line": _fn_fleet_pulse_line,
    "fleet_live": _fn_fleet_live,
    "mail_overview": _fn_mail_overview,
    "mail_threads": _fn_mail_threads,
    "overhead": _fn_overhead,
    "desk_overview": _fn_desk_overview,
    "desk_project": _fn_desk_project,
    "triage": _fn_triage,
    "closure_health": _fn_closure_health,
    "reference_catalog": _fn_reference_catalog,
    "census": _fn_census,
    "obligation_backlog": _fn_obligation_backlog,
}

# Functions that brief the whole project rather than anchor on one entity, no subject needed.
# `project` is here too: it drills into one repo, taken from the focused subject or `args.repo`,
# so it must run without a bound subject (it returns a "focus a repo" note if given neither).
# Note: `projects`, `briefing`, `decisions` are gone as Functions, they decomposed into pure
# op-trees (a `table`, a `sections`, a `sections`+show-original, see DEFAULT_COMPOSITIONS):
# opinion turned into primitives the user owns.
# `lap` anchors on args.ref or the subject; `lint` audits the whole graph, no anchor at all.
# `triage` is the same shape as `lint`, census/buckets both scope via `args`, never a subject.
_SUBJECT_FREE = {"canon", "search", "family", "family_drift", "portfolio", "pulse", "project",
                 "lap", "lint", "echoes", "wall", "desk_decisions", "practices",
                 "fleet_live_agents", "fleet_pulse_line", "fleet_live", "mail_overview",
                 "mail_threads", "overhead", "desk_overview", "desk_project", "triage",
                 "closure_health", "reference_catalog", "census", "obligation_backlog",
                 "project_worktrees", "backup_status"}


def list_functions() -> list[str]:
    """The registered Functions a composition may reference (the authoring channel reads
    this to know what's beyond the closed op set)."""
    return sorted(_FUNCTIONS)


# Guardrails adopted from Palantir's Object Set API (load-tested, not arbitrary).
MAX_TRAVERSE_HOPS = 3
MAX_AGGREGATE_DIMS = 3
# `group`'s own cap matches aggregate's own dimension cap, not arbitrary: arc->status->owner
# (roadmap's real depth) is exactly 3.
MAX_GROUP_DEPTH = 3


@dataclass
class Result:
    """A composition's output: an object set, a value list, or aggregate rows."""

    kind: str  # "objects" | "values" | "rows" | "data"
    objects: list[uuid.UUID] = field(default_factory=list)
    values: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    data: Any = None  # a Function's native output (list/dict), opaque to the ops
    # `object_cols`: set by `select`'s `scope` path only. Tells `_package`/`object_items` to
    # also carry `status`/`created_at` (objects-table columns, not winning_props assertions)
    # for a caller that needs them, e.g. browse's own keyset Load More cursor. False (every
    # other producer of an "objects" Result) is unchanged.
    object_cols: bool = False
    # When each object last moved (newest assertion or link), set by a `moved` sort only.
    moved: dict[uuid.UUID, datetime] = field(default_factory=dict)
    # `select` with scope.context: each item also says who made it and in which project, and
    # carries the title every line has
    with_context: bool = False
    lines: bool = False   # only what a line of the table shows


# `group`'s body evaluates against "this partition's members", threaded the same way
# `_ACL_CALLER` already threads the reflection ACL through nested `_eval` calls (a contextvar,
# not a new parameter on every op handler): a nested `group`'s own `{"op":"these"}` shadows the
# outer one, exactly the lexical scoping a reader expects. Holds the partition's own raw
# `Result` (the function-output-re-entering-the-op-tree case), not just a bare UUID list, so a
# Function-sourced partition (kind="rows") nests `group`/`order`/`take` under its own body
# exactly like an object-sourced one (kind="objects"), no second leaf type needed.
_THESE: ContextVar[Result | None] = ContextVar("_THESE", default=None)
_GROUP_DEPTH: ContextVar[int] = ContextVar("_GROUP_DEPTH", default=0)


def _coerce(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


def _num(v: Any) -> float | None:
    """Best-effort numeric coercion for ordering/aggregation; None if not a number."""
    if isinstance(v, bool):  # bool is an int subclass, exclude it
        return None
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", "").strip())
        except ValueError:
            return None
    return None


async def _props(pool: asyncpg.Pool, oid: uuid.UUID) -> dict[str, str]:
    # The current value of each property is the winning assertion across sources, resolved
    # by evidence grade first (constitution #5: SELF_DECLARED > ... > DERIVED), then recency,
    # so a fresh DERIVED re-assertion never overrides an older SELF_DECLARED one (a re-opened
    # thread a session already resolved must not win). winning_props (migration 0015) is the
    # one definition of that ordering; every read site calls it, so it can't drift.
    rows = await pool.fetch(
        "SELECT name, value #>> '{}' AS v FROM winning_props(ARRAY[$1]::uuid[])", oid,
    )
    return {r["name"]: r["v"] for r in rows}


async def _props_batch(
    pool: asyncpg.Pool, oids: list[uuid.UUID], names: list[str] | None = None,
) -> dict[uuid.UUID, dict[str, str]]:
    """Batched sibling of `_props`: `winning_props`'s own signature already takes an array
    (`object_items`, line ~4130, already calls it this way), but the `select` op's inner
    loop called `_props` once per object instead, a singleton-array round trip repeated N
    times. Measured live: 2947 active Threads, ~3.07ms/call, the live desk's two
    Thread-scanning sections paying it twice, 2 x 2947 x 3.07ms = 18.1s projected against
    16-17s measured on the console's own `/` route. This is the same resolution rule as
    `_props` (constitution #5, winning_props' own ordering), batched, never a second
    definition of "winning." `_props` itself is unchanged and still used by every other
    call site (`collect`/`focus`/etc.); this fixes only the `select` op's own N+1, scoped
    deliberately: batch the read, do not rewrite the op. Every requested id gets an entry
    (possibly empty), so a caller can `.get(oid)`
    without a fallback for 'never asked'."""
    if not oids:
        return {}
    if names is None:
        rows = await pool.fetch(
            "SELECT object_id, name, value #>> '{}' AS v FROM winning_props($1::uuid[])", oids,
        )
    else:
        # `names`: only the properties the caller will look at. A select over a whole type
        # (100,000 records of one project) read every fact of every record to test one or two
        # of them: ten times the rows, and 300 MB of them held at once.
        rows = await pool.fetch(
            "SELECT object_id, name, value #>> '{}' AS v FROM winning_props($1::uuid[]) "
            "WHERE name = ANY($2::text[])", oids, names)
    out: dict[uuid.UUID, dict[str, str]] = {oid: {} for oid in oids}
    for r in rows:
        out[r["object_id"]][r["name"]] = r["v"]
    return out


def _project_filter_arrays(
    project: list[str] | None,
) -> tuple[list[str] | None, list[str] | None]:
    """`project` repeats (`&project=a&project=b`) for a multi-repo scope pill, the console
    already sends it this way (console.js's applyRepoFilter/objectSetUrl loops SELECTED_REPOS
    onto repeated `&project=` params). This endpoint used to accept only the last one FastAPI
    bound a bare `str | None` to, so a multi-repo selection quietly filtered on whichever repo
    happened to be last in the list, a server-side scoping gap that a capped client-side fetch
    could not fix. Returns parallel (canonical, bare-name) arrays, `None` for an empty
    selection so the SQL's own `IS NULL` no-op branch is unchanged for the common
    single/no-repo case.

    Moved here from app.py as part of the Browse tab extraction: app.py's
    `/objects`/`/objects/counts` and this module's `list_objects_scoped` all need the exact
    same multi-repo matching rule, one definition, not three drifting copies. app.py imports
    this rather than keeping its own nested duplicate."""
    names = [p.strip() for p in (project or []) if p and p.strip()]
    if not names:
        return None, None
    canons = [n if n.startswith("repo:") else f"repo:{n}" for n in names]
    bare = [n[5:] if n.startswith("repo:") else n for n in names]
    return canons, bare


# What belongs to a project, found once as a set (the project's own object, then the things
# linked to it) and not asked of every object in turn: a project reads in a fraction of a second
# instead of several. Nothing is read unless a project is given.
_PROJECT_MEMBERS_CTE_BODY = (
    "proj AS (SELECT id FROM objects WHERE $6::text[] IS NOT NULL "
    "  AND type IN ('SoftwareProject', 'Project') "
    "  AND (canonical = ANY($6::text[]) OR canonical = ANY($7::text[]) "
    "       OR lower(canonical) = ANY(SELECT lower(x) FROM unnest($6::text[]) x))), "
    "members AS ("
    "  SELECT l.from_id AS id FROM links l JOIN proj ON proj.id = l.to_id "
    "   WHERE l.valid_until IS NULL OR l.valid_until > now() "
    "  UNION "
    "  SELECT l.to_id AS id FROM links l JOIN proj ON proj.id = l.from_id "
    "   WHERE l.valid_until IS NULL OR l.valid_until > now())"
)
_SCOPE_SORTS = ("made", "name", "moved", "kind")
_PROJECT_MEMBERS_CTE = "WITH " + _PROJECT_MEMBERS_CTE_BODY + " "


# How many of the newest events each source (assertions, links by from, links by to) a "last
# moved" page reads on its first try; each retry reads four times as many, up to the cap.
_MOVED_FIRST_WINDOW = 600
_MOVED_LAST_WINDOW = 40_000


async def _list_objects_moved(
    pool: asyncpg.Pool, *, case_id: uuid.UUID | None, types_arr: list[str] | None,
    tokens: list[str] | None, limit: int, exclude_types: list[str] | None,
    proj_canons: list[str] | None, proj_names: list[str] | None, status: str | None,
    before_moved: datetime | None, before_id: uuid.UUID | None, quiet: bool = False,
    among: list[uuid.UUID] | None = None, left_out: str = "",
) -> list[dict[str, Any]]:
    """Objects by when they last moved, newest first, over all rows.

    An object moved when an assertion was written about it or a link was made from or to it.
    Nothing is stored per object: the newest events are read from the end of the time indexes
    (assertions and links, `created_at DESC`), the newest event of each object is kept, and the
    page is the first `limit` of those that pass the filters. A window of the newest K events
    per source is complete only down to its oldest time (`horizon`, the latest of the three
    sources' oldest times); an object last moved at or before the horizon could be missing a
    newer event outside the window, so it is left for a wider window. The keyset is
    (last moved, id): the next page asks for objects whose newest event is older than the last
    row's, and drops those that have a newer one (looked up by object, not by time: the time
    index would read every newer event of all objects for each candidate), so no object
    appears twice. Newest first
    only: the least recently moved cannot be found from the end of an index."""
    edge = uuid.UUID(int=(1 << 128) - 1)
    # a filter that keeps few of the objects (a project, a type) starts with a wider window
    window = _MOVED_FIRST_WINDOW * (10 if proj_canons or types_arr or tokens else 1)
    window = min(window, _MOVED_LAST_WINDOW) if among is None else _MOVED_LAST_WINDOW
    rows: list[Any] = []
    while True:
        rows = await pool.fetch(
            "WITH " + _PROJECT_MEMBERS_CTE_BODY + ", "
            "wa AS (SELECT object_id AS oid, created_at AS t FROM assertions "
            "  WHERE created_at <= COALESCE($8::timestamptz, 'infinity') "
            "  ORDER BY created_at DESC LIMIT $11), "
            "wf AS (SELECT from_id AS oid, created_at AS t FROM links "
            "  WHERE created_at <= COALESCE($8::timestamptz, 'infinity') "
            "  ORDER BY created_at DESC LIMIT $11), "
            "wt AS (SELECT to_id AS oid, created_at AS t FROM links "
            "  WHERE created_at <= COALESCE($8::timestamptz, 'infinity') "
            "  ORDER BY created_at DESC LIMIT $11), "
            "horizon AS (SELECT GREATEST("
            "  (SELECT CASE WHEN count(*) = $11 THEN min(t) END FROM wa), "
            "  (SELECT CASE WHEN count(*) = $11 THEN min(t) END FROM wf), "
            "  (SELECT CASE WHEN count(*) = $11 THEN min(t) END FROM wt)) AS t), "
            "m AS (SELECT oid, max(t) AS t FROM ("
            "  SELECT * FROM wa UNION ALL SELECT * FROM wf UNION ALL SELECT * FROM wt) e "
            "  GROUP BY oid), "
            "cand AS MATERIALIZED ("
            "SELECT o.id, o.type, o.canonical, o.status, o.created_at, m.t AS last_moved "
            "FROM m JOIN objects o ON o.id = m.oid "
            "WHERE o.status NOT IN ('archived','merged','retired') "
            "  AND ($10::text IS NULL OR o.status = $10) "
            "  AND ((SELECT t FROM horizon) IS NULL OR m.t > (SELECT t FROM horizon)) "
            "  AND ($8::timestamptz IS NULL OR (m.t, o.id) < ($8, COALESCE($9, $12::uuid))) "
            "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
            "        WHERE co.object_id = o.id AND co.case_id = $1)) "
            "  AND ($2::text[] IS NULL OR o.type = ANY($2::text[])) "
            "  AND ($5::text[] IS NULL OR NOT (o.type = ANY($5::text[]))) "
            "  AND ($6::text[] IS NULL OR (o.canonical = ANY($6::text[]) "
            "        OR o.canonical = ANY($7::text[]) OR o.id IN (SELECT id FROM members))) "
            "  AND ($3::text[] IS NULL OR NOT EXISTS ("
            "        SELECT 1 FROM unnest($3::text[]) AS tok "
            "        WHERE o.canonical NOT ILIKE '%' || tok || '%' "
            "          AND NOT EXISTS (SELECT 1 FROM current_assertions a "
            "             WHERE a.object_id=o.id "
            "             AND a.name IN ('name','summary','title','rationale') "
            "             AND a.value #>> '{}' ILIKE '%' || tok || '%'))) "
            + (QUIET_SQL if quiet else "") + left_out
            + (" AND o.id = ANY($13::uuid[]) " if among is not None else "") +
            "ORDER BY m.t DESC, o.id DESC) "
            # read in the order the CTE holds, stopping at the page: the (costly) look for a
            # newer event runs only on the candidates actually reached
            "SELECT * FROM cand c WHERE $8::timestamptz IS NULL OR ("
            "  NOT EXISTS (SELECT 1 FROM assertions a WHERE a.object_id = c.id "
            "        AND a.created_at + interval '0' > $8) "
            "  AND NOT EXISTS (SELECT 1 FROM links l WHERE l.from_id = c.id "
            "        AND l.created_at + interval '0' > $8) "
            "  AND NOT EXISTS (SELECT 1 FROM links l WHERE l.to_id = c.id "
            "        AND l.created_at + interval '0' > $8)) "
            "LIMIT $4",
            case_id, types_arr, tokens, limit, exclude_types, proj_canons, proj_names,
            before_moved, before_id, status, window, str(edge),
            *([among] if among is not None else []),
        )
        if len(rows) >= limit or window >= _MOVED_LAST_WINDOW:
            return [dict(r) for r in rows]
        # widen by how short the page fell: the share kept so far says how far to read
        window = min(_MOVED_LAST_WINDOW, window * min(64, max(4, 2 * limit // max(len(rows), 1))))


# `quiet`: what a person reads in a table: no automatic notice of the system (a message with the
# event mark, as the messages page leaves them out), and an agent only as the one that holds a
# seat now (one under its living name, not every generation it made of itself). Alias `o`.
QUIET_SQL = (
    " AND NOT (o.type = 'Message' AND o.canonical ~ '^message:[0-9]+$' AND EXISTS ("
    "   SELECT 1 FROM fleet_messages fm WHERE fm.event AND fm.id = CASE "
    "   WHEN o.canonical ~ '^message:[0-9]+$' THEN substring(o.canonical from 9)::bigint END)) "
    " AND (o.type <> 'Agent' OR EXISTS (SELECT 1 FROM links hl WHERE hl.from_id = o.id "
    "   AND hl.type = 'holds' AND (hl.valid_until IS NULL OR hl.valid_until > now()))) "
)
# and no closed work and no note of a program, unless it is asked for
OPEN_SQL = f" AND NOT {closed_sql('o')} AND NOT {machine_handoff_sql('o')} "


def _left_out_sql(closed: bool, programs: bool) -> str:
    """What a scope leaves out: `closed` is the closed work of people and agents, `programs` the
    notes of programs: the closed ones, and the handoffs that a hook wrote."""
    if closed and programs:
        return ""
    if not closed and not programs:
        return OPEN_SQL
    note = closed_note_sql("o")
    if closed:
        return f" AND NOT {note} AND NOT {machine_handoff_sql('o')} "
    return f" AND (NOT {closed_sql('o')} OR {note}) "



# A word that more things than this have is a common one: the newest page is full of it soon, so it
# is looked for row by row. A rarer one is looked up in the indexes of words.
_COMMON_WORD = 2000
_COMMON_FOR = 600.0                    # seconds before a common word is counted again
_common_words: dict[str, float] = {}   # which only says how it is looked for, never what is found


async def _ids_with_words(
    pool: asyncpg.Pool, tokens: list[str] | None,
) -> tuple[list[uuid.UUID] | None, list[str] | None]:
    """The things that have every rare word of a filter (None where no word is rare), and the words
    that are left to look for row by row. The same places are read either way."""
    found: set[uuid.UUID] | None = None
    left: list[str] = []
    for tok in tokens or []:
        word, now = tok.lower(), time.monotonic()
        # the index holds three letters at a time; and a common word is not counted for every page
        if len(tok) < 3 or now - _common_words.get(word, -_COMMON_FOR) < _COMMON_FOR:
            left.append(tok)
            continue
        rows = await pool.fetch(
            "(SELECT a.object_id AS id FROM current_assertions a WHERE a.is_current "
            "  AND a.name IN ('name', 'summary', 'title', 'rationale') "
            "  AND a.value #>> '{}' ILIKE $1 LIMIT $2) "
            "UNION ALL (SELECT id FROM objects WHERE canonical ILIKE $1 LIMIT $2)",
            f"%{tok}%", _COMMON_WORD)
        if len(rows) >= _COMMON_WORD:
            if len(_common_words) >= 500:
                _common_words.clear()
            _common_words[word] = now
            left.append(tok)
            continue
        ids = {r["id"] for r in rows}
        found = ids if found is None else found & ids
    return (None if found is None else list(found)), (left or None)


async def _apart(pool: asyncpg.Pool, which: Any) -> list[uuid.UUID] | None:
    """`apart` of a scope: "unfiled" is what belongs to no project, "upkeep" what was made for
    upkeep and belongs to none; the two the map says it does not draw."""
    if which not in ("unfiled", "upkeep"):
        return None
    from src.orchestrator.global_map import apart
    return await apart(pool, upkeep=which == "upkeep")


async def list_objects_scoped(
    pool: asyncpg.Pool,
    *,
    case_id: uuid.UUID | None = None,
    object_type: str | None = None,
    object_types: list[str] | None = None,
    status: str | None = None,
    q: str | None = None,
    exclude_types: list[str] | None = None,
    project: list[str] | None = None,
    limit: int = 100,
    before_created_at: datetime | None = None,
    before_id: uuid.UUID | None = None,
    sort: str | None = None,
    descending: bool = True,
    before_name: str | None = None,
    before_moved: datetime | None = None,
    quiet: bool = False,
    left_out: str = "",
    since: datetime | None = None,
    only: list[uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    """The shared object-listing query, extracted so there is one definition and one test
    suite over both callers: case/project scoping (multi-repo, case-insensitive, matching
    either the object's own canonical or a project it's in_repo-linked to), word-order-proof
    search tokens (<=6, every token must match somewhere in canonical or a
    name/summary/title/rationale assertion), an exclude_types filter, and keyset pagination
    (before_created_at/before_id; OFFSET paging would re-sort the whole table per page). This
    is the exact SQL app.py's `/objects` route ran inline before this extraction,
    parameterized and moved here so `select`'s own new opt-in args
    (project/case_id/q/exclude_types/cursor) and `/objects` itself share one implementation
    instead of two that can drift.

    The table filter query shape: `object_types` is the multi-select sibling of the legacy
    singular `object_type`, a caller may pass either (never both meaningfully; `object_types`
    wins when both are given), matching the browse table's own multi-pill type-filter bar.
    `status`, when given, is an extra equality narrowing layered on top of, never a
    replacement for, the unconditional "not a terminal status" rule below (matching every
    existing `/objects` caller byte-for-byte when `status` is omitted, byte-identical to
    today).
    Returns raw rows ({id, type, canonical, status, created_at}), no name/display_label,
    presentation (resolve_label/disambiguate_labels) stays each caller's own concern,
    unchanged from today."""
    tokens = (q.split()[:6] if q else None) or None
    types_arr = list(object_types) if object_types else ([object_type] if object_type else None)
    if project:
        from src.orchestrator.object_kinds import expand_systems
        project = await expand_systems(pool, project)   # a system's name: all its projects
    proj_canons, proj_names = _project_filter_arrays(project)
    if only is not None and sort is None:
        sort = "made"       # the plain listing has no place for a list of things
    if sort == "moved":
        return await _list_objects_moved(
            pool, case_id=case_id, types_arr=types_arr, tokens=tokens, limit=limit,
            exclude_types=exclude_types, proj_canons=proj_canons, proj_names=proj_names,
            status=status, before_moved=before_moved, before_id=before_id, quiet=quiet,
            among=only, left_out=left_out)
    quiet_sql = (QUIET_SQL if quiet else "") + left_out
    if sort in ("made", "name", "kind"):
        # Sorted by the server over ALL rows (no cap per kind): by when it was made or by its
        # name, with a keyset key (made: created_at then id; name: canonical then id) so the
        # next page starts where this one ended.
        col, op = ("created_at" if sort == "made" else "canonical"), ("<" if descending else ">")
        way = "DESC" if descending else "ASC"
        key_value = "$8" if sort == "made" else "$11"
        kind = "timestamptz" if sort == "made" else "text"
        edge = str(uuid.UUID(int=(1 << 128) - 1 if descending else 0))  # where the key starts
        if sort == "kind":
            # by the kind's own word, and inside a kind the newest first (the keyset has two
            # directions, so it is written out)
            far = str(uuid.UUID(int=(1 << 128) - 1))
            keyset = (f"($11::text IS NULL OR o.type {op} $11 OR (o.type = $11 AND "
                      f"(o.created_at, o.id) < (COALESCE($8, 'infinity'::timestamptz), "
                      f"COALESCE($9, '{far}'::uuid))))")
            order = f"o.type {way}, o.created_at DESC, o.id DESC"
        else:
            keyset = (f"({key_value}::{kind} IS NULL OR (o.{col}, o.id) {op} "
                      f"({key_value}, COALESCE($9, '{edge}'::uuid)))")
            order = f"o.{col} {way}, o.id {way}"
        if quiet and types_arr and "Agent" in types_arr and (
                set(types_arr) <= {"Agent", "Seat", "Person"}):
            # of the agents only those with a seat are shown, a few of tens of thousands: start
            # from them instead of going through all, and look for the words in these few
            ids: list[uuid.UUID] | None = [r["id"] for r in await pool.fetch(
                "SELECT from_id AS id FROM links WHERE type = 'holds' "
                "  AND (valid_until IS NULL OR valid_until > now()) "
                "UNION SELECT id FROM objects WHERE type = ANY($1::text[]) AND type <> 'Agent'",
                types_arr)]
        else:
            ids, tokens = await _ids_with_words(pool, tokens)
        if only is not None:    # these things and no others
            ids = only if ids is None else list(set(only) & set(ids))
        among = " AND o.id = ANY($13::uuid[])" if ids is not None else ""
        rows = await pool.fetch(
            _PROJECT_MEMBERS_CTE + "SELECT id, type, canonical, status, created_at FROM objects o "
            "WHERE status NOT IN ('archived','merged','retired') "
            "  AND ($10::text IS NULL OR o.status = $10) "
            "  AND ($8::timestamptz IS NULL OR $8::timestamptz IS NOT NULL) "
            "  AND ($11::text IS NULL OR $11::text IS NOT NULL) "
            "  AND ($12::timestamptz IS NULL OR o.created_at > $12) "
            "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
            "        WHERE co.object_id = o.id AND co.case_id = $1)) "
            "  AND ($2::text[] IS NULL OR type = ANY($2::text[])) "
            "  AND ($5::text[] IS NULL OR NOT (type = ANY($5::text[]))) "
            "  AND ($6::text[] IS NULL OR (o.canonical = ANY($6::text[]) "
            "        OR o.canonical = ANY($7::text[]) OR o.id IN (SELECT id FROM members))) "
            "  AND ($3::text[] IS NULL OR NOT EXISTS ("
            "        SELECT 1 FROM unnest($3::text[]) AS tok "
            "        WHERE o.canonical NOT ILIKE '%' || tok || '%' "
            "          AND NOT EXISTS (SELECT 1 FROM current_assertions a "
            "             WHERE a.object_id=o.id "
            "             AND a.name IN ('name','summary','title','rationale') "
            "             AND a.value #>> '{}' ILIKE '%' || tok || '%'))) "
            f"  {among} AND {keyset} {quiet_sql}"
            f"ORDER BY {order} LIMIT $4",
            case_id, types_arr, tokens, limit, exclude_types, proj_canons, proj_names,
            before_created_at, before_id, status, before_name, since,
            *([ids] if ids is not None else []),
        )
        return [dict(r) for r in rows]
    if before_created_at is not None:
        rows = await pool.fetch(
            _PROJECT_MEMBERS_CTE + "SELECT id, type, canonical, status, created_at FROM objects o "
            "WHERE status NOT IN ('archived','merged','retired') "
            "  AND ($10::text IS NULL OR o.status = $10) "
            "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
            "        WHERE co.object_id = o.id AND co.case_id = $1)) "
            "  AND ($2::text[] IS NULL OR type = ANY($2::text[])) "
            "  AND ($5::text[] IS NULL OR NOT (type = ANY($5::text[]))) "
            "  AND ($6::text[] IS NULL OR ("
            "        o.canonical = ANY($6::text[]) OR o.canonical = ANY($7::text[]) "
            "        OR o.id IN (SELECT id FROM members)"
            "      )) "
            "  AND ($3::text[] IS NULL OR NOT EXISTS ("
            "        SELECT 1 FROM unnest($3::text[]) AS tok "
            "        WHERE o.canonical NOT ILIKE '%' || tok || '%' "
            "          AND NOT EXISTS (SELECT 1 FROM current_assertions a "
            "             WHERE a.object_id=o.id "
            "             AND a.name IN ('name','summary','title','rationale') "
            "             AND a.value #>> '{}' ILIKE '%' || tok || '%'))) "
            "  AND (o.created_at, o.id) < "
            "      ($8, COALESCE($9, '00000000-0000-0000-0000-000000000000'::uuid)) "
            "ORDER BY created_at DESC, id DESC LIMIT $4",
            case_id, types_arr, tokens, limit, exclude_types, proj_canons, proj_names,
            before_created_at, before_id, status,
        )
    else:
        rows = await pool.fetch(
            "WITH " + _PROJECT_MEMBERS_CTE_BODY + ", scoped_objects AS ("
            "  SELECT id, type, canonical, status, created_at,"
            "         ROW_NUMBER() OVER ("
            "           PARTITION BY type ORDER BY created_at DESC) as type_rn "
            "  FROM objects o "
            "  WHERE status NOT IN ('archived','merged','retired') "
            "    AND ($8::text IS NULL OR o.status = $8) "
            "    AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
            "          WHERE co.object_id = o.id AND co.case_id = $1)) "
            "    AND ($2::text[] IS NULL OR type = ANY($2::text[])) "
            "    AND ($5::text[] IS NULL OR NOT (type = ANY($5::text[]))) "
            "    AND ($6::text[] IS NULL OR ("
            "          o.canonical = ANY($6::text[]) OR o.canonical = ANY($7::text[]) "
            "          OR o.id IN (SELECT id FROM members)"
            "        )) "
            "    AND ($3::text[] IS NULL OR NOT EXISTS ("
            "          SELECT 1 FROM unnest($3::text[]) AS tok "
            "          WHERE o.canonical NOT ILIKE '%' || tok || '%' "
            "            AND NOT EXISTS (SELECT 1 FROM current_assertions a "
            "               WHERE a.object_id=o.id "
            "               AND a.name IN ('name','summary','title','rationale') "
            "               AND a.value #>> '{}' ILIKE '%' || tok || '%'))) "
            ") "
            "SELECT id, type, canonical, status, created_at "
            "FROM scoped_objects "
            "WHERE type_rn <= (CASE WHEN $2::text[] IS NOT NULL THEN $4 ELSE 300 END) "
            "ORDER BY created_at DESC LIMIT $4",
            case_id, types_arr, tokens, limit, exclude_types, proj_canons, proj_names, status,
        )
    return [dict(r) for r in rows]


def _distinct[T](values: list[T]) -> list[T]:
    seen: set[T] = set()
    out: list[T] = []
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _setop[T](op: str, lists: list[list[T]]) -> list[T]:
    """Union (concat+dedup) or intersect, preserving the first set's order."""
    if not lists:
        return []
    if op == "intersect":
        common = set(lists[0]).intersection(*(set(x) for x in lists[1:]))
        return [x for x in _distinct(lists[0]) if x in common]
    return _distinct([x for lst in lists for x in lst])


def _row_action_arg(row: dict[str, Any], spec: dict[str, Any]) -> Any:
    """One arg's value for a `row_actions` (plural) template: exactly one of `{"literal":
    v}` (a caller-given constant, e.g. `because: "operator: done"`) or `{"property": p}`
    (`row.get(p)`, a Function's row is already its own facts, no `_props` indirection
    needed; a list-valued property, e.g. a thread-fold's own id list, passes through
    unchanged, no separate bulk-arg primitive required).

    Refuses loudly on either malformed shape, rather than picking a silent winner: both
    keys present is almost certainly a copy-paste mistake with the wrong one live, and a
    quiet precedence there is exactly the kind of bug that survives review because the
    other value looked plausible too. An unknown key is the same class of mistake, a
    KeyError-shaped refusal now beats a None arg the verb accepts silently, where the
    operator only notices when the write does the wrong thing. Deliberately not shared
    with `row_action`'s (singular) own inline resolution, that one is live in production
    and stays untouched; only `row_actions` gets the richer template."""
    unknown = set(spec) - {"literal", "property"}
    if unknown:
        raise ValueError(f"row_actions arg spec has unknown key(s) {sorted(unknown)}: {spec!r}")
    if "literal" in spec and "property" in spec:
        raise ValueError(f"row_actions arg spec has BOTH literal and property: exactly "
                         f"one is required: {spec!r}")
    if "literal" in spec:
        return spec["literal"]
    if "property" in spec:
        return row.get(str(spec["property"]))
    raise ValueError(f"row_actions arg spec needs literal or property: {spec!r}")


async def _eval(pool: asyncpg.Pool, node: dict[str, Any], subject: uuid.UUID | None) -> Result:
    op = node.get("op")

    if op == "subject":
        return Result("objects", objects=[subject] if subject else [])

    if op == "these":
        # The nearest enclosing `group`'s own partition, see _THESE above. Empty outside a
        # group body (never an error: an author testing a fragment standalone gets an empty
        # set, not a crash, same "guess never poisons a real answer" spirit as the rest of
        # this dispatcher). Returns the partition's own Result verbatim, "objects" for a
        # DB-sourced partition, "rows" for a Function-sourced one, so whatever nests under
        # `body` (a further group/order/take/table) sees the same kind it would from any
        # other op.
        return _THESE.get() or Result("objects")

    if op == "select":
        ot = node.get("object_type")
        cp = node.get("canonical_prefix")
        where = node.get("where", []) or []
        # Status filter: the projects composition's own active/all toggle needed a real
        # "all" to filter, and every composition before this shared one hardcoded
        # `status='active'`. This is opt-in, never a silent behavior change: omitted (the
        # default, every caller before this one) resolves to the exact same `['active']`
        # list the old hardcoded clause always produced, so an untouched composition's
        # result is byte-identical. `"any"` lifts the filter entirely (NULL array = no AND
        # clause); an explicit list narrows to exactly those statuses (e.g.
        # `["active","retired"]`).
        raw_status = node.get("status")
        statuses: list[str] | None
        if raw_status is None:
            statuses = ["active"]
        elif raw_status == "any":
            statuses = None
        elif isinstance(raw_status, list):
            statuses = [str(s) for s in raw_status]
        else:
            statuses = [str(raw_status)]
        # Subject-link filter (browse's click-through): opt-in, same discipline as `status`
        # above. Absent (every composition before this one) or no subject bound (browse's
        # own default, unfiltered top-200 recency) leaves `link_ids` None and the extra AND
        # clause inert, byte-identical old behavior. Given a subject is bound (a
        # row_action's `bind_subject`, the projects->browse drill), narrows to the
        # neighborhood one hop from the subject via that link/direction, same convention
        # `_rollup`/`traverse` already use ("in" = a link pointing into the subject, e.g.
        # in_repo's own object->project direction), so "browse" scoped to a SoftwareProject
        # subject shows exactly the object_count column's own set, not a re-derived notion
        # of "this project's objects."
        subject_link = node.get("subject_link")
        link_ids: list[uuid.UUID] | None = None
        if subject_link and subject is not None:
            ltype = subject_link.get("link_type")
            direction = subject_link.get("direction", "in")
            col_to = "to_id" if direction == "in" else "from_id"
            col_from = "from_id" if direction == "in" else "to_id"
            link_rows = await pool.fetch(
                f"SELECT {col_from} AS n FROM links WHERE {col_to}=$1 "
                "AND ($2::text IS NULL OR type=$2)",
                subject, ltype,
            )
            link_ids = [r["n"] for r in link_rows]
        # Scope: opt-in, same discipline as `status`/`subject_link` above. Absent (every
        # composition before this one) leaves the row fetch exactly as it always was,
        # byte-identical. Given, delegates to `list_objects_scoped` (the same function
        # /objects' own REST route calls, since the earlier extraction) for case/project
        # scoping, word-order-proof search, exclude_types, and keyset pagination, one
        # definition, not a second copy of that SQL drifting inside the op-tree dispatcher.
        # Two things this path does not compose with, documented rather than silently
        # wrong: `canonical_prefix` has no equivalent in list_objects_scoped (ignored on
        # this path, /objects never supported prefix filtering either) and `status`'s own
        # opt-in is superseded by list_objects_scoped's own historical "not a terminal
        # status" rule (matching every /objects caller) rather than combined with it.
        # `subject_link` does still compose (applied as a post-filter below, same as the
        # scope-less path), and `where`/props/neighborhood downstream are untouched either
        # way, only the row fetch itself branches here.
        scope = node.get("scope")
        moved: dict[uuid.UUID, datetime] = {}
        # `is not None`, not truthiness: `scope: {}` is a deliberate opt-in ("use
        # list_objects_scoped, no narrowing beyond its own default rules") a caller like
        # browse sends for its unscoped "All Repos" state. `if scope:` would silently
        # treat an empty dict as absent and fall through to the old branch, losing
        # exclude_types/cursor/object_cols exactly when a caller asked for them the most
        # plainly.
        if scope is not None:
            # A saved composition's spec round-trips through JSON storage, a UUID/datetime
            # in the node arrives back as a plain string, never the Python object a caller
            # constructing the spec programmatically might pass; accept either, same
            # leniency `_row_action_arg`/other opt-in args elsewhere in this dispatcher
            # already extend to a stored spec's own JSON-native types.
            raw_case_id = scope.get("case_id")
            cursor = scope.get("cursor") or {}
            raw_before_created_at = cursor.get("before_created_at")
            raw_before_id = cursor.get("before_id")
            sort = scope.get("sort") if scope.get("sort") in _SCOPE_SORTS else None
            raw_before_moved = cursor.get("before_moved")
            scope_rows = await list_objects_scoped(
                pool,
                sort=sort, descending=scope.get("direction", "desc") != "asc",
                before_name=cursor.get("before_name"), quiet=bool(scope.get("quiet")),
                # looking for words looks in everything
                left_out="" if scope.get("q") else _left_out_sql(
                    scope.get("closed") is not False, scope.get("programs") is not False),
                since=(datetime.fromisoformat(scope["since"]) if scope.get("since") else None),
                before_moved=(datetime.fromisoformat(raw_before_moved)
                              if isinstance(raw_before_moved, str) else raw_before_moved),
                case_id=(uuid.UUID(raw_case_id) if isinstance(raw_case_id, str)
                        else raw_case_id),
                object_type=ot, object_types=scope.get("types"), status=scope.get("status"),
                q=scope.get("q"),
                exclude_types=scope.get("exclude_types"), project=scope.get("project"),
                only=await _apart(pool, scope.get("apart")),
                limit=int(scope.get("limit", 100)),
                before_created_at=(datetime.fromisoformat(raw_before_created_at)
                                   if isinstance(raw_before_created_at, str)
                                   else raw_before_created_at),
                before_id=(uuid.UUID(raw_before_id) if isinstance(raw_before_id, str)
                          else raw_before_id),
            )
            rows = [{"id": r["id"]} for r in scope_rows]
            moved = {r["id"]: r["last_moved"] for r in scope_rows if r.get("last_moved")}
        else:
            # ORDER BY created_at, id: this query carried no order at all, so row order was
            # whatever the planner's physical scan happened to produce, usually insertion
            # order on a quiet local box (a sequential scan with no concurrent writers tends
            # to return heap order), but Postgres never guarantees that, and a
            # shared-container-under-real-load plan (parallel workers, a different scan
            # choice from buffer/lock contention) can and did return rows out of insertion
            # order, which every downstream group/table/collect op then silently inherited
            # as if it were meaningful.
            # `created_at` (indexed by migration 0054) is the deterministic,
            # insertion-order-matching key every caller actually wants; `id` (a random UUID)
            # is only the tiebreaker for two rows sharing one timestamp.
            rows = await pool.fetch(
                "SELECT id FROM objects "
                "WHERE ($3::text[] IS NULL OR status = ANY($3::text[])) "
                "AND ($1::text IS NULL OR type=$1) "
                "AND ($2::text IS NULL OR canonical LIKE $2 || '%') "
                "AND ($4::uuid[] IS NULL OR id = ANY($4::uuid[])) ORDER BY created_at, id",
                ot, cp, statuses, link_ids,
            )
        if scope is not None and link_ids is not None:
            keep = set(link_ids)
            rows = [r for r in rows if r["id"] in keep]
        # The house boundary: a composition selecting Reflections, by type or by an untyped
        # select-all, reads only the caller's own house; the record stays whole, this lens
        # narrows
        if ot in (None, "Reflection"):
            refl = [r["id"] for r in await pool.fetch(
                "SELECT id FROM objects WHERE id = ANY($1::uuid[]) AND type='Reflection'",
                [r["id"] for r in rows])] if ot is None else [r["id"] for r in rows]
            if refl:
                ok = await _visible_reflections(pool, refl, _ACL_CALLER.get())
                hidden = set(refl) - ok
                rows = [r for r in rows if r["id"] not in hidden]
        # `neighborhood` is a dimension, not a property: an object's tree is an in_repo edge,
        # not an assertion. Resolving it here (batched, only when asked for) makes it filterable
        # like any other fact, which is what lets `bundle`'s rows drill straight back into their
        # fruit with no bespoke drill path: select Thread where neighborhood=osiris.
        hoods: dict[Any, dict[str, Any]] = {}
        if any(c.get("property") == NEIGHBORHOOD for c in where):
            hoods = await neighborhoods_of(pool, [r["id"] for r in rows])
        # Batched, not one winning_props round trip per row: the console's own `/` route
        # measured 16-17s from exactly this shape, scanning ~2947 active Threads twice at
        # ~3ms/call. See `_props_batch`.
        wanted = sorted({str(c["property"]) for c in where
                         if c.get("property") not in (None, NEIGHBORHOOD)})
        props_by_id = await _props_batch(pool, [r["id"] for r in rows], wanted)
        out: list[uuid.UUID] = []
        by_hood = bool(hoods) or any(c.get("property") == NEIGHBORHOOD for c in where)
        # a record with none of the properties asked about answers every condition the same
        # way, so ask once instead of once per record
        blank_ok = (not by_hood) and all(
            match_condition(None, c.get("op", "contains"), c.get("value")) for c in where)
        for r in rows:
            facts = props_by_id.get(r["id"], {})
            if not facts and not by_hood:
                if blank_ok:
                    out.append(r["id"])
                continue
            if by_hood:
                facts[NEIGHBORHOOD] = (hoods.get(r["id"]) or {}).get("name", "(no tree)")
            if all(match_condition(facts.get(c.get("property")), c.get("op", "contains"),
                                   c.get("value")) for c in where):
                out.append(r["id"])
        # `object_cols`: a `scope`-driven select is the one path a composition consumer
        # (browse's own Load More) needs `status`/`created_at` back. object_items'
        # packaging normally carries neither (they're objects-table columns, not
        # winning_props assertions, and no caller before this one ever needed them).
        # Flagged on the Result rather than threaded as a new _package parameter every
        # other op would have to pass None for.
        return Result("objects", objects=out, object_cols=scope is not None,
                      moved=moved if scope is not None else {},
                      with_context=bool(scope is not None and scope.get("context")),
                      lines=bool(scope is not None and scope.get("lines")))

    if op == "traverse":
        base = await _eval(pool, node["from"], subject)
        seeds = base.objects
        direction = node.get("direction", "both")
        hops = min(int(node.get("hops", 1)), MAX_TRAVERSE_HOPS)
        ltype = node.get("link_type")
        seen, frontier = set(seeds), set(seeds)
        for _ in range(hops):
            if not frontier:
                break
            ids = list(frontier)
            clause = {
                "out": "from_id = ANY($1::uuid[])",
                "in": "to_id = ANY($1::uuid[])",
            }.get(direction, "(from_id = ANY($1::uuid[]) OR to_id = ANY($1::uuid[]))")
            rows = await pool.fetch(
                "SELECT CASE WHEN from_id = ANY($1::uuid[]) THEN to_id ELSE from_id END AS n "
                f"FROM links WHERE {clause} AND ($2::text IS NULL OR type=$2)",
                ids, ltype,
            )
            nxt = {r["n"] for r in rows} - seen
            seen |= nxt
            frontier = nxt
        # The neighbourhood is everything reached except the seeds themselves
        return Result("objects", objects=[i for i in seen if i not in set(seeds)])

    if op == "collect":
        base = await _eval(pool, node["from"], subject)
        props = node.get("properties", []) or []
        transform = _TRANSFORMS.get(node.get("transform", "identity"), _TRANSFORMS["identity"])
        vals: list[str] = []
        props_by_id = await _props_batch(pool, base.objects)
        for oid in base.objects:
            facts = props_by_id[oid]
            for p in props:
                v = facts.get(p)
                if v is None:
                    continue
                t = transform(v)
                if t:
                    vals.append(t)
        return Result("values", values=_distinct(vals))

    if op == "subtract":
        left = await _eval(pool, node["left"], subject)
        right = await _eval(pool, node["right"], subject)
        rset = set(right.values)
        return Result("values", values=[v for v in left.values if v not in rset])

    if op in ("union", "intersect"):
        sets = [await _eval(pool, s, subject) for s in node.get("sets", [])]
        if not sets:
            return Result("objects")
        kind = sets[0].kind
        if any(s.kind != kind for s in sets) or kind == "rows":
            raise ValueError(f"{op} requires same-kind object/value sets")
        if kind == "objects":
            return Result("objects", objects=_setop(op, [s.objects for s in sets]))
        return Result("values", values=_setop(op, [s.values for s in sets]))

    if op == "bundle":
        # Fanout: each project is a tree with its own set of associated objects (its
        # "fruit"). Collapse any object set into its trees: one row per neighborhood,
        # counted, ordered by weight. Returns the same {group, metric} shape `aggregate`
        # does, so it renders through the console's existing ranked-table renderer and
        # drills back through the existing drill, because `neighborhood` is a real
        # dimension of `select` (below), clicking a tree re-selects exactly its associated
        # objects. Nothing about this knows what a Thread is: bundle a set of commits,
        # files, decisions or threads and it works the same.
        base = await _eval(pool, node["from"], subject)
        by = node.get("by", NEIGHBORHOOD)
        if by != NEIGHBORHOOD:
            raise ValueError(
                f"bundle fans out by '{NEIGHBORHOOD}' (the in_repo tree); "
                f"for a plain property use aggregate(group_by=['{by}'])")
        hoods = await neighborhoods_of(pool, base.objects)
        tally: dict[str, dict[str, Any]] = {}
        for oid in base.objects:
            h = hoods.get(oid)
            key = h["name"] if h else "(no tree)"
            row = tally.setdefault(key, {"group": {NEIGHBORHOOD: key}, "metric": 0,
                                         "id": h["id"] if h else None})
            row["metric"] += 1
        return Result("rows", rows=sorted(tally.values(), key=lambda r: -int(r["metric"])))

    if op == "aggregate":
        base = await _eval(pool, node["from"], subject)
        group_by = node.get("group_by", []) or []
        if len(group_by) > MAX_AGGREGATE_DIMS:
            raise ValueError(f"aggregate supports ≤{MAX_AGGREGATE_DIMS} group_by dimensions")
        metric = node.get("metric", {"type": "count"}) or {"type": "count"}
        return Result("rows", rows=await _aggregate(pool, base.objects, group_by, metric))

    if op == "table":
        base = await _eval(pool, node["from"], subject)
        return Result("rows", rows=await _table(
            pool, base.objects, node.get("columns", []) or [], node.get("row_action")))

    if op == "order":
        base = await _eval(pool, node["from"], subject)
        return await _order(pool, base, node.get("by"), node.get("dir", "asc"))

    if op == "take":
        n = max(0, int(node.get("n", 0)))
        inner = node["from"]
        if inner.get("op") == "table":
            # A table has one row per object, in the order of its input, so the first n rows
            # are the table of the first n objects. Cut the objects first: building the
            # columns for every object of a project and then throwing all but n away read the
            # properties of 100,000 records to show 15 (9 of orient's 14 seconds).
            src = await _eval(pool, inner["from"], subject)
            return Result("rows", rows=await _table(
                pool, src.objects[:n], inner.get("columns", []) or [], inner.get("row_action")))
        base = await _eval(pool, inner, subject)
        return Result(base.kind, objects=base.objects[:n], values=base.values[:n],
                      rows=base.rows[:n], data=base.data)

    if op == "sections":
        # A page of compositions: eval each section's body, render it to items, key by title.
        # This is Notion's page-of-blocks / a "briefing", the shape every subject-free
        # read-model already returns, now composed from primitives instead of hand-written SQL.
        data: dict[str, Any] = {}
        for sec in node.get("sections", []) or []:
            title = str(sec.get("title", "section"))
            body = sec.get("body")
            res = await _eval(pool, body, subject) if body else Result("values")
            data[title] = await _package(pool, res)
        return Result("data", data=data)

    if op == "group":
        # The dynamic section: `sections` needs its titles hardcoded in the spec; `aggregate`
        # groups but keeps only a metric. `group` is the missing middle, one section per
        # distinct value of a property, each holding its own full sub-result (nestable: a
        # partition's `body` may itself be another `group`, resolving `{"op":"these"}` to
        # this partition, arc -> status -> owner is three of these composed, nothing more).
        depth = _GROUP_DEPTH.get()
        if depth >= MAX_GROUP_DEPTH:
            raise ValueError(f"group nesting exceeds {MAX_GROUP_DEPTH} levels")
        by = node.get("by")
        if not by:
            raise ValueError("group requires 'by'")
        body = node.get("body")
        if not body:
            raise ValueError("group requires 'body'")
        base = await _eval(pool, node["from"], subject)
        # Two sources of members to partition: real objects (DB-driven, re-derives the `by`
        # property per object like `aggregate` always has) or a Function's own
        # already-materialized rows (the function-output-re-entering-the-op-tree case: a
        # Function's list-of-dicts output arrives here as kind="rows", see the `function` op
        # below). Both converge into the same title -> Result map before the existing
        # per-partition eval loop, which doesn't care which source produced it.
        bucket_results: dict[str, Result] = {}
        if base.kind == "rows":
            row_buckets: dict[str, list[dict[str, Any]]] = {}
            for row in base.rows:
                key = row.get(by) if isinstance(row, dict) else None
                title = str(key) if key is not None else "(none)"
                row_buckets.setdefault(title, []).append(row)
            bucket_results = {t: Result("rows", rows=rs) for t, rs in row_buckets.items()}
        else:
            buckets = await _group_by(pool, base.objects, [str(by)])
            bucket_results = {
                (str(key[0]) if key and key[0] is not None else "(none)"):
                    Result("objects", objects=[oid for oid, _ in members])
                for key, members in buckets.items()
            }
        partitions: dict[str, Any] = {}
        depth_token = _GROUP_DEPTH.set(depth + 1)
        try:
            for title, members in bucket_results.items():
                these_token = _THESE.set(members)
                try:
                    partitions[title] = await _package(pool, await _eval(pool, body, subject))
                finally:
                    _THESE.reset(these_token)
        finally:
            _GROUP_DEPTH.reset(depth_token)
        sequence = node.get("sequence")
        if sequence:
            # Listed titles first, in the given order (one absent from the data is a
            # silent no-op, same as an empty group always was). Everything else appends
            # after, alphabetically, visible, never dropped: a typo'd or new title must
            # never vanish just because nobody added it to the sequence yet.
            ordered: dict[str, Any] = {t: partitions[t] for t in sequence if t in partitions}
            ordered.update(sorted((t, v) for t, v in partitions.items() if t not in sequence))
            partitions = ordered
        return Result("data", data=partitions)

    if op == "function":
        name = str(node.get("name", ""))
        fn = _FUNCTIONS.get(name)
        if fn is None:
            raise ValueError(f"unknown function: {name!r}")
        if subject is None and name not in _SUBJECT_FREE:
            raise ValueError(f"function {name!r} requires a subject")
        data = await fn(pool, subject, node.get("args", {}) or {})
        # The function-output-re-entering-the-op-tree case: a Function whose own output is
        # already row-shaped (a list of dicts, `desk_decisions`'s messages, `roadmap_open`'s
        # ranked threads) is no longer a dead-end leaf. Shape-based, not an opt-in flag on
        # the Function itself: `group`/`order`/`take` already branch on Result.kind, so this
        # one reclassification is what lets them all reach a Function's output for free. A
        # dict-shaped Function (sections-like output, `pulse`, `wall`) stays kind="data";
        # nothing there is orderable/groupable and nothing should be.
        if isinstance(data, list) and all(isinstance(x, dict) for x in data):
            row_action = node.get("row_action")
            if row_action:
                # A Function's row is already its own facts, so this needs no `_props`/
                # `_col_value` indirection the way `_table`'s object-backed version does:
                # `row.get(property)` directly. The client half (table() recognizing
                # `_action` as a control, a click-delegate POSTing to /act) was
                # browser-verified against the live desk's resolve button. A
                # `"run:<function>"` action is the navigation form: the client dispatches a
                # DOM event instead of POSTing, and the page shell runs the named Function
                # via /compositions/run-spec, showing its Result. Singular only: one action,
                # one property-templated arg each, see `row_actions` below for a row that
                # affords more than one verb.
                for row in data:
                    row["_action"] = {
                        "action": row_action.get("action"),
                        "args": {arg: row.get(str(spec.get("property")))
                                for arg, spec in (row_action.get("args") or {}).items()},
                    }
            row_actions = node.get("row_actions")
            if row_actions:
                # Plural: a row that affords more than one verb (chrome.py's /desk:
                # done/not mine/later, three different actions on one debt row) can't be
                # expressed by `row_action`'s single {action, args}. `row_actions` is a list
                # of {label, action, args}; each row gets `_actions: [...]`, one entry per
                # declared verb. The client renders N buttons, same click delegate as the
                # singular form. Note: desk_project's own three-verb debt rows embed
                # `_actions` directly in Python rather than declaring `row_actions` here,
                # see that Function's own docstring for why this node-level path isn't the
                # fit there.
                for row in data:
                    row["_actions"] = [
                        {"label": str(ra.get("label") or ra.get("action") or ""),
                         "action": ra.get("action"),
                         "args": {arg: _row_action_arg(row, spec)
                                 for arg, spec in (ra.get("args") or {}).items()}}
                        for ra in row_actions
                    ]
            return Result("rows", rows=data)
        return Result("data", data=data)

    raise ValueError(f"unknown composition op: {op!r}")


def _col_value(oid: uuid.UUID, facts: dict[str, str], prop: str) -> Any:
    """The value one property name resolves to for one row, shared by column resolution and
    `row_action`'s own arg templates, so both name properties the same way. `id` is special:
    not an assertion, a row is a candidate object, not a fact about one, so it never lives
    in `facts`. Same 8-char short-id convention every other read site uses
    (_owned_open_threads' substring(o.id::text,1,8), the open-thread wall's own ids)."""
    if prop == "id":
        return str(oid)[:8]
    if prop == "name":
        # The same resolve_label chain /objects itself uses, never a second
        # name-resolution notion for compositions: `facts` already carries every
        # LABEL_CHAIN property (winning_props returns all current properties, not just
        # requested columns, same "already have it, don't re-fetch" reasoning as `summary`
        # above) plus `type`/`canonical` whenever any column asked for `property:"name"`
        # (`_table`'s own obj_cols_needed extension).
        # This is universal, not type policy: returns the raw canonical, unstripped, on
        # the canonical tier. A type-specific "never show the repo: prefix" rule is
        # SoftwareProject's own UI policy, not this shared function's to encode (see the
        # `name_fallback` column kind below for where that opt-in policy lives).
        obj_type, canonical = facts.get("type"), facts.get("canonical")
        if obj_type and canonical:
            return label_line(str(obj_type), facts, str(canonical))
        return facts.get("name")
    if prop == "summary":
        # The corrected summary wins by default: `facts` already carries both properties
        # (winning_props returns every current one, not just requested columns), same
        # COALESCE law as _SUMMARY_DISPLAY_SQL, applied here for the op-tree's own column
        # path (roadmap's resolved/retracted sections and any other `table` op reading a
        # Thread's summary).
        return facts.get("corrected_summary") or facts.get("summary")
    return facts.get(prop)


_TEXT_LABELS = frozenset(
    {"summary", "statement", "text", "rationale", "title", "body", "corrected_summary"})


def label_line(obj_type: str, facts: dict[str, Any], canonical: str) -> str:
    """What a row of the Map's table is called: the object's own name where it has one. Where
    its label is a written text (a thread's or a decision's summary) it is the title every line has
    (line_title.py), the writer's headline first. Only the rows of the page asked are made."""
    res = resolve_label(obj_type, facts, canonical)
    if res.source != "canonical" and res.field in _TEXT_LABELS:
        return line_title(res.label, facts.get("headline"), limit=140) or res.label
    return res.label


async def _table(
    pool: asyncpg.Pool, objects: list[uuid.UUID], columns: list[dict[str, Any]],
    row_action: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """One row per object; each column is a property value or a rollup over a link (Notion's
    database+rollups / Palantir's object-set + per-object aggregate). Over a bounded set (a
    select/traverse result), so per-object queries are fine, the whole point is that the set
    is already candidate-gated by the op that produced it.

    `row_action` (the write leg) declares a control every row carries, not a displayed
    column: `{"action":<name>,"args":{<argname>: {"property":P}}}`. Each row's own args get
    resolved here, from that same row's own already-fetched facts (the identical
    `_col_value` a column would use), and attached as a private `_action` key the renderer
    reads, never a column, never sent to the client as displayed data. The op-tree only ever
    declares the shape; `/act`'s own registry (a separate, closed dispatch table) is what
    actually enforces which actions and args are real, this function has no opinion on
    that, same discipline as everywhere else in this dispatcher (a Function/op computes
    data, it never decides what's safe to write).

    Props read is batched: measured live via an index-scan trace, one `_table` call inside
    `orient()`'s project-briefing averaged ~42.8k assertions_supersedes_idx scans / ~15.7k
    assertions_object_name_idx scans and ~2.2s wall-clock for a single call, the same
    per-object `_props()` loop already fixed in the `select` op, unmigrated here. See
    `_props_batch`."""
    # Object columns (canonical/type/status), not assertions: `_props`/`winning_props`
    # only ever reads `current_assertions`, so a column asking for one of these by name
    # would silently resolve to None without this (caught live wiring `canonical` into the
    # `projects` composition, the same _OBJ_COLS whitelist `_rollup`'s own `of:"first"`
    # already trusts, reused here rather than re-declared).
    obj_cols_needed = {str(c["property"]) for c in columns
                      if "property" in c and str(c["property"]) in _OBJ_COLS}
    # Name resolution needs `type`+`canonical` too: a `property:"name"` column or a
    # `name_fallback` column (see `_col_value`/below) calls resolve_label, which needs
    # this row's own object type and canonical, fetched here regardless of whether some
    # other column also asked for them explicitly.
    if any(("property" in c and str(c["property"]) == "name") or "name_fallback" in c
           for c in columns):
        obj_cols_needed |= {"type", "canonical"}
    obj_cols: dict[uuid.UUID, dict[str, Any]] = {}
    if obj_cols_needed and objects:
        cols_sql = ", ".join(sorted(obj_cols_needed))
        obj_cols = {r["id"]: dict(r) for r in await pool.fetch(
            f"SELECT id, {cols_sql} FROM objects WHERE id = ANY($1::uuid[])", objects)}
    # Function columns: a column whose value comes from a registered Function's own
    # row-shaped output, real domain logic (triage's bucket classification), exactly what
    # a Function is for per this module's own top-of-file law, never re-derived as a
    # rollup/property. Called once per distinct (name, args) pair across the whole table,
    # batched, never per-object, the same batching discipline _props_batch already
    # established for assertions. Matched back to each object by its own "id" field; an
    # object absent from the Function's own output (e.g. triage buckets default to
    # status="active", so a retired project has none) degrades that column to None,
    # never a crash or a stale borrowed value.
    fn_col_specs = [c["function"] for c in columns if "function" in c]
    fn_results: dict[str, dict[str, dict[str, Any]]] = {}
    for fn_spec in fn_col_specs:
        fn_name = str(fn_spec.get("name"))
        fn_args = fn_spec.get("args") or {}
        key = fn_name + "|" + json.dumps(fn_args, sort_keys=True)
        if key in fn_results:
            continue
        fn = _FUNCTIONS.get(fn_name)
        data: Any = None
        if fn is not None:
            try:
                data = await fn(pool, None, fn_args)
            except Exception:  # noqa: BLE001 - a function column that fails degrades every
                # row on it to None, never crashes the whole table.
                data = None
        fn_results[key] = ({str(r["id"]): r for r in data
                            if isinstance(r, dict) and "id" in r}
                           if isinstance(data, list) else {})
    rows: list[dict[str, Any]] = []
    props_by_id = await _props_batch(pool, objects)
    rolled = {id(c): await _rollup_many(pool, objects, c["rollup"])
              for c in columns if "property" not in c and "rollup" in c}
    # `"else": "created_at"`: a rollup that finds nothing shows when the object was recorded.
    born: dict[uuid.UUID, str] = {}
    if objects and any(c.get("else") == "created_at" for c in columns):
        born = {r["id"]: r["created_at"].astimezone(UTC).isoformat() for r in await pool.fetch(
            "SELECT id, created_at FROM objects WHERE id = ANY($1::uuid[])", objects)}
    for oid in objects:
        facts = props_by_id.get(oid, {})
        if oid in obj_cols:
            facts = {**facts, **{k: v for k, v in obj_cols[oid].items() if k != "id"}}
        row: dict[str, Any] = {}
        for col in columns:
            name = str(col.get("name") or col.get("property") or "col")
            if "property" in col:
                row[name] = _col_value(oid, facts, str(col["property"]))
            elif "rollup" in col:
                row[name] = rolled[id(col)].get(oid)
                if row[name] is None and col.get("else") == "created_at":
                    row[name] = born.get(oid)
            elif "function" in col:
                fn_spec = col["function"]
                key = (str(fn_spec.get("name")) + "|"
                      + json.dumps(fn_spec.get("args") or {}, sort_keys=True))
                fn_row = fn_results.get(key, {}).get(str(oid))
                row[name] = fn_row.get(str(fn_spec.get("field"))) if fn_row else None
            elif "name_fallback" in col:
                # The projects-specific policy half, kept out of `_col_value`'s own shared
                # "name" resolution on purpose: a SoftwareProject's `repo:` canonical
                # prefix must never leak into the UI, plus an honest `unnamed` signal for
                # the frontend. One resolve_label call, two fields picked off it via
                # `field` (same convention `function` columns already use for picking a
                # field off one shared computation). {"strip_prefix":?,"field":"name"|"unnamed"}.
                spec = col["name_fallback"]
                obj_type, canonical = facts.get("type"), facts.get("canonical")
                resolved = (resolve_label(str(obj_type), facts, str(canonical))
                           if obj_type and canonical else None)
                if resolved is None:
                    row[name] = None
                elif spec.get("field") == "unnamed":
                    row[name] = resolved.source == "canonical"
                else:
                    row[name] = (resolved.label.removeprefix(str(spec.get("strip_prefix", "")))
                                if resolved.source == "canonical" else label_line(
                                    str(obj_type), facts, str(canonical)))
            else:
                row[name] = None
        if row_action:
            action: dict[str, Any] = {"action": row_action.get("action")}
            if row_action.get("bind_subject"):
                # The subject-bind mode: this row's own object is the target composition's
                # subject, not a set of per-row args templated into a Function call, a
                # different verb from the `args` mode above (the mail_overview to
                # mail_threads drill), for a target that's an op-tree, not a Function
                # (browse has no Function to call via run-spec). The client runs the
                # normal /compositions/<name>/run with this subject, exactly as
                # "project"/"family"/"portfolio" already do when a human picks a subject
                # by hand, never a new client-side notion of what "browse" is.
                action["subject"] = str(oid)
            else:
                action["args"] = {
                    arg: _col_value(oid, facts, str(spec.get("property")))
                    for arg, spec in (row_action.get("args") or {}).items()
                }
            row["_action"] = action
        rows.append(row)
    return rows


# Object columns a rollup may pluck directly (not assertions): the canonical is how a linked
# Commit/entity is named, so `show-original` over a link needs it. Whitelisted, so safe to inline.
_OBJ_COLS = frozenset({"canonical", "type", "status"})


async def _rollup_many(
    pool: asyncpg.Pool, oids: list[uuid.UUID], spec: dict[str, Any],
) -> dict[uuid.UUID, Any]:
    """One rollup column for a whole table: count / max / min / sum / avg of a property on
    the objects reached by `link_type` in `direction`, optionally filtered to `object_type`.
    `of:"first"` is Notion's SHOW-ORIGINAL, for a single relation, plucks the one related
    object's value (a property OR an object column like `canonical`); the enabler for showing
    a linked commit's hash/date without abusing max(). An object with nothing to roll up is
    absent (its cell is None), except for a count, which is 0.

    Three queries for the column, however many rows: asked per row, the decision log's two
    columns were 24,000 queries and 19 s."""
    direction, of = spec.get("direction", "both"), spec.get("of", "count")
    out_leg = "SELECT l.from_id AS oid, l.to_id AS rid, l.id AS lid FROM links l " \
              "WHERE l.from_id = ANY($1::uuid[]) AND ($2::text IS NULL OR l.type=$2)"
    in_leg = "SELECT l.to_id AS oid, l.from_id AS rid, l.id AS lid FROM links l " \
             "WHERE l.to_id = ANY($1::uuid[]) AND ($2::text IS NULL OR l.type=$2)"
    legs = {"in": in_leg, "out": out_leg}.get(
        str(direction), f"{out_leg} UNION ALL {in_leg} AND l.from_id <> l.to_id")
    reached: dict[uuid.UUID, list[uuid.UUID]] = {}
    for r in await pool.fetch(f"SELECT oid, rid FROM ({legs}) x ORDER BY lid",
                              oids, spec.get("link_type")):
        reached.setdefault(r["oid"], []).append(r["rid"])
    if spec.get("object_type"):
        every = list({rid for rids in reached.values() for rid in rids})
        kept = {r["id"] for r in await pool.fetch(
            "SELECT id FROM objects WHERE id = ANY($1::uuid[]) AND type=$2",
            every, spec["object_type"])}
        reached = {o: [rid for rid in dict.fromkeys(rids) if rid in kept]
                   for o, rids in reached.items()}
    if of == "count":
        return {o: len(reached.get(o, ())) for o in oids}
    prop = str(spec.get("property") or "")
    if not prop or not reached:
        return {}
    every = list({rid for rids in reached.values() for rid in rids})
    is_column = prop in _OBJ_COLS         # an object column (canonical/type/status), whitelisted
    found = await pool.fetch(
        f"SELECT id AS rid, {prop} AS v FROM objects WHERE id = ANY($1::uuid[]) ORDER BY {prop}",
        every) if is_column else await pool.fetch(
        "SELECT object_id AS rid, value #>> '{}' AS v FROM winning_props($1::uuid[]) "
        "WHERE name=$2", every, prop)
    value = {r["rid"]: r["v"] for r in found if r["v"] is not None}
    rank = {rid: i for i, rid in enumerate(value)} if is_column else {}
    out: dict[uuid.UUID, Any] = {}
    for o, rids in reached.items():
        hit = [rid for rid in dict.fromkeys(rids) if rid in value]
        if is_column:
            hit.sort(key=rank.__getitem__)
        if hit:
            out[o] = _rolled_up(str(of), [value[rid] for rid in hit])
    return out


def _rolled_up(of: str, values: list[Any]) -> Any:
    if of == "first":                     # show-original: the single related object's value
        return values[0]
    if of == "max":
        return max(values)
    if of == "min":
        return min(values)
    nums = [n for n in (_num(v) for v in values) if n is not None]
    if of == "sum":
        return sum(nums)
    if of == "avg":
        return sum(nums) / len(nums) if nums else None
    return None


async def _group_by(
    pool: asyncpg.Pool, objects: list[uuid.UUID], group_by: list[str],
) -> dict[tuple[str | None, ...], list[tuple[uuid.UUID, dict[str, str]]]]:
    """Bucket objects by one or more property values, the one grouping loop shared by
    `aggregate` (which collapses each bucket to a metric, discarding the rest) and `group`
    (which keeps each bucket as its own renderable sub-result). Each bucket keeps (object id,
    its already-fetched facts) so neither caller re-queries the same properties twice."""
    groups: dict[tuple[str | None, ...], list[tuple[uuid.UUID, dict[str, str]]]] = {}
    props_by_id = await _props_batch(pool, objects)
    for oid in objects:
        facts = props_by_id[oid]
        key = tuple(facts.get(g) for g in group_by)
        groups.setdefault(key, []).append((oid, facts))
    return groups


async def _aggregate(
    pool: asyncpg.Pool, objects: list[uuid.UUID], group_by: list[str], metric: dict[str, Any]
) -> list[dict[str, Any]]:
    """Group objects by property values, compute one metric per group (Palantir groupBy /
    Notion rollup). group_by=[] aggregates the whole set into a single row."""
    mtype = metric.get("type", "count")
    field_name = metric.get("field")
    groups = await _group_by(pool, objects, group_by)
    rows: list[dict[str, Any]] = []
    for key, members in groups.items():
        group = {g: k for g, k in zip(group_by, key, strict=True)}
        if mtype == "count":
            value: float | int = len(members)
        else:
            raw = [m[1].get(field_name) for m in members] if field_name else []
            if mtype == "cardinality":
                value = len({v for v in raw if v is not None})
            else:
                nums = [n for n in (_num(v) for v in raw) if n is not None]
                value = _metric_over(mtype, nums)
        rows.append({"group": group, "metric": value})
    return rows


def _metric_over(mtype: str, nums: list[float]) -> float:
    if not nums:
        return 0.0
    if mtype == "sum":
        return sum(nums)
    if mtype == "avg":
        return sum(nums) / len(nums)
    if mtype == "min":
        return min(nums)
    if mtype == "max":
        return max(nums)
    raise ValueError(f"unknown aggregate metric: {mtype!r}")


async def _order(
    pool: asyncpg.Pool, base: Result, by: str | None, direction: str
) -> Result:
    rev = direction == "desc"
    if base.kind == "rows":
        def rkey(r: dict[str, Any]) -> tuple[float, str]:
            if by in (None, "metric"):
                v = r.get("metric")
            elif by in r:                       # a flat `table` column
                v = r.get(by)
            else:                               # an aggregate group dimension
                v = r.get("group", {}).get(by)
            n = _num(v)
            return (n if n is not None else 0.0, "" if v is None else str(v))
        return Result("rows", rows=sorted(base.rows, key=rkey, reverse=rev))
    if base.kind == "values":
        def vkey(v: str) -> tuple[float, str]:
            n = _num(v)
            return (n if n is not None else float("inf"), v)
        return Result("values", values=sorted(base.values, key=vkey, reverse=rev))
    # objects: 'recency' orders by object birth (created_at), the one axis a property sort
    # can't reach (created_at is an object column, not an assertion): "newest first" / "recent
    # N" views (orient's recent decisions, any what's-new lens). Surfaced through the scoped
    # briefing; the composer couldn't order by time until here.
    if by in ("recency", "newest", "created"):
        rows = await pool.fetch(
            "SELECT id FROM objects WHERE id = ANY($1::uuid[]) "
            f"ORDER BY created_at {'DESC' if rev else 'ASC'}, id",
            base.objects,
        )
        return Result("objects", objects=[r["id"] for r in rows])
    # objects: order by a property (numeric if possible, else lexical)
    keyed: list[tuple[float, str, uuid.UUID]] = []
    facts = await _props_batch(pool, base.objects) if by else {}
    for oid in base.objects:
        raw = facts.get(oid, {}).get(by) if by else None
        n = _num(raw)
        keyed.append((n if n is not None else float("inf"), str(raw or ""), oid))
    keyed.sort(key=lambda t: (t[0], t[1]), reverse=rev)
    return Result("objects", objects=[t[2] for t in keyed])


# --- persistence + run ------------------------------------------------------

async def save_composition(
    pool: asyncpg.Pool, name: str, spec: dict[str, Any], kind: str = "lens",
    *, webhook_url: str | None = None, active: bool = True, room_id: uuid.UUID | None = None,
    description: str | None = None, section: str | None = None,
    refresh_secs: int | None = None,
) -> uuid.UUID:
    """Save (or update) a composition by name. Fork = save under a new name. `webhook_url`
    and `active` are a watch's execution metadata (a lens ignores them). `room_id` scopes it
    to a stance; a re-save without one keeps the existing one; a genuine create without one
    gets the named fallback below, never a bare NULL, see the room_id section below.
    `description` = one line of 'when to open this'; `section` = which shelf of the composer
    sidebar (arrive | wall | memory | fleet | engine | casework). description and
    refresh_secs keep their prior value when omitted on a re-save, same COALESCE-keeps-prior
    contract as always; section and room_id no longer can be omitted into NULL at all, on
    either a create or a re-save (see below, both needed the same fix, for the same reason).
    `refresh_secs` is how often the watermark-poller should check for this lens while it's
    the one on screen. None (the default) means manual only: a lens goes live because
    someone decided it should, never because it inherited a global tick.

    Must be sectioned: neither the MCP save_composition tool nor the HTTP /compositions
    route ever pass `section`, a fresh save through either always arrives here with
    section=None. Without a guard, that upserts section=NULL directly (the UPDATE branch's
    COALESCE only ever protects a re-save, never a genuine create), and a room_id=NULL,
    section=NULL composition renders nowhere: room=NULL excludes it from every room-scoped
    read, and section=NULL used to have no NOT-NULL backstop either. `_more` is already the
    client's own fallback shelf label (osiris.js: `c.section||'_more'`) for exactly this
    case, reused here rather than inventing a second sentinel, so an uncategorized
    composition still lands somewhere a reader can find it.

    room_id gets the same treatment: room_id=NULL turned out to have the identical
    "invisible outside the god view" defect section=NULL did (0 of 28 compositions visible
    in the one room in active use have room_id=NULL, confirmed live). Resolved the same
    way, for the same Postgres reason (below): reuse the prior row's room_id on a re-save,
    or the 'engineer' room by name (not a hardcoded id) on a genuine create with none at
    all, looked up fresh each call since a room's id isn't portable across environments the
    way the string '_more' is. The fallback firing is logged (logger.warning), never
    silent: a misfiled-but-visible composition is recoverable, an invisible one isn't.

    Unlike section, room_id gets no DB-level NOT NULL constraint. The column carries
    `REFERENCES rooms(id) ON DELETE SET NULL` (migration 0010) specifically so deleting a
    room gracefully orphans its compositions back to unassigned rather than breaking the
    delete; a NOT NULL constraint would turn deleting any room that still has compositions
    in it into a hard failure. Room deletion setting room_id to NULL is a real, legitimate,
    different case from 'never assigned one at creation', only the latter is what this
    function's own resolution closes. If the 'engineer' room itself doesn't exist in this
    environment (every test DB; a fresh install before anyone's created a room), room_id is
    left None rather than fabricating a value that would fail its own foreign key, logged
    either way, so the gap is visible rather than assumed away."""
    if section is None:
        # Postgres validates NOT NULL against the attempted insert row even on a path that
        # will end up taking the ON CONFLICT DO UPDATE branch, the UPDATE SET clause's own
        # COALESCE(EXCLUDED.section, compositions.section) below never gets a chance to run
        # if the plain INSERT tuple itself already violates the constraint. So the "keep
        # prior value on omission" resolution has to happen here, in Python, for section
        # specifically: reuse the existing row's section on a re-save, or '_more' if there's
        # no prior row at all (a genuine create); section is never passed as a literal NULL
        # into the query below, in either case.
        prior_section = await pool.fetchval(
            "SELECT section FROM compositions WHERE name=$1", name)
        if prior_section is None:
            logger.warning(
                "save_composition(%r): no section given and none on record, "
                "defaulting to the '_more' shelf", name)
        section = prior_section or "_more"
    if room_id is None:
        prior_room = await pool.fetchval(
            "SELECT room_id FROM compositions WHERE name=$1", name)
        if prior_room is not None:
            room_id = prior_room
        else:
            fallback_room = await pool.fetchval(
                "SELECT id FROM rooms WHERE name='engineer'")
            if fallback_room is not None:
                logger.warning(
                    "save_composition(%r): no room_id given and none on record, "
                    "defaulting to the 'engineer' room (%s)", name, fallback_room)
                room_id = fallback_room
            else:
                # Rooms are retired: a fresh install has no 'engineer' room, so an
                # unassigned room is the normal state and not worth a line per saved
                # composition on first run.
                logger.debug(
                    "save_composition(%r): no room_id given, none on record, and no "
                    "'engineer' room exists here, leaving room_id unassigned", name)
    return await pool.fetchval(  # type: ignore[no-any-return]
        "INSERT INTO compositions (name, kind, spec, webhook_url, active, room_id, "
        " description, section, refresh_secs) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) "
        "ON CONFLICT (name) DO UPDATE SET spec=EXCLUDED.spec, kind=EXCLUDED.kind, "
        "  webhook_url=EXCLUDED.webhook_url, active=EXCLUDED.active, "
        "  room_id=COALESCE(EXCLUDED.room_id, compositions.room_id), "
        "  description=COALESCE(EXCLUDED.description, compositions.description), "
        "  section=COALESCE(EXCLUDED.section, compositions.section), "
        "  refresh_secs=COALESCE(EXCLUDED.refresh_secs, compositions.refresh_secs) "
        "RETURNING id",
        name, kind, spec, webhook_url, active, room_id, description, section, refresh_secs,
    )


async def save_watch(
    pool: asyncpg.Pool, name: str, object_type: str | None, where: list[dict[str, Any]],
    *, canonical_prefix: str | None = None, webhook_url: str | None = None,
    room_id: uuid.UUID | None = None,
) -> uuid.UUID:
    """Save a watch, a composition whose spec is a `select` op. The same spec runs as a
    lens (current members) and drives the evaluator (alert on a new member). One primitive."""
    spec: dict[str, Any] = {"op": "select", "object_type": object_type, "where": where}
    if canonical_prefix:
        spec["canonical_prefix"] = canonical_prefix
    return await save_composition(pool, name, spec, "watch", webhook_url=webhook_url,
                                  room_id=room_id)


async def _spec_of(pool: asyncpg.Pool, ref: str) -> dict[str, Any] | None:
    row = await pool.fetchrow(
        "SELECT spec FROM compositions WHERE name=$1 OR id::text=$1", ref
    )
    return _coerce(row["spec"]) if row else None


# --- rooms: the stance (a Room is a composition of compositions, authorable by Claude) --

async def create_room(
    pool: asyncpg.Pool, name: str, config: dict[str, Any] | None = None
) -> uuid.UUID:
    """Create (or update) a Room, a saved stance the operator switches between. The FDE
    move: Claude mints one from a sentence, then assigns compositions to it."""
    return await pool.fetchval(  # type: ignore[no-any-return]
        "INSERT INTO rooms (name, config) VALUES ($1,$2) "
        "ON CONFLICT (name) DO UPDATE SET config=EXCLUDED.config RETURNING id",
        name, config or {},
    )


async def resolve_room(pool: asyncpg.Pool, ref: str | None) -> uuid.UUID | None:
    """A room by name or id (None ref returns None, the All/unassigned scope)."""
    if not ref:
        return None
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT id FROM rooms WHERE name=$1 OR id::text=$1", ref
    )


async def list_rooms(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    return [
        {"id": str(r["id"]), "name": r["name"], "config": _coerce(r["config"])}
        for r in await pool.fetch("SELECT id, name, config FROM rooms ORDER BY created_at")
    ]


async def list_compositions(
    pool: asyncpg.Pool, room_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Saved compositions. `room_id` scopes to a stance (None = all rooms, the god view).
    `refresh_secs` rides along here, not on run_composition's own result, it's composition
    metadata (same table/row as description/section), read once when the sidebar loads
    rather than re-fetched on every run."""
    return [
        {"id": str(r["id"]), "name": r["name"], "kind": r["kind"], "spec": _coerce(r["spec"]),
         "webhook_url": r["webhook_url"], "active": r["active"],
         "room_id": str(r["room_id"]) if r["room_id"] else None,
         "description": r["description"], "section": r["section"],
         "refresh_secs": r["refresh_secs"]}
        for r in await pool.fetch(
            "SELECT id, name, kind, spec, webhook_url, active, room_id, description, section, "
            " refresh_secs "
            "FROM compositions "
            "WHERE ($1::uuid IS NULL OR room_id=$1) ORDER BY created_at", room_id
        )
    ]


async def object_items(
    pool: asyncpg.Pool, ids: list[uuid.UUID], *, with_object_cols: bool = False,
    moved: dict[uuid.UUID, datetime] | None = None, with_context: bool = False,
    lines: bool = False,
) -> list[dict[str, Any]]:
    """Label a result set's objects and carry their compact properties, in two batch
    queries, not N. The view-switcher needs this: the Graph view uses label/type, the
    Table view shows property columns (sector, date, ...) without a per-row fetch.

    Label resolution is `resolve_label`, the same rule/chain/canonical engine every other
    consumer now shares, not a fourth hand-rolled fallback chain agreeing with the others
    by coincidence. `display_label` is `disambiguate_labels` across this result set, the
    board/table views are exactly where the reported bug (three rows truncating to one
    indistinguishable string) is most visible.

    `with_object_cols` is opt-in, same discipline as every other flag: False (every caller
    before this one) is byte-identical. True also selects `status`/`created_at` in the
    same batched objects query (they're objects-table columns, not winning_props
    assertions, so there's no second round trip) and carries them onto each item, browse's
    own keyset Load More derives its next cursor from `created_at`/`id` on the
    composition's own returned rows, the same helper `/objects` and `select`'s `scope` arg
    both share."""
    if not ids:
        return []
    cols = "id, type, canonical, status, created_at" if with_object_cols else "id, type, canonical"
    objs = await pool.fetch(
        f"SELECT {cols} FROM objects WHERE id = ANY($1::uuid[])", ids
    )
    props: dict[uuid.UUID, dict[str, str]] = {}
    for r in await pool.fetch(
        # a line is called by the beginning of a text: the long ones are not carried for it
        f"SELECT object_id, name, {'left(' if lines else ''}value #>> '{{}}'"
        f"{', 600)' if lines else ''} AS v FROM winning_props($1::uuid[])", ids,
    ):
        props.setdefault(r["object_id"], {})[r["name"]] = r["v"]
    meta = {o["id"]: o for o in objs}
    out: list[dict[str, Any]] = []
    for i, oid in enumerate(ids):  # preserve the composition's order
        if i % 16 == 15:
            await asyncio.sleep(0)      # a title is about a millisecond's work, a page has 240
        o = meta.get(oid)
        if o is None:
            continue
        p = props.get(oid, {})
        res = resolve_label(o["type"], p, o["canonical"])
        item = {"id": str(oid), "type": o["type"], "canonical": o["canonical"],
                "label": res.label, "props": p,
                **({"subtitle": res.subtitle} if res.subtitle else {})}
        if with_object_cols:
            item["status"] = o["status"]
            item["created_at"] = o["created_at"].isoformat() if o["created_at"] else None
        if moved and oid in moved:
            item["last_moved"] = moved[oid].isoformat()
        if with_context:
            if o["type"] == "Thread" and p.get("status", "open") != "open":
                item["closed"] = True
            title = label_line(o["type"], p, o["canonical"])
            if title == o["canonical"]:   # no name rule for the kind: the first written line it has
                said = next((p[k] for k in _TITLE_FACTS if p.get(k)), "")
                title = line_title(said, p.get("headline"), limit=140) or title if said else title
            item["title"] = title
            made = p.get("authored_date") if o["type"] == "Commit" else None
            if made and re.match(r"\d{4}-\d\d-\d\dT", made):   # a commit by its own date
                item["made_at"] = datetime.fromisoformat(made).astimezone(UTC).isoformat()
        out.append(item)
    disp = disambiguate_labels([(o["id"], o["label"], o["canonical"]) for o in out])
    for o in out:
        o["display_label"] = disp[o["id"]]
    if with_context:
        ctx = await row_context(
            pool, [(uuid.UUID(x["id"]), x["type"], x["canonical"]) for x in out])
        for o in out:
            o.update(ctx.get(uuid.UUID(o["id"]), {}))
            if o["type"] == "Agent" and o.get("who_name"):
                # an agent's line says what it last did; its name is under Who
                o["title"] = o.get("last_did") or o["who_name"][:1].upper() + o["who_name"][1:]
            elif o["type"] == "Agent":
                # without a name beside it those words would read as if they were the thing itself
                o["title"] = o.get("program") or "An agent without a name"
                o["says"] = (f"last wrote: {o['last_did']}" if o.get("last_did")
                             else o["canonical"].removeprefix("agent:"))
    if lines:
        out = [{k: v for k, v in o.items() if k not in _NOT_IN_A_LINE} for o in out]
    return out


# What the table never shows; its texts were nine tenths of an answer.
_NOT_IN_A_LINE = ("props", "label", "subtitle", "display_label")


# The facts a thing is called by when its kind has no name rule of its own, the first there wins.
_TITLE_FACTS = ("subject", "name", "title", "summary", "statement", "text")


# Who wrote a commit where that is proved (ingest/commit_writers.py): the API sets the one the
# project map also reads
COMMIT_WRITERS: Any = None


# What names the one who made a thing, by what the thing is; the first that is there wins.
_WHO_LINKS = ("sent_by", "committed_by", "owned_by")
_WHERE_LINKS = ("in_repo", "works_in", "broadcast_to")


async def row_context(
    pool: asyncpg.Pool, rows: list[tuple[uuid.UUID, str, str]],
) -> dict[uuid.UUID, dict[str, Any]]:
    """For the rows of a table: `who` (the person it is: a seat's own name, else the agent) and
    `project` (the project it is in, bare name), read for all rows together in three queries.
    A message is by its sender, a commit by its committer, a thread by its owner, anything
    written by an agent by the agent that wrote it, an agent by itself; others have no one."""
    from src.orchestrator.conversations import keys_of

    ids = [r[0] for r in rows]
    if not ids:
        return {}
    kind = {r[0]: r[1] for r in rows}
    canon = {r[0]: r[2] for r in rows}
    links = await pool.fetch(
        "SELECT l.from_id AS oid, l.type AS lt, t.canonical AS target, t.type AS tt "
        "FROM links l JOIN objects t ON t.id = l.to_id "
        "WHERE l.from_id = ANY($1::uuid[]) AND l.type = ANY($2::text[]) "
        "  AND (l.valid_until IS NULL OR l.valid_until > now())",
        ids, list(_WHO_LINKS + _WHERE_LINKS))
    writers = {r["object_id"]: r["source_id"] for r in await pool.fetch(
        "SELECT DISTINCT ON (object_id) object_id, source_id FROM assertions "
        "WHERE object_id = ANY($1::uuid[]) AND name IN ('summary','title','subject','name') "
        "ORDER BY object_id, id", ids)}
    who: dict[uuid.UUID, str] = {}
    where: dict[uuid.UUID, str] = {}
    for lt in _WHO_LINKS:
        for r in links:
            if r["lt"] == lt and r["oid"] not in who and r["tt"] in ("Agent", "Seat", "Person"):
                who[r["oid"]] = r["target"]
    for r in links:
        if r["lt"] in _WHERE_LINKS and r["oid"] not in where and r["tt"] == "SoftwareProject":
            where[r["oid"]] = r["target"].removeprefix("repo:")
    if COMMIT_WRITERS is not None and "Commit" in kind.values():
        COMMIT_WRITERS.warm(pool, datetime.now(UTC) - timedelta(days=4))   # behind this read
    written = getattr(COMMIT_WRITERS, "of", None) or {}
    for oid in ids:
        proved = written.get(canon[oid]) if kind[oid] == "Commit" else None
        if proved is not None and proved.agent:
            who[oid] = proved.agent          # the writer, not the one who joined the work
        if oid not in who:
            if kind[oid] in ("Agent", "Seat"):
                who[oid] = canon[oid]
            elif (writers.get(oid) or "").startswith("agent:"):
                who[oid] = writers[oid]
        if kind[oid] == "SoftwareProject":
            where.setdefault(oid, canon[oid].removeprefix("repo:"))
    people = await keys_of(pool, set(who.values()))
    named = set(people.values())
    names = {r["canonical"]: r["v"] for r in await pool.fetch(
        "SELECT DISTINCT ON (o.canonical) o.canonical, a.value #>> '{}' AS v "
        "FROM current_assertions a JOIN objects o ON o.id = a.object_id "
        "WHERE o.canonical = ANY($1::text[]) AND o.type IN ('Seat', 'Agent', 'Person') "
        "  AND a.name IN ('name', 'handle') "
        "ORDER BY o.canonical, (o.type = 'Seat') DESC, (a.name = 'name') DESC",
        list(named))} if named else {}
    names = {c: v for c, v in names.items() if c.startswith("seat:") or "in " not in v}
    # whom a message was written to, by name, so that copies of one mail stand as one line
    mails = [i for i in ids if kind[i] == "Message"]
    to_of: dict[uuid.UUID, list[str]] = {}
    if mails:
        for r in await pool.fetch(
                "SELECT l.from_id, t.canonical AS seat, "
                " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = t.id "
                "   AND a.name IN ('name', 'handle') "
                "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS v "
                "FROM links l JOIN objects t ON t.id = l.to_id "
                "WHERE l.from_id = ANY($1::uuid[]) AND l.type = 'addressed_to' "
                "  AND t.type = 'Seat' AND (l.valid_until IS NULL OR l.valid_until > now()) "
                "ORDER BY l.first_seen", mails):
            if r["v"] and "in " not in r["v"]:
                to_of.setdefault(r["from_id"], []).append(r["v"])
    # the last work of the agents drawn: the newest thing each wrote, for all of them in one read
    agents = [canon[i] for i in ids if kind[i] == "Agent"]
    last_work = {r["source_id"]: r["at"] for r in await pool.fetch(
        "SELECT source_id, max(created_at) AS at FROM assertions "
        "WHERE source_id = ANY($1::text[]) GROUP BY source_id", agents)} if agents else {}
    # and what each last wrote in words (a summary or a subject), to say what it last did
    last_did = {r["source_id"]: r["v"] for r in await pool.fetch(
        "SELECT DISTINCT ON (source_id) source_id, value #>> '{}' AS v FROM assertions "
        "WHERE source_id = ANY($1::text[]) AND name IN ('summary', 'subject') "
        f"  AND {not_a_notice_sql("value #>> '{}'")} "
        "ORDER BY source_id, created_at DESC", agents)} if agents else {}
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for oid in ids:
        item: dict[str, Any] = {}
        if kind[oid] == "Agent" and canon[oid] in last_work:
            item["last_work"] = last_work[canon[oid]].isoformat()
        if kind[oid] == "Agent" and last_did.get(canon[oid]):
            said = last_did[canon[oid]]
            item["last_did"] = line_title(said, None, limit=140) or said
        if kind[oid] == "Agent" and is_program(canon[oid]):
            item["program"] = called(canon[oid])
        elif kind[oid] == "Thread" and is_program(writers.get(oid)):
            item["program"] = called(str(writers[oid]))
        if oid in who:
            person = people.get(who[oid], who[oid])
            item["who"] = person
            item["who_name"] = "You" if person == "operator" else names.get(person) or ""
        if to_of.get(oid):
            item["to"] = to_of[oid]
        if oid in where:
            item["project"] = where[oid]
        elif kind[oid] in FOR_ALL:
            item["for_all"] = True
        out[oid] = item
    return out


async def _package(pool: asyncpg.Pool, res: Result) -> Any:
    """Render a Result into the items the generic renderer consumes, objects become labelled
    rows, rows/values/data pass through. Shared by `run_spec` and the `sections` op (a section
    body is packaged exactly as a top-level composition would be)."""
    if res.kind == "objects":
        return await object_items(pool, res.objects, with_object_cols=res.object_cols,
                                  moved=res.moved, with_context=res.with_context,
                                  lines=res.lines)
    if res.kind == "rows":
        return res.rows
    if res.kind == "data":
        return res.data  # a Function's / sections' native output, passed through untouched
    return res.values


def _count_leaves(node: Any) -> int:
    """How many actual rows a nested "data" dict holds, not `len(dict)` (top-level keys,
    what `run_spec`'s own `count` field already means and keeps meaning; this is the honest
    total `take`/`depth` bound against, the number the large-response problem is actually
    about). A dict recurses (section -> arc -> owner ...); a list is that many rows; a
    scalar is one."""
    if isinstance(node, dict):
        return sum(_count_leaves(v) for v in node.values())
    if isinstance(node, list):
        return len(node)
    return 1


def _bound_items(
    items: Any, *, fields: list[str] | None, take: int | None, depth: int | None,
    offset: int | None = None,
) -> tuple[Any, dict[str, dict[str, int]]]:
    """The lens doing its own job instead of leaning on `budget.fit()`'s blind backstop: a
    caller who knows they want 3 rows of 2 fields should never have to receive 53 full rows
    and pay the trim after. Same "no silent caps" law as `fit()` (same "shown"/"of" shape
    too, so a reader who's seen one has seen both): every path this actually trims is
    reported, never a quiet drop. Structural dict nesting (a `group`'s own section/arc/owner
    keys) is walked, never filtered by `fields`, `fields` only ever prunes a leaf row's own
    columns; `depth` collapses everything below the requested level to its honest count
    rather than silently rendering it flat (a caller who asked for depth=1 must not be
    quietly handed depth=3).

    `offset`: `take` alone can only ever show the first N of a list, on every call,
    forever, there is no way to ask for the next N. Measured live: a 603-item open-threads
    composition, asked for with no lens at all, correctly reported `_bounded: shown 37 of
    603` (the generic backstop does announce itself) but offered no way to see items
    38-603 short of building ~20 separate narrower, hand-partitioned compositions
    (owner-by-owner, keyword-by-keyword), the actual workaround this problem forced.
    `offset` skips N before taking, so `take=50, offset=50` is page 2 of the same ordering
    the composition's own op-tree already produced (rank/order runs inside the op-tree,
    this never re-sorts, same law `take` alone already held), one simple, honest counter,
    not a stateful cursor token, because the ordering itself is already stable per spec."""
    dropped: dict[str, dict[str, int]] = {}
    start = offset or 0

    def walk(node: Any, path: tuple[str, ...], remaining_depth: int | None) -> Any:
        if isinstance(node, dict):
            if remaining_depth is not None and remaining_depth <= 0:
                total = _count_leaves(node)
                dropped[".".join(path) or "(root)"] = {"shown": 0, "of": total}
                return {"_count": total}
            next_depth = None if remaining_depth is None else remaining_depth - 1
            return {k: walk(v, (*path, str(k)), next_depth) for k, v in node.items()}
        if isinstance(node, list):
            end = start + take if take is not None else None
            kept = node[start:end]
            if start or (take is not None and len(node) > start + len(kept)):
                entry = {"shown": len(kept), "of": len(node)}
                if start:
                    entry["offset"] = start
                dropped[".".join(path) or "(root)"] = entry
            return [_bound_row(x, fields) for x in kept]
        return node

    return walk(items, (), depth), dropped


def _bound_row(item: Any, fields: list[str] | None) -> Any:
    if fields and isinstance(item, dict):
        return {k: item[k] for k in fields if k in item}
    return item


async def run_spec(
    pool: asyncpg.Pool, spec: dict[str, Any], subject: uuid.UUID | None = None,
    name: str = "(spec)", caller: str | None = None,
    *, fields: list[str] | None = None, take: int | None = None, depth: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    """Evaluate an op-tree and package the Result for the generic renderer. The inline
    composer runs an ephemeral working spec through here as you edit chips, no save.
    `caller` is who is reading (an agent id, 'operator'/'console' for the human's own
    surfaces, None for anonymous), the reflection ACL's input, carried to the ops on a
    contextvar so a nested select inherits it without parameter-threading.

    `fields`/`take`/`depth` (projection/pagination) bound the packaged result before it
    ever reaches a caller: `fields` keeps only the named columns on each leaf row, `take`
    caps each list to its first N (composition ops already put the most relevant rows
    first, rank/order run inside the op-tree, this never re-sorts), `depth` caps how many
    nested dict levels (a `group`'s own section/arc/owner structure) get walked before
    collapsing to an honest count. None (the default, every existing caller) is a complete
    no-op, untouched items, unchanged shape, byte-identical to before this existed.

    `offset` skips N items before `take`, `take` alone can only ever show a list's first
    N, forever; `take=50, offset=50` is page 2 of the same stable ordering the op-tree
    already produced. A 603-item composition used to force a caller into building dozens
    of hand-partitioned narrower compositions just to see past item 37, this is the plain
    counter that replaces that workaround."""
    token = _ACL_CALLER.set(caller) if caller is not None else None
    try:
        res = await _eval(pool, spec, subject)
        items = await _package(pool, res)
    finally:
        if token is not None:
            _ACL_CALLER.reset(token)
    count = len(items) if isinstance(items, list | dict) else 1
    out: dict[str, Any] = {"composition": name, "kind": res.kind, "count": count,
                           "items": items, "spec": spec}
    if fields or take is not None or depth is not None or offset is not None:
        out["items"], dropped = _bound_items(items, fields=fields, take=take, depth=depth,
                                             offset=offset)
        if dropped:
            # `_projected`, never `_bounded`: `budget.fit()` (the later, generic backstop
            # every MCP tool result passes through, mcp_server.BoundedMCP.call_tool) writes
            # its own `_bounded` key if the response is still over budget after this; a
            # shared key name would let one silently clobber the other's honest receipt.
            out["_projected"] = {"tool": "run_composition", "note": (
                "you asked for a bounded view: this names exactly what's not shown, same "
                "as an unrequested trim would."), "dropped": dropped}
    return out


async def run_composition(
    pool: asyncpg.Pool, ref: str, subject: uuid.UUID | None = None,
    caller: str | None = None,
    *, fields: list[str] | None = None, take: int | None = None, depth: int | None = None,
    offset: int | None = None,
) -> dict[str, Any]:
    """Execute a saved composition (by name or id), optionally against a subject.
    `caller` = who is reading (the reflection ACL's input, see run_spec). `fields`/`take`/
    `depth`/`offset`, see run_spec; a roadmap-sized composition (61K chars, 53 threads,
    unbounded, was the original proof case) can now be asked for narrow and small in one
    call instead of shipping whole and getting post-processed by hand, and `offset` pages
    past the first `take` instead of forcing a hand-partitioned rebuild per page."""
    spec = await _spec_of(pool, ref)
    if spec is None:
        return {"error": f"no composition {ref!r}"}
    return await run_spec(pool, spec, subject, name=ref, caller=caller,
                          fields=fields, take=take, depth=depth, offset=offset)


# --- default compositions (templates, the engine's opinions, now forkable) --
# `operational-vs-disclosed-geography` is the former `discrepancy` read-model, expressed
# as a composition: opinion has left the engine, it's a named, forkable spec the user
# owns. (Single-subject; the cluster-following nuance of discrepancy.py is left aside.)
GEOGRAPHY_DISCREPANCY: dict[str, Any] = {
    "op": "subtract",
    "left": {"op": "collect", "transform": "country", "properties": ["location"],
             "from": {"op": "traverse", "from": {"op": "subject"},
                      "direction": "both", "hops": 2}},
    "right": {"op": "collect", "transform": "country", "properties": list(_HOME_PROPS),
              "from": {"op": "subject"}},
}
# `briefing`: "where am I?" restored in one read (the arrival prosthesis: a returning human
# and a fresh Claude share the same zero-context state). Formerly three hand-written SQL queries;
# now a `sections` op-tree, each section a pure select->(order->take)->table. Opinion left the
# engine: the briefing is a page of compositions the user can fork, not coded output.
BRIEFING: dict[str, Any] = {
    "op": "sections",
    "sections": [
        # the raw open-thread select showed 919 rows on 2026-07-11, 850 of them untouched
        # miner echoes; the wall function is the graded truth
        {"title": "The wall: what's genuinely unresolved",
         "body": {"op": "function", "name": "wall"}},
        {"title": "Recent work: what just happened",
         "body": {"op": "table",
                  "from": {"op": "take", "n": 8,
                           "from": {"op": "order", "by": "authored_date", "dir": "desc",
                                    "from": {"op": "select", "object_type": "Commit",
                                             "where": [{"property": "summary",
                                                        "op": "present"}]}}},
                  "columns": [{"name": "change", "property": "summary"},
                              {"name": "scope", "property": "scope"},
                              {"name": "when", "property": "authored_date"}]}},
        {"title": "Resolved: self-healed by later commits",
         "body": {"op": "table",
                  "from": {"op": "select", "object_type": "Thread",
                           "where": [{"property": "status", "op": "eq", "value": "resolved"}]},
                  "columns": [{"name": "thread", "property": "summary"},
                              {"name": "by", "property": "resolved_in"},
                              {"name": "because", "property": "resolved_because"}]}},
    ],
}
# `decision-log`: the project's WHY, mined into `Decision` objects. Formerly a SQL Function;
# now a single-section `sections` op-tree: the `of:"first"` (show-original) rollup plucks each
# decision's `decided_in` commit canonical + date (the renderer formats the ISO date), ordered
# newest-first. `summary present` drops empty rows. A kind filter is a `where` the user forks in.
DECISION_LOG: dict[str, Any] = {
    "op": "sections",
    "sections": [
        {"title": "Decisions: the project's WHY (mined from commit rationale)",
         "body": {"op": "order", "by": "when", "dir": "desc",
                  "from": {"op": "table",
                           "from": {"op": "select", "object_type": "Decision",
                                    "where": [{"property": "summary", "op": "present"},
                                              {"property": "imported_from", "op": "absent"}]},
                           "columns": [
                               {"name": "decision", "property": "summary"},
                               {"name": "kind", "property": "kind"},
                               # the gray: a value here means this entry is dead, its
                               # successor's short id + summary ride along, so the log
                               # skims honestly without hiding the history
                               {"name": "superseded", "property": "superseded_because"},
                               {"name": "in", "rollup": {"direction": "out",
                                    "link_type": "decided_in", "of": "first",
                                    "property": "canonical"}},
                               {"name": "when", "rollup": {"direction": "out",
                                    "link_type": "decided_in", "of": "first",
                                    "property": "authored_date"},
                                # most decisions are recorded directly, with no commit to
                                # date them: undated, they led the log in no order at all
                                "else": "created_at"},
                           ]}}},
    ],
}
# the scoped arrival briefing: orient's project view as a pure composition (was bespoke SQL
# in mcp_server._project_briefing). The fleet-wide `briefing`'s selects, intersected with
# the subject project's in_repo neighbourhood and recency-ordered. Run with a SoftwareProject
# subject; each section is take(table(order(intersect(select, traverse)))).
PROJECT_BRIEFING: dict[str, Any] = {
    "op": "sections",
    "sections": [
        # open_threads: the project's unresolved set, recency-desc. The pure op-tree can't
        # express "obligations first" (single-key order, no computed priority), so orient's
        # assembly layer (mcp_server._project_briefing) re-ranks this, obligations float above
        # ordinary threads, and display-caps at 25. The `take` here is only a safety ceiling on
        # the set the ranker sees; a standalone fork still gets the recency-ordered lens.
        {"title": "open_threads", "body": {
            "op": "take", "n": 100, "from": {
                "op": "table", "columns": [{"property": "summary"}, {"property": "kind"},
                                           {"property": "is_handoff"}],
                "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                    "op": "intersect", "sets": [
                        {"op": "select", "object_type": "Thread", "where": [
                            {"property": "status", "op": "eq", "value": "open"}]},
                        {"op": "traverse", "from": {"op": "subject"}, "direction": "in",
                         "link_type": "in_repo", "hops": 1}]}}}}},
        # superseded decisions leave the recent lens (the supersedes verb): a corrected
        # hypothesis must not brief the next session as if it still stood. The record
        # keeps it; the decision-log (audit view) still lists it under its successor.
        {"title": "recent_decisions", "body": {
            "op": "take", "n": 15, "from": {
                "op": "table", "columns": [{"property": "id"}, {"property": "summary"},
                                           {"property": "kind"}, {"property": "is_handoff"}],
                "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                    "op": "intersect", "sets": [
                        {"op": "select", "object_type": "Decision", "where": [
                            {"property": "superseded_by", "op": "absent"},
                            # ...and never brief a human or agent with the miner's
                            # retracted slop: the janitor sweeps its own output, and the
                            # record keeps every row
                            {"property": "retracted", "op": "absent"},
                            # a record read from a file is never briefed as one of ours
                            {"property": "imported_from", "op": "absent"}]},
                        {"op": "traverse", "from": {"op": "subject"}, "direction": "in",
                         "link_type": "in_repo", "hops": 1}]}}}}},
        # the live tensions: held polarities the session inherits (not a verdict). A Tension
        # is its own type, so grade-resolution / consolidation never flatten it into an answer.
        {"title": "tensions", "body": {
            "op": "take", "n": 20, "from": {
                "op": "table", "columns": [{"property": "pole_a"}, {"property": "pole_b"},
                                           {"property": "lean"}],
                "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                    "op": "intersect", "sets": [
                        {"op": "select", "object_type": "Tension"},
                        {"op": "traverse", "from": {"op": "subject"}, "direction": "in",
                         "link_type": "in_repo", "hops": 1}]}}}}},
        # the project's registered blind spots: the shape of its own ignorance, what the
        # harness here cannot see, and where the real verification lives. Held like
        # a Tension (its own type, never resolved away); orient speaks them so a session
        # knows before it trusts a green harness.
        {"title": "blind_spots", "body": {
            "op": "take", "n": 10, "from": {
                "op": "table", "columns": [{"property": "surface"}, {"property": "cannot_see"},
                                           {"property": "verify_with"}],
                "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                    "op": "intersect", "sets": [
                        {"op": "select", "object_type": "BlindSpot"},
                        {"op": "traverse", "from": {"op": "subject"}, "direction": "in",
                         "link_type": "in_repo", "hops": 1}]}}}}},
    ],
}


def _roadmap_status_group(status: str) -> dict[str, Any]:
    """arc -> owner over one project's threads at a given status: pure op-tree, no Function
    needed. Closing a thread is itself a self_declared act (capture.py/dispose.py), so an
    untouched resolved/retracted thread cannot exist by construction, the echo-filter the
    open section still needs (see `_fn_roadmap_open`) simply does not apply here."""
    return {
        "op": "group", "by": "arc", "body": {
            "op": "group", "by": "owner", "from": {"op": "these"}, "body": {
                "op": "table", "from": {"op": "these"},
                "columns": [{"property": "id"}, {"property": "summary"},
                           {"property": "kind"}]}},
        "from": {"op": "intersect", "sets": [
            {"op": "select", "object_type": "Thread",
             "where": [{"property": "status", "op": "eq", "value": status}]},
            {"op": "traverse", "from": {"op": "subject"}, "direction": "in",
             "link_type": "in_repo", "hops": 1}]},
    }


def _roadmap_open_group() -> dict[str, Any]:
    """arc -> owner over the open bucket: the function-output-re-entering-the-op-tree case.
    `roadmap_open` still has to be a Function (the echo-filter is real evidence-provenance
    logic no `select` can express), but its output is no longer a dead-end leaf, so the
    arc/owner nesting is the same `group`-by-arc-then-owner op-tree `_roadmap_status_group`
    already uses for resolved/retracted, just sourced from a Function instead of a
    `select`. No `table` step needed at the leaf: `roadmap_open`'s own rows already carry
    exactly the columns a table step would fetch."""
    return {
        "op": "group", "by": "arc", "from": {"op": "function", "name": "roadmap_open"},
        "body": {"op": "group", "by": "owner", "from": {"op": "these"},
                 "body": {"op": "these"}},
    }


# The migrated roadmap: the composition-abstraction read half, the proof case; `open` was
# later restored to a pure `group`-by-arc-then-owner tree too, once a Function's output
# could re-enter the op-tree. `sections` stays keyed by status, not arc, at the top level,
# deliberately: arc as the single top-level axis across all three statuses would need
# unioning a Function-sourced set with two `select`-sourced ones under one grouping, a
# bigger, structurally different change `group` consuming a function-node doesn't by itself
# imply. All three sections are now the same shape one level down, arc -> owner -> threads,
# `open` via `_roadmap_open_group`, `resolved`/`retracted` via `_roadmap_status_group`.
ROADMAP: dict[str, Any] = {
    "op": "sections",
    "sections": [
        {"title": "open", "body": _roadmap_open_group()},
        {"title": "resolved", "body": _roadmap_status_group("resolved")},
        {"title": "retracted", "body": _roadmap_status_group("retracted")},
    ],
}


# The migrated docs composition: simpler than roadmap, no Function needed at all: `topic`
# is a real stored property, one `group` level is the whole shape. `where: topic present`
# excludes an untopiced Reference entirely (deliberate, unchanged from docs.py's own note:
# `topic` is exactly what marks the seeded docs canon, never a catch-all bucket a plain
# fleet-wide Reference would fall into). The fixed section order
# (getting-started/concepts/reference/deployment/history) was presentation policy living
# outside the op-tree: app.py's /canon route re-sorted the returned dict by hand. A route
# special-casing a composition's own output is exactly the pattern this composition
# refuses: `group`'s new `sequence` param moves the policy into the op-tree, where every
# reader of this composition (the route, /ui, a future consumer) gets the same order for
# free, and the route-level re-sort retires with it.
DOCS: dict[str, Any] = {
    "op": "group", "by": "topic",
    "sequence": ("getting-started", "concepts", "reference", "deployment", "history"),
    "from": {"op": "select", "object_type": "Reference",
             "where": [{"property": "topic", "op": "present"}]},
    "body": {"op": "table", "from": {"op": "these"},
             "columns": [{"property": "canonical"}, {"property": "name"},
                        {"property": "vendor"}]},
}


# The live desk: "what's actionable for the operator right now," the wedge meant to end
# the briefs rot. Expressible today with existing ops + Functions, no `group` needed,
# three flat sections. Resolved/stale fall out by construction: `status=open` in each
# select excludes them, nothing further to build. `decisions_awaiting_a_call` is a
# Function (fleet_messages isn't the object graph, so it can't be a pure op, same class as
# `desk_decisions`'s own docstring explains). `drift_alarms` depends on `severity`
# actually being stamped, today only `alarm_schema_drift` does.
#
# The write leg: `owed_to_you`/`drift_alarms` carry a `row_action` resolving a real
# thread, `resolve_thread`. `decisions_awaiting_a_call`'s own action (`settle`) is
# attached directly inside `_fn_desk_decisions` itself, not here: a Function's output is
# Python-native, no `row_action` templating applies to it.
_RESOLVE_ACTION = {"action": "resolve_thread", "args": {"ref": {"property": "id"}}}

LIVE_DESK: dict[str, Any] = {
    "op": "sections",
    "sections": [
        {"title": "owed_to_you", "body": {
            "op": "table", "columns": [{"property": "id"}, {"property": "summary"},
                                       {"property": "kind"}],
            "row_action": _RESOLVE_ACTION,
            "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                "op": "select", "object_type": "Thread", "where": [
                    {"property": "status", "op": "eq", "value": "open"},
                    {"property": "owner", "op": "eq", "value": "operator"}]}}}},
        {"title": "decisions_awaiting_a_call",
         "body": {"op": "function", "name": "desk_decisions"}},
        {"title": "drift_alarms", "body": {
            "op": "table", "columns": [{"property": "id"}, {"property": "summary"}],
            "row_action": _RESOLVE_ACTION,
            "from": {"op": "order", "by": "recency", "dir": "desc", "from": {
                "op": "select", "object_type": "Thread", "where": [
                    {"property": "status", "op": "eq", "value": "open"},
                    {"property": "severity", "op": "eq", "value": "alarm"}]}}}},
    ],
}


# The fleet strip: the pilot proving "everything becomes a Composition" on the cheapest
# possible case: zero UI code, no view-type registry, no branch in renderWallView. Two
# Functions because neither leg is expressible as a pure op (liveness/seatedness are
# derived at read time from agent_mounts, not stored graph properties on Agent, see
# _fn_fleet_live_agents's own docstring). Ranked, never the wall the plain "fleet"
# composition already renders (every agent the graph knows, unfiltered).
FLEET_STRIP: dict[str, Any] = {
    "op": "sections",
    "sections": [
        # The two halves are scoped differently (pulse fleet-wide, live_agents
        # project-scoped): label it, never silently rescope either leg. The fleet-wide
        # number is genuinely useful; say what each half covers.
        {"title": "pulse (fleet-wide)", "body": {"op": "function", "name": "fleet_pulse_line"}},
        {"title": "live_agents (this project only)",
         "body": {"op": "function", "name": "fleet_live_agents"}},
    ],
}


# The census entry point's two fixed-args saved compositions: a new named tool was the wrong
# shape, the direction is fewer tools, and `census` was already a composition Function.
# Two separate saved compositions, one per `kind`, rather than one composition taking a
# variable arg, the exact same wall mail_threads hit above (a Function that reads `args.X`
# at call time cannot be baked into a single saved spec with one fixed value and still
# answer every caller's question). `graph_census` stays registered as a hidden deprecated
# alias for any caller who already knows its name.
CENSUS_SEAT_PROPERTY_CONTRADICTIONS: dict[str, Any] = {
    "op": "function", "name": "census", "args": {"kind": "seat_property_contradictions"},
}
CENSUS_COHORT: dict[str, Any] = {
    "op": "function", "name": "census", "args": {"kind": "cohort"},
}


# The backlog view: a parity census gap. The console had a lens for the fleet's own live
# bodies (/fleet, and its own composition-engine port FLEET_STRIP above) but none for its
# open obligations, the other half of "what needs attention." Zero new UI code, same as
# fleet-strip's own pilot: `obligation_backlog` is already registered and subject-free, so
# wrapping it as its own saved composition is the whole port. osiris.js's generic
# `renderData` (its own dict/list-shaped Function-output path, the render-hygiene ratchet's
# intended exit for exactly this kind of page) renders by_project/by_seat as tables and the
# scalar counts as header chips with no bespoke renderer, in Python or JS, needed at all.
BACKLOG: dict[str, Any] = {"op": "function", "name": "obligation_backlog"}


# The mail overview: the overview-only half of /mail's port. `mail_threads` (registered as
# a Function, above) is not saved as its own composition here, it takes `args.box`, and a
# saved composition with a baked-in box would only ever show one fixed mailbox. The
# drill-in: each row's own `row_action` runs mail_threads for that row's box via the
# "run:" navigation dispatch, a click switches the board to that box's threads, no manual
# args-input mechanism needed. Closes the gap this comment used to flag as open.
MAIL_OVERVIEW: dict[str, Any] = {
    "op": "function", "name": "mail_overview",
    "row_action": {"action": "run:mail_threads", "args": {"box": {"property": "box"}}},
}


DEFAULT_COMPOSITIONS: dict[str, dict[str, Any]] = {
    "operational-vs-disclosed-geography": GEOGRAPHY_DISCREPANCY,
    # the arrival briefing: a `sections` op-tree, no longer a hand-written Function.
    "briefing": BRIEFING,
    # the scoped briefing: orient's per-project bearings, subject = a SoftwareProject.
    "project-briefing": PROJECT_BRIEFING,
    # the migrated roadmap: subject = a SoftwareProject.
    "roadmap": ROADMAP,
    # the migrated docs canon: no subject needed.
    "docs": DOCS,
    # the live desk: no subject needed.
    "live-desk": LIVE_DESK,
    # the fleet strip's migration pilot: not "fleet" (taken: every agent the graph knows,
    # unranked). No subject needed.
    "fleet-strip": FLEET_STRIP,
    # The smallest entry point, folded: population counts three obligations were stuck without.
    # No subject needed, one kind fixed each (see
    # CENSUS_SEAT_PROPERTY_CONTRADICTIONS/CENSUS_COHORT's own comment for why two
    # compositions, not one taking a variable arg).
    "census-seat-property-contradictions": CENSUS_SEAT_PROPERTY_CONTRADICTIONS,
    "census-cohort": CENSUS_COHORT,
    # /fleet's full-fidelity port: additive, the route stays live beside this for a
    # side-by-side look before anything retires. Neither "fleet" (every agent ever seen,
    # no liveness) nor "fleet-strip" (one project, live+seated only) is this:
    # soul-folding, doors/ancestors (flattened to prose, see _fn_fleet_live's own
    # docstring for what that means and why), the wake ledger, the hourly budget, and the
    # cross-project view all live here. No subject needed.
    "fleet-live": {"op": "function", "name": "fleet_live"},
    # The backlog view: see BACKLOG's own comment above for why this needed no bespoke
    # renderer at all, in Python or JS. No subject needed.
    "backlog": BACKLOG,
    # /mail's overview half: no subject needed. mail_threads stays a Function only (no
    # saved composition): see MAIL_OVERVIEW's own comment for why a fixed-box composition
    # isn't the right shape yet.
    "mail": MAIL_OVERVIEW,
    # /overhead's port: no subject needed; the harness-cost + retained-telemetry
    # read-model, one Function, two data sources (see _fn_overhead).
    "overhead": {"op": "function", "name": "overhead"},
    # /desk's landing roster: the roster itself stays read-only (counts, not individual
    # debts, see _fn_desk_overview's own docstring). The write side lives on
    # desk_project, walked into with args.project (own docstring: done/not mine/later on
    # a debt, settle on an ask, embedded directly on each row). desk_project stays a
    # Function only, same shape as mail_threads/args.box, no saved composition.
    "desk": {"op": "function", "name": "desk_overview"},
    # the former bespoke read-models, now forkable compositions over named Functions,
    # opinion left engine code (no more hardcoded read-model + bespoke MCP tool per lens).
    "co-investment-ties": {"op": "function", "name": "coinvest"},
    "who-is-this": {"op": "function", "name": "subject_report"},
    # The upstream-centric read: subject = any object a read-set could point at (Message,
    # URL, or ordinary object). REST/MCP mirrors are the existing generic composition
    # routes (POST /compositions/upstream-readers/run,
    # composition(action='run', name='upstream-readers')), no bespoke route pair needed.
    "upstream-readers": {"op": "function", "name": "upstream_readers"},
    "screen-financing-network": {"op": "function", "name": "screen_network"},
    # the dedicated canon view: the project's design memory (Palantir/Notion + own docs),
    # rendered as a sectioned read-model. Run with no subject; `consult_canon(q)` queries it.
    "design-canon": {"op": "function", "name": "canon", "args": {}},
    # the type catalog this system ships: schema.py's static manifest, deliberately not
    # catalog.py's live accretive one. No subject needed; also the pool-free source
    # docs_compiler.py's REFERENCE.md render reads.
    "reference": {"op": "function", "name": "reference_catalog"},
    # the decision log: the project's WHY, a `sections` op-tree (was a Function).
    "decision-log": DECISION_LOG,
    # the family audit: what drifted across a set of similar repos (every ingested family).
    "family-consistency": {"op": "function", "name": "family"},
    # content drift: for the files a family shares, do they agree (license type / config bytes)?
    "family-drift": {"op": "function", "name": "family_drift"},
    # the portfolio map: every ingested repo's stack + what it's about (distinctive terms),
    # cross-repo cognition's gather step; the lens/tripwire names the shared primitives.
    "portfolio": {"op": "function", "name": "portfolio"},
    # the heartbeat digest: what the off-the-clock pulse found while you were away.
    "pulse-digest": {"op": "function", "name": "pulse"},
    # the fleet roster: every Claude instance registered in the shared graph, its model and
    # project, on the human console. A pure op-tree (select Agent -> table), not a
    # hardcoded panel: the composer discipline holds even here.
    "fleet": {
        "op": "table",
        "from": {"op": "select", "object_type": "Agent"},
        "columns": [
            {"name": "agent", "property": "name"},
            {"name": "model", "property": "source_model"},
            {"name": "project", "property": "project"},
        ],
    },
    # the developer project browser, decomposed: no longer a hardcoded Function, a pure
    # op-tree the user owns. `select` the repos -> `table` with rollup columns (Notion
    # database+rollups) -> `order` by last-touched. This is what "everything is composed"
    # means in practice.
    # This was the enumeration entry point already, but `name` alone isn't addressable (no
    # canonical/id to act on) and gave no way to tell a real repo from the
    # zero-commit/zero-file registry noise, `canonical` and `on_disk_path` are both plain
    # object columns / assertion properties already, so this is wiring, not construction
    # (measured live: 60 active SoftwareProjects, most 0 commits/0 files).
    "projects": {
        "op": "order", "by": "last_touched", "dir": "desc",
        "from": {
            "op": "table",
            # status="any": the client-side active/all toggle needs every status in one
            # fetch to filter locally, same shape the hardcoded /projects route already
            # fetches (every status, client-side toggle), the `status` column below is
            # what the toggle actually reads.
            "from": {"op": "select", "object_type": "SoftwareProject", "status": "any"},
            "columns": [
                # Name: the old /projects route's own "project never repo" ruling,
                # `strip_prefix` opts into stripping a genuinely-unnamed project's
                # canonical scheme rather than showing it raw, `unnamed` is the honest
                # sibling flag so the frontend marks it distinct instead of passing a
                # stripped id off as a real name. Policy lives here (a composition-owned
                # opt-in), never in `_col_value`'s own shared "name" resolution (every
                # other composition's `property:"name"` column stays type-neutral, raw
                # canonical on no-match).
                {"name": "project", "name_fallback": {"strip_prefix": "repo:"}},
                {"name": "unnamed", "name_fallback": {"strip_prefix": "repo:",
                                                       "field": "unnamed"}},
                {"name": "canonical", "property": "canonical"},
                {"name": "status", "property": "status"},
                {"name": "on_disk_path", "property": "on_disk_path"},
                # Object count: the old /projects route's own object_count, every object
                # reached via in_repo, no type filter, same rollup shape as commits/files
                # below but object_type omitted (_rollup's own "optionally filtered to
                # object_type", the whole-link-set count).
                {"name": "object_count", "rollup": {"direction": "in", "link_type": "in_repo",
                                                    "of": "count"}},
                {"name": "commits", "rollup": {"direction": "in", "link_type": "in_repo",
                                               "object_type": "Commit", "of": "count"}},
                {"name": "files", "rollup": {"direction": "in", "link_type": "in_repo",
                                             "object_type": "File", "of": "count"}},
                {"name": "last_touched", "rollup": {"direction": "in", "link_type": "in_repo",
                                                    "object_type": "Commit", "of": "max",
                                                    "property": "authored_date"}},
                # Bucket: the old /projects route's own badge, triage's existing bucket
                # classification (orphan/contradicted/duplicate_suspect/stale/hub/thin/normal),
                # never re-derived. Buckets mode defaults to status="active" (no "any" of
                # its own yet), so a retired project degrades to bucket=None here, honest,
                # not a crash; every active project (the population the badges were ever
                # meant to flag) is covered.
                {"name": "bucket", "function": {"name": "triage",
                                                "args": {"mode": "buckets",
                                                         "object_type": "SoftwareProject",
                                                         "limit": 2000},
                                                "field": "bucket"}},
                {"name": "contradicted_on", "function": {"name": "triage",
                                                         "args": {"mode": "buckets",
                                                                  "object_type": "SoftwareProject",
                                                                  "limit": 2000},
                                                         "field": "contradicted_on"}},
                # Worktree nesting: every live Worktree's own name+branch, grouped by
                # parent, see _fn_project_worktrees' own docstring for the frontend
                # follow-up this backend piece deliberately does not build (the shared
                # table() renderer already shows this as flattened prose via _flatVal,
                # not indented rows).
                {"name": "worktrees", "function": {"name": "project_worktrees", "args": {},
                                                   "field": "worktrees"}},
            ],
            # Click-through: the old /projects route's own openProjectInBrowse, bind_subject,
            # not args, since "browse" is an op-tree with no Function to drill into via
            # run-spec. The client runs browse's own saved composition with this row's
            # project as subject; browse's own subject_link (see its own entry above)
            # narrows to exactly that project's in_repo set.
            "row_action": {"action": "run:browse", "bind_subject": True},
        },
    },
    "project": {"op": "function", "name": "project"},
    # the per-object provenance timeline: how the graph came to believe a thing.
    "lap": {"op": "function", "name": "lap"},
    # the graph auditing itself: report-only findings, testimony not verdicts.
    "graph-lint": {"op": "function", "name": "lint"},
    # The census half of triage-as-a-primitive: types + counts + health, the left pane.
    # Buckets (the middle pane, per-type drill) needs args.object_type per call, so it has
    # no static saved composition, reach it via
    # run-spec/{"op":"function","name":"triage","args":{"mode":"buckets","object_type":...}}
    # or the `triage` MCP tool directly, the same ephemeral path mail_threads/desk_project use.
    "type-census": {"op": "function", "name": "triage"},
    # The four numbers as a standing surface, fleet-wide by default: how much of thread
    # closure is held by structure vs memory. Per-project scope is args.repo (no static
    # saved composition for that, same reason `triage` buckets mode has none, reach it via
    # run-spec or the `closure_health` MCP tool directly).
    "closure-health": {"op": "function", "name": "closure_health"},
    "echoes": {"op": "function", "name": "echoes"},
    # The one wall law: the graded unresolved view, orient's law as a lens.
    "the-wall": {"op": "function", "name": "wall", "args": {"me": ["operator"]}},
    # Browse's first proof: the entity explorer's own object-set load (console.js's
    # loadObjectSet, a bespoke /objects?type=... fetch feeding a hand-rolled table/board
    # renderer) proven as a composition, the newest 200 active objects, no type filter,
    # rendered through Osiris.renderResult exactly like any other saved composition since
    # the composer shell already runs/renders any saved spec generically. Deliberately
    # narrow, not yet a full port: type-pill filtering, search, sort-toggle, and
    # room-scoping all stay Browse-specific UI chrome for now, the op-tree vocabulary has
    # `select`'s own `object_type`/`where` for the first two, but no "current UI room"
    # concept to express the third, and a full port would mean either extending the op
    # vocabulary or wrapping this in a Function; scoped here to proving the render path
    # works end-to-end for real object data before touching any of that. The hardcoded
    # page stays live, nothing is cut by this entry.
    # `subject_link` is opt-in, inert on every unsubjected run (the entity explorer's own
    # load, every test built against the earlier piece), a subject-bound run (projects'
    # click-through row_action) narrows to that project's own in_repo neighborhood instead
    # of the global top-200.
    "browse": {"op": "take", "n": 200,
               "from": {"op": "order", "by": "recency", "dir": "desc",
                        "from": {"op": "select",
                                 "subject_link": {"link_type": "in_repo", "direction": "in"}}}},
}

# The shelf: which sidebar section a lens belongs to + one line of 'when to open this'.
# Applied by the seeder to defaults and to already-saved compositions whose names it
# knows, replacing what used to be 19 flat, hard-to-navigate chips.
_COMP_META: dict[str, tuple[str, str]] = {
    "briefing": ("arrive", "start here: the graded wall, recent work, what self-healed"),
    "pulse-digest": ("arrive", "what the autonomic loop sensed lately"),
    "the-wall": ("wall", "what is GENUINELY unresolved: obligations first, echoes counted"),
    "live-desk": ("wall", "what's actionable for the operator right now: owed, decisions, "
                          "drift alarms"),
    "fleet-strip": ("fleet", "live co-agents right now, ranked: not the wall 'fleet' already "
                             "renders"),
    "fleet-live": ("fleet", "the full roster: every project, souls folded by generation, "
                            "doors/ancestors, the wake ledger and hourly budget"),
    "mail": ("fleet", "every mailbox with traffic, busiest-latest first (overview only: "
                      "see mail_threads for one box)"),
    "desk": ("wall", "what you owe each project, oldest first: see desk_project for one "
                     "(overview only, same shape as mail/mail_threads)"),
    "backlog": ("wall", "every open obligation, by project and by seat, past-window "
                        "flagged: desk's own per-project gauge widened fleet-wide, plus "
                        "who's actually carrying it"),
    "open threads": ("wall", "the raw unresolved list (ungraded: prefer the-wall)"),
    "echoes": ("wall", "the triage pile: untouched miner echoes, oldest first"),
    "decision-log": ("memory", "every decision with its WHY; superseded entries grayed"),
    "design-canon": ("memory", "the design memory: ask it before re-deriving"),
    "reference": ("memory", "the type catalog osiris SHIPS: static and pool-free, never a "
                            "live accretive stub"),
    "docs": ("memory", "the docs canon by topic: getting-started, concepts, reference, "
                       "deployment, history"),
    "recent work": ("memory", "latest commits across the graph"),
    "changelog by area": ("memory", "what changed, grouped by area"),
    "fable-commits": ("memory", "commits authored by fleet sessions"),
    "the composer arc": ("memory", "the composer's own build history"),
    "fleet": ("fleet", "every agent the graph knows"),
    "projects": ("fleet", "all repos by recency of touch"),
    "project": ("fleet", "one repo's brief: focus a repo or pass args.repo"),
    "project-briefing": ("fleet", "a project's scoped briefing (what orient reads)"),
    "portfolio": ("fleet", "the operator's repos as a portfolio"),
    "roadmap": ("fleet", "a project's work map: open/resolved/retracted, arc then owner"),
    "graph-lint": ("engine", "the graph auditing itself: findings, not verdicts"),
    "type-census": ("engine", "every type's health: counts, orphans, thin, median links"),
    "closure-health": ("engine", "the four numbers: how much of thread closure is held by "
                                 "structure vs memory, fleet-wide"),
    "census-seat-property-contradictions": ("engine", "every (seat, property) pair "
        "currently holding more than one live distinct value, fleet-wide"),
    "census-cohort": ("engine", "the adoption instrument's own cohort-aged "
        "connectivity figures"),
    "family-consistency": ("engine", "config families that should agree but don't"),
    "family-drift": ("engine", "how config families drift over time"),
    "lap": ("engine", "one object's provenance timeline: how belief formed"),
    "upstream-readers": ("engine", "who could plausibly trace to this upstream object, "
                                   "and what they went on to write"),
    "overhead": ("engine", "what the harness itself costs: hidden channels, cache vs "
                          "fresh, reminders, compactions, retained telemetry"),
    "operational-vs-disclosed-geography": ("casework", "where an org operates vs claims"),
    "co-investment-ties": ("casework", "who co-invests with the subject"),
    "who-is-this": ("casework", "the subject's dossier at a glance"),
    "screen-financing-network": ("casework", "the subject's financing network, screened"),
    "browse": ("memory", "the newest 200 objects, no type filter: browse's own first proof "
                        "as a composition"),
}

# Auto-refresh: absent means manual only, the default for every composition not named
# here, a lens goes live because someone decided it should, never by inheriting a global
# tick. This was extended to "mail" and "fleet-strip" first ("mail and the fleet strip
# want seconds; docs, design-canon and the decision log want never"), then to "fleet-live"
# on the same reasoning: refresh_secs belongs to a composition whose answer goes stale,
# and who is alive right now is the most perishable fact in the graph, a fleet roster that
# must be manually re-run is a fleet roster that lies by default.
#
# 8s, not the 5s used elsewhere copied by habit (that number was picked for an SSE push
# lane's own server-side tick, a continuous connection, it carries no informational weight
# for a poll interval). Measured instead (watermark.py's own docstring has the full
# numbers): the watermark query itself costs 0.071ms server-side, ~0.25ms round trip, a
# non-factor at any plausible tick rate, even with dozens of open tabs. The real
# constraint is UX: 8s is fast enough that a burst of new mail or a newly-mounted agent
# surfaces within one ordinary human glance, and slow enough to read as meaningfully
# different from a genuinely real-time push surface (the inbox's own SSE feed), a poll
# dressed up as a stream would be dishonest about what it is.
_COMP_REFRESH_SECS: dict[str, int] = {
    "mail": 8,
    "fleet-strip": 8,
    "fleet-live": 8,
}


async def seed_default_compositions(pool: asyncpg.Pool) -> int:
    for name, spec in DEFAULT_COMPOSITIONS.items():
        section, desc = _COMP_META.get(name, (None, None))
        await save_composition(pool, name, spec, "lens", description=desc, section=section,
                               refresh_secs=_COMP_REFRESH_SECS.get(name))
    # the shelf also reaches saved, non-default lenses it knows by name (agent-authored
    # variants of the defaults), metadata only, never their spec
    for name, (section, desc) in _COMP_META.items():
        if name not in DEFAULT_COMPOSITIONS:
            await pool.execute(
                "UPDATE compositions SET section=$2, description=$3 "
                "WHERE name=$1 AND section IS NULL", name, section, desc)
    return len(DEFAULT_COMPOSITIONS)
