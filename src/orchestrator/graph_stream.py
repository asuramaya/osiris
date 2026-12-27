"""GRAPH VISUALIZATION STREAM: one endpoint streaming the whole graph as typed
arrays, whose shape was agreed with the client renderer team before it was frozen.
The three.js renderer is the sole consumer, built against this wire format.

WIRE FORMAT: a 4-byte little-endian uint32 header length, that many bytes of UTF-8 JSON
header, then the raw arrays concatenated back to back in the order the header's own
`arrays` map names them (see `_ARRAY_ORDER`): x/y (Float32), type_code/project_code
(Uint16), weight (Float32), status_flag (Uint8, a bitmask: bit0 reserved for a
retired/superseded state, bit1 = CONTESTED per capture.py's own shared CONTESTED_SQL,
the rest reserved), edge_src/edge_dst (Uint32), edge_type_code (Uint8). Array POSITION
is the object index, so there is no redundant index column, per the renderer team's own
read of the proposal.

FOUR ADDITIONS BEYOND THE FROZEN BINARY SHAPE, all header-only (never touching the
arrays the renderer team signed off on), flagged here and in the build report rather
than done quietly:
  1. `object_ids`: an index-aligned array of UUID strings in the JSON header. Needed
     so a consumer (or this module's own future delta poller) can resolve an array
     index back to a real object id; the frozen binary arrays deliberately carry none.
  2. Deltas key on object id (a string), not on array index. Building a persisted,
     cross-request index-assignment registry is out of scope for a spike-stage
     renderer that does not exist yet; a client already holds the snapshot's own
     `object_ids` array and can resolve a delta's id to its own local index in O(1)
     either way. This is a documented departure from the dispatch's literal "keyed
     by object index" wording, not a silent one.
  3. `edge_types`: a code table for `edge_type_code`, same shape as `types`/
     `projects`. A gap found while the renderer team wired against the live endpoint:
     the frozen shape resolved node type/project codes but left `edge_type_code`
     nameless, needed for real relationship color-coding rather than a raw
     hash-on-int placeholder.
  4. `link_type_class`: index-aligned to `edge_types`, "structural"|"semantic" (as
     of the physics layout work: "container"|"structural"|"semantic", where
     container is a flag nested inside the structural class, see
     src.ontology.link_classes.link_class's own docstring), agreed with the renderer
     team before this was committed. The renderer reads the classification off the
     wire rather than hardcoding a second copy client-side; graph_layout.py's own
     relax pass reads the same table to decide which edges are allowed to pull two
     objects together (semantic only, never structural/membership).

NOTE ON THE RETIRED BIT (worth naming, not a bug): today's snapshot query only ever
includes objects the layout heartbeat has actually placed, which itself only ever
places `status NOT IN ('archived','merged','retired')` objects (graph_layout.py), so
bit0 reads 0 for every object this endpoint can currently return. The bit is
reserved, not wired to anything live yet, exactly the same population boundary every
other /graph endpoint already draws.

THE LEGIBILITY PASS:
  5. `labels`: an index-aligned array of short display strings, chosen as a
     header table over a batched GET /graph/labels?ids= endpoint. Every object in the
     snapshot needs a label on first paint regardless, so a table costs one field on a
     payload the client already fetches rather than a second N-object round trip (or a
     second endpoint's own pagination/caching story) for data with the exact same
     lifetime as the snapshot itself. Built by `_short_label`, matching the renderer's
     own formatting rule exactly (Agent by handle, SoftwareProject by repo name,
     Person by name, else type plus a short title, 40 chars hard-truncated with an
     ellipsis) so the two renderings never disagree.
  6. `project_aggregates` / `type_aggregates`: level-of-detail summaries,
     computed in Python from the same positions already resident in memory (no extra
     query). Per project, and per (project, type), a centroid, member count, and a
     radius (the max member distance from that centroid, a tight, exact bound, a
     documented choice over a percentile estimate). `type` here is genuinely the
     object's own type, unlike placement (a separate legibility fix killed type
     rings there); the renderer's own LOD plan draws "type glyphs" at mid zoom, a
     display grouping independent of how objects are actually laid out.
  7. `cluster_edges`: one record per (project pair, link class) with a live
     edge count, for the far-zoom aggregated-edges view, computed from the same
     edge_src/edge_dst/project_code arrays already built, no extra query.

DENSITY NOT DISCS, plus two follow-ups flagged for later, folded into the same
change since all three ship together here:
  8. `edge_weight`: a new index-aligned Float32 array parallel to edge_src/edge_dst/
     edge_type_code (added to `_ARRAY_ORDER`, a real wire-format change agreed with
     the renderer team before commit). Raw, never a pre-normalised 0-1
     curve, per the renderer team's own steer: the client already log2-normalises
     client-side for cluster_edges' color-brightness mix, and raw keeps that
     flexibility rather than baking one curve into the wire. Flat 1.0 for every
     individual link for now: a later client-side change retires "strongest N" edge
     filtering entirely, so every edge now draws at every zoom, alpha scaled by
     on-screen count, and there is no live consumer asking this array to
     differentiate individual edges yet. The field exists on the wire because the
     dispatch asked for it and a future consumer may want it; `type_pair_edges`' own
     `count` below is the renderer's actual next real-weight consumer.
  9. `type_pair_edges`: one record per ((project,type) bucket pair, link class) with
     a live count, the same shape as `cluster_edges` one level finer. cluster_edges is
     project-to-project only (same-project pairs excluded), this is bucket-to-bucket
     (same-bucket pairs excluded, but same-project-different-type is included), a
     follow-up addressing "the mid tier now draws no edges because the stream has
     no (project,type)-pair aggregate."
     `count` doubles as this record's own weight (a live edge count is already a real
     ranking, unlike the individual-edge case `edge_weight` above exists to fix).
 10. THE NAMELESS-AGENT LABEL FIX: an Agent with no `handle` assertion used to fall
     through to `type_name + canonical` ("Agent agent:b5f0f4b4..."), the exact
     "labels show ids" shape the whole legibility pass was meant to kill, just for
     the one type that can genuinely lack a name (an anonymous swarm session that
     never claimed a name). Fixed per the rule: lineage handle plus generation
     when the Agent's own lineage currently holds a Seat (`seats.held_seat`, the same
     path orient()/mount() use), else, per THE AGENT IDENTITY FIX: "<Patronym> <ROMAN>
     · <model short>" from the `patronym`
     assertion, the canonical's own generation suffix, and a short-formed
     `source_model`, with a trailing " ⌊ sub" marker for a sidechain fork
     (`is_sidechain`), superseding an earlier "Agent · <model> in <project>" whose
     own `model` lookup came back empty for 7,618 live osiris agents, rendering
     "Agent · ? in osiris". Never the raw id either way: a patronym-less agent
     (disclosed as possible, not observed) falls back to its own canonical short
     id rather than a bare "?". THE IDENTITY FORMAT IS ALWAYS USED FOR AGENT: a bare
     `handle`/`name` assertion used to bypass this whole scheme and win as the label
     directly (258 live agents stuck reading as a bare handle, no numeral),
     resolved for every Agent row now, that raw string only ever seeding the
     patronym slot when a real `patronym` assertion is absent, never standing in
     for the label itself.
     THE 1,851 REMAINDER: of 19,540 Agent labels checked at the time,
     17,689 carried a numeral; the rest were an auto-generated `name`
     assertion ("claude in osiris", "general-purpose spawn") wrongly seeding
     the patronym slot as if it were a real name, or a generation-1 label
     dropping its own roman numeral outright. A LATER REGRESSION: the fix for
     that remainder (a per-shape `name`-string detector)
     both missed a third auto-shape ("<model> · <description>", lineage.py:247)
     and, for a spawned child whose `patronym` is already the compound "<stem>
     <parent ROMAN>.<ordinal>" `patronym_for` mints, appended a second fresh
     roman numeral on top (e.g. "I.1 I"). STOP PATTERN-MATCHING NAME STRINGS:
     `name`/`summary`/`title` are never read for an Agent's stem at all now,
     closed-endedly, and a compound patronym's own embedded roman+ordinal is
     read as the complete generation field rather than recomputed and
     appended again, see `_agent_identity_labels`'s own docstring.
 11. `created_at`: a new index-aligned Float32 array (epoch seconds, added to
     `_ARRAY_ORDER`, same real-wire-format-change convention as `edge_weight` above)
     for a lineage-timeline view: a focused Agent's own succession chain lays out on
     a real time axis, needing each session's own first-seen moment. `o.created_at`
     was already SELECTed (it drives this query's own stable ORDER BY) but never left
     the query as data, so it is genuinely free, no second query, no extra join.
     Precision is whatever `objects.created_at` already carries (row-insert time, not
     a curated "minted" assertion), named `created_at` rather than `minted_at` on the
     wire to say exactly that, honestly, rather than implying a richer provenance
     concept this one column doesn't carry. Float32, not float64, like every other
     array here: at today's epoch magnitude (~1.79e9) the ULP is 128s, so a value can
     round up to ~64s off its real timestamp, fine for a timeline spanning
     weeks/months/years, disclosed for any future consumer that reaches for
     sub-minute precision.
"""
from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import logging
import math
import os
import re
import struct
import sys
import time
import uuid
from array import array
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import asyncpg

from src.missing import MissingPackage
from src.ontology.link_classes import link_class
from src.orchestrator.capture import CONTESTED_SQL
from src.orchestrator.filing import projects_of

_log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
STATUS_RETIRED = 1 << 0
STATUS_CONTESTED = 1 << 1
_LABEL_MAX_CHARS = 40

# STOP PATTERN-MATCHING NAME STRINGS: the `name`/`summary`/`title` assertions are
# never read for an Agent's stem at all, not even through a detector for a known
# machine-generated shape (an earlier fix's own `_is_auto_shaped_name`, which this
# replaces). `name` on an Agent is always either a human-legible echo of a
# structural field (redundant) or one of several auto-generated shapes this module
# has no closed list of (agents.py:4060's "<model> in <project>", lineage.py:358's
# "<agent_type> spawn", lineage.py:247's "<model> · <description>", and whatever the
# next one turns out to be); excluding shapes one regex at a time chases an open
# set forever. The stem comes only from structured fields: `patronym`, else
# `handle` (stripped to its leading alphabetic run, since a legacy or malformed
# handle can carry noise no real name does), else the canonical short id.
_LEADING_ALPHA_RE = re.compile(r"[A-Za-z]+")

# A `patronym` assertion is minted by `patronym_for` (lineage.py) in exactly one
# compound shape for a spawned child: "<parent's own display name> <parent's
# ROMAN numeral>.<birth ordinal>" (e.g. "Alpha I.1", "Beta XIII.4"; the
# roman belongs to the parent, the child rides it dotted). THE DOUBLE NUMERAL BUG:
# treating that whole compound as a bare stem and then appending this child's own
# freshly-computed generation roman on top produced e.g. "Alpha I.1 I", two
# numerals, one already embedded in the compound, one appended fresh. This regex
# recognizes the same sanctioned shape `_PATRONYM_ORDINAL` (lineage.py) already
# parses for the same assertion, splitting a compound patronym into its real stem
# and its already-complete generation+ordinal, so nothing is appended twice.
_PATRONYM_COMPOUND_RE = re.compile(r"^(.+) ([IVXLCDM]+)\.(\d+)$")

# The trailing sidechain-fork marker `_agent_identity_labels` appends (module
# docstring, " ⌊ sub" marker); `_short_label`'s own truncation must never clip it.
_SUB_SUFFIX_RE = re.compile(r" ⌊ sub$")


def _short_label(
    type_name: str, canonical: str, handle: str | None, name: str | None,
    title: str | None, *, agent_fallback: str | None = None,
) -> str:
    """THE LEGIBILITY PASS: the client never guesses a
    label. Agent by its own resolved identity format (never a raw handle/name/id
    directly, see `agent_fallback` below), SoftwareProject by its own repo name
    (canonical minus the 'repo:' scheme), Person by name, everything else its own
    type plus a short title. `title` is the object's own current summary/title/
    subject/name assertion (whichever wins by confidence then recency, one query,
    see fetch_snapshot's own correlated subquery), never canonical, for any type
    that actually carries one (Decision/Thread/Message/Commit and friends). Fixed
    after a live check found the first cut of this function fell through to
    canonical for every type outside Agent/SoftwareProject/Person, so a Decision
    read "Decision decision:91da77..." on the deployed space, the original
    "labels show ids" problem in a new coat. Canonical is the last
    resort now, only when no title-shaped assertion exists at all. One line (any
    embedded newline/whitespace run collapsed to a single space, since a Decision's
    own summary is often multi-line prose), hard-truncated at 40 characters with an
    ellipsis, matching the renderer's own formatting rule exactly so the two
    renderings never disagree.

    `agent_fallback` (`_agent_identity_labels`, computed for every Agent row):
    a caller-resolved "lineage handle + generation" or "<patronym> <roman> ·
    <model>" string (see `fetch_snapshot`'s own resolution, a Seat lookup and
    a couple of assertion reads this pure function has no pool to make
    itself). Required for type Agent, never optional, so an Agent never reads
    its own raw handle/name/summary/subject assertion as a label directly, or,
    worse, canonical, the exact id-shaped label this whole rule exists to
    kill.

    THE IDENTITY FORMAT IS ALWAYS USED FOR AGENT: a bare `handle` assertion used to
    win before `agent_fallback` ever ran, so 258 live Agent labels read as a bare
    handle with no generation, because a raw handle stamp (the lineage's own
    name, no numeral) short-circuited past the seat/patronym resolver entirely.
    `agent_fallback` (renamed `_agent_identity_labels`, now computed for every
    Agent row, not just handle-less ones) is required for type Agent now; the
    handle/name fields only ever feed it as a patronym fallback, never bypass
    it as a label of their own."""
    if type_name == "Agent" and agent_fallback:
        label = agent_fallback
    elif type_name == "SoftwareProject":
        label = canonical.removeprefix("repo:") or canonical
    elif type_name == "Person" and name:
        label = name
    elif title:
        label = f"{type_name} {' '.join(title.split())}"
    else:
        label = f"{type_name} {canonical}"
    if len(label) > _LABEL_MAX_CHARS:
        # AGENT LABEL COSMETICS: a hard slice at
        # _LABEL_MAX_CHARS could land inside (or just past) a trailing sidechain
        # marker (" ⌊ sub"), clipping it into unreadable noise, so truncate the
        # stem/model body, never the marker itself. The marker is short and fixed
        # (6 chars), so this trades a few characters over the nominal ceiling in
        # the sidechain case for a marker that always reads whole.
        m = _SUB_SUFFIX_RE.search(label)
        suffix = m.group(0) if m else ""
        body = label[:len(label) - len(suffix)] if suffix else label
        label = body[:_LABEL_MAX_CHARS - len(suffix) - 1] + "…" + suffix
    return label


def _centroid_and_radius(points: list[tuple[float, float]]) -> tuple[float, float, float]:
    """A group's own centroid plus the max member distance from it: a tight, exact
    bound (never a percentile estimate) so a client-drawn LOD circle always fully
    contains every real member."""
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    radius = max(math.hypot(px - cx, py - cy) for px, py in points)
    return cx, cy, radius


# name -> struct format code; order here IS the wire order.
_ARRAY_ORDER: tuple[tuple[str, str], ...] = (
    ("x", "f"), ("y", "f"),
    ("type_code", "H"), ("project_code", "H"),
    ("weight", "f"), ("status_flag", "B"),
    ("edge_src", "I"), ("edge_dst", "I"), ("edge_type_code", "B"), ("edge_weight", "f"),
    ("created_at", "f"),
)


def _pack_column(code: str, col: Sequence[Any]) -> bytes:
    """One column as little-endian bytes, straight from its numbers (`struct.pack(*col)` would
    first build a tuple of every value). A value the type cannot hold is an error, as before."""
    try:
        packed = array(code, col)
    except OverflowError as exc:
        raise struct.error(str(exc)) from exc
    if sys.byteorder == "big":
        packed.byteswap()
    return packed.tobytes()


def encode_snapshot(
    *,
    object_ids: list[str], x: list[float], y: list[float],
    type_code: Sequence[int], project_code: Sequence[int], weight: Sequence[float],
    status_flag: Sequence[int], edge_src: Sequence[int], edge_dst: Sequence[int],
    edge_type_code: Sequence[int], edge_weight: Sequence[float], types: list[str],
    projects: list[str], edge_types: list[str], link_type_class: list[str],
    labels: list[str], created_at: list[float],
    watermark: int = 0,
    project_aggregates: list[dict[str, Any]] | None = None,
    type_aggregates: list[dict[str, Any]] | None = None,
    cluster_edges: list[dict[str, Any]] | None = None,
    type_pair_edges: list[dict[str, Any]] | None = None,
    community_code: list[int] | None = None,
    communities: list[dict[str, Any]] | None = None,
) -> bytes:
    """Pure function, no DB: builds the exact wire bytes from already-resolved
    columns. The DB-facing half (`fetch_snapshot`) is the only caller that ever
    needs a live pool, so this half is fully unit-testable on its own."""
    count = len(object_ids)
    edge_count = len(edge_src)
    arrays: dict[str, Sequence[Any]] = {
        "x": x, "y": y, "type_code": type_code, "project_code": project_code,
        "weight": weight, "status_flag": status_flag, "created_at": created_at,
        "edge_src": edge_src, "edge_dst": edge_dst, "edge_type_code": edge_type_code,
        "edge_weight": edge_weight,
    }
    for name in ("x", "y", "type_code", "project_code", "weight", "status_flag",
                 "created_at"):
        if len(arrays[name]) != count:
            raise ValueError(
                f"{name} has {len(arrays[name])} entries, expected {count} (count)")
    for name in ("edge_src", "edge_dst", "edge_type_code", "edge_weight"):
        if len(arrays[name]) != edge_count:
            raise ValueError(
                f"{name} has {len(arrays[name])} entries, expected {edge_count} "
                f"(edge_count)")
    if len(link_type_class) != len(edge_types):
        raise ValueError(
            f"link_type_class has {len(link_type_class)} entries, expected "
            f"{len(edge_types)} (len(edge_types))")
    if len(labels) != count:
        raise ValueError(f"labels has {len(labels)} entries, expected {count} (count)")
    community_code = community_code if community_code is not None else [0] * count
    if len(community_code) != count:
        raise ValueError(
            f"community_code has {len(community_code)} entries, expected {count} (count)")
    body = bytearray()
    offsets: dict[str, dict[str, int | str]] = {}
    for name, code in _ARRAY_ORDER:
        col = arrays[name]
        packed = _pack_column(code, col)
        offsets[name] = {"offset": len(body), "length": len(col), "dtype": code}
        body.extend(packed)

    header = {
        "schema_version": SCHEMA_VERSION, "count": count, "edge_count": edge_count,
        "types": types, "projects": projects, "edge_types": edge_types,
        "link_type_class": link_type_class, "object_ids": object_ids,
        "labels": labels, "watermark": watermark,
        "project_aggregates": project_aggregates or [],
        "type_aggregates": type_aggregates or [],
        "cluster_edges": cluster_edges or [],
        "type_pair_edges": type_pair_edges or [],
        "community_code": community_code,
        "communities": communities or [],
        "arrays": offsets,
    }
    header_bytes = json.dumps(header).encode()
    return struct.pack("<I", len(header_bytes)) + header_bytes + bytes(body)


def decode_snapshot(data: bytes) -> dict[str, Any]:
    """The reference decoder: a Python-side duplicate of what a JS client does, used
    by this module's own round-trip test and by the CLI mirror's summary line. A
    real renderer works straight off the typed-array offsets in the header instead."""
    (header_len,) = struct.unpack_from("<I", data, 0)
    header = json.loads(bytes(data[4:4 + header_len]).decode())
    body = data[4 + header_len:]
    out: dict[str, Any] = {
        k: header[k] for k in
        ("schema_version", "count", "edge_count", "types", "projects", "edge_types",
         "link_type_class", "object_ids", "labels", "watermark",
         "project_aggregates", "type_aggregates", "cluster_edges", "type_pair_edges",
         "community_code", "communities")
    }
    for name, meta in header["arrays"].items():
        code = str(meta["dtype"])
        n = int(meta["length"])
        off = int(meta["offset"])
        out[name] = list(struct.unpack_from(f"<{n}{code}", body, off))
    return out


def _model_short(model: str) -> str:
    """claude-sonnet-5 -> sonnet-5: the vendor prefix carries no information a
    reader of these labels needs; every model source_model ever
    asserts here is a Claude one, so a fixed prefix strip is exact, not a guess."""
    return model.removeprefix("claude-")


def _display_stem(stem: str) -> str:
    """AGENT LABEL COSMETICS: a seat's own `handle`
    assertion is stored in whatever casing it was first claimed with (e.g. 'alpha')
    next to a patronym-derived stem, which is always already correctly
    cased (e.g. 'Beta'), producing a visibly inconsistent header ('alpha CVII' beside
    'Beta LXXII'). `str.islower()` is true only when the string has at least one
    cased character and none of them are uppercase, so a stem with no letters at all
    (never happens for a real handle, but a defensive case) or one already carrying
    any capital passes through untouched: this only ever capitalises the single
    all-lowercase shape that actually needs it."""
    return stem[0].upper() + stem[1:] if stem.islower() else stem


async def _agent_identity_labels(
    pool: asyncpg.Pool, rows: list[asyncpg.Record],
) -> dict[uuid.UUID, str]:
    """THE IDENTITY FORMAT IS ALWAYS USED FOR AGENT: a live header
    check found 258 Agent labels still reading as a bare handle
    with no generation, because a raw `handle`/`name` assertion on the object was
    winning in `_short_label` before this function ever ran, since this
    function used to resolve only the handle-less subset. Now resolved for
    every Agent row, unconditionally; `_short_label` no longer has a bypass
    branch of its own.

    Lineage handle plus generation when the Agent's own lineage currently holds a
    Seat: that's the recognisable, load-bearing name a reader actually wants
    for a live seat-holder. Otherwise, per THE AGENT IDENTITY FIX (a live count found
    7,618 osiris agents were rendering "Agent · ? in osiris" because the old
    fallback's own `model` lookup came back empty for this subset and
    `patronym`, which does carry a real name for almost all of them, was never
    read): "<stem> <ROMAN>[.ordinal] · <model short>", with `source_model`
    short-formed (`_model_short`); a sidechain fork (`is_sidechain`) gets a
    trailing " ⌊ sub" marker on top, disclosure not suppression (mailbox.py's
    own is_sidechain disclosure rule). Never "?" and
    never a bare stem with no numeral.

    STRUCTURAL FIELDS ONLY, NEVER NAME/SUMMARY/TITLE: the stem is `patronym`, else
    `handle`'s own leading alphabetic run, else the canonical short id; `name` is
    never read for an Agent at all, closed-endedly (see `_LEADING_ALPHA_RE`'s own
    module comment for why a per-shape detector was the wrong fix). THE DOUBLE
    NUMERAL FIX: `patronym_for` (lineage.py) mints a spawned
    child's patronym as the compound "<parent stem> <parent ROMAN>.<birth
    ordinal>" (e.g. "Alpha I.1"); treating that as a bare stem and
    appending this child's own freshly-computed roman on top produced "Alpha
    I.1 I". `_PATRONYM_COMPOUND_RE` recognises the shape and uses its
    embedded roman+ordinal as the complete generation field, stem split out
    separately, nothing appended twice. EVERY AGENT LABEL CARRIES A NUMERAL:
    generation 1 shows "I", never omitted, in both the
    seat branch and this one."""
    agents = [r for r in rows if r["type"] == "Agent"]
    if not agents:
        return {}
    from src.orchestrator.agents import _generation, _roman_display
    from src.orchestrator.seats import held_seat_handles

    ids = [r["id"] for r in agents]
    detail_rows = await pool.fetch(
        "SELECT o.id, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='source_model' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS model, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='patronym' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS patronym, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='seat_generation' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS seat_generation, "
        "  EXISTS(SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='is_sidechain' AND a.value #>> '{}' = 'true') AS is_sidechain "
        "FROM objects o WHERE o.id = ANY($1::uuid[])", ids)
    detail_by_id = {r["id"]: r for r in detail_rows}
    seat_handles = await held_seat_handles(pool, [r["canonical"] for r in agents])

    out: dict[uuid.UUID, str] = {}
    for r in agents:
        oid, canonical = r["id"], r["canonical"]
        detail = detail_by_id.get(oid)
        # THE MODEL SUFFIX ON EVERY LABEL: computed once,
        # applied uniformly to whichever branch below resolves the stem.
        # The seat branch used to omit it entirely (by the original design of
        # THE NAMELESS-AGENT LABEL FIX), and the canonical-stem fallback still
        # would have without this, same gap in a third place.
        model = detail["model"] if detail else None
        model_suffix = f" · {_model_short(model)}" if model else ""
        sub_suffix = " ⌊ sub" if detail and detail["is_sidechain"] else ""

        seat_handle = seat_handles.get(canonical)
        if seat_handle:
            # THE SEAT-GENERATION FIX: a
            # seat-succession canonical (agent:seat-<id>-g<N>) stamps its own
            # ordinal as a `seat_generation` assertion (`agents.seat_label`'s
            # own authoritative source), never encoded in the canonical's own
            # roman/g-suffix string the way an ordinary lineage id is.
            # `_generation(canonical)` silently returned 1 for any such id
            # below the "-g40" numeric-overflow threshold (a "-g3" or "-g45"
            # canonical parses as a brand-new root, not a real generation),
            # dropping the numeral and printing a bare handle. Read the real
            # assertion first, falling back to the canonical parse only when
            # it's genuinely absent (an agent claimed before the seat convention,
            # `seat_label`'s own documented fallback case).
            seat_gen_raw = detail["seat_generation"] if detail else None
            gen = int(seat_gen_raw) if seat_gen_raw else _generation(canonical)[1]
            # THE WRONG ROMAN FUNCTION: a prior regression called
            # `agents._to_roman`, the canonical-id-suffix formatter, capped
            # at 39 and falling back to a raw "g<n>" escape hatch above that
            # (agents.py's own docstring: "a lineage deeper than that gets a
            # plain numeric suffix"), exactly the shape it exists to produce
            # for a mintable id, never meant to reach a human-facing label.
            # `agents._roman_display` is the unbounded display formatter
            # (already uppercase) `seat_label` itself uses for a label like
            # "Alpha CVI", the one this module always should have called.
            # EVERY AGENT LABEL CARRIES A NUMERAL: generation 1
            # used to omit the roman suffix entirely, so a first-generation
            # seat-holder read as a bare handle indistinguishable from the old
            # bypass this whole arc exists to kill: show "I" rather than drop it.
            out[oid] = (f"{_display_stem(seat_handle)} {_roman_display(gen)}"
                       f"{model_suffix}{sub_suffix}")
            continue
        # STOP PATTERN-MATCHING NAME STRINGS: the `name`
        # assertion is never read here at all any more, see the module-level
        # comment above `_LEADING_ALPHA_RE`. Stem is patronym, else handle's
        # own leading alphabetic run (never the raw handle verbatim, since a
        # legacy value can carry noise past the first word), else nothing
        # (falls to the canonical stem below).
        raw_patronym = detail["patronym"] if detail else None
        compound = _PATRONYM_COMPOUND_RE.match(raw_patronym) if raw_patronym else None
        # THE DOUBLE NUMERAL FIX: when the patronym is
        # already the compound "<stem> <ROMAN>.<ordinal>" shape `patronym_for`
        # mints for a spawned child, that is the complete generation+sub-index,
        # never recomputed fresh and appended a second time on top.
        if compound:
            stem: str | None = compound.group(1)
            gen_display = f"{compound.group(2)}.{compound.group(3)}"
        else:
            handle_match = _LEADING_ALPHA_RE.match(r["handle"]) if r["handle"] else None
            stem = raw_patronym or (handle_match.group(0) if handle_match else None)
            gen_display = None
        if not stem:
            out[oid] = f"{canonical.removeprefix('agent:')}{model_suffix}{sub_suffix}"
            continue
        if gen_display is None:
            # EVERY AGENT LABEL CARRIES A NUMERAL: same rule
            # as the seat branch above, "I" for generation 1, never a bare stem.
            gen = _generation(canonical)[1]
            gen_display = _roman_display(gen)
        # AGENT LABEL COSMETICS: applied once here,
        # after both the compound-patronym and the raw_patronym/handle-fallback
        # branches above have resolved `stem`. A compound patronym like "alpha
        # I.1" carries its own inherited casing from a lowercase-handled parent
        # (patronym_for stamps the parent's own display stem verbatim), the same
        # defect as the seat branch's raw handle, just one hop removed.
        out[oid] = f"{_display_stem(stem)} {gen_display}{model_suffix}{sub_suffix}"
    return out


# THE IN-FLIGHT GAP: outbox ids are handed out at insert time but become visible at COMMIT, so a
# bare max(id) can be larger than a row still uncommitted in another transaction; a cursor set
# there skips that row for good once it commits. `safe_outbox_ceiling` returns the highest id
# below which nothing can still appear: the visible tip when no transaction is in flight, else
# one before the first id missing from the recent window (a missing id is an uncommitted row or a
# rolled-back one; the two cannot be told apart, so the cursor waits at it). The wait is bounded:
# a gap only counts while the row just above it is younger than `STALL_SECONDS`, so a rolled-back
# id stops holding anything back after that long, and a transaction that stays open longer than
# that is the one case this does not cover. Ids below the oldest surviving row (retention) never
# count. One statement, so the in-flight check and the rows it judges share a snapshot.
GAP_WINDOW = 5000
STALL_SECONDS = 30.0


async def safe_outbox_ceiling(pool: asyncpg.Pool, after: int | None = None) -> tuple[int, int]:
    """`(ceiling, tip)`: `tip` is the highest visible outbox id, `ceiling` the highest id
    that is safe to advance a cursor to (equal to `tip` unless a lower id is still missing
    while a transaction is in flight). Looks for gaps above `after`, or in the last
    `GAP_WINDOW` ids when `after` is None."""
    row = await pool.fetchrow(
        "SELECT t.tip, t.busy, "
        "  (SELECT min(g) FROM generate_series("
        "     GREATEST(COALESCE($1::bigint, 0), t.tip - $2::bigint, t.oldest) + 1, t.tip) g "
        "   WHERE NOT EXISTS (SELECT 1 FROM outbox o WHERE o.id = g) "
        "     AND (SELECT o2.created_at FROM outbox o2 WHERE o2.id > g ORDER BY o2.id LIMIT 1) "
        "         >= now() - make_interval(secs => $3::float8)) AS first_gap "
        "FROM (SELECT COALESCE((SELECT max(id) FROM outbox), 0) AS tip, "
        "             COALESCE((SELECT min(id) FROM outbox), 0) AS oldest, "
        "             pg_snapshot_xmin(pg_current_snapshot()) "
        "               <> pg_snapshot_xmax(pg_current_snapshot()) AS busy) t",
        after, GAP_WINDOW, STALL_SECONDS)
    tip = int(row["tip"])
    if row["busy"] and row["first_gap"] is not None:
        return int(row["first_gap"]) - 1, tip
    return tip, tip


# Every placed, live object with what the canvas needs to draw it. Shared by the whole-graph
# snapshot and `fetch_objects`, so an object added live looks the same as after a reload.
_OBJECT_ROWS_SQL = (
    "SELECT o.id, o.type, o.canonical, o.created_at, "
    "  (SELECT g.x FROM graph_layout g WHERE g.object_id=o.id) AS x, "
    "  (SELECT g.y FROM graph_layout g WHERE g.object_id=o.id) AS y, "
    "  (SELECT a.value #>> '{}' FROM current_assertions a "
    "   WHERE a.object_id=o.id AND a.name='handle' "
    "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS handle, "
    "  (SELECT a.value #>> '{}' FROM current_assertions a "
    "   WHERE a.object_id=o.id AND a.name='name' "
    "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name, "
    "  COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
    "   WHERE a.object_id=o.id AND a.name='corrected_summary' "
    "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1), "
    "   (SELECT a.value #>> '{}' FROM current_assertions a "
    "   WHERE a.object_id=o.id AND a.name IN ('summary','title','subject','name') "
    "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1)) AS title, "
    f"  {CONTESTED_SQL} AS contested "
    "FROM objects o "
    "WHERE o.status NOT IN ('archived','merged','retired') "
    "  AND o.type <> 'Postponement' "
    "  AND EXISTS (SELECT 1 FROM graph_layout g WHERE g.object_id=o.id) "
)

# Every live relationship. A decision that replaces another records it as a `supersedes`
# PROPERTY (see that LinkType's own entry in ontology/schema.py), so reading `links` alone
# never drew most replacements; the property is read as an edge here. An emptied property is
# an undone replacement and yields nothing.
_EDGES_CTE = (
    "WITH replaced AS ("
    "  SELECT DISTINCT ON (a.object_id) a.object_id AS from_id, a.value #>> '{}' AS ref "
    "  FROM current_assertions a WHERE a.name='supersedes' "
    "  ORDER BY a.object_id, a.confidence DESC, a.observed_at DESC, a.id DESC"
    "), edges AS ("
    "  SELECT from_id, to_id, type FROM links "
    "  WHERE valid_until IS NULL OR valid_until > now() "
    "  UNION ALL "
    "  SELECT r.from_id, t.id, 'supersedes' FROM replaced r "
    "  JOIN objects t ON t.id = CASE WHEN r.ref ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' "
    "                               THEN r.ref::uuid END "
    "  WHERE NOT EXISTS (SELECT 1 FROM links l WHERE l.from_id=r.from_id AND l.to_id=t.id "
    "                      AND l.type='supersedes' "
    "                      AND (l.valid_until IS NULL OR l.valid_until > now()))"
    ") "
)


# Housekeeping belongs to no project and is not missing one: the graph's own type definitions,
# its queue of proposals, and what its scheduled jobs write (notices to the operator, mostly).
_SYSTEM_SQL = (
    "SELECT o.id FROM objects o WHERE o.id = ANY($1::uuid[]) AND (o.type IN ('Type','Proposal') "
    "  OR EXISTS (SELECT 1 FROM object_events e WHERE e.object_id=o.id AND e.event_type='create' "
    "               AND (e.actor LIKE 'cron:%' OR e.actor LIKE 'system:%')))"
)


async def _project_names(
    pool: asyncpg.Pool, ids: list[uuid.UUID],
) -> dict[uuid.UUID, tuple[uuid.UUID | None, str]]:
    """`{object id: (its project's id, that project's canonical)}` (see `filing.projects_of`),
    or `(None, "system")` for housekeeping. An id left out names no project: "unfiled"."""
    filed = await projects_of(pool, ids)
    canon = {r["id"]: r["canonical"] for r in await pool.fetch(
        "SELECT id, canonical FROM objects WHERE id = ANY($1::uuid[])",
        list(set(filed.values())))}
    names: dict[uuid.UUID, tuple[uuid.UUID | None, str]] = {
        oid: (pid, canon[pid]) for oid, pid in filed.items() if pid in canon}
    rest = [i for i in ids if i not in names]
    names.update({r["id"]: (None, "system") for r in await pool.fetch(_SYSTEM_SQL, rest)})
    return names


MAX_LIVE_OBJECTS = 500


async def fetch_objects(
    pool: asyncpg.Pool, ids: list[uuid.UUID], new_ids: list[uuid.UUID],
) -> dict[str, Any]:
    """The current state of a few objects, for a canvas applying a delta without reloading
    the graph. `nodes` omits any id that is not placed or no longer live, which is how the
    caller learns to drop it. `edges` is every relationship leaving any of these objects, plus
    those arriving at `new_ids`, the objects the caller has never drawn: an edge that already
    existed when an object was first placed is announced by nothing else."""
    wanted = list(dict.fromkeys([*ids, *new_ids]))[:MAX_LIVE_OBJECTS]
    rows = await pool.fetch(_OBJECT_ROWS_SQL + "AND o.id = ANY($1::uuid[])", wanted)
    projects = await _project_names(pool, [r["id"] for r in rows])
    agent_labels = await _agent_identity_labels(pool, rows)
    degrees = {r["id"]: int(r["n"]) for r in await pool.fetch(
        "SELECT i.id, "
        "  (SELECT count(*) FROM links WHERE from_id=i.id "
        "     AND (valid_until IS NULL OR valid_until > now())) + "
        "  (SELECT count(*) FROM links WHERE to_id=i.id "
        "     AND (valid_until IS NULL OR valid_until > now())) AS n "
        "FROM unnest($1::uuid[]) AS i(id)", [r["id"] for r in rows])}
    nodes: dict[uuid.UUID, dict[str, Any]] = {}
    for r in rows:
        nodes.setdefault(r["id"], {
            "id": str(r["id"]), "type": r["type"],
            "project": projects.get(r["id"], (None, "unfiled"))[1],
            "x": float(r["x"] or 0.0), "y": float(r["y"] or 0.0),
            "degree": degrees.get(r["id"], 0),
            "statusFlag": STATUS_CONTESTED if r["contested"] else 0,
            "createdAt": r["created_at"].timestamp() if r["created_at"] else 0.0,
            "label": _short_label(
                r["type"], r["canonical"], r["handle"], r["name"], r["title"],
                agent_fallback=agent_labels.get(r["id"])),
        })
    edge_rows = await pool.fetch(
        _EDGES_CTE + "SELECT DISTINCT e.from_id, e.to_id, e.type FROM edges e "
        "JOIN objects f ON f.id=e.from_id JOIN objects t ON t.id=e.to_id "
        "WHERE (e.from_id = ANY($1::uuid[]) OR e.to_id = ANY($2::uuid[])) "
        "  AND f.status NOT IN ('archived','merged','retired') "
        "  AND t.status NOT IN ('archived','merged','retired') "
        "  AND EXISTS (SELECT 1 FROM graph_layout g WHERE g.object_id=f.id) "
        "  AND EXISTS (SELECT 1 FROM graph_layout g WHERE g.object_id=t.id)",
        list(nodes), [i for i in new_ids if i in nodes])
    return {"nodes": list(nodes.values()), "edges": [
        {"source": str(r["from_id"]), "target": str(r["to_id"]), "type": r["type"],
         "edgeClass": link_class(r["type"])} for r in edge_rows]}


async def fetch_snapshot(pool: asyncpg.Pool) -> bytes:
    """The live query: every already-placed object's position/type/project/weight/
    status, plus every live edge between two objects both in that set, encoded via
    `encode_snapshot`. Row order is `o.created_at ASC, o.id ASC` (stable within one
    call) but is not persisted as a registry anywhere; see the module docstring for
    why deltas key on object id rather than this order.

    THE DELTA CURSOR FIX: the header carries the
    outbox watermark this snapshot was built at, read first, before the position/
    edge queries below, so an event landing mid-snapshot is still covered by the
    main query (its row is simply included) rather than falling into the gap between
    "already in the snapshot" and "cursor starts after it." The one-sided risk this
    ordering accepts is a rare harmless replay (the client re-applies a delta whose
    effect the snapshot already carried), never a silent drop.

    MEMORY: this runs every few minutes inside a console held to a fixed memory limit, over
    tens of thousands of objects and hundreds of thousands of links. Nothing here holds the
    database's rows: each is read through a cursor in small batches and folded straight into
    compact columns (numbers in arrays, one string per label), and links are numbered by the
    database (an object's place in the list) so no id is ever held per link. Peak memory is a
    fraction of what holding every row cost, and it is the same snapshot."""
    watermark, _ = await safe_outbox_ceiling(pool)
    ids: list[uuid.UUID] = []
    xs: list[float] = []
    ys: list[float] = []
    type_codes: array[int] = array("i")
    type_index: dict[str, int] = {}
    statuses: array[int] = array("b")
    labels: list[str] = []
    created_ats: list[float] = []
    agents: list[dict[str, Any]] = []   # only Agents need a second look for their label
    async with pool.acquire() as conn, conn.transaction(isolation="repeatable_read",
                                                        readonly=True):
        async for r in conn.cursor(
                _OBJECT_ROWS_SQL + "ORDER BY o.created_at ASC, o.id ASC", prefetch=2000):
            oid, kind = r["id"], r["type"]
            ids.append(oid)
            xs.append(float(r["x"] or 0.0))
            ys.append(float(r["y"] or 0.0))
            type_codes.append(type_index.setdefault(kind, len(type_index)))
            statuses.append(STATUS_CONTESTED if r["contested"] else 0)
            created_ats.append(r["created_at"].timestamp() if r["created_at"] else 0.0)
            if kind == "Agent":
                agents.append({"i": len(ids) - 1, "id": oid, "type": kind,
                               "canonical": r["canonical"], "handle": r["handle"],
                               "name": r["name"], "title": r["title"]})
                labels.append("")
            else:
                labels.append(_short_label(kind, r["canonical"], r["handle"], r["name"],
                                           r["title"], agent_fallback=None))
        project_names = await _project_names(pool, ids)
        weights = [0.0] * len(ids)
        async for r in conn.cursor(
                "SELECT m.ord, count(*) AS n FROM ("
                "  SELECT from_id AS node FROM links "
                "    WHERE valid_until IS NULL OR valid_until > now() "
                "  UNION ALL "
                "  SELECT to_id AS node FROM links "
                "    WHERE valid_until IS NULL OR valid_until > now()"
                ") x JOIN unnest($1::uuid[]) WITH ORDINALITY m(id, ord) ON m.id = x.node "
                "GROUP BY m.ord", ids, prefetch=5000):
            weights[r["ord"] - 1] = float(r["n"])
        agent_fallback = await _agent_identity_labels(pool, agents)
        for a in agents:
            labels[a["i"]] = _short_label(
                a["type"], a["canonical"], a["handle"], a["name"], a["title"],
                agent_fallback=agent_fallback.get(a["id"]))
        edge_src: array[int] = array("i")
        edge_dst: array[int] = array("i")
        edge_type_codes: array[int] = array("i")
        edge_type_index: dict[str, int] = {}
        if ids:
            async for r in conn.cursor(
                    _EDGES_CTE + ", m AS (SELECT id, ord FROM unnest($1::uuid[]) "
                    "WITH ORDINALITY t(id, ord)) "
                    "SELECT a.ord AS f, b.ord AS t, e.type FROM edges e "
                    "JOIN m a ON a.id = e.from_id JOIN m b ON b.id = e.to_id "
                    "ORDER BY a.ord, b.ord, e.type",
                    ids, prefetch=10000):
                edge_src.append(r["f"] - 1)
                edge_dst.append(r["t"] - 1)
                edge_type_codes.append(
                    edge_type_index.setdefault(r["type"], len(edge_type_index)))
    # Seconds of calculation over every object and link: in a thread, because the same loop
    # answers every click in the console, and it is rebuilt every few minutes.
    return await asyncio.to_thread(
        _assemble_snapshot, watermark, ids, xs, ys, type_codes, type_index, statuses, labels,
        created_ats, weights, project_names, edge_src, edge_dst, edge_type_codes,
        edge_type_index)


_EDGE_PIECE = 50_000


def _communities_by_place(
    project_of: list[uuid.UUID | None], edge_src: array[int], edge_dst: array[int],
    edge_types: list[str],
) -> dict[int, tuple[uuid.UUID, int]]:
    """`graph_physics._detect_communities` over places in the list rather than ids: the same
    Leiden run per project over its own internal, non-structural links, in the same order, so the
    same partition; one pass over the links instead of one per project."""
    import random

    from src.ontology.link_classes import STRUCTURAL_LINK_TYPES
    from src.orchestrator.graph_physics import (
        _COMMUNITY_MIN_MEMBERS,
        _COMMUNITY_MIN_SIZE,
        _igraph,
    )

    ig = _igraph()

    by_project: dict[uuid.UUID, list[int]] = defaultdict(list)
    for i, pid in enumerate(project_of):
        if pid is not None:
            by_project[pid].append(i)
    big = {pid for pid, members in by_project.items() if len(members) > _COMMUNITY_MIN_MEMBERS}
    if not big:
        return {}
    local = {pid: {i: n for n, i in enumerate(members)}
             for pid, members in by_project.items() if pid in big}
    # each project's links as one flat run of numbers (a tuple per link would cost ten times
    # as much), handed to igraph in pieces
    edges: dict[uuid.UUID, array[int]] = {pid: array("i") for pid in big}
    structural = [t in STRUCTURAL_LINK_TYPES for t in edge_types]
    for k in range(len(edge_src)):
        f, t = edge_src[k], edge_dst[k]
        pid = project_of[f]
        if pid is None or pid not in big or project_of[t] != pid or structural[k]:
            continue
        idx = local[pid]
        edges[pid].append(idx[f])
        edges[pid].append(idx[t])
    out: dict[int, tuple[uuid.UUID, int]] = {}
    for pid, members in by_project.items():
        if pid not in big:
            continue
        sub = ig.Graph()
        sub.add_vertices(len(members))
        flat = edges[pid]
        for start in range(0, len(flat), 2 * _EDGE_PIECE):
            piece = flat[start:start + 2 * _EDGE_PIECE]
            sub.add_edges(list(zip(piece[0::2], piece[1::2], strict=True)))
        del edges[pid], flat
        random.seed(pid.int)
        clustering = sub.community_leiden(objective_function="modularity", n_iterations=2)
        sizes = clustering.sizes()
        for n, i in enumerate(members):
            comm = clustering.membership[n]
            if sizes[comm] >= _COMMUNITY_MIN_SIZE:
                out[i] = (pid, comm)
    return out


def _assemble_snapshot(
    watermark: int, ids: list[uuid.UUID], xs: list[float], ys: list[float],
    type_codes: array[int], type_index: dict[str, int], statuses: array[int],
    labels: list[str], created_ats: list[float], weights: list[float],
    project_names: dict[uuid.UUID, tuple[uuid.UUID | None, str]],
    edge_src: array[int], edge_dst: array[int], edge_type_codes: array[int],
    edge_type_index: dict[str, int],
) -> bytes:
    """The snapshot from columns already read. No database, no loop: safe in a thread."""
    object_ids = [str(oid) for oid in ids]
    project_index: dict[str, int] = {}
    project_codes: list[int] = []
    project_of: list[uuid.UUID | None] = []
    project_uuid_to_code: dict[uuid.UUID, int] = {}
    for oid in ids:
        resolved_id, project_key = project_names.get(oid, (None, "unfiled"))
        pcode = project_index.setdefault(project_key, len(project_index))
        project_codes.append(pcode)
        project_of.append(resolved_id)
        if resolved_id is not None:
            project_uuid_to_code.setdefault(resolved_id, pcode)

    # COMMUNITY CODE: the same Leiden partition the physics migration computes (see
    # `_communities_by_place`), scoped to projects over `_COMMUNITY_MIN_MEMBERS`. `community_code`
    # is index-aligned to `object_ids`/`project_code` exactly like the frozen arrays; 0 is the
    # sentinel for "no real community" (a small project, or a genuinely noise-sized Leiden
    # cluster). `communities` (the header table, not a new DB table) never carries an entry for
    # it, same convention `project_aggregates`/`type_aggregates` already use for their own code
    # spaces.
    edge_type_names = [name for name, _ in sorted(edge_type_index.items(), key=lambda kv: kv[1])]
    community_membership = _communities_by_place(
        project_of, edge_src, edge_dst, [edge_type_names[c] for c in edge_type_codes])

    community_index: dict[tuple[uuid.UUID, int], int] = {}
    community_codes: list[int] = [0] * len(object_ids)
    for obj_idx, (pid, local_id) in community_membership.items():
        key = (pid, local_id)
        code = community_index.setdefault(key, len(community_index) + 1)
        community_codes[obj_idx] = code
    community_points: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for i, code in enumerate(community_codes):
        if code:
            community_points[code].append((xs[i], ys[i]))
    communities = []
    for (pid, _local_id), code in sorted(community_index.items(), key=lambda kv: kv[1]):
        pts = community_points.get(code, [])
        cx, cy, radius = _centroid_and_radius(pts)
        communities.append({
            "community": code, "project": project_uuid_to_code.get(pid, 0),
            "count": len(pts), "cx": round(cx, 2), "cy": round(cy, 2),
            "radius": round(radius, 2),
        })

    # DENSITY NOT DISCS: a flat per-edge weight, raw, not a
    # pre-normalised 0-1 curve (the client already log2-normalises
    # client-side for cluster_edges' own color-brightness mix, and raw keeps that
    # flexibility rather than baking one curve into the wire). 1.0 for every
    # individual link for now: a later client-side change retires
    # "strongest N" filtering entirely (every edge draws at every zoom, alpha
    # scaled by on-screen count instead), so there is no live consumer asking this
    # array to differentiate individual edges yet; a real per-edge count/weight is
    # exactly what `type_pair_edges`' own `count` field already provides one level
    # up, which is named as the actual next consumer.
    edge_weights: list[float] = [1.0 for _ in edge_src]

    types = [name for name, _ in sorted(type_index.items(), key=lambda kv: kv[1])]
    projects = [name for name, _ in sorted(project_index.items(), key=lambda kv: kv[1])]
    edge_types = [name for name, _ in sorted(edge_type_index.items(), key=lambda kv: kv[1])]
    link_type_class = [link_class(name) for name in edge_types]

    # THE LEGIBILITY PASS: LOD aggregates, computed from the positions already
    # resident above, no extra query.
    proj_points: dict[int, list[tuple[float, float]]] = defaultdict(list)
    type_points: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    for i in range(len(object_ids)):
        pt = (xs[i], ys[i])
        proj_points[project_codes[i]].append(pt)
        type_points[(project_codes[i], type_codes[i])].append(pt)
    project_aggregates = []
    for pcode, pts in proj_points.items():
        cx, cy, radius = _centroid_and_radius(pts)
        project_aggregates.append({
            "project": pcode, "count": len(pts),
            "cx": round(cx, 2), "cy": round(cy, 2), "radius": round(radius, 2),
        })
    type_aggregates = []
    for (pcode, tcode), pts in type_points.items():
        cx, cy, radius = _centroid_and_radius(pts)
        type_aggregates.append({
            "project": pcode, "type": tcode, "count": len(pts),
            "cx": round(cx, 2), "cy": round(cy, 2), "radius": round(radius, 2),
        })

    # THE LEGIBILITY PASS: one record per (project pair, link class), same
    # edge/project arrays already built, no extra query.
    cluster_counts: dict[tuple[int, int, str], int] = defaultdict(int)
    for i in range(len(edge_src)):
        p1, p2 = project_codes[edge_src[i]], project_codes[edge_dst[i]]
        if p1 == p2:
            continue
        a, b = (p1, p2) if p1 <= p2 else (p2, p1)
        cluster_counts[(a, b, link_type_class[edge_type_codes[i]])] += 1
    cluster_edges = [
        {"a": a, "b": b, "class": cls, "count": n}
        for (a, b, cls), n in cluster_counts.items()
    ]

    # DENSITY NOT DISCS: one record per (project,type)-bucket pair,
    # the same shape one level finer. Same-bucket pairs excluded (a self-loop has
    # nothing to draw a mid-tier line between), but a same-project different-type
    # pair is included (unlike cluster_edges' cross-project-only rule), since the
    # mid tier needs edges between type clusters within one project too.
    type_pair_counts: dict[tuple[tuple[int, int], tuple[int, int], str], int] = defaultdict(int)
    for i in range(len(edge_src)):
        b1 = (project_codes[edge_src[i]], type_codes[edge_src[i]])
        b2 = (project_codes[edge_dst[i]], type_codes[edge_dst[i]])
        if b1 == b2:
            continue
        bucket_a, bucket_b = (b1, b2) if b1 <= b2 else (b2, b1)
        type_pair_counts[(bucket_a, bucket_b, link_type_class[edge_type_codes[i]])] += 1
    type_pair_edges = [
        {"a": {"project": bucket_a[0], "type": bucket_a[1]},
         "b": {"project": bucket_b[0], "type": bucket_b[1]},
         "class": cls, "count": n}
        for (bucket_a, bucket_b, cls), n in type_pair_counts.items()
    ]

    return encode_snapshot(
        object_ids=object_ids, x=xs, y=ys, type_code=type_codes,
        project_code=project_codes, weight=weights, status_flag=statuses,
        edge_src=edge_src, edge_dst=edge_dst, edge_type_code=edge_type_codes,
        edge_weight=edge_weights,
        types=types, projects=projects, edge_types=edge_types,
        link_type_class=link_type_class, labels=labels, created_at=created_ats,
        watermark=watermark,
        project_aggregates=project_aggregates, type_aggregates=type_aggregates,
        cluster_edges=cluster_edges, type_pair_edges=type_pair_edges,
        community_code=community_codes, communities=communities,
    )


async def outbox_watermark(pool: asyncpg.Pool) -> int:
    """The current tip of the outbox, right now: the same read `fetch_snapshot` uses
    to stamp a snapshot's own watermark, exposed separately for a client that connects
    to `/graph/stream/deltas` with no cursor of its own. Resolve to
    this, never 0, so a fresh connection with no prior snapshot starts listening from
    now instead of replaying the whole outbox."""
    return (await safe_outbox_ceiling(pool))[0]


async def resolve_deltas_start_cursor(
    pool: asyncpg.Pool, *, since: int | None, last_event_id: str | None,
) -> int:
    """THE DELTA CURSOR FIX: where a fresh
    `/graph/stream/deltas` connection starts: the LATER of `since` (a client passing
    /graph/stream's own watermark) and the standard SSE `Last-Event-ID` reconnect header,
    and only when neither is given, `outbox_watermark`, i.e. "now," never the backlog.
    The later of the two, because a browser's automatic reconnect re-requests the ORIGINAL
    url (still carrying the snapshot's own `since`) with a newer `Last-Event-ID`: resuming
    from the snapshot again would replay everything since it, while the header says exactly
    where the stream had got to. A snapshot is served from a cache now, so `since` is what
    keeps a client from missing the changes between the snapshot and the present.
    Pulled out of the route itself so this decision is directly unit-testable without
    standing up a real SSE connection."""
    parsed_last: int | None = None
    if last_event_id is not None:
        try:
            parsed_last = int(last_event_id)
        except ValueError:
            parsed_last = None
    known = [c for c in (since, parsed_last) if c is not None]
    if known:
        return max(known)
    return await outbox_watermark(pool)


_DELTAS_PAGE_LIMIT = 500


class GapWatch:
    """Per delta stream: remembers the outbox id the stream was held at (see
    `safe_outbox_ceiling`) and, once the stream goes past it, says whether that row ever
    arrived. A row that never shows up after the hold ended is the one case the bounded wait
    does not cover (a transaction open longer than `STALL_SECONDS`), or a rolled-back id; one
    warning names the id so a skipped row can be found."""

    def __init__(self) -> None:
        self.held_at: int | None = None

    async def observe(self, pool: asyncpg.Pool, ceiling: int, tip: int) -> None:
        if ceiling < tip:
            self.held_at = ceiling + 1
            return
        gap, self.held_at = self.held_at, None
        if gap is not None and not await pool.fetchval(
                "SELECT EXISTS (SELECT 1 FROM outbox WHERE id = $1)", gap):
            _log.warning(
                "delta stream went past outbox id %s, which had not appeared when the hold on "
                "it ended: that insert was rolled back, or its transaction stayed open past "
                "%.0f s and the row, if it commits later, is not delivered to this stream",
                gap, STALL_SECONDS)


async def deltas_since(
    pool: asyncpg.Pool, cursor: int, *, limit: int = _DELTAS_PAGE_LIMIT,
    gap_watch: GapWatch | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Poll the outbox table for graph-relevant events past `cursor` (an outbox id):
    the same poll-and-diff idiom /cases/{id}/stream already uses
    (app.py), never a new push mechanism. Returns
    `(deltas, new_cursor)`; an empty list with an unchanged cursor means nothing
    graph-relevant happened since the last poll. Each delta is keyed by object id (a
    string), see the module docstring for why, not array index.

    THE DELTA CURSOR FIX: one page at a time
    (`limit`, never the whole backlog), coalesced to the latest event per object
    within that page (a live-state view only cares about an object's current
    position/status, not every intermediate event it passed through), positions
    resolved for the whole page with plain joins instead of two correlated subqueries
    per row. `new_cursor` advances to the highest outbox id actually seen in the page,
    including rows coalesced away, so nothing already read is ever re-scanned,
    even though only the survivor per object is reported.

    THE OUTBOX GAP: 'layout_moved' (graph_layout._LAYOUT_MOVED_EVENT)
    joins the type list here for exactly this reason and needs no new branch below --
    every type other than 'object_merged' already resolves to op='moved' and gets the
    same graph_x/graph_y join, which is exactly what a freshly-positioned object needs.

    A MERGE NAMES THE SURVIVOR: `object_merged` is written against the object that lives on,
    with the folded one in its payload, so the payload's `loser` is what gets op='retired' and
    the survivor is an ordinary change. Relationship events are keyed by the object the link
    leaves. An op says only that an object changed; `fetch_objects` has its current state."""
    ceiling, tip = await safe_outbox_ceiling(pool, cursor)
    if gap_watch is not None:
        await gap_watch.observe(pool, ceiling, tip)
    rows = await pool.fetch(
        "WITH raw AS ("
        "  SELECT o.id AS outbox_id, o.object_id, o.event_type, o.payload "
        "  FROM outbox o "
        "  WHERE o.id > $1 AND o.id <= $3 AND o.event_type IN "
        "    ('object_created','property_added','object_merged','object_unmerged', "
        "     'layout_moved','link_created','link_invalidated') "
        "    AND o.object_id IS NOT NULL "
        "  ORDER BY o.id ASC "
        "  LIMIT $2"
        "), changed AS ("
        "  SELECT object_id, outbox_id, false AS retired FROM raw "
        "  UNION ALL "
        "  SELECT (payload->>'loser')::uuid, outbox_id, true FROM raw "
        "  WHERE event_type='object_merged' AND payload->>'loser' IS NOT NULL"
        ") "
        "SELECT DISTINCT ON (r.object_id) "
        "  r.object_id, r.outbox_id, r.retired, "
        "  g.x AS x, g.y AS y, "
        "  max(r.outbox_id) OVER () AS page_max "
        "FROM changed r "
        "LEFT JOIN graph_layout g ON g.object_id=r.object_id "
        "ORDER BY r.object_id, r.outbox_id DESC",
        cursor, limit, ceiling)
    if not rows:
        return [], cursor
    new_cursor = max(int(r["page_max"]) for r in rows)
    deltas: list[dict[str, Any]] = []
    for r in rows:
        op = "retired" if r["retired"] else "moved"
        delta: dict[str, Any] = {"op": op, "id": str(r["object_id"])}
        if r["x"] is not None and r["y"] is not None:
            delta["x"] = float(r["x"])
            delta["y"] = float(r["y"])
        deltas.append(delta)
    return deltas, new_cursor


# --- THE SNAPSHOT CACHE: opening Browse must not wait for a rebuild ---------------------------
#
# `fetch_snapshot` rebuilds the whole graph on every call (63,000 objects and 250,000 edges
# measured live: first byte after 50 seconds, because the response is built whole before any
# of it is sent, and its JSON header alone is 5.5 MB). The wire format is frozen and its
# header needs every object, so the response cannot honestly start early. What can: serve a
# snapshot that was already built. Safe because every snapshot carries the outbox WATERMARK
# it was built at and the client catches up through `/graph/stream/deltas?since=<watermark>`,
# so a snapshot a few minutes old is the same graph minus a short, replayable tail.
#
#   * a snapshot younger than `FRESH_SECONDS` is served as is;
#   * an older one up to `MAX_STALE_SECONDS` is served immediately while ONE background
#     rebuild runs (a failed rebuild keeps the old snapshot and tries again next request);
#   * past that (or with nothing built yet) the request waits for the build, and
#     concurrent requests share that one build instead of starting their own;
#   * the console warms the cache at startup and refreshes it every `REFRESH_SECONDS`, so a
#     person opening Browse almost never meets a cold cache.

FRESH_SECONDS = 60.0
MAX_STALE_SECONDS = 1800.0   # bounded: the deltas replayed after a snapshot grow with its age
REFRESH_SECONDS = 300.0
_SNAPSHOT_FILE_ENV = "OSIRIS_GRAPH_SNAPSHOT_FILE"
_DEFAULT_SNAPSHOT_FILE = "~/.local/state/osiris/graph_snapshot.bin"


def snapshot_file_path() -> Path:
    """Where the last snapshot is kept so a restart does not begin with an empty cache."""
    return Path(os.environ.get(_SNAPSHOT_FILE_ENV) or _DEFAULT_SNAPSHOT_FILE).expanduser()


def _write_snapshot_file(path: Path, data: bytes) -> None:
    # the file holds every object's name and summary: private to the owner, in a private directory
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    tmp.chmod(0o600)  # a leftover .tmp from an older run may carry looser bits
    tmp.replace(path)


def _read_snapshot_file(path: Path, max_age: float) -> tuple[bytes, float] | None:
    """`(bytes, age seconds)` of a persisted snapshot that is young enough and whole, else
    None. Whole = its header parses, carries this build's schema version, and the file is
    long enough to hold what the header promises; anything else is ignored, never served."""
    try:
        age = time.time() - path.stat().st_mtime
        if age > max_age:
            return None
        data = path.read_bytes()
        (header_len,) = struct.unpack_from("<I", data, 0)
        header = json.loads(bytes(data[4:4 + header_len]).decode())
        if header.get("schema_version") != SCHEMA_VERSION:
            return None
        end = max(int(m["offset"]) + int(m["length"]) * struct.calcsize(str(m["dtype"]))
                  for m in header["arrays"].values())
        if len(data) < 4 + header_len + end:
            return None
    except (OSError, ValueError, KeyError, struct.error):
        return None
    return data, max(age, 0.0)


def give_memory_back() -> None:
    """After a build the working lists are gone, but the allocator keeps their pages. Hand them
    back to the system, so a console held to a memory limit holds only what it uses (a no-op
    where the C library has no `malloc_trim`)."""
    import ctypes
    import gc

    gc.collect()
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


LONGEST_UNBUILT_SECS = 3600.0
# a new build takes many seconds of the process that answers the pages, and right after a start
# everybody's pages ask at once: with the last snapshot in hand it waits this long
FIRST_BUILD_AFTER = 60.0


class SnapshotCache:
    def __init__(
        self, *, fresh_secs: float = FRESH_SECONDS, max_stale_secs: float = MAX_STALE_SECONDS,
        refresh_secs: float = REFRESH_SECONDS,
        build: Callable[[asyncpg.Pool], Awaitable[bytes]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        persist_path: Path | None = None,
    ) -> None:
        self.fresh_secs = fresh_secs
        self.max_stale_secs = max_stale_secs
        self.refresh_secs = refresh_secs
        self._build = build or fetch_snapshot
        self._clock = clock
        self._data: bytes | None = None
        self._packed: tuple[bytes, bytes] | None = None     # (snapshot, the same compressed)
        self._built_at = 0.0
        self._inflight: asyncio.Task[bytes] | None = None
        self._inflight_started = 0.0
        self.builds = 0
        self.skipped = 0          # refresher rounds that found nothing written since the last build
        self._built_tip: int | None = None
        self._told_missing = False      # a package of the full install is absent: said once
        self._really_built_at = 0.0
        self.persist_path = persist_path
        self._restored = False

    async def restore(self) -> bool:
        """Load the snapshot the previous process left behind, if it is young enough, so the
        first viewer after a restart is served at once (the delta stream catches it up from
        its own watermark). Does nothing once a snapshot is held."""
        if self.persist_path is None or self._restored or self._data is not None:
            return False
        self._restored = True
        found = await asyncio.to_thread(
            _read_snapshot_file, self.persist_path, self.max_stale_secs)
        if found is None or self._data is not None:
            return False
        data, age = found
        await self.packed(data)
        if self._data is not None:      # one was built meanwhile, and is the newer one
            return False
        self._data = data
        self._built_at = self._clock() - age
        return True

    async def packed(self, data: bytes) -> bytes:
        """The snapshot compressed: once per snapshot and off the loop, and as soon as there is
        one. It takes most of a second, which the first to open the map after every new snapshot
        used to wait for."""
        kept = self._packed
        if kept is None or kept[0] is not data:
            kept = self._packed = (data, await asyncio.to_thread(gzip.compress, data, 6))
        return kept[1]

    def age(self) -> float | None:
        return None if self._data is None else self._clock() - self._built_at

    def _start_build(self, pool: asyncpg.Pool) -> asyncio.Task[bytes]:
        if self._inflight is None or self._inflight.done():
            self._inflight_started = self._clock()
            self._inflight = asyncio.create_task(self._run_build(pool))
        return self._inflight

    async def _tip(self, pool: asyncpg.Pool) -> int | None:
        """The newest outbox id: every write to the graph adds one, so the same number twice means
        nothing was written between. None when it cannot be read (then nothing is ever skipped)."""
        try:
            return int(await pool.fetchval("SELECT COALESCE(max(id), 0) FROM outbox"))
        except Exception:  # noqa: BLE001 - a number we cannot read is a reason to build, not to fail
            return None

    async def _run_build(self, pool: asyncpg.Pool) -> bytes:
        tip = await self._tip(pool)     # read BEFORE the build: a write during it counts next time
        data = await self._build(pool)
        await self.packed(data)        # the one before is served until this one is ready to go
        self._data, self._built_at, self._built_tip = data, self._clock(), tip
        self._really_built_at = self._built_at
        self.builds += 1
        if self._build is fetch_snapshot:   # built in this process: its leftovers are here too
            await asyncio.to_thread(give_memory_back)
        if self.persist_path is not None:
            try:
                await asyncio.to_thread(_write_snapshot_file, self.persist_path, data)
            except OSError:
                _log.warning("could not persist the graph snapshot", exc_info=True)
        return data

    async def get(self, pool: asyncpg.Pool, *, fresh: bool = False) -> tuple[bytes, float]:
        """`(snapshot bytes, age in seconds)`. Returns at once when a usable snapshot exists.
        `fresh=True` (a client that just learned of a change the cached snapshot may not hold,
        or found the graph empty) waits for a build that STARTED after this call, joining one
        already running only if it began after it."""
        if fresh:
            requested = self._clock()
            running = self._inflight
            if running is not None and not running.done() and self._inflight_started < requested:
                with contextlib.suppress(Exception):
                    await asyncio.shield(running)  # too early to hold this change: let it end
            running = self._inflight
            if running is None or running.done() or self._inflight_started < requested:
                running = self._start_build(pool)
            return await asyncio.shield(running), 0.0
        await self.restore()
        age = self.age()
        if self._data is not None and age is not None and age <= self.max_stale_secs:
            if age > self.fresh_secs:
                task = self._start_build(pool)
                task.add_done_callback(_log_failed_refresh)
            return self._data, age
        # nothing usable: wait for the (shared) build; shield so one caller giving up
        # does not cancel the build the others are waiting on
        data = await asyncio.shield(self._start_build(pool))
        return data, 0.0

    async def run_refresher(self, pool: asyncpg.Pool, stop: asyncio.Event) -> None:
        """Warms the cache, then rebuilds it every `refresh_secs` until `stop` is set. A
        failed build is logged and retried next round, never fatal to the console."""
        with contextlib.suppress(Exception):
            if await self.restore():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=FIRST_BUILD_AFTER)
        while not stop.is_set():
            try:
                tip = await self._tip(pool) if self._data is not None else None
                if self._told_missing:
                    pass        # the package arrives with a restart; nothing to build until then
                elif (tip is not None and tip == self._built_tip
                        and self._clock() - self._really_built_at < LONGEST_UNBUILT_SECS
                        and (self._inflight is None or self._inflight.done())):
                    # nothing was written since the last build: it is as current as a new one
                    # would be, so it is not made again (a quiet install did this every 5 minutes
                    # for as long as it ran). A write that commits after a later one has the smaller
                    # number and would not show here, so it is still built once an hour.
                    self._built_at = self._clock()
                    self.skipped += 1
                else:
                    await self._start_build(pool)
            except MissingPackage as exc:
                # a small install has no graph library: the map is not drawn there, which is a
                # fact about the install and not a failure. Said once; a page that asks for the
                # map gets the sentence.
                if not self._told_missing:
                    self._told_missing = True
                    _log.info("the map is not drawn in this install: %s", exc)
            except Exception:  # noqa: BLE001 - a failed warm-up must not take the console down
                _log.warning("graph snapshot refresh failed", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self.refresh_secs)


def _log_failed_refresh(task: asyncio.Task[bytes]) -> None:
    if not task.cancelled() and isinstance(task.exception(), MissingPackage):
        return    # said once by the refresher; the page that asks gets the sentence
    if not task.cancelled() and task.exception() is not None:
        _log.warning("graph snapshot refresh failed; serving the previous one",
                     exc_info=task.exception())
