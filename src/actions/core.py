"""The Actions layer, the *only* mutation path into the ontology.

Every method is atomic: the domain write, its ``audit_log`` row, and any
``outbox`` / ``object_events`` rows all commit in one transaction. UI clicks,
helper outputs, and analyst edits must all go through here. No bypassing.

Embodies the resolved rulings:
  * append-only ``assertions`` with a *backward* ``supersedes`` pointer; old
    rows are never mutated. Supersession is *within-source* (multi-source set).
  * merges are *event-sourced*: ``object_events`` is the source of truth and
    ``objects.status``/``merged_into`` are a projection updated alongside.
  * cascades flow through the durable ``outbox`` (not fire-and-forget pub/sub).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, cast

import asyncpg

from src.db.pool import pin
from src.ontology.catalog import check_link_type, check_object_type

Json = dict[str, Any]

_BUMP_FLUSH_SECS = 5.0   # a batch of observed_at bumps gets this long, never longer


class ActionError(Exception):
    """Raised when an action would violate an invariant."""


# who takes agents that did nothing out of the lists (orchestrator/nameless_agents.py)
PASSERS_BY = "hygiene:nameless-agents"


class Actions:
    def __init__(self, pool: asyncpg.Pool, conn: asyncpg.Connection | None = None) -> None:
        # When bound (via atomic()), every write JOINS this one connection's transaction so a
        # multi-step capture is all-or-nothing — no orphan object husk from a process death
        # between the create and its summary. None = the standalone default (each call its own).
        #
        # A bound Actions' `.pool` is that SAME connection, pinned (src/db/pool.py's
        # PinnedPool), never the shared pool: a body holding this transaction (and the
        # advisory xact locks assert_property takes on it) that reached `a.pool.fetchval`
        # or handed `a` to a helper doing so used to draw a SECOND pooled connection while
        # holding the first. Enough of those in flight at once (record_decision's grounds/
        # commit checks, a burst of mint-locked heartbeats) is the 2026-09-29
        # pool-starvation deadlock. Pinned, the body can never ask the pool for another
        # slot; each pinned call runs in its own savepoint, and reads now see this
        # transaction's own uncommitted writes (the consistent view, not a stale one).
        self.pool = pin(pool, conn) if conn is not None else pool
        self._conn = conn
        # (assertion id, observed_at, the assert_property arguments) for each no-op bump decided
        # while a `batched_bumps()` block is open; None when no block is open. The arguments are
        # kept so a bump that finds its row superseded can be redone the long way.
        self._bump_sink: list[tuple[int, datetime, dict[str, Any]]] | None = None

    @asynccontextmanager
    async def batched_bumps(self) -> AsyncIterator[None]:
        """Within this block, an assert_property that finds its fact already current (the no-op
        case) records the `observed_at` bump instead of committing it, and the block applies all
        of them in ONE statement on the way out. A mount re-states about a dozen unchanged
        facts; each bump was its own commit (about 4 ms of WAL sync), so the dozen cost about 50
        ms and now cost one. The end state is the same: every bump lands, only the moment moves
        from each call to the end of the block. A bound (in-transaction) Actions, or a block
        already open, does nothing here: that caller's own transaction decides when it commits.

        What a caller is told inside the block is the id that was current when the call decided.
        If a concurrent writer supersedes that row before the block ends, the assertion is
        redone through the locked path at the end (see `_apply_bumps`), so the stored result is
        the same as if the call had come after the writer; only the id already handed back is
        then the older one. Do not use an id returned inside this block to link to."""
        if self._conn is not None or self._bump_sink is not None:
            yield
            return
        self._bump_sink = []
        try:
            yield
        except BaseException:
            # the body failed: still land the bumps already decided (they are true), but a
            # failure while doing so must never replace the error the caller is about to see
            await self._flush_bumps_quietly()
            raise
        else:
            # a bump is bookkeeping; failing to land one must not fail the caller's work
            await self._flush_bumps_quietly()

    async def _flush_bumps_quietly(self) -> None:
        assert self._bump_sink is not None
        sink, self._bump_sink = self._bump_sink, None
        try:
            await asyncio.wait_for(self._apply_bumps(sink), _BUMP_FLUSH_SECS)
        except Exception:  # noqa: BLE001 - bounded, and never masks the caller's own error
            logging.getLogger(__name__).warning(
                "batched observed_at bumps for %d assertion(s) were not applied", len(sink),
                exc_info=True)

    async def _apply_bumps(self, sink: list[tuple[int, datetime, dict[str, Any]]]) -> None:
        """Move the recorded observed_at values forward in one UPDATE per distinct timestamp
        (one in practice: a registration uses one `now`). The UPDATE goes to `assertions_hot`
        directly: the `assertions` view's INSTEAD OF trigger writes every column back from its
        own snapshot, which can flip a row a concurrent writer just superseded back to current.
        Current rows always live in the hot table. A row the UPDATE does not touch was
        superseded (or bumped past this time) in the meantime: that assertion is redone through
        the locked path, so what the caller was told is never a superseded id."""
        newest: dict[int, tuple[datetime, dict[str, Any]]] = {}
        for aid, at, kwargs in sink:
            if aid not in newest or at > newest[aid][0]:
                newest[aid] = (at, kwargs)
        by_time: dict[datetime, list[int]] = {}
        for aid, (at, _kw) in newest.items():
            by_time.setdefault(at, []).append(aid)
        missed: list[int] = []
        async with self._read() as conn:
            for at, ids in by_time.items():
                done = await conn.fetch(
                    "UPDATE assertions_hot SET observed_at=$2 "
                    "WHERE id = ANY($1::bigint[]) AND is_current AND observed_at < $2 "
                    "RETURNING id", ids, at)
                landed = {r["id"] for r in done}
                missed.extend(i for i in ids if i not in landed)
        for aid in missed:
            await self.assert_property(**newest[aid][1], _fast=False)

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[asyncpg.Connection]:
        """A transaction-scoped connection: the caller's (when bound, one flat txn, no nested
        savepoint) or a freshly acquired one wrapped in its own transaction (the default)."""
        if self._conn is not None:
            yield self._conn
        else:
            async with self.pool.acquire() as conn, conn.transaction():
                yield conn

    @asynccontextmanager
    async def _read(self) -> AsyncIterator[asyncpg.Connection]:
        """Like _tx but for read helpers, bound connection or a plain acquire, no transaction."""
        if self._conn is not None:
            yield self._conn
        else:
            async with self.pool.acquire() as conn:
                yield conn

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[Actions]:
        """A transaction boundary spanning several Actions calls. `async with actions.atomic()
        as a` yields an Actions bound to ONE connection+transaction: the create, its assertions,
        and its links either all commit or all roll back. The fix for the non-atomic capture
        path (record_decision was five sequential txns, a crash between them left an orphan)."""
        async with self.pool.acquire() as conn, conn.transaction():
            yield Actions(self.pool, conn=conn)

    # --- internal plumbing (run inside an already-open transaction) -------

    async def _audit(
        self, conn: Any, action: str, actor: str, case_id: uuid.UUID | None, payload: Json
    ) -> None:
        await conn.execute(
            "INSERT INTO audit_log (action, actor, case_id, payload) VALUES ($1,$2,$3,$4)",
            action,
            actor,
            case_id,
            payload,
        )

    async def _outbox(
        self,
        conn: Any,
        event_type: str,
        object_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        payload: Json,
    ) -> None:
        await conn.execute(
            "INSERT INTO outbox (event_type, object_id, case_id, payload) VALUES ($1,$2,$3,$4)",
            event_type,
            object_id,
            case_id,
            payload,
        )

    # --- 1. create_or_find_object ----------------------------------------

    async def come_back(self, agent: str) -> bool:
        """An agent that was taken out of the lists because it had done nothing, and is here now
        after all: active again, with an event. Only what that repair retired (its actor is
        PASSERS_BY and a label); one that was retired for any other reason stays so."""
        async with self._read() as conn:
            gone = await conn.fetchval(
                "SELECT o.id FROM objects o WHERE o.type='Agent' AND o.canonical=$1 "
                "AND o.status='retired' AND (SELECT e.actor FROM object_events e "
                "  WHERE e.object_id=o.id AND e.event_type='status_change' "
                "  ORDER BY e.id DESC LIMIT 1) LIKE $2", agent, PASSERS_BY + ":%")
        if gone is None:
            return False
        await self.set_status(gone, "active", "it came back", agent)
        return True

    async def create_or_find_object(
        self,
        type_: str,
        canonical: str,
        actor: str,
        case_id: uuid.UUID | None = None,
        hop_distance: int = 0,
    ) -> uuid.UUID:
        """Deterministic find-or-create on (type, canonical). Emits object_created
        only on genuine creation. Adds case membership (idempotent) when scoped."""
        if actor.startswith("agent:"):      # whoever writes is here
            await self.come_back(actor)
        async with self._tx() as conn:
            # validate against the catalog USING THIS TRANSACTION'S OWN CONNECTION, never
            # a fresh self.pool.acquire() — inside atomic(), self._conn is already one of
            # the pool's N connections; a second acquire here would need an (N+1)th that
            # concurrent atomic() callers holding all N can never free (a real deadlock,
            # found live under test_concurrency.py's 40-way concurrent record_decision).
            # An accretion (an undeclared type self-declaring as a stub, task #97 workstream
            # 2) joins THIS SAME transaction — the throwaway Actions below is bound to `conn`,
            # never a second acquire, so the stub Type's creation is atomic with whatever
            # write triggered it.
            await check_object_type(conn, type_, actions=Actions(self.pool, conn=conn),
                                    actor=actor)
            # AN ALIAS IS NEVER A STUB (operator ruling "A RENAME MIGRATES THE CANONICAL
            # TOO", Thoth DM 12786): a SoftwareProject's retired canonical (object_aliases,
            # appended by change_canonical) names the SAME object forever — a write that
            # still spells it lands on the migrated object instead of minting a twin. The
            # one kernel choke point every mint door (capture, gitlog, ingest, mount)
            # already funnels through, so no door needs its own alias check. Only
            # SoftwareProject ever carries aliases; every other type pays nothing.
            aliased = (await conn.fetchval(
                "SELECT object_id FROM object_aliases WHERE type=$1 AND alias=$2",
                type_, canonical) if type_ == "SoftwareProject" else None)
            row = None if aliased is not None else await conn.fetchrow(
                "INSERT INTO objects (type, canonical) VALUES ($1,$2) "
                "ON CONFLICT (type, canonical) DO NOTHING RETURNING id",
                type_,
                canonical,
            )
            if row is not None:
                object_id = cast(uuid.UUID, row["id"])
                await conn.execute(
                    "INSERT INTO object_events (event_type, object_id, payload, actor, case_id) "
                    "VALUES ('create',$1,$2,$3,$4)",
                    object_id,
                    {"type": type_, "canonical": canonical},
                    actor,
                    case_id,
                )
                await self._audit(
                    conn,
                    "create_object",
                    actor,
                    case_id,
                    {"object_id": str(object_id), "type": type_, "canonical": canonical},
                )
                await self._outbox(
                    conn, "object_created", object_id, case_id, {"type": type_}
                )
            else:
                object_id = cast(
                    uuid.UUID,
                    aliased if aliased is not None else await conn.fetchval(
                        "SELECT id FROM objects WHERE type=$1 AND canonical=$2", type_, canonical
                    ),
                )
                # THE CORPSE GATE (task #29's orphan-link write path): a canonical held
                # by a MERGED object must resolve to its living head, never the corpse —
                # 2410 in_repo/works_in links landed on merged repo:osiris because this
                # find returned whatever row owned the name, status unread. Walk
                # merged_into to the head so every canonical-keyed writer lands on the
                # survivor the merge chose.
                seen = {object_id}
                while True:
                    nxt = await conn.fetchval(
                        "SELECT merged_into FROM objects WHERE id=$1 AND status='merged'",
                        object_id)
                    if nxt is None or nxt in seen:
                        break
                    seen.add(nxt)
                    object_id = cast(uuid.UUID, nxt)

            if case_id is not None:
                await conn.execute(
                    "INSERT INTO case_objects (case_id, object_id, hop_distance) VALUES ($1,$2,$3) "
                    "ON CONFLICT (case_id, object_id) DO NOTHING",
                    case_id,
                    object_id,
                    hop_distance,
                )
            return object_id

    async def import_object(
        self,
        object_id: uuid.UUID,
        type_: str,
        canonical: str,
        created_at: datetime,
        actor: str,
        origin: str | None = None,
    ) -> bool:
        """Land an object that was written elsewhere (an open-format import) under its
        ORIGINAL id and creation time. Idempotent: an id already present is left alone.
        Returns True only when a row was created. Never merges: a different object that
        already holds the same (type, canonical) raises ValueError, so the caller decides
        (the importer keeps the two apart and says so). The create event carries
        `imported: true` and the file's `imported_from` so the provenance of the row is
        never lost, and so a later run of the same file may add to it, and no other may."""
        async with self._tx() as conn:
            await check_object_type(conn, type_, actions=Actions(self.pool, conn=conn),
                                    actor=actor)
            holder = await conn.fetchrow(
                "SELECT id FROM objects WHERE type=$1 AND canonical=$2", type_, canonical)
            if holder is not None and holder["id"] != object_id:
                raise ValueError(f"{type_} {canonical!r} is already held by another object")
            row = await conn.fetchrow(
                "INSERT INTO objects (id, type, canonical, created_at) VALUES ($1,$2,$3,$4) "
                "ON CONFLICT DO NOTHING RETURNING id",
                object_id, type_, canonical, created_at)
            if row is None:
                return False
            await conn.execute(
                "INSERT INTO object_events (event_type, object_id, payload, actor) "
                "VALUES ('create',$1,$2,$3)",
                object_id, {"type": type_, "canonical": canonical, "imported": True,
                 "imported_from": origin}, actor)
            await self._audit(conn, "import_object", actor, None,
                              {"object_id": str(object_id), "type": type_,
                               "canonical": canonical})
            return True

    async def import_objects(
        self,
        rows: list[tuple[uuid.UUID, str, str, datetime]],
        actor: str,
        origin: str | None = None,
    ) -> int:
        """`import_object` for a batch, one transaction: (id, type, canonical, created_at)
        rows the caller has already checked are free (no row here holds the id or the name).
        Rows that raced in since are left alone. Returns how many were created. One audit row
        for the batch; one create event per object, as before."""
        if not rows:
            return 0
        async with self._tx() as conn:
            for typ in {r[1] for r in rows}:
                await check_object_type(conn, typ, actions=Actions(self.pool, conn=conn),
                                        actor=actor)
            made = await conn.fetch(
                "INSERT INTO objects (id, type, canonical, created_at) "
                "SELECT * FROM unnest($1::uuid[], $2::text[], $3::text[], $4::timestamptz[]) "
                "ON CONFLICT DO NOTHING RETURNING id, type, canonical",
                [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows],
                [r[3] for r in rows])
            if made:
                await conn.executemany(
                    "INSERT INTO object_events (event_type, object_id, payload, actor) "
                    "VALUES ('create',$1,$2,$3)",
                    [(m["id"], {"type": m["type"], "canonical": m["canonical"],
                                "imported": True, "imported_from": origin}, actor)
                     for m in made])
                await self._audit(conn, "import_objects", actor, None,
                                  {"created": len(made), "imported_from": origin})
            return len(made)

    async def import_facts(
        self,
        chunk: list[tuple[uuid.UUID, list[dict[str, Any]]]],
        actor: str,
    ) -> tuple[int, int]:
        """`assert_property` for the facts of several objects, one transaction. Each fact is
        {name, value, source, observed_at, confidence, evidence_class, evidence_uri,
        evidence_sha256}, in the order they were learned. Same rules as assert_property: a
        fact is superseded only by a later one from the SAME source, a fact identical to the
        current one is no change, and one already there (same name, source, time and value)
        is skipped, so a second run adds nothing. Returns (created, already there). Writes one
        audit row for the batch and no outbox rows: an import is not a live event to watch."""
        created = present = 0
        if not chunk:
            return 0, 0
        async with self._tx() as conn:
            oids = sorted({oid for oid, _ in chunk}, key=str)
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(x)) FROM unnest($1::text[]) x",
                [f"import:{o}" for o in oids])
            have: set[tuple[Any, ...]] = set()
            current: dict[tuple[Any, ...], tuple[int, str, float, str | None]] = {}
            for r in await conn.fetch(
                    "SELECT id, object_id, name, source_id, observed_at, value, confidence, "
                    "evidence_class, is_current FROM assertions WHERE object_id = ANY($1)",
                    oids):
                enc = json.dumps(r["value"], sort_keys=True)
                have.add((r["object_id"], r["name"], r["source_id"], r["observed_at"], enc))
                if r["is_current"]:
                    current[(r["object_id"], r["name"], r["source_id"])] = (
                        r["id"], enc, float(r["confidence"]), r["evidence_class"])
            flips: list[int] = []
            for oid, facts in chunk:
                for f in facts:
                    enc = json.dumps(f["value"], sort_keys=True)
                    if (oid, f["name"], f["source"], f["observed_at"], enc) in have:
                        present += 1
                        continue
                    triple = (oid, f["name"], f["source"])
                    prior = current.get(triple)
                    if (prior is not None and prior[1] == enc
                            and abs(prior[2] - float(f["confidence"])) < 1e-6
                            and prior[3] == f["evidence_class"]):
                        present += 1
                        continue
                    new_id = cast(int, await conn.fetchval(
                        "INSERT INTO assertions "
                        "(object_id,name,value,source_id,evidence_uri,evidence_sha256,"
                        " observed_at,confidence,supersedes,evidence_class) "
                        "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id",
                        oid, f["name"], f["value"], f["source"], f.get("evidence_uri"),
                        f.get("evidence_sha256"), f["observed_at"], f["confidence"],
                        prior[0] if prior else None, f["evidence_class"]))
                    if prior is not None:
                        flips.append(prior[0])
                    current[triple] = (new_id, enc, float(f["confidence"]),
                                       f["evidence_class"])
                    have.add((oid, f["name"], f["source"], f["observed_at"], enc))
                    created += 1
            if flips:
                await conn.execute(
                    "UPDATE assertions SET is_current=false WHERE id = ANY($1::bigint[])", flips)
            if created:
                await self._audit(conn, "import_facts", actor, None,
                                  {"objects": len(oids), "created": created})
        return created, present

    async def import_links(
        self,
        rows: list[dict[str, Any]],
        actor: str,
    ) -> tuple[int, int]:
        """`create_link` for a batch, one transaction. Each row is {from_id, to_id, type,
        source, first_seen, confidence, evidence_class, properties, valid_until}. A link that
        ended in the file is written with its `valid_until` in the same insert, so a link that
        was ended and later made again stays two links, one ended and one live, and an
        interruption cannot leave an ended one standing. A link already there (same ends, type,
        source and first_seen) is skipped. Returns (created, already there); the audit row
        counts how many were written already ended."""
        if not rows:
            return 0, 0
        created = ended = 0
        async with self._tx() as conn:
            for typ in {r["type"] for r in rows}:
                await check_link_type(conn, typ, actions=Actions(self.pool, conn=conn),
                                      actor=actor)
            for r in rows:
                got = await conn.fetchval(
                    "INSERT INTO links (from_id,to_id,type,properties,source_id,first_seen,"
                    "last_seen,confidence,evidence_class,valid_until) "
                    "SELECT $1,$2,$3,$4,$5,$6,$6,$7,$8,$9 WHERE NOT EXISTS ("
                    "  SELECT 1 FROM links WHERE from_id=$1 AND to_id=$2 AND type=$3 "
                    "  AND source_id=$5 AND first_seen=$6) RETURNING id",
                    r["from_id"], r["to_id"], r["type"], r.get("properties") or {},
                    r["source"], r["first_seen"], r["confidence"], r["evidence_class"],
                    r.get("valid_until"))
                if got is not None:
                    created += 1
                    ended += int(r.get("valid_until") is not None)
            if created:
                await self._audit(conn, "import_links", actor, None,
                                  {"created": created, "ended": ended})
        return created, len(rows) - created

    # --- 2. assert_property ----------------------------------------------

    async def assert_property(
        self,
        object_id: uuid.UUID,
        name: str,
        value: Any,
        source_id: str,
        observed_at: datetime,
        confidence: float,
        *,
        case_id: uuid.UUID | None = None,
        helper_run_id: uuid.UUID | None = None,
        evidence_uri: str | None = None,
        evidence_sha256: str | None = None,
        evidence_class: str | None = None,
        actor: str | None = None,
        _fast: bool = True,
    ) -> int:
        """Append a property assertion. Supersedes the prior non-superseded
        assertion *from the same source* (within-source supersession); other
        sources' values coexist as the multi-source set. `evidence_class` records
        HOW the fact was obtained (see parsers/evidence.py)."""
        actor = actor or source_id
        if self._conn is None and _fast:
            # THE NO-OP FAST PATH. Most assertions repeat what is already current (every mount
            # and heartbeat re-states about a dozen facts), and a no-op never inserts, so it
            # needs neither the transaction nor the advisory lock below: those exist to
            # serialize a read-modify-write that inserts. Read the current row; when it is the
            # same value, confidence and evidence class, the only possible effect is moving
            # observed_at forward, one guarded UPDATE. Measured live: a no-op went from about
            # 6.7 ms (BEGIN, lock, read, UPDATE, COMMIT) to two round trips. The UPDATE goes to
            # `assertions_hot`, never the `assertions` view (its INSTEAD OF trigger rewrites every
            # column from a stale snapshot and could flip a row a concurrent writer just
            # superseded back to current), and only matches a row that is STILL current. When it
            # touches nothing the row was superseded or bumped past us, and the assertion is done
            # the long way below, so a superseded id is never returned. Anything that is not a
            # no-op falls through to the locked path unchanged.
            async with self._read() as conn:
                quick = await conn.fetchrow(
                    "SELECT a.id, a.value, a.observed_at, a.confidence, a.evidence_class "
                    "FROM assertions a "
                    "WHERE a.object_id=$1 AND a.name=$2 AND a.source_id=$3 AND a.is_current "
                    "LIMIT 1",
                    object_id, name, source_id)
                if (
                    quick is not None
                    and quick["value"] == value
                    and abs(float(quick["confidence"]) - float(confidence)) < 1e-6
                    and quick["evidence_class"] == evidence_class
                ):
                    if observed_at <= quick["observed_at"]:
                        return cast(int, quick["id"])
                    if self._bump_sink is not None:
                        self._bump_sink.append((quick["id"], observed_at, {
                            "object_id": object_id, "name": name, "value": value,
                            "source_id": source_id, "observed_at": observed_at,
                            "confidence": confidence, "case_id": case_id,
                            "helper_run_id": helper_run_id, "evidence_uri": evidence_uri,
                            "evidence_sha256": evidence_sha256,
                            "evidence_class": evidence_class, "actor": actor}))
                        return cast(int, quick["id"])
                    bumped = await conn.fetchval(
                        "UPDATE assertions_hot SET observed_at=$2 "
                        "WHERE id=$1 AND is_current AND observed_at < $2 RETURNING id",
                        quick["id"], observed_at)
                    if bumped is not None:
                        return cast(int, bumped)
                    # touched nothing: superseded or bumped past us in the meantime; decide
                    # again under the lock
        async with self._tx() as conn:
            # Within-source supersession is a read-modify-write (find the non-superseded
            # prior, then INSERT pointing `supersedes` at it). Under a FLEET, the same source
            # can assert the same property concurrently — and without serialization every
            # racer reads the SAME prior and they all insert, forking the chain into N live
            # rows (caught by the concurrency stress test: 18 lived where 1 should). A
            # txn-scoped advisory lock on the exact (object,name,source) triple serializes
            # just that contended key — different triples and different SOURCES never wait,
            # so multi-source parallelism (the common fleet case) is untouched.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1))",
                f"{object_id}:{name}:{source_id}",
            )
            # The (object,name,source)-scoped "current" row IS is_current=true for that
            # triple (supersession is same-source-only, so at most one row per triple ever
            # carries the flag — migration 0047's own invariant). Reading it this way is one
            # indexed lookup on assertions_is_current_idx (object_id,name) WHERE is_current,
            # filtered by source_id — O(1), never the anti-join's O(history-depth) scan the
            # old `NOT EXISTS (SELECT 1 FROM assertions s WHERE s.supersedes=a.id)` form paid
            # on every single write (thread 2a280e07: measured live, 42 (object,name,source)
            # triples over 1000 rows deep, 24.9% of assertions_hot, four unbounded-reassertion
            # sources — the write path never needed to re-derive "not superseded", the very
            # thing is_current already tracks for it).
            prior_row = await conn.fetchrow(
                "SELECT a.id, a.value, a.observed_at, a.confidence, a.evidence_class "
                "FROM assertions a "
                "WHERE a.object_id=$1 AND a.name=$2 AND a.source_id=$3 AND a.is_current "
                "LIMIT 1",
                object_id,
                name,
                source_id,
            )
            prior = prior_row["id"] if prior_row else None
            # WRITE-SIDE NO-OP GUARD (operator ruling on thread 2a280e07, mail 9240: "both —
            # kernel guard and fix the sources"): same source, same VALUE, CONFIDENCE, and
            # EVIDENCE_CLASS as its own current row → no NEW row, ever — that triple is what
            # actually repeats identically on every tick for the four measured sources (git
            # ingest, the mount-heartbeat self-assert, disk-census, half-heal-detect), all of
            # which hold value/confidence/evidence_class constant and only advance observed_at.
            # observed_at is DELIBERATELY excluded from the growth decision (that clock is
            # exactly what a reassertion cron always advances) but NOT thrown away: a genuinely
            # NEWER observation bumps the existing row's own observed_at in place (one indexed
            # UPDATE by primary key, same cost class as the is_current flip below) rather than
            # forking a new supersession link — so "confirmed still true at T2" still moves
            # last_touched/recency reads (compositions.py's open_thread_wall, ruling a4bd555c)
            # forward, with zero row growth. A genuine CONFIDENCE or EVIDENCE_CLASS change,
            # even at an unchanged value, is real information (test_lap_lint's coin-flip
            # specimen: the same "Berlin" reasserted at 0.99 must still break a 0.9/0.9 tie)
            # and always falls through to a real new row below, same as a changed value would.
            # `confidence` is stored `real` (Postgres float4) — an exact Python-float
            # equality after the round trip fails for ordinary decimals (0.9 comes back
            # 0.8999999761581421), which would have silently defeated even the OLD narrower
            # guard's own confidence check every time it ran. abs-tolerance comparison
            # matches float4's own ~7-significant-digit precision.
            if (
                prior_row is not None
                and prior_row["value"] == value
                and abs(float(prior_row["confidence"]) - float(confidence)) < 1e-6
                and prior_row["evidence_class"] == evidence_class
            ):
                if observed_at > prior_row["observed_at"]:
                    await conn.execute(
                        "UPDATE assertions SET observed_at=$2 WHERE id=$1", prior, observed_at)
                return cast(int, prior_row["id"])
            new_id = cast(
                int,
                await conn.fetchval(
                    "INSERT INTO assertions "
                    "(object_id,name,value,source_id,case_id,helper_run_id,evidence_uri,"
                    " evidence_sha256,observed_at,confidence,supersedes,evidence_class) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) RETURNING id",
                    object_id,
                    name,
                    value,
                    source_id,
                    case_id,
                    helper_run_id,
                    evidence_uri,
                    evidence_sha256,
                    observed_at,
                    confidence,
                    prior,
                    evidence_class,
                ),
            )
            if prior is not None:
                # is_current (migration 0047, thread 2a280e07): the flip costs one
                # indexed UPDATE by primary key, in the SAME transaction as the insert
                # above — never a new read, since `prior` is exactly the row current_
                # assertions' anti-join would have excluded anyway.
                await conn.execute("UPDATE assertions SET is_current=false WHERE id=$1", prior)
            # ONE WRITE PER FACT: the assertions row just inserted already records who spoke
            # (`source_id`), when (`created_at`), what it replaced (`supersedes`), and the
            # object and name, so an audit row saying the same thing is a second copy of the
            # same fact (it was 6.6M of the audit table's 7.0M rows). The audit row is kept
            # only when it adds something the assertions table cannot hold: an `actor` that
            # is not the source (a caller writing on someone else's behalf). audit_log stays
            # the record of non-assertion actions.
            if actor != source_id:
                await self._audit(
                    conn,
                    "assert_property",
                    actor,
                    case_id,
                    {"object_id": str(object_id), "name": name, "supersedes": prior},
                )
            await self._outbox(conn, "property_added", object_id, case_id, {"name": name})
            return new_id

    # --- 2b. supersede_assertion (the CROSS-source supersede) -------------

    async def supersede_assertion(
        self,
        object_id: uuid.UUID,
        name: str,
        superseded_id: int,
        value: Any,
        source_id: str,
        observed_at: datetime,
        confidence: float,
        because: str,
        *,
        case_id: uuid.UUID | None = None,
        evidence_class: str | None = None,
        actor: str | None = None,
    ) -> int:
        """The one legitimate way to retire ANOTHER source's assertion explicitly (thread
        52911d2a, found diagnosing b9aa7326): assert_property's own supersession is scoped
        to the SAME source only ("other sources' values coexist as the multi-source set") —
        by design, for legitimate multi-source corroboration, but it leaves a peer's
        CORRECTION of another agent's bad self-declaration structurally unable to retire it.
        Khnum's own correct_agent_house call on agent:ad1a1cb0-g40-xxiv proved this live: the
        right value landed, the wrong one stayed current, both simultaneously "current" per
        current_assertions' own definition (every row nothing else's supersedes points at).

        `because` is recorded in the audit trail, a cross-source retirement crosses
        accountability lines (someone else's self-declared word), so the justification is
        never optional the way assert_property's own routine same-source supersession
        doesn't need one.

        Raises ActionError when `superseded_id` isn't a `name` assertion on `object_id`, or
        is already superseded, the orchestrator-level `retire_assertion` is expected to
        have already checked this and returned a friendlier error dict; this is the
        last-resort invariant, matching merge_objects' own defense-in-depth."""
        actor = actor or source_id
        async with self._tx() as conn:
            target = await conn.fetchrow(
                "SELECT id FROM assertions WHERE id=$1 AND object_id=$2 AND name=$3",
                superseded_id, object_id, name,
            )
            if target is None:
                raise ActionError(
                    f"assertion {superseded_id} is not a {name!r} assertion on this object")
            already = await conn.fetchval(
                "SELECT 1 FROM assertions WHERE supersedes=$1", superseded_id)
            if already:
                raise ActionError(f"assertion {superseded_id} is already superseded")
            new_id = cast(
                int,
                await conn.fetchval(
                    "INSERT INTO assertions "
                    "(object_id,name,value,source_id,case_id,observed_at,confidence,"
                    " supersedes,evidence_class) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id",
                    object_id,
                    name,
                    value,
                    source_id,
                    case_id,
                    observed_at,
                    confidence,
                    superseded_id,
                    evidence_class,
                ),
            )
            # is_current (migration 0047, thread 2a280e07) — same discipline as
            # assert_property's own flip, see its comment
            await conn.execute(
                "UPDATE assertions SET is_current=false WHERE id=$1", superseded_id)
            await self._audit(
                conn,
                "supersede_assertion",
                actor,
                case_id,
                {"object_id": str(object_id), "name": name, "superseded_id": superseded_id,
                 "because": because},
            )
            await self._outbox(conn, "property_added", object_id, case_id, {"name": name})
            return new_id

    # --- 2b*. assert_singular_property (the CROSS-source collapse, opt-in) -

    async def assert_singular_property(
        self,
        object_id: uuid.UUID,
        name: str,
        value: Any,
        source_id: str,
        observed_at: datetime,
        confidence: float,
        *,
        because: str = (
            "a single-current-value property collapsed across sources, a workflow "
            "transition (e.g. a thread's resolve) supersedes every open witness, unlike "
            "assert_property's own same-source-only rule (ruling 1335332e, thread 6361)"
        ),
        case_id: uuid.UUID | None = None,
        evidence_uri: str | None = None,
        evidence_sha256: str | None = None,
        evidence_class: str | None = None,
        actor: str | None = None,
    ) -> int:
        """assert_property's own supersession is scoped to the SAME source only, correct
        for multi-source corroboration (deploy_guard's alarm_schema_drift opens the same
        alarm Thread from two boot services on purpose, source=f"boot:{service}" each,
        thread 35c425f9), but wrong for a property that is single-valued PER OBJECT
        regardless of who writes it: a Thread's own `status` in the interactive obligation
        lifecycle (one agent opens, a different one resolves, exactly one workflow state
        should ever be current, ruling 1335332e).

        `singular` is a property of the WRITE, not of the function (Thoth's scoping call,
        thread 6361 msg 6408): a caller reaches for THIS verb, instead of assert_property,
        only at the specific call sites where cross-source collapse is correct —
        resolve_thread's own status/resolved_in/resolved_because writes and
        record_decision's inline thread-close of the same shape, never open_thread's,
        which must keep coexisting so a second boot service's witness isn't destroyed.
        DEFAULT stays coexist (assert_property); this is an opt-in door, never a global
        behavior change, because a wrong default that DESTROYS a witness is categorically
        worse than a wrong default that merely leaves a leak unfixed at an un-migrated site.

        Collapses EVERY other current row for (object_id, name), not just one arbitrary
        witness, so resolving a thread with N open witnesses (N boot services corroborating
        one alarm, say) still leaves exactly one current `status` afterward, not N-1.
        Defers straight to assert_property when nothing else is current (the common case:
        nothing to collapse) or when this source itself was already the sole holder."""
        actor = actor or source_id
        async with self._tx() as conn:
            bound = Actions(self.pool, conn=conn)
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1))", f"{object_id}:{name}")
            current_rows = await conn.fetch(
                "SELECT id, source_id FROM assertions WHERE object_id=$1 AND name=$2 "
                "AND is_current",
                object_id, name,
            )
            others = [r for r in current_rows if r["source_id"] != source_id]
            if not others:
                return await bound.assert_property(
                    object_id, name, value, source_id, observed_at, confidence,
                    case_id=case_id, evidence_uri=evidence_uri,
                    evidence_sha256=evidence_sha256, evidence_class=evidence_class,
                    actor=actor,
                )
            own = next((r for r in current_rows if r["source_id"] == source_id), None)
            primary = own or others[0]
            new_id = await bound.supersede_assertion(
                object_id, name, primary["id"], value, source_id, observed_at, confidence,
                because, case_id=case_id, evidence_class=evidence_class, actor=actor,
            )
            remaining = [r["id"] for r in current_rows if r["id"] != primary["id"]]
            if remaining:
                await conn.execute(
                    "UPDATE assertions SET is_current=false WHERE id = ANY($1::bigint[])",
                    remaining,
                )
            return new_id

    # --- 2c. repair_stale_current_flags (the migration-0047 backfill) -----

    async def repair_stale_current_flags(
        self, *, limit: int, actor: str,
    ) -> list[int]:
        """Heal the maintained `is_current` MATERIALIZATION (migration 0047) where a real
        `supersedes` FK already excludes a row but the flip never landed (thread 09bde57e —
        a migration-time backfill-completeness gap, not an ongoing write-path bug: both
        writers of `supersedes` (assert_property above, supersede_assertion) flip it in the
        SAME transaction as their INSERT, so no live path can leave a fresh gap).

        Touches ONLY the flag, never an assertion's own content, the kernel itself
        (constitution #3) is untouched, this repairs its projection, same class of act as
        0047's own one-time backfill UPDATE. Batched (`limit`) and idempotent: a row already
        flipped drops out of the WHERE clause, so re-running to walk a large population in
        batches, or after a partial failure, is always safe. Returns the ids actually
        flipped, oldest-observed first, empty when nothing (in this batch) was stale."""
        async with self._tx() as conn:
            rows = await conn.fetch(
                "WITH batch AS ("
                " SELECT a.id FROM assertions a JOIN assertions s ON s.supersedes = a.id "
                " WHERE a.is_current ORDER BY a.observed_at ASC LIMIT $1) "
                "UPDATE assertions SET is_current=false WHERE id IN (SELECT id FROM batch) "
                "RETURNING id",
                limit,
            )
            repaired = sorted(cast(int, r["id"]) for r in rows)
            await self._audit(
                conn, "repair_stale_current_flags", actor, None,
                {"repaired_count": len(repaired), "repaired_ids": repaired},
            )
            return repaired

    # --- 3. create_link --------------------------------------------------

    async def create_link(
        self,
        from_id: uuid.UUID,
        to_id: uuid.UUID,
        type_: str,
        source_id: str,
        observed_at: datetime,
        confidence: float,
        *,
        properties: Json | None = None,
        case_id: uuid.UUID | None = None,
        helper_run_id: uuid.UUID | None = None,
        evidence_uri: str | None = None,
        evidence_sha256: str | None = None,
        evidence_class: str | None = None,
        actor: str | None = None,
    ) -> int:
        """Append a typed link. `evidence_class` records WHY the edge exists (the
        frontier's primary anchor signal; see parsers/evidence.py). (Phase 0: plain
        insert; edge consolidation/dedup and valid_until come with later phases.)"""
        actor = actor or source_id
        async with self._tx() as conn:
            # this transaction's own connection, never a fresh self.pool.acquire() — see
            # create_or_find_object's identical note (the pool-exhaustion deadlock inside
            # atomic()); the accretion path shares it the same way, see that method's note
            await check_link_type(conn, type_, actions=Actions(self.pool, conn=conn),
                                  actor=actor)
            new_id = cast(
                int,
                await conn.fetchval(
                    "INSERT INTO links "
                    "(from_id,to_id,type,properties,source_id,case_id,helper_run_id,"
                    " evidence_uri,evidence_sha256,first_seen,last_seen,confidence,evidence_class) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$10,$11,$12) RETURNING id",
                    from_id,
                    to_id,
                    type_,
                    properties or {},
                    source_id,
                    case_id,
                    helper_run_id,
                    evidence_uri,
                    evidence_sha256,
                    observed_at,
                    confidence,
                    evidence_class,
                ),
            )
            await self._audit(
                conn,
                "create_link",
                actor,
                case_id,
                {"from_id": str(from_id), "to_id": str(to_id), "type": type_},
            )
            await self._outbox(
                conn, "link_created", from_id, case_id, {"to_id": str(to_id), "type": type_}
            )
            return new_id

    # --- 3b. invalidate_link (compensating event; never DELETE) ----------

    async def invalidate_link(
        self,
        from_id: uuid.UUID,
        to_id: uuid.UUID,
        type_: str,
        actor: str,
        when: datetime,
        *,
        case_id: uuid.UUID | None = None,
        reason: str | None = None,
    ) -> int:
        """Deactivate every currently-active link on this (from, to, type) triple by stamping
        `valid_until`: the column the schema has reserved since Phase 0 for exactly this
        ('explicit deactivation, never delete') but that nothing had yet written to. A healed
        link is never gone: it stops counting as current (readers filter on `valid_until IS
        NULL OR valid_until > now()`), and its row stays exactly where it was created, in whose
        name, and why. Idempotent, a triple with nothing active returns 0.

        `reason` (thread badb4040, the generic retire_link door) rides in the SAME audit/
        outbox payload this call already writes on a real deactivation, no second write,
        no second table. Optional here at the kernel layer (most internal callers heal a
        link as routine bookkeeping, no narrative owed); `retire_link`'s own MCP door makes
        it mandatory, the same way `retire_assertion` already requires `because`."""
        async with self._tx() as conn:
            # this transaction's own connection — see create_or_find_object's identical note
            await check_link_type(conn, type_, actions=Actions(self.pool, conn=conn),
                                  actor=actor)
            tag = await conn.execute(
                "UPDATE links SET valid_until=$4 WHERE from_id=$1 AND to_id=$2 AND type=$3 "
                "AND valid_until IS NULL",
                from_id,
                to_id,
                type_,
                when,
            )
            n = int(tag.rsplit(" ", 1)[-1])
            if n:
                audit_payload: dict[str, Any] = {
                    "from_id": str(from_id), "to_id": str(to_id), "type": type_}
                outbox_payload: dict[str, Any] = {"to_id": str(to_id), "type": type_}
                if reason:
                    audit_payload["reason"] = reason
                    outbox_payload["reason"] = reason
                await self._audit(conn, "invalidate_link", actor, case_id, audit_payload)
                await self._outbox(
                    conn, "link_invalidated", from_id, case_id, outbox_payload,
                )
            return n

    # --- 4. merge_objects (event-sourced) --------------------------------

    async def merge_objects(
        self,
        winner_id: uuid.UUID,
        loser_id: uuid.UUID,
        justification: str,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> None:
        """Record a merge as an append-only event, update the identity
        projection, leave assertions in place (resolve-on-read), and union
        case memberships. Assertions are never rewritten, provenance survives."""
        if winner_id == loser_id:
            raise ActionError("cannot merge an object into itself")
        async with self._tx() as conn:
            rows = await conn.fetch(
                "SELECT id, status FROM objects WHERE id = ANY($1::uuid[])",
                [winner_id, loser_id],
            )
            by_id = {r["id"]: r["status"] for r in rows}
            if winner_id not in by_id or loser_id not in by_id:
                raise ActionError("both winner and loser must exist")
            if by_id[loser_id] == "merged":
                raise ActionError("loser is already merged")

            await conn.execute(
                "INSERT INTO object_events "
                "(event_type, object_id, related_id, payload, actor, case_id) "
                "VALUES ('merge',$1,$2,$3,$4,$5)",
                winner_id,
                loser_id,
                {"justification": justification},
                actor,
                case_id,
            )
            await conn.execute(
                "UPDATE objects SET status='merged', merged_into=$1 WHERE id=$2",
                winner_id,
                loser_id,
            )
            await conn.execute(
                "INSERT INTO links "
                "(from_id,to_id,type,properties,source_id,confidence,first_seen,last_seen) "
                "VALUES ($1,$2,'same_as',$3,$4,1.0,now(),now())",
                loser_id,
                winner_id,
                {"reason": "merge"},
                actor,
            )
            await conn.execute(
                "INSERT INTO case_objects "
                "(case_id, object_id, hop_distance, added_by_run, added_at) "
                "SELECT case_id, $1, hop_distance, added_by_run, added_at "
                "FROM case_objects WHERE object_id=$2 "
                "ON CONFLICT (case_id, object_id) DO NOTHING",
                winner_id,
                loser_id,
            )
            await self._audit(
                conn,
                "merge_objects",
                actor,
                case_id,
                {"winner": str(winner_id), "loser": str(loser_id), "justification": justification},
            )
            await self._outbox(
                conn, "object_merged", winner_id, case_id, {"loser": str(loser_id)}
            )

    async def unmerge_objects(
        self,
        loser_id: uuid.UUID,
        justification: str,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> None:
        """The compensating act for a wrong merge (constitution §3: heal with events,
        never delete). Restores the merged object to active and clears the projection;
        the original merge event and its same_as link stay in the record as witnesses
        of the era. First used for the repo:osiris↔repo:thoth direction defect (task
        #29): the ruling said one project, one room, the execution buried the true
        name under the day-old fracture label, and 2410 links landed on the corpse."""
        async with self._tx() as conn:
            row = await conn.fetchrow(
                "SELECT status, merged_into FROM objects WHERE id=$1", loser_id)
            if row is None:
                raise ActionError("object does not exist")
            if row["status"] != "merged":
                raise ActionError("object is not merged, nothing to unmerge")
            await conn.execute(
                "INSERT INTO object_events "
                "(event_type, object_id, related_id, payload, actor, case_id) "
                "VALUES ('unmerge',$1,$2,$3,$4,$5)",
                loser_id,
                row["merged_into"],
                {"justification": justification},
                actor,
                case_id,
            )
            await conn.execute(
                "UPDATE objects SET status='active', merged_into=NULL WHERE id=$1",
                loser_id,
            )
            await self._audit(
                conn,
                "unmerge_objects",
                actor,
                case_id,
                {"restored": str(loser_id), "was_merged_into": str(row["merged_into"]),
                 "justification": justification},
            )
            await self._outbox(
                conn, "object_unmerged", loser_id, case_id,
                {"was_merged_into": str(row["merged_into"])},
            )

    # --- 5. split_object (Phase 0 skeleton: records lineage) -------------

    async def split_object(
        self,
        object_id: uuid.UUID,
        partition_spec: Json,
        justification: str,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> list[uuid.UUID]:
        """Carve new objects out of ``object_id`` per ``partition_spec['parts']``
        (each ``{type, canonical}``) and record the split lineage as events.
        Full assertion re-partitioning is deferred to the ER phase; this keeps
        the primitive present, audited, and reversible via the event log."""
        parts = partition_spec.get("parts", [])
        new_ids: list[uuid.UUID] = []
        async with self._tx() as conn:
            for part in parts:
                new_id = cast(
                    uuid.UUID,
                    await conn.fetchval(
                        "INSERT INTO objects (type, canonical) VALUES ($1,$2) "
                        "ON CONFLICT (type, canonical) DO UPDATE SET canonical=EXCLUDED.canonical "
                        "RETURNING id",
                        part["type"],
                        part["canonical"],
                    ),
                )
                new_ids.append(new_id)
                await conn.execute(
                    "INSERT INTO object_events "
                    "(event_type, object_id, related_id, payload, actor, case_id) "
                    "VALUES ('split',$1,$2,$3,$4,$5)",
                    object_id,
                    new_id,
                    {"part": part},
                    actor,
                    case_id,
                )
                if case_id is not None:
                    await conn.execute(
                        "INSERT INTO case_objects (case_id, object_id) VALUES ($1,$2) "
                        "ON CONFLICT (case_id, object_id) DO NOTHING",
                        case_id,
                        new_id,
                    )
                await self._outbox(conn, "object_created", new_id, case_id, {"type": part["type"]})
            await self._audit(
                conn,
                "split_object",
                actor,
                case_id,
                {
                    "object_id": str(object_id),
                    "justification": justification,
                    "new": [str(i) for i in new_ids],
                },
            )
            return new_ids

    # --- status transitions (event-sourced; for pattern hygiene) ---------

    async def set_status(
        self,
        object_id: uuid.UUID,
        status: str,
        justification: str,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> None:
        """Transition an object's lifecycle status, recorded as an append-only
        object_event so snapshots replay correctly. Used by pattern hygiene to
        archive stale patterns (DESIGN §11)."""
        async with self._tx() as conn:
            event = "archive" if status == "archived" else "status_change"
            await conn.execute(
                "INSERT INTO object_events (event_type, object_id, payload, actor, case_id) "
                "VALUES ($1,$2,$3,$4,$5)",
                event,
                object_id,
                {"status": status, "justification": justification},
                actor,
                case_id,
            )
            await conn.execute("UPDATE objects SET status=$1 WHERE id=$2", status, object_id)
            await self._audit(
                conn, "set_status", actor, case_id,
                {"object_id": str(object_id), "status": status},
            )

    async def record_object_event(
        self,
        object_id: uuid.UUID,
        event_type: str,
        payload: Json,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> int:
        """Append one object_event (the object's own append-only history) and its audit row.
        For an act that changes an object through other verbs and wants one line saying so
        (a restore from a past moment): it never changes the object itself."""
        async with self._tx() as conn:
            event_id = cast(int, await conn.fetchval(
                "INSERT INTO object_events (event_type, object_id, payload, actor, case_id) "
                "VALUES ($1,$2,$3,$4,$5) RETURNING id",
                event_type, object_id, payload, actor, case_id))
            await self._audit(
                conn, event_type, actor, case_id,
                {"object_id": str(object_id), "event_id": event_id})
            return event_id

    # --- canonical migration (a rename moves the string, never the uuid) --

    async def change_canonical(
        self,
        object_id: uuid.UUID,
        new_canonical: str,
        because: str,
        actor: str,
        *,
        alias_old: bool = True,
    ) -> dict[str, Any]:
        """Migrate an object's `canonical` by a COMPENSATING EVENT ('canonical_changed'
        in object_events, payload {from, to, because}), the uuid, every edge and every
        assertion stay put (they key on the uuid); only the unique (type, canonical)
        string moves. With `alias_old=True` (the default) the RETIRED string is appended
        to `object_aliases` in the same transaction so anything still spelling it
        resolves to this object forever (append-only; nothing is deleted). No-op when
        the canonical already equals `new_canonical`. Refuses (ActionError) when another
        object of the same type already holds `new_canonical`: the caller (the rename
        door) decides what to do about a merged holder BEFORE calling this; this kernel
        verb never picks a side."""
        async with self._tx() as conn:
            row = await conn.fetchrow(
                "SELECT type, canonical FROM objects WHERE id=$1 FOR UPDATE", object_id)
            if row is None:
                raise ActionError(f"no such object: {object_id}")
            old = str(row["canonical"])
            if old == new_canonical:
                return {"changed": False, "canonical": old}
            holder = await conn.fetchrow(
                "SELECT id, status FROM objects WHERE type=$1 AND canonical=$2",
                row["type"], new_canonical)
            if holder is not None and holder["id"] != object_id:
                raise ActionError(
                    f"{new_canonical!r} is already held by {holder['id']} "
                    f"(status={holder['status']})")
            taken = await conn.fetchval(
                "SELECT object_id FROM object_aliases WHERE type=$1 AND alias=$2",
                row["type"], new_canonical)
            if taken is not None and taken != object_id:
                raise ActionError(
                    f"{new_canonical!r} is an alias of a different object ({taken})")
            await conn.execute(
                "UPDATE objects SET canonical=$1 WHERE id=$2", new_canonical, object_id)
            await conn.execute(
                "INSERT INTO object_events (event_type, object_id, payload, actor) "
                "VALUES ('canonical_changed',$1,$2,$3)",
                object_id, {"from": old, "to": new_canonical, "because": because}, actor)
            if alias_old:
                await conn.execute(
                    "INSERT INTO object_aliases (type, alias, object_id, because, actor) "
                    "VALUES ($1,$2,$3,$4,$5) ON CONFLICT (type, alias) DO NOTHING",
                    row["type"], old, object_id, because, actor)
            # the new canonical may itself have been an alias of THIS object (a rename
            # back): it is the live canonical again, so it stops being an alias
            # (append-only means we never DELETE — the row is simply superseded by the
            # objects row; resolution checks objects first, so it is inert)
            await self._audit(
                conn, "change_canonical", actor, None,
                {"object_id": str(object_id), "from": old, "to": new_canonical})
            await self._outbox(conn, "canonical_changed", object_id, None, {"from": old})
            return {"changed": True, "from": old, "canonical": new_canonical}

    async def resolve_alias(self, type_: str, canonical: str) -> uuid.UUID | None:
        """The object a RETIRED canonical (an alias) names, or None. Live canonicals
        are objects.canonical's job; this reads object_aliases only."""
        return cast(uuid.UUID | None, await self.pool.fetchval(
            "SELECT object_id FROM object_aliases WHERE type=$1 AND alias=$2",
            type_, canonical))

    # --- 6. tag_object ---------------------------------------------------

    async def tag_object(
        self,
        object_id: uuid.UUID,
        tag: str,
        scope: str,
        actor: str,
        case_id: uuid.UUID | None = None,
    ) -> int:
        """Tags are additive (no within-source supersede): stored as 'tag'
        assertions so they inherit provenance and audit for free."""
        async with self._tx() as conn:
            new_id = cast(
                int,
                await conn.fetchval(
                    "INSERT INTO assertions "
                    "(object_id,name,value,source_id,case_id,observed_at,confidence) "
                    "VALUES ($1,'tag',$2,$3,$4,now(),1.0) RETURNING id",
                    object_id,
                    {"tag": tag, "scope": scope},
                    actor,
                    case_id,
                ),
            )
            await self._audit(
                conn,
                "tag_object",
                actor,
                case_id,
                {"object_id": str(object_id), "tag": tag, "scope": scope},
            )
            await self._outbox(
                conn, "property_added", object_id, case_id, {"name": "tag", "tag": tag}
            )
            return new_id

    async def execute(self, query: str, *args: Any) -> str:
        """Raw SQL joining this Actions' OWN transaction when bound (inside an
        `atomic()` block), a fresh pool connection otherwise, for a caller that needs
        one extra write alongside assert_property/create_link in the SAME atomic
        sequence (a bespoke table `assert_property` has no verb for, e.g. `fleet_
        messages`/`agent_mounts`) without reaching into the private `_conn` directly.
        No audit/outbox row, this is a passthrough, not a domain write; the CALLER's
        own assert_property calls in the same block carry the audit trail."""
        async with self._tx() as conn:
            return cast(str, await conn.execute(query, *args))

    # --- read helpers (no mutation; used by callers and tests) -----------

    async def resolve_object_id(self, object_id: uuid.UUID) -> uuid.UUID:
        """Follow the merged_into chain to the current canonical (winner) id."""
        async with self._read() as conn:
            current = object_id
            for _ in range(100):
                nxt = await conn.fetchval("SELECT merged_into FROM objects WHERE id=$1", current)
                if nxt is None:
                    return current
                current = cast(uuid.UUID, nxt)
            raise ActionError("merge chain too deep (cycle?)")

    async def current_values(self, object_id: uuid.UUID, name: str) -> list[Json]:
        """Current value(s) of a property, the multi-source set, one per source."""
        async with self._read() as conn:
            rows = await conn.fetch(
                "SELECT value, source_id, confidence, observed_at FROM current_assertions "
                "WHERE object_id=$1 AND name=$2 ORDER BY source_id",
                object_id,
                name,
            )
            return [dict(r) for r in rows]

    async def would_be_noop_assert(
        self, object_id: uuid.UUID, name: str, source_id: str, value: Any,
    ) -> bool:
        """True when THIS source's own current value for (object_id, name) already
        equals `value`: a read-before-write guard a periodic source calls BEFORE
        assert_property, not a replacement for it (ruling 0623995e, thread 2a280e07:
        assert_property's own byte-dup skip compares `observed_at` too, so it never
        fires for a source that stamps a fresh clock on every tick, a same-value
        reassertion at a NEW timestamp is deliberately treated as real information
        THERE, "confirmed still true at T2". This helper is for the different, coarser
        question a periodic source asks: "do I have anything NEW to say at all", so it
        can skip the call, and the fresh-clock write, entirely).

        Scoped to THIS source specifically (`source_id`), never the cross-source
        `current_assertions` winner, a different, higher-confidence source's value
        disagreeing with this source's own prior assertion is not this source's own
        no-op to detect (using the cross-source winner here would make a source that
        can never win its own comparison re-assert forever, chasing a value it can
        never make current, the exact shape found live in disk-census's own
        already-known-repo path, decision 0623995e)."""
        # is_current-backed (migration 0047), the SAME O(1) lookup assert_property's own
        # kernel guard uses — never the anti-join this whole ruling exists to stop paying
        # on every write; a pre-write check that re-derived "not superseded" via the old
        # NOT EXISTS scan would defeat its own purpose on a deep-history triple.
        async with self._read() as conn:
            row = await conn.fetchrow(
                "SELECT a.value FROM assertions a "
                "WHERE a.object_id=$1 AND a.name=$2 AND a.source_id=$3 AND a.is_current "
                "LIMIT 1",
                object_id, name, source_id,
            )
        return row is not None and row["value"] == value
