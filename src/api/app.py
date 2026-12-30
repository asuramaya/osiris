"""Object Set Service: REST read/query surface over the typed graph (DESIGN §2.4).

Powers the Cytoscape/MapLibre UI: object search, an object's current (multi-source)
properties, an N-hop subgraph for the canvas, the helpers available on an object
(from the manifest registry, not hardcoded, DESIGN §8 UI), the handoff + merge
review trays, and time-travel snapshots ("what did we know on Tuesday", §12) which
the event-sourced design makes a bounded query.

Mutations stay in the Actions layer; this surface is read-only plus a couple of
analyst decisions (resolve a merge candidate, resolve a handoff) that themselves
go through actions/services.
"""

from __future__ import annotations

import asyncio
import hashlib
import json as _json
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.middleware.gzip import GZipMiddleware

from src.actions.core import Actions
from src.api import first_use
from src.api.deps import get_pool
from src.api.merge_words import plain_reason
from src.api.session_words import SESSION_GONE
from src.config.settings import get_settings
from src.connectors.leases import LeaseStore
from src.connectors.osint4all import suggest_manifests
from src.connectors.registry import CONNECTORS
from src.connectors.searxng import search_manifests, searxng_search
from src.db.pool import create_pool
from src.db.redis import create_redis
from src.dissemination.brief import build_case_brief
from src.missing import MissingPackage
from src.ontology.catalog import seed_catalog
from src.ontology.classify import classify
from src.ontology.intake import intake
from src.ontology.labels import disambiguate_labels, fetch_label_props, resolve_label
from src.ontology.resolution import (
    find_person_merge_candidates,
    resolve_candidate,
    review_tray,
)
from src.ontology.schema import catalog as ontology_catalog
from src.orchestrator import messages
from src.orchestrator.cobrowse import cobrowse_open
from src.orchestrator.compositions import (
    _project_filter_arrays,
    list_compositions,
    list_objects_scoped,
    object_items,
    run_composition,
    run_spec,
    save_composition,
    save_watch,
)
from src.orchestrator.console import get_console, set_console
from src.orchestrator.dossier import entity_dossier
from src.orchestrator.federation import federated_query, promote, to_preview
from src.orchestrator.graph_stream import SnapshotCache, snapshot_file_path
from src.orchestrator.handoff import abandon, open_handoff, post_back
from src.orchestrator.handoff import tray as handoff_tray
from src.orchestrator.kinds import run_outcome
from src.orchestrator.manifests import load_manifests, project_triggers
from src.orchestrator.monitor import (
    heartbeat_age_secs,
)
from src.orchestrator.runner import load_input_object
from src.orchestrator.watermark import graph_watermark
from src.work_queue import NO_WORKER, optional_queue_pool, queue_wanted

_HELPERS_DIR = Path(__file__).resolve().parent.parent.parent / "helpers"
_UI_DIR = Path(__file__).resolve().parent.parent / "ui" / "static"
# how old Claude Code's list of what runs may be for a page's side parts, in seconds: Home, which
# every open console keeps asking for, reads it anew every four seconds and a little
LIST_LATELY = 6.0


class StoryNamesBody(BaseModel):
    names: list[str] = []


class TalkSearchBody(BaseModel):
    """One piece of a search through conversations: the words, the run they belong to, and where
    the last piece stopped."""

    model_config = ConfigDict(extra="forbid")
    q: str = Field(max_length=200)
    run: str = Field(max_length=64)
    next: dict[str, Any] | None = None


class _RevalidatingStaticFiles(StaticFiles):
    """A plain reload could still serve a STALE osiris.css/console.js/space.js after a /ui
    deploy: an adversarial review measured the canvas controls still bottom-anchored on a
    freshly-deployed build (the exact rect a stale cached stylesheet renders), reproduced
    live while verifying an earlier change, fixed only by a hard reload.
    Starlette's own StaticFiles sends ETag/Last-Modified but no Cache-Control, so a browser's
    HEURISTIC cache can reuse a plain-reload response without even a conditional request.
    `no-cache` forces revalidation on every load (a 304 on an unchanged file, a real refetch
    on a changed one) without disabling caching outright: the actual fix for a codebase
    whose static assets change every few minutes during active development."""

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # type: ignore[arg-type]
        # an address that carries its build (?v=..., put there by the page itself) names exactly
        # one version of the file: kept by the browser for good. Any other address revalidates.
        scope = args[2] if len(args) > 2 else kwargs.get("scope") or {}
        query: bytes = scope.get("query_string", b"") if isinstance(scope, dict) else b""
        versioned = re.search(rb"(^|&)v=[0-9a-z]+", query) is not None
        response.headers["Cache-Control"] = (
            f"public, max-age={365 * 24 * 3600}, immutable" if versioned else "no-cache")
        return response


_log = logging.getLogger("osiris.api")


async def compute_stats(pool: asyncpg.Pool, redis: Any, case_id: uuid.UUID) -> dict[str, Any]:
    by_type = {
        r["type"]: r["n"]
        for r in await pool.fetch(
            "SELECT o.type, count(*) AS n FROM objects o "
            "JOIN case_objects co ON co.object_id = o.id "
            "WHERE co.case_id = $1 GROUP BY o.type ORDER BY n DESC",
            case_id,
        )
    }
    pending = await pool.fetchval(
        "SELECT count(*) FROM handoffs h JOIN helper_runs r ON r.id = h.helper_run_id "
        "WHERE h.case_id = $1 AND h.resolved_at IS NULL AND r.status = 'awaiting_human'",
        case_id,
    )
    rate_left = await redis.get(f"budget:{case_id}:rate")
    return {
        "by_type": by_type,
        "total": sum(by_type.values()),
        "pending_handoffs": pending,
        "rate_credits_remaining": int(rate_left) if rate_left is not None else None,
    }


# The lists beside a long conversation (what happened since you looked, the mail, the
# conversations, the folded notes) are asked for every 8 seconds by an open page. They were kept
# for 5, so the answer was gone at each asking and was worked out anew every time (0.12 s and 0.3 s
# of the processor). Kept for 9, the asking after the one that worked it out is a lookup: half the
# readings, an answer at most 9 s old, and a change the person makes (a button) still clears it.
POLL_KEPT = 9.0

# The mail and the conversations change only when something is written, so they are kept for a
# minute under a key that names what the lists show: the newest message and conversation (the
# primary keys, exact and at once) and the number of writes to the five tables behind them (a
# message read, a person joined; the database counts these itself and shows them within about a
# second). Nothing new: the key is the same and the asking is a lookup. Something new: the key
# differs and the answer is worked out at that very asking. One small read, about a millisecond.
LIST_KEPT = 60.0
_STAMP = (
    "SELECT (SELECT max(id) FROM fleet_messages), (SELECT max(id) FROM conversations), "
    "(SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_user_tables "
    " WHERE relname IN ('fleet_messages', 'message_recipients', 'message_addressees', "
    "'conversations', 'conversation_people'))")


async def change_stamp(pool: asyncpg.Pool) -> tuple[Any, ...]:
    """What the mail and conversation lists depend on, in one small read."""
    return tuple(await pool.fetchrow(_STAMP) or ())


def create_app(pool: asyncpg.Pool | None = None) -> FastAPI:
    async def _prime(app: FastAPI) -> None:
        import httpx

        try:
            await asyncio.sleep(0.1)    # the server is answering first
            transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 1))
            async with httpx.AsyncClient(
                    transport=transport, base_url="http://127.0.0.1:8011", timeout=90,
                    headers={"origin": "http://127.0.0.1:8011"}) as c:
                for path in ("/global", "/home?happened=no", "/agents/status", "/agents/roles",
                             "/console/list", "/map/global"):
                    started = time.monotonic()
                    await c.get(path)
                    _log.info("primed %s in %.2f s", path, time.monotonic() - started)
                # the pages one goes to first: the projects somebody works in, one after another
                rows = (await c.get("/home?happened=no")).json().get("sessions") or []
                for name in list(dict.fromkeys(r["project"] for r in rows if r.get("project")))[:8]:
                    started = time.monotonic()
                    await c.get("/conversations", params={
                        "level": "project", "project": name, "limit": 100})
                    got = await c.get(f"/projects/{quote(name, safe='')}/conversation")
                    if got.status_code == 200:
                        await c.get(f"/conversations/{got.json()['id']}", params={"limit": 40})
                    _log.info("primed %s in %.2f s", name, time.monotonic() - started)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - priming is a courtesy, never a reason not to serve
            _log.exception("priming the first reads failed")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings = get_settings()
        own = pool is None
        app.state.pool = pool or await create_pool(
            settings.database_url, max_size=settings.osiris_api_pool_size,
            application_name="osiris-console")
        # the Type catalog: schema.py's declared types as graph objects.
        # ensure_type's keep-prior-on-omission contract makes this safe to run on
        # every boot, idempotent, never blanking an already-richer Type.
        # On a boot after the first the catalog is there and seeding it again adds nothing, but it
        # took 7 of the 10 seconds before the console listened (measured: 7.1 s on a busy
        # computer, the rest of the lifespan about 2 s). So it runs beside, after the console
        # listens; on a first boot (no type yet) it still comes first.
        catalog_seeding: asyncio.Task[None] | None = None
        if await app.state.pool.fetchval("SELECT 1 FROM objects WHERE type = 'Type' LIMIT 1"):
            catalog_seeding = asyncio.create_task(_seed_catalog_beside(app.state.pool))
        else:
            await seed_catalog(Actions(app.state.pool))
        # an act of settling and condensing that was going on when the console last stopped is
        # taken up again from its file (its work was a task of the old process)
        from src.orchestrator import condense_act

        app.state.acts_resumed = asyncio.create_task(condense_act.resume_all(app.state.pool))
        # manifests = file helpers + search-engine dorking + osint4all suggest sources
        searches = search_manifests()
        app.state.manifests = {**load_manifests(_HELPERS_DIR), **searches, **suggest_manifests()}
        app.state.connectors = {**CONNECTORS, **{hid: searxng_search for hid in searches}}
        app.state.redis = (create_redis(settings.redis_url)
                           if queue_wanted(settings.redis_url) else None)
        # the Arq queue: the API ENQUEUES heavy jobs (e.g. case expansion) onto the
        # worker via this pool instead of running them inline, keeping the worker cut
        # cleanly from the request-serving surface.
        app.state.arq = await optional_queue_pool(settings.redis_url)
        # triggers are a projection of manifests: (re)project on startup so a
        # fresh deployment actually fires helpers (else Expand finds no triggers).
        # THE APP MUST ALWAYS BIND: a live incident found a concurrent pg_dump holding a
        # lock project_triggers' own TRUNCATE needed, hanging startup.
        # project_triggers no longer takes that lock and sets its own bounded
        # `lock_timeout`, so this can only still raise LockNotAvailableError against some
        # OTHER exclusive-lock holder nobody anticipated. Caught here rather than
        # left to hang the lifespan forever: log once, leave the previous projection in
        # place, and let the console come up regardless (a stale trigger set is a much
        # smaller failure than a console that never binds).
        try:
            await project_triggers(app.state.pool, app.state.manifests)
        except asyncpg.exceptions.LockNotAvailableError:
            _log.warning(
                "project_triggers timed out waiting for a lock on `triggers` (likely a "
                "concurrent pg_dump or similar); leaving the previous projection in "
                "place, the console still binds")
        if own:     # a rebuild of the Map must not hold up the pages: it has its own process
            from src.orchestrator.graph_build import build_apart

            _snapshot_cache(app, build=build_apart)
        graph_refresher = asyncio.create_task(
            _snapshot_cache(app).run_refresher(app.state.pool, app.state.shutting_down))
        # a small install has no worker to prune the two tables it prunes: this does, the same way
        from src.orchestrator import small_retention

        retention = small_retention.start(app.state.pool, settings.redis_url) if own else None
        # THE SIGNAL, NOT THE LIFESPAN, ENDS THE STREAMS: uvicorn waits for open requests BEFORE
        # it runs the lifespan shutdown below, so a flag set only there came too late to end the
        # SSE loops it was written for (src/shutdown_signal.py). Set it when SIGTERM arrives.
        from src.shutdown_signal import chain_shutdown_signal

        restore_signals = chain_shutdown_signal(app.state.shutting_down.set)
        # The first page after a start asks for the bar, Home, the sessions' status and the roles:
        # each cost seconds cold (python imports, a cold database cache, nine other reads at once).
        # They are asked once here, in turn, by the console itself, so the first browser finds them
        # kept.
        prime = asyncio.create_task(_prime(app)) if own else None
        from src.orchestrator.loop_lag import LoopLag

        stalls = LoopLag(say=True)      # one line in the log for each time nobody was answered
        if own:
            stalls.start()
        try:
            yield
        finally:
            stalls.stop()
            if catalog_seeding is not None:
                catalog_seeding.cancel()
                with suppress(asyncio.CancelledError):
                    await catalog_seeding
            if prime is not None:
                prime.cancel()
                with suppress(asyncio.CancelledError):
                    await prime
            restore_signals()
            app.state.shutting_down.set()
            graph_refresher.cancel()
            with suppress(asyncio.CancelledError):
                await graph_refresher
            await small_retention.stop(retention)
            await app.state.warm.close()
            if app.state.arq is not None:
                await app.state.arq.aclose()
            if app.state.redis is not None:
                await app.state.redis.aclose()
            if own:
                await app.state.pool.close()

    async def _seed_catalog_beside(pool: asyncpg.Pool) -> None:
        """The catalog of types, seeded again after the console listens. It is idempotent: a
        failure is one line in the log and the types already there stay."""
        try:
            await seed_catalog(Actions(pool))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the console must not stop for it
            _log.warning("the catalog of types could not be seeded again at start", exc_info=True)

    first_use.load()
    app = FastAPI(title="Osiris Object Set Service", lifespan=lifespan)

    @app.exception_handler(MissingPackage)
    async def _missing_package(_request: Request, exc: MissingPackage) -> JSONResponse:
        """A small install lacks this package: its one sentence, not a bare 500."""
        return JSONResponse({"detail": str(exc)}, status_code=501)
    # THE CONSOLE GRACEFUL SHUTDOWN: an SSE generator's `while not await
    # request.is_disconnected()` loop never notices the SERVER shutting down, only a
    # client-initiated disconnect, which a browser holding a stream open across a restart
    # never sends. Every SSE route below also checks this event, set the instant uvicorn's
    # shutdown sequence reaches the lifespan above (right after `yield` returns, before the
    # pool/redis/arq teardown that follows), so a stalled stream now exits on its own
    # within one `keep-alive` tick instead of holding the process open until systemd's
    # TimeoutStopSec SIGKILLs it. Set HERE, not inside the lifespan closure: a test
    # fixture building `create_app()` without ever driving its lifespan (tests/
    # test_graph_stream.py's/test_api.py's own `client` fixture, neither of which calls
    # `app.router.lifespan_context`) must still find a real Event on `app.state` the
    # instant `create_app()` returns, never an AttributeError the first time an SSE
    # route's loop condition is evaluated.
    app.state.shutting_down = asyncio.Event()
    from src.api.warm_cache import ClearOnWrite, WarmCache

    app.state.warm = WarmCache()
    from src.orchestrator.story_moment import MomentShelf

    app.state.moments = MomentShelf()
    app.add_middleware(ClearOnWrite)

    async def _listed(ttl: float = 2.0) -> list[dict[str, Any]]:
        """Claude Code's own list of what runs. Asking starts a program (0.13 s of processor time,
        seconds on a busy computer), so readers within two seconds share one asking."""
        from src.orchestrator.harness_process import roster_strict

        return await app.state.warm.cached(  # type: ignore[no-any-return]
            "claude-agents", roster_strict, ttl=ttl)

    app.state.listed = _listed

    async def _listed_lately() -> list[dict[str, Any]]:
        """The same list for a page's side parts: while a console is open Home asks for it every
        few seconds, so they read Home's and start no program of their own."""
        return await _listed(LIST_LATELY)

    def _home_core(pool: asyncpg.Pool) -> Callable[[], Awaitable[dict[str, Any]]]:
        """What the agent list is drawn from, read afresh each second while somebody looks: a state
        that changes (waiting for its own command, done) shows within two."""
        from src.orchestrator.home import read_home_core

        async def listed() -> list[dict[str, Any]]:
            return await _listed(1.0)

        async def read() -> dict[str, Any]:
            return await read_home_core(pool, list_sessions=listed)

        return read

    async def _warm_home(
        pool: asyncpg.Pool, since: datetime | None = None, *, with_happened: bool = True,
    ) -> dict[str, Any]:
        """Home's answer, from the one reading everybody shares: the part that is the same for every
        reader is kept ready (see warm_cache.py), `happened` is the reader's own. The /home route
        and the "needs you" list both read Home through this, so a cold start does the work once,
        not once for each of them."""
        from src.orchestrator.home import happened, join_home, look_since

        warm = app.state.warm
        if not with_happened:   # counting it takes a hundred times as long as all the rest
            return dict(await warm.get("home-core", _home_core(pool), fresh=1.0))
        start = look_since(since, datetime.now(UTC))
        if since is None:   # no reader's own time: one minute for everyone, so they share a reading
            start = start.replace(second=0, microsecond=0)
        key = ("happened", start.isoformat())
        # the two readings do not wait on one another (cold, each takes most of a second)
        core, done = await asyncio.gather(
            warm.get("home-core", _home_core(pool), fresh=1.0),
            warm.cached(key, lambda: happened(pool, start), 5.0))
        return join_home(core, start, done)

    async def _kept_home(pool: asyncpg.Pool) -> dict[str, Any]:
        return await _warm_home(pool, with_happened=False)

    app.state.read_home = _kept_home

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/worker")
    async def worker_health(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """The dead-man's-switch: is the worker (the tripwire) alive? Reports the age of its
        last heartbeat vs. the staleness threshold. 'never' = it has not beaten yet."""
        age = await heartbeat_age_secs(p)
        threshold = get_settings().osiris_worker_heartbeat_stale_secs
        if age is None:
            return {"status": "never", "age_secs": None, "threshold_secs": threshold}
        return {"status": "ok" if age <= threshold else "stale",
                "age_secs": round(age, 1), "threshold_secs": threshold}

    @app.get("/schema")
    async def get_schema(request: Request) -> Response:
        """The semantic layer: the declared Object-Type + Link-Type catalog. Every
        surface reads its types/colours/shapes from here (one source of truth).
        It has its own fingerprint: a page that already holds it is answered 304 with no body
        (14 KB on every open of the console over a slow link)."""
        body = _json.dumps(ontology_catalog(), separators=(",", ":"), default=str).encode()
        tag = '"' + hashlib.sha256(body).hexdigest()[:20] + '"'
        headers = {"ETag": tag, "Cache-Control": "no-cache"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)

    @app.post("/cases")
    async def create_case(body: NewCaseBody, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        cid = await p.fetchval(
            "INSERT INTO cases (name, owner, budgets, room_id) VALUES ($1,$2,$3,$4) RETURNING id",
            body.name,
            get_settings().osiris_actor,
            body.budgets or {},
            body.room_id,
        )
        return {"id": str(cid), "name": body.name}

    @app.post("/cases/{case_id}/intake")
    async def case_intake(
        case_id: uuid.UUID, body: IntakeBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Paste anything: classify it, create the typed object in the case."""
        type_ = body.type or classify(body.raw)
        object_id = await intake(Actions(p), type_, body.raw, get_settings().osiris_actor, case_id)
        return {"object_id": str(object_id), "type": type_, "canonical": body.raw.strip()}

    @app.post("/cases/{case_id}/expand")
    async def case_expand(case_id: uuid.UUID, request: Request) -> dict[str, Any]:
        """ENQUEUE the case expansion onto the worker and return immediately. The
        heavy crawl never runs in the API's event loop, so a runaway expansion can't
        block or crash the console. The SSE stream surfaces progress, reading the same
        Postgres the worker writes to."""
        if request.app.state.arq is None:
            raise HTTPException(503, NO_WORKER)
        job = await request.app.state.arq.enqueue_job("expand_case_job", str(case_id))
        return {"started": True, "job_id": job.job_id if job else None}

    @app.patch("/cases/{case_id}")
    async def patch_case(
        case_id: uuid.UUID, body: CasePatch, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, bool]:
        if body.name is not None:
            await p.execute("UPDATE cases SET name=$2 WHERE id=$1", case_id, body.name)
        if body.budgets is not None:
            await p.execute("UPDATE cases SET budgets=$2 WHERE id=$1", case_id, body.budgets)
        return {"updated": True}

    @app.post("/cases/{case_id}/archive")
    async def archive_case(
        case_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, bool]:
        await p.execute("UPDATE cases SET archived_at=now() WHERE id=$1", case_id)
        return {"archived": True}

    @app.get("/cases/{case_id}")
    async def get_case(case_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        row = await p.fetchrow(
            "SELECT id, name, owner, budgets FROM cases WHERE id=$1", case_id
        )
        if row is None:
            raise HTTPException(404, "case not found")
        return dict(row)

    @app.get("/cases")
    async def list_cases(p: asyncpg.Pool = Depends(get_pool)) -> list[dict[str, Any]]:
        """Analyses (never room-scoped; see the room-retirement note below)."""
        rows = await p.fetch(
            "SELECT c.id, c.name, c.owner, count(DISTINCT co.object_id) AS object_count "
            "FROM cases c LEFT JOIN case_objects co ON co.case_id = c.id "
            "WHERE c.archived_at IS NULL "
            "GROUP BY c.id ORDER BY c.created_at DESC"
        )
        return [dict(r) for r in rows]

    # ROOM'S REST SURFACE IS DELETED, NOT RENAMED: GET/POST /rooms, the `?room=` READ
    # filter on /cases and /compositions, and every last piece of JS plumbing that built
    # one are all gone now, not just the earlier mint/list routes. UNTOUCHED: the
    # underlying orchestrator.compositions.create_room/list_rooms functions, the `rooms`
    # table itself (a reversible retirement, not a delete: it stays as read-only history),
    # room_id columns, and save_composition's own room_id fallback-assignment machinery
    # on the WRITE side remain, a separate, deeper piece this cleanup's own read-scope
    # rewrite never touched.

    @app.get("/search")
    async def knowledge_search(
        q: str, limit: int = Query(12, le=50), quick: bool = False,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """ONE ENGINE: the console search bar rides the SAME fn_search as the MCP tool,
        grade times recency ranking, testimony per hit, and the search lands in
        search_log so console searches feed the retrieval telemetry instead of being
        invisible to it. /objects?q= below remains the object BROWSER's typed filter (a
        different job: enumerate by type, not rank knowledge). `quick` is the first answer while
        somebody types (search_quick.py); the page asks this one when the typing rests."""
        from src.orchestrator.semantics import warm_while_searched

        warm_while_searched(p)
        if quick:
            from src.orchestrator.search_quick import quick_search

            return await quick_search(p, q, max(1, limit))
        out = await run_spec(
            p, {"op": "function", "name": "search",
                "args": {"q": q, "limit": limit, "caller": "console", "collapse": True}},
            None, name="search")
        items: dict[str, Any] = out["items"]
        return items


    @app.get("/objects/counts")
    async def object_counts(
        p: asyncpg.Pool = Depends(get_pool),
        case_id: uuid.UUID | None = None,
        project: list[str] | None = Query(None),
        exclude_types: str | None = None,
    ) -> dict[str, Any]:
        """The cheap aggregate the browse surface's own count/scope chrome needs: a
        per-type census over the SAME live scope `/objects` enumerates (same status
        filter, same case/project scoping), instead of the shell inferring counts from a
        capped `/objects?limit=1500` fetch (silently wrong the moment a type or scope
        exceeds the cap, as measured on a real 31,189-object, 10,617-Agent graph). Not
        row-identical to `/objects`'s per-type 300-cap window: this is the TRUE count,
        uncapped, the number the cap itself needs to be honest about."""
        excl = [t.strip() for t in exclude_types.split(",") if t.strip()] \
            if exclude_types else None
        proj_canons, proj_names = _project_filter_arrays(project)
        rows = await p.fetch(
            "SELECT type, COUNT(*) AS n FROM objects o "
            "WHERE status NOT IN ('archived','merged','retired') AND type <> 'Type' "
            "  AND ($1::uuid IS NULL OR EXISTS (SELECT 1 FROM case_objects co "
            "        WHERE co.object_id = o.id AND co.case_id = $1)) "
            "  AND ($2::text[] IS NULL OR NOT (type = ANY($2::text[]))) "
            "  AND ($3::text[] IS NULL OR EXISTS ("
            "        SELECT 1 FROM links l "
            "        JOIN objects p ON (p.id = l.to_id OR p.id = l.from_id) "
            "        WHERE (l.from_id = o.id OR l.to_id = o.id) "
            "          AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "          AND p.type IN ('SoftwareProject', 'Project') "
            "          AND (p.canonical = ANY($3::text[]) OR p.canonical = ANY($4::text[]) "
            "               OR lower(p.canonical) = ANY("
            "                 SELECT lower(x) FROM unnest($3::text[]) x)) "
            "      ) OR o.canonical = ANY($3::text[]) OR o.canonical = ANY($4::text[])) "
            "GROUP BY type ORDER BY n DESC",
            case_id, excl, proj_canons, proj_names,
        )
        by_type = {r["type"]: r["n"] for r in rows}
        return {"by_type": by_type, "total": sum(by_type.values())}

    @app.get("/objects/kinds")
    async def object_kinds(
        p: asyncpg.Pool = Depends(get_pool),
        case_id: uuid.UUID | None = None,
        project: list[str] | None = Query(None),
    ) -> dict[str, Any]:
        """Every kind of thing in the graph in its group, with counts that add up to the total
        for the whole graph or the project (or system) asked, and the systems of projects."""
        from src.orchestrator.object_kinds import map_overview

        return await map_overview(p, project=project, case_id=case_id)

    @app.get("/objects/new")
    async def object_new(
        since: datetime, p: asyncpg.Pool = Depends(get_pool),
        project: list[str] | None = Query(None),
    ) -> dict[str, Any]:
        """How many things the table would list were recorded after `since`."""
        from src.orchestrator.object_kinds import count_new

        return {"n": await count_new(p, since=since, project=project)}

    @app.get("/objects/systems")
    async def object_systems(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Every project and every system with its kinds and counts, from one read; and
        {project name: system name} for the pages that only need who belongs together. It counts
        every thing there is (0.25 s) and every open page asks four times a minute, so all of them
        share one count for half a minute."""
        from src.orchestrator.object_kinds import systems_and_counts

        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            "objects-systems", lambda: systems_and_counts(p), ttl=30.0)

    @app.get("/objects")
    async def list_objects(
        p: asyncpg.Pool = Depends(get_pool),
        case_id: uuid.UUID | None = None,
        type: str | None = None,
        types: list[str] | None = Query(None),
        status: str | None = None,
        q: str | None = None,
        exclude_types: str | None = None,
        project: list[str] | None = Query(None),
        limit: int = Query(100, le=2000),
        before_created_at: datetime | None = None,
        before_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        # exclude_types (comma list): the shell's default set drops the 900 dead Agent
        # hulls (10 live of 920 measured on 2026-07-11); agents belong to the fleet lens;
        # a toggle brings them back deliberately
        excl = [t.strip() for t in exclude_types.split(",") if t.strip()] \
            if exclude_types else None
        # THE EXTRACTION (Browse tab cutover): this route's own scoping/search/pagination
        # SQL moved to compositions.list_objects_scoped, so the composition system's
        # `select` op can gain the exact same capability as a set of opt-in args rather
        # than a second, drifting copy of this query. Pure refactor: same params, same
        # defaults, same two-branch (keyset vs. capped) behavior.
        #
        # THE TABLE FILTER QUERY SHAPE: `types` (repeatable) is the multi-select sibling
        # of the legacy singular `type`. A caller passing both gets `types`, matching the
        # browse table's own multi-pill filter bar; `status` is an extra equality
        # narrowing, layered on top of (never replacing) list_objects_scoped's own
        # unconditional terminal-status exclusion.
        rows = await list_objects_scoped(
            p, case_id=case_id, object_type=type, object_types=types, status=status,
            q=q, exclude_types=excl, project=project,
            limit=limit, before_created_at=before_created_at, before_id=before_id,
        )
        # `name` used to be a raw SQL COALESCE (_OBJ_LABEL), chain-only, no per-type RULE
        # tier. resolve_label per row (one batched property fetch, not N) plus
        # disambiguate_labels across the whole returned set: this IS the sidebar/table's
        # own object list, the surface a reported collision bug (three rows truncating
        # to one string) was most visible on.
        return await _object_list_rows(p, rows)

    @app.post("/objects/batch")
    async def objects_batch(
        body: ObjectIdsBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> list[dict[str, Any]]:
        """The same rows /objects returns, for up to 500 named objects in one request: the
        browse table's rows for whatever the graph is focused on. Read-only; a POST because
        500 ids do not fit in a URL. Ids that match nothing are left out."""
        rows = await p.fetch(
            "SELECT id, type, canonical, status, created_at FROM objects "
            "WHERE id = ANY($1::uuid[]) ORDER BY created_at DESC, id DESC", body.ids)
        return await _object_list_rows(p, rows)

    @app.get("/objects/edge_counts")
    async def object_edge_counts(
        ids: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, int]:
        """A batched edge-count lookup for Browse's own tiles (an "N links" badge), kept
        as its OWN endpoint rather than a per-row COUNT joined into `list_objects`'s
        already-complex query, which the browse surface calls for up to 2000 rows at
        once; this is a second, cheap, opt-in fetch the client makes for whatever page
        it actually rendered. `ids` is a comma-separated list of object uuids;
        blank/malformed entries are skipped, never a 400: a stray bad id in a
        client-built list shouldn't blank the whole badge row. UNION ALL over both
        `links_from_idx`/`links_to_idx` (migration 0001) rather than a single OR query,
        so each half stays index-only."""
        id_list: list[uuid.UUID] = []
        for raw in ids.split(","):
            raw = raw.strip()
            if not raw:
                continue
            try:
                id_list.append(uuid.UUID(raw))
            except ValueError:
                continue
        if not id_list:
            return {}
        rows = await p.fetch(
            "SELECT node, count(*) AS n FROM ("
            "  SELECT from_id AS node FROM links WHERE from_id = ANY($1::uuid[]) "
            "    AND (valid_until IS NULL OR valid_until > now())"
            "  UNION ALL"
            "  SELECT to_id AS node FROM links WHERE to_id = ANY($1::uuid[]) "
            "    AND (valid_until IS NULL OR valid_until > now())"
            ") x GROUP BY node",
            id_list,
        )
        return {str(r["node"]): int(r["n"]) for r in rows}

    # WAVE B item 3 (graph visualizer, thread 8839): the two coarser LEVELS OF DETAIL above
    # item 2's own individual-node viewport -- level 0 (supernodes per project) and level 1
    # (clusters by type inside one project). Deliberately NOT heartbeat-precomputed like
    # item 1's own per-object positions: the population these aggregate over is projects
    # and types (bounded at a few hundred rows), not the 41k-object graph itself, so a plain
    # GROUP BY on every request is already cheap and genuinely mechanical (no hand-run
    # step) -- the "precomputed" concern item 1 exists to solve (an O(n^2) relaxation over
    # 41k nodes per request) simply doesn't apply to a count/avg rollup over a few hundred.
    # `_LIVE_LINK_COUNTS` is shared by both: one full-links-table aggregate rather than a
    # correlated per-row EXISTS subquery, so "orphan" (zero live links -- graph_lint/
    # triage's own bucket definition, compositions.py's `p.link_count = 0`) stays a single
    # join, never N queries.
    _LIVE_LINK_COUNTS = (
        "(SELECT node, count(*) AS n FROM ("
        "  SELECT from_id AS node FROM links WHERE valid_until IS NULL OR valid_until > now()"
        "  UNION ALL"
        "  SELECT to_id AS node FROM links WHERE valid_until IS NULL OR valid_until > now()"
        ") x GROUP BY node)"
    )
    _GRAPH_POS_JOIN = (
        "LEFT JOIN (SELECT object_id, x AS v FROM graph_layout) gx ON gx.object_id = o.id "
        "LEFT JOIN (SELECT object_id, y AS v FROM graph_layout) gy ON gy.object_id = o.id "
    )

    @app.get("/graph/stream")
    async def graph_stream_snapshot(
        request: Request, fresh: bool = Query(False), p: asyncpg.Pool = Depends(get_pool),
    ) -> Response:
        """NAVIGABLE SPACE, THE SERVER: the whole graph as typed arrays, a shape agreed
        on and frozen before this route landed. See
        src.orchestrator.graph_stream's own module docstring for the exact wire format:
        `fetch_snapshot` does the whole query+encode. The response comes from
        `SnapshotCache` (see there): a snapshot built a moment ago is served at once, its
        own header watermark is where the client's delta stream resumes, and
        `X-Graph-Snapshot-Age` says how old it is. `?fresh=1` waits for a snapshot built
        after the request instead (a client that has just learned of a change, or found the
        graph empty)."""
        from src.orchestrator.graph_layout import place_small_graph

        # a small install has no layout worker: the first to ask for the map places it
        if await place_small_graph(p):
            fresh = True
        data, age = await _snapshot_cache(request.app).get(p, fresh=fresh)
        headers = {"X-Graph-Snapshot-Age": f"{age:.1f}", "Vary": "Accept-Encoding"}
        if "gzip" in request.headers.get("accept-encoding", ""):
            # 13 MB of typed arrays, 3.8 MB compressed. The middleware would compress it again on
            # every request (0.4 s of the server's loop each time); it is compressed once per
            # snapshot, when it is built, and the same bytes go to everyone who asks.
            packed = await _snapshot_cache(request.app).packed(data)
            return Response(content=packed, media_type="application/octet-stream",
                            headers={**headers, "Content-Encoding": "gzip"})
        return Response(content=data, media_type="application/octet-stream", headers=headers)

    @app.post("/graph/stream/objects")
    async def graph_stream_objects(
        body: LiveObjectsBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """What the canvas asks after a delta names changed objects: their current drawing
        state and relationships (see graph_stream.fetch_objects), so one new object costs one
        small read instead of a rebuild of the whole snapshot. Read-only."""
        from src.orchestrator.graph_stream import fetch_objects

        return await fetch_objects(p, body.ids, body.new_ids)

    @app.get("/graph/stream/deltas")
    async def graph_stream_deltas(
        request: Request, since: int | None = Query(None), v: int = 1,
    ) -> Response:
        """SSE: pushes graph deltas (moved/added/retired, keyed by object id, see the
        module docstring for why not array index) since the last poll, over the SAME
        poll-and-diff loop /cases/{id}/stream already uses.

        THE DELTA CURSOR FIX: a fresh connection NEVER starts from cursor 0 any more.
        That scanned the whole outbox (5.3M+ rows and growing) on every page load,
        reconnect, or deploy restart, measured pinning the console at 84-87% CPU for
        minutes. The starting cursor is, in order: the `since` query param (a client
        passes /graph/stream's own response header `watermark`, since it just fetched
        the full snapshot and wants only what changed after it), else the standard SSE
        `Last-Event-ID` reconnect header (each event below carries `id: <cursor>`, so a
        browser's native EventSource auto-reconnect resumes exactly where it left off
        with zero client code), else, and only then, `outbox_watermark(pool)`: "now",
        not the backlog. A client that genuinely wants the full backlog fetches
        /graph/stream first, exactly like before; this endpoint itself never replays it."""
        from src.orchestrator.graph_stream import (
            GapWatch,
            deltas_since,
            resolve_deltas_start_cursor,
        )

        # A page loaded before livestream.js existed holds this stream even when nobody looks at the
        # map; a few such tabs use up the browser's connections. 204 ends an EventSource for good.
        if v < 2:
            return Response(status_code=204)
        cursor = await resolve_deltas_start_cursor(
            request.app.state.pool, since=since,
            last_event_id=request.headers.get("last-event-id"))

        gap_watch = GapWatch()

        async def gen() -> AsyncIterator[str]:
            nonlocal cursor
            while (not request.app.state.shutting_down.is_set()
                  and not await request.is_disconnected()):
                deltas, cursor = await deltas_since(
                    request.app.state.pool, cursor, gap_watch=gap_watch)
                if deltas:
                    yield f"id: {cursor}\ndata: {_json.dumps(deltas)}\n\n"
                else:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/objects/{object_id}")
    async def get_object(
        object_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        from src.orchestrator import credence

        obj = await p.fetchrow(
            "SELECT id, type, canonical, status, merged_into FROM objects WHERE id=$1", object_id
        )
        if obj is None:
            raise HTTPException(404, "object not found")
        props = await p.fetch(
            "SELECT name, value, source_id, confidence, evidence_class, observed_at "
            "FROM current_assertions WHERE object_id=$1 ORDER BY name, source_id",
            object_id,
        )
        label_props = (await fetch_label_props(p, [object_id])).get(object_id, {})
        name = resolve_label(obj["type"], label_props, obj["canonical"]).label
        # the space view's search-pick fly-to needs a position for an arbitrary object
        # id, and no endpoint returned one before this; additive only (two more scalar
        # reads off the same graph_x/graph_y heartbeat every other graph endpoint
        # already reads), never a new route.
        pos = await p.fetchrow(
            "SELECT (SELECT x FROM graph_layout WHERE object_id=$1) AS x, "
            "(SELECT y FROM graph_layout WHERE object_id=$1) AS y",
            object_id,
        )
        # the browse object view is a DIFFERENT route than /dossier and bypassed
        # credence entirely before this; same agreement/distinct_upstreams/disputed
        # shape dossier.py's entity_dossier already carries, from the SAME shared
        # helper, so a reader sees the independence signal here too, not only on the
        # separate dossier panel most sessions never open.
        by_name: dict[str, list[Any]] = {}
        for r in props:
            by_name.setdefault(r["name"], []).append(r)
        sources_by_name = {n: {r["source_id"] for r in rows} for n, rows in by_name.items()}
        signals = await credence.property_signals(Actions(p), object_id, sources_by_name)
        # dossier.py's own SQL forces text extraction (`value #>> '{}'`) before comparing;
        # this route returns the raw jsonb value (a dict/list for a non-scalar property is
        # unhashable), so agreement compares a stable json.dumps form instead of the value.
        agreement_by_name = {
            n: (
                "single" if len(rows) == 1 else
                "agreeing" if len({_json.dumps(r["value"], sort_keys=True) for r in rows}) == 1
                else "contradicting"
            )
            for n, rows in by_name.items()
        }
        return {
            **dict(obj),
            "name": name,
            "x": pos["x"],
            "y": pos["y"],
            "properties": [
                {
                    "name": r["name"], "value": r["value"], "source_id": r["source_id"],
                    "confidence": float(r["confidence"]) if r["confidence"] is not None else None,
                    "evidence_class": r["evidence_class"],
                    "how": _HOW_LABELS.get(r["evidence_class"] or "", r["evidence_class"]),
                    "source_label": _SOURCE_LABELS.get(r["source_id"], r["source_id"]),
                    "observed": r["observed_at"].isoformat() if r["observed_at"] else None,
                    "agreement": agreement_by_name[r["name"]],
                    "distinct_upstreams": signals[r["name"]]["distinct_upstreams"],
                    "disputed": signals[r["name"]]["disputed"],
                    "upstream_ids": signals[r["name"]]["upstream_ids"],
                }
                for r in props
            ],
        }

    @app.post("/objects/resolve-canonicals")
    async def resolve_canonicals(
        body: ResolveCanonicalsBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """THE CANONICAL-RESOLVE ENDPOINT: a batch of raw canonicals ->
        {canonical, uuid, handle_or_name} each, ONE call, so any table cell showing a
        bare `seat:xxxx`/`agent:xxxx`/`repo:xxxx` can render the reader-facing handle
        with the canonical on hover instead of the canonical itself. Composes the SAME
        resolve_label/fetch_label_props two-tier machinery every other object-identity
        surface already uses (get_object, above), never a second labelling rule. A
        canonical this project's own objects table has never seen (deleted, mistyped, or
        from a different graph entirely) comes back with `uuid`/`handle_or_name` both
        null rather than dropped from the list: the caller's own canonical is always the
        key it gets an answer back under, requested order preserved, duplicates in the
        request answered identically without a second query."""
        seen: list[str] = []
        for c in body.canonicals[:500]:
            if c not in seen:
                seen.append(c)
        rows = await p.fetch(
            "SELECT id, type, canonical FROM objects WHERE canonical = ANY($1::text[])", seen,
        ) if seen else []
        by_canonical = {r["canonical"]: r for r in rows}
        label_props = await fetch_label_props(p, [r["id"] for r in rows])
        resolved: dict[str, dict[str, Any]] = {}
        for c in seen:
            row = by_canonical.get(c)
            if row is None:
                resolved[c] = {"canonical": c, "uuid": None, "handle_or_name": None}
                continue
            props = label_props.get(row["id"], {})
            handle_or_name = resolve_label(row["type"], props, row["canonical"]).label
            resolved[c] = {"canonical": c, "uuid": str(row["id"]), "handle_or_name": handle_or_name}
        return {"resolved": [resolved[c] for c in body.canonicals[:500]]}

    @app.get("/objects/{object_id}/content")
    async def object_content(
        object_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """The renderable CONTENT of a node: the document-viewer primitive. A Commit returns
        its `git show` DIFF (the git backbone made readable); a Reference / any object with a
        `body` returns its markdown; a PDF source returns a url. Generic, no per-type UI code."""
        row = await p.fetchrow(
            "SELECT o.type, o.canonical FROM objects o WHERE o.id=$1", object_id,
        )
        if row is None:
            raise HTTPException(404, "object not found")
        props = (await fetch_label_props(p, [object_id])).get(object_id, {})
        title = resolve_label(row["type"], props, row["canonical"]).label
        if row["type"] == "Commit" and row["canonical"].startswith("commit:"):
            diff = await _git_show(row["canonical"].split(":", 1)[1])
            if diff:
                return {"kind": "diff", "title": title, "content": diff}
        if row["type"] == "SoftwareProject":
            readme = await _git_file("HEAD:README.md")
            if readme:
                return {"kind": "markdown", "title": title, "content": readme}
        body = await p.fetchval(
            "SELECT value #>> '{}' FROM current_assertions "
            "WHERE object_id=$1 AND name IN ('body','rationale') "
            "ORDER BY (name='body') DESC LIMIT 1",
            object_id,
        )
        if body:
            return {"kind": "markdown", "title": title, "content": body}
        return {"kind": "none", "title": title, "content": ""}

    # --- node management (all via the audited Actions layer) ----------------
    @app.post("/objects/{object_id}/properties")
    async def add_property(
        object_id: uuid.UUID, body: PropertyBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, int]:
        aid = await Actions(p).assert_property(
            object_id, body.name, body.value, get_settings().osiris_actor,
            datetime.now(UTC), 1.0,
        )
        return {"assertion_id": aid}

    @app.post("/objects/{object_id}/tags")
    async def add_tag(
        object_id: uuid.UUID, body: TagBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        await Actions(p).tag_object(object_id, body.tag, body.scope, get_settings().osiris_actor)
        return {"tagged": body.tag}

    @app.post("/objects/{object_id}/subject")
    async def mark_subject(
        object_id: uuid.UUID, body: SubjectBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        """Pin an object as the case subject ('this is me'). Tags it, mints/links a
        per-case Person hub (subject:<case_id>) when the object is an identity
        fragment, and seeds Person merge-candidate generation so the hub starts
        attracting matches in the review tray."""
        actor = get_settings().osiris_actor
        row = await p.fetchrow("SELECT type FROM objects WHERE id=$1", object_id)
        if row is None:
            raise HTTPException(status_code=404, detail="object not found")
        await Actions(p).tag_object(object_id, "subject", "case", actor, case_id=body.case_id)
        hub_id = await Actions(p).create_or_find_object(
            "Person", f"subject:{body.case_id}", actor, body.case_id
        )
        await Actions(p).tag_object(hub_id, "subject", "case", actor, case_id=body.case_id)
        link_type = {"Account": "has_account", "Email": "has_email",
                     "Username": "has_username"}.get(row["type"])
        if link_type and object_id != hub_id:
            exists = await p.fetchval(
                "SELECT 1 FROM links WHERE from_id=$1 AND to_id=$2 AND type=$3 LIMIT 1",
                hub_id, object_id, link_type,
            )
            if not exists:
                await Actions(p).create_link(
                    hub_id, object_id, link_type, actor, datetime.now(UTC), 1.0,
                    case_id=body.case_id,
                )
        await find_person_merge_candidates(p)
        return {"subject": str(object_id), "hub": str(hub_id)}

    @app.post("/objects/{object_id}/claim-identity")
    async def claim_identity(
        object_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        """'This is me' for the developer persona. The resolver unifies dev identities that
        share a name/handle (ada ↔ ada), but CAN'T infer that a real name and a
        handle are the same person ("Ada Lovelace" ↔ ada1815 share no key). That's a human call.
        The first claim TAGS a Person as the canonical operator identity ('self'); a later
        claim MERGES that identity into the self, so you unify across repos by asserting it.
        Merge is event-sourced + reversible; the loser's commits re-attribute to the winner."""
        actor = get_settings().osiris_actor
        row = await p.fetchrow(
            "SELECT type FROM objects WHERE id=$1 AND status='active'", object_id)
        if row is None:
            raise HTTPException(status_code=404, detail="object not found")
        if row["type"] != "Person":
            raise HTTPException(status_code=400, detail="only a Person can be claimed as identity")
        self_id = await p.fetchval(
            "SELECT o.id FROM objects o JOIN current_assertions a ON a.object_id=o.id "
            "WHERE o.type='Person' AND o.status='active' "
            "AND a.name='tag' AND a.value->>'tag'='self' LIMIT 1"
        )
        if self_id is None:
            await Actions(p).tag_object(object_id, "self", "operator", actor)
            return {"action": "designated", "self": str(object_id)}
        if self_id == object_id:
            return {"action": "already-self", "self": str(object_id)}
        await Actions(p).merge_objects(
            self_id, object_id, "operator: this is me (cross-repo identity)", actor
        )
        return {"action": "merged", "self": str(self_id), "merged": str(object_id)}

    @app.get("/objects/{object_id}/dossier")
    async def entity_dossier_ep(
        object_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """The 'who is this?' answer for a FEDERATED entity (sanctioned party / PEP /
        company): its identity properties plus its ownership/family/director network,
        each endpoint named. Complements the `who-is-this` composition (the footprint/
        tier lens)."""
        # The graph view renders this as a node's full neighborhood (module docstring,
        # dossier.py). Unlike the MCP tool, this console-facing endpoint keeps the
        # pre-diet default of every relationship row, not the collapsed count+sample.
        dossier = await entity_dossier(p, object_id, want_relationships=True)
        if not dossier:
            raise HTTPException(404, "object not found")
        return dossier

    @app.post("/objects/{object_id}/archive")
    async def archive_object(
        object_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        await Actions(p).set_status(
            object_id, "archived", "analyst archived", get_settings().osiris_actor
        )
        return {"status": "archived"}

    @app.get("/objects/{object_id}/graph")
    async def object_graph(
        object_id: uuid.UUID,
        p: asyncpg.Pool = Depends(get_pool),
        hops: int = Query(1, ge=0, le=12),
    ) -> dict[str, list[dict[str, Any]]]:
        seen: set[uuid.UUID] = {object_id}
        frontier: set[uuid.UUID] = {object_id}
        for _ in range(hops):
            if not frontier:
                break
            rows = await p.fetch(
                "SELECT to_id AS n FROM links WHERE from_id = ANY($1::uuid[]) "
                "UNION SELECT from_id AS n FROM links WHERE to_id = ANY($1::uuid[])",
                list(frontier),
            )
            nxt = {r["n"] for r in rows} - seen
            seen |= nxt
            frontier = nxt

        node_rows = await p.fetch(
            "SELECT o.id, o.type, o.canonical FROM objects o WHERE o.id = ANY($1::uuid[])",
            list(seen),
        )
        node_props = await fetch_label_props(p, [r["id"] for r in node_rows])
        # agents painted with the fleet view's own live/idle/dead states, not a bare
        # type color: the same LIVE_SECS window seats.py's own occupancy read uses
        # (900s), plus an IDLE tier (seen in the last day) so a body that stepped away
        # reads differently from one that never will again. Looked up by CANONICAL
        # (agent:<id>), the same string agent_mounts.agent_id stores: an Agent object's
        # `id` (uuid) is never what a mount row keys on.
        agent_ids = [r["canonical"] for r in node_rows if r["type"] == "Agent" and r["canonical"]]
        agent_state: dict[str, str] = {}
        if agent_ids:
            state_rows = await p.fetch(
                "SELECT agent_id, max(last_seen) AS last_seen FROM agent_mounts "
                "WHERE agent_id = ANY($1::text[]) GROUP BY agent_id",
                agent_ids,
            )
            now = datetime.now(UTC)
            for r in state_rows:
                last_seen = r["last_seen"]
                if last_seen is None:
                    state = "dead"
                elif (now - last_seen).total_seconds() <= 900:
                    state = "live"
                elif (now - last_seen).total_seconds() <= 86400:
                    state = "idle"
                else:
                    state = "dead"
                agent_state[r["agent_id"]] = state
        nodes = [
            {"id": str(r["id"]), "type": r["type"], "canonical": r["canonical"],
             "label": resolve_label(r["type"], node_props.get(r["id"], {}),
                                    r["canonical"]).label,
             **({"agent_state": agent_state.get(r["canonical"], "dead")}
                if r["type"] == "Agent" else {})}
            for r in node_rows
        ]
        edge_rows = await p.fetch(
            "SELECT from_id, to_id, type FROM links "
            "WHERE from_id = ANY($1::uuid[]) AND to_id = ANY($1::uuid[])",
            list(seen),
        )
        edges = [
            {"source": str(r["from_id"]), "target": str(r["to_id"]), "type": r["type"]}
            for r in edge_rows
        ]
        return {"nodes": nodes, "edges": edges}

    @app.get("/objects/{object_id}/related")
    async def object_related(
        object_id: uuid.UUID,
        p: asyncpg.Pool = Depends(get_pool),
        type: str | None = None,
        direction: str | None = None,
    ) -> dict[str, Any]:
        """The neighbours reached by a link type/direction, as a RESULT SET (enriched
        objects, table-ready). This is the typed pivot behind 'open as set' (W3): a
        relationship group → an object set → a view. `direction` = out | in | both."""
        rows = await p.fetch(
            "SELECT DISTINCT CASE WHEN from_id=$1 THEN to_id ELSE from_id END AS n "
            "FROM links WHERE (from_id=$1 OR to_id=$1) "
            "  AND ($2::text IS NULL OR type=$2) "
            "  AND ($3::text IS NULL OR (CASE WHEN from_id=$1 THEN 'out' ELSE 'in' END)=$3)",
            object_id, type, direction,
        )
        ids = [r["n"] for r in rows]
        items = await object_items(p, ids)
        return {"kind": "objects", "count": len(items), "items": items}

    @app.get("/objects/{object_id}/helpers")
    async def available_helpers(
        object_id: uuid.UUID, request: Request, p: asyncpg.Pool = Depends(get_pool)
    ) -> list[dict[str, Any]]:
        obj = await p.fetchrow("SELECT type FROM objects WHERE id=$1", object_id)
        if obj is None:
            raise HTTPException(404, "object not found")
        manifests = request.app.state.manifests
        return [
            {"id": m.id, "name": m.name, "tier": m.tier, "description": m.description}
            for m in manifests.values()
            if m.consumes.type == obj["type"] and m.enabled
        ]

    @app.get("/cases/{case_id}/tray")
    async def case_tray(
        case_id: uuid.UUID, p: asyncpg.Pool = Depends(get_pool)
    ) -> list[dict[str, Any]]:
        return await handoff_tray(Actions(p), case_id=case_id)

    @app.get("/merge-candidates")
    async def merge_candidates(
        project: str | None = None, p: asyncpg.Pool = Depends(get_pool),
    ) -> list[dict[str, Any]]:
        """The merge-review tray, each pair annotated with both sides' label + type so
        the analyst can resolve in place (no raw uuids). `project` keeps only the pairs where
        either record is filed under that project."""
        out: list[dict[str, Any]] = []
        tray = await review_tray(p)
        if project:
            from src.orchestrator.filing import projects_of

            pid = await p.fetchval(
                "SELECT id FROM objects WHERE type='SoftwareProject' AND status='active' "
                "AND lower(canonical) IN (lower($1), lower('repo:' || $1)) LIMIT 1", project)
            filed = await projects_of(p, [x for c in tray for x in (c["a_id"], c["b_id"])]) \
                if pid else {}
            tray = [c for c in tray if pid and pid in (filed.get(c["a_id"]), filed.get(c["b_id"]))]
        for c in tray:
            a, b = await _label(p, c["a_id"]), await _label(p, c["b_id"])
            out.append({
                "id": c["id"], "score": float(c["score"]), "reasons": _coerce_json(c["reasons"]),
                "plain": plain_reason(_coerce_json(c["reasons"]), float(c["score"])),
                "a_id": str(c["a_id"]), "a_label": a["label"], "a_type": a["type"],
                "b_id": str(c["b_id"]), "b_label": b["label"], "b_type": b["type"],
            })
        return out

    @app.post("/merge-candidates/{candidate_id}/resolve")
    async def resolve_merge(
        candidate_id: int, body: ResolveBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        await resolve_candidate(
            Actions(p), candidate_id, body.decision, get_settings().osiris_actor
        )
        return {"resolved": body.decision}

    @app.post("/handoffs/{handoff_id}/open")
    async def handoff_open(handoff_id: int, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, str]:
        await open_handoff(Actions(p), handoff_id)
        return {"status": "in_browser"}

    @app.post("/handoffs/{handoff_id}/abandon")
    async def handoff_abandon(
        handoff_id: int, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, str]:
        await abandon(Actions(p), handoff_id)
        return {"status": "abandoned"}

    @app.post("/handoffs/{handoff_id}/postback")
    async def handoff_postback(
        handoff_id: int, body: PostbackBody, request: Request
    ) -> dict[str, int]:
        pool = request.app.state.pool
        helper_id = await pool.fetchval("SELECT helper_id FROM handoffs WHERE id=$1", handoff_id)
        manifest = request.app.state.manifests.get(helper_id)
        if manifest is None:
            raise HTTPException(404, f"no manifest for handoff helper {helper_id!r}")
        return await post_back(Actions(pool), manifest, handoff_id, body.result)

    @app.get("/cases/{case_id}/stats")
    async def case_stats(case_id: uuid.UUID, request: Request) -> dict[str, Any]:
        if request.app.state.redis is None:
            raise HTTPException(503, NO_WORKER)
        return await compute_stats(request.app.state.pool, request.app.state.redis, case_id)

    @app.get("/cases/{case_id}/stream")
    async def case_stream(case_id: uuid.UUID, request: Request) -> StreamingResponse:
        """SSE: push case stats as they change (DESIGN §4, one-way, SSE). The UI
        watches this so the graph/badges update live as the cascade expands."""
        if request.app.state.redis is None:
            raise HTTPException(503, NO_WORKER)
        async def gen() -> AsyncIterator[str]:
            last = ""
            while (not request.app.state.shutting_down.is_set()
                  and not await request.is_disconnected()):
                stats = await compute_stats(
                    request.app.state.pool, request.app.state.redis, case_id
                )
                payload = _json.dumps(stats)
                if payload != last:
                    yield f"data: {payload}\n\n"
                    last = payload
                else:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(1.5)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/handoffs/{handoff_id}/cobrowse")
    async def handoff_cobrowse(handoff_id: int, request: Request) -> dict[str, Any]:
        """Drive a real browser to the parked URL, capture the session as a lease,
        and return a summary for the analyst to review."""
        return await cobrowse_open(
            Actions(request.app.state.pool),
            LeaseStore(request.app.state.pool),
            handoff_id,
            bound_ip="127.0.0.1",
            issued_by=get_settings().osiris_actor,
        )

    @app.get("/cases/{case_id}/brief.pdf")
    async def case_brief(case_id: uuid.UUID, request: Request) -> Response:
        pdf = await build_case_brief(
            request.app.state.pool, case_id, generated_at=datetime.now(UTC)
        )
        return Response(content=pdf, media_type="application/pdf")

    @app.get("/cases/{case_id}/snapshot")
    async def snapshot(
        case_id: uuid.UUID,
        at: str,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Objects in the case that existed at time `at` (ISO-8601), with their
        property values as of then: a bounded query over the append-only ledger."""
        try:
            as_of = datetime.fromisoformat(at)
        except ValueError as exc:
            raise HTTPException(422, f"invalid 'at' timestamp: {at}") from exc
        rows = await p.fetch(
            "SELECT o.id, o.type, o.canonical FROM objects o "
            "JOIN case_objects co ON co.object_id = o.id AND co.case_id = $1 "
            "WHERE EXISTS (SELECT 1 FROM object_events e WHERE e.object_id=o.id "
            "  AND e.event_type='create' AND e.created_at <= $2)",
            case_id,
            as_of,
        )
        return {"as_of": at, "objects": [dict(r) for r in rows]}

    @app.post("/federate")
    async def federate(body: FederateBody, request: Request) -> dict[str, Any]:
        """Query a source against an object IN PLACE: returns a preview, no writes."""
        manifest, connector, input_object = await _federation_ctx(request, body)
        result = await federated_query(
            request.app.state.pool, connector, manifest.parser, input_object,
            helper_id=manifest.id, cache_ttl=manifest.cache_ttl,
        )
        return to_preview(result)

    @app.post("/promote")
    async def promote_endpoint(body: PromoteBody, request: Request) -> dict[str, int]:
        """Materialize the selected previewed results into the case graph."""
        manifest, connector, input_object = await _federation_ctx(request, body)
        result = await federated_query(
            request.app.state.pool, connector, manifest.parser, input_object,
            helper_id=manifest.id, cache_ttl=manifest.cache_ttl,
        )
        return await promote(
            Actions(request.app.state.pool),
            result,
            source_id=manifest.id,
            input_object=input_object,
            case_id=body.case_id,
            selected=body.selected,
        )

    # --- watermark: auto-refresh's whole mechanism. Poll THIS, never
    # the composition. See src/orchestrator/watermark.py's own docstring for the four
    # markers, why they're separate rather than combined, and the measured cost.
    @app.get("/watermark")
    async def watermark_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        return await graph_watermark(p)

    @app.get("/pulse")
    async def pulse_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """Ambient surface segments for console header and live telemetry."""
        from src.orchestrator import mounts, surface
        seg = await surface.fetch(p)
        line = await mounts.fleet_pulse(p)
        return {
            "line": line,
            "live": seg.live.data,
            "owed": seg.owed.data,
            "briefs": seg.briefs_total.data,
            "wakes": seg.wakes.data,
            "spend": seg.spend.data,
        }

    # --- compositions: the composer's primitive (lenses + watches as one) ----
    @app.get("/compositions")
    async def list_compositions_route(p: asyncpg.Pool = Depends(get_pool)) -> list[dict[str, Any]]:
        """Saved compositions (lens + watch): never room-scoped on read any more (see the
        room-retirement note near /cases). list_compositions's own room_id parameter
        is untouched (still a real, general-purpose filter no caller happens to use with a
        real value today); this route just never binds a query param to it any more."""
        return await list_compositions(p)

    @app.post("/compositions")
    async def save_composition_route(
        body: CompositionBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Save (or fork) a composition: a named op-tree the substrate runs. Authoring is
        usually Claude-over-MCP; this is the human save/fork channel."""
        cid = await save_composition(p, body.name, body.spec, body.kind, room_id=body.room_id)
        return {"id": str(cid), "name": body.name}

    @app.post("/compositions/{name}/run")
    async def run_composition_route(
        name: str, body: RunCompositionBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Run a saved composition (the LENS execution), optionally against a subject.
        Returns its Result (objects / values / rows / data) for the generic renderer."""
        subject = uuid.UUID(body.subject) if body.subject else None
        try:
            # the console is the operator's own surface: its lenses see every house
            return await run_composition(p, name, subject, caller="console")
        except ValueError as exc:  # e.g. a Function that needs a subject, or a bad op
            return {"error": str(exc)}

    @app.post("/compositions/run-spec")
    async def run_spec_route(
        body: RunSpecBody, request: Request, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Run an EPHEMERAL op-tree (the inline composer's working spec). The chips
        edit a working spec and re-run it here without saving; 'Save as' persists it."""
        subject = uuid.UUID(body.subject) if body.subject else None
        from src.api.global_map import _insides
        from src.orchestrator import compositions as _compositions

        _compositions.COMMIT_WRITERS = _insides(request).writers   # who wrote a commit
        try:
            return await run_spec(p, body.spec, subject, name=body.name or "(working)",
                                  caller="console")
        except ValueError as exc:
            return {"error": str(exc)}

    # THE TRIAGE VERBS: deliberate clicks write through the Actions waist, signed
    # analyst:operator, the highest-grade testimony in the system. resolve closes;
    # obligation/question/task reclassify WITHOUT touching status (untouched is not the
    # same as resolved). Bulk-capable: the echo pile drains by stories, not one call
    # per click.
    @app.post("/threads/triage")
    async def triage_threads(
        body: ThreadTriageBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        # THE FOUR EXITS OFF THE DESK: a debt used to have two exits, do-it or rot, so
        # everything the operator was ever cc'd on piled up on him. resolve = done,
        # assign = NOT MINE (hand it back to the project that owes it; orient puts it on
        # THEIR wall), defer = mine, not now (hidden at the lens until its date),
        # obligation/question/task = it isn't what it claims to be. Only `resolve`
        # touches status; the other three never lie about state.
        from src.orchestrator.capture import (
            assign_thread,
            defer_thread,
            reclassify_thread,
            resolve_thread,
        )
        verbs = ("resolve", "obligation", "question", "task", "assign", "defer")
        if body.verb not in verbs:
            return {"error": f"verb must be one of {' | '.join(verbs)}"}
        if body.verb == "assign" and not (body.owner or "").strip():
            return {"error": "assign needs an owner: a project name, 'agent:<id>', or 'operator'"}
        acts = Actions(p)
        out: list[dict[str, str]] = []
        for ref in body.ids[:200]:
            if body.verb == "resolve":
                tid = await resolve_thread(acts, ref, because=body.because,
                                           source="analyst:operator")
            elif body.verb == "assign":
                tid = await assign_thread(acts, ref, owner=(body.owner or "").strip(),
                                          because=body.because, source="analyst:operator")
            elif body.verb == "defer":
                tid = await defer_thread(acts, ref, days=body.days, because=body.because,
                                         source="analyst:operator")
            else:
                tid = await reclassify_thread(acts, ref, kind=body.verb,
                                              because=body.because,
                                              source="analyst:operator")
            out.append({"ref": ref, **({"id": str(tid), "ok": "1"} if tid
                                       else {"error": "no match"})})
        done = sum(1 for o in out if o.get("ok"))
        return {"verb": body.verb, "acted": done, "missed": len(out) - done,
                "results": out, "by": "analyst:operator"}

    # THE BACKUP CONFIG PANEL'S WRITE ENDPOINT: the console's own REST route onto
    # write_backup_settings, mirroring the MCP `backup_settings(action=...)` tool
    # one-for-one; both wrap the SAME orchestrator function, never one calling the
    # other, same split `/threads/triage` and the `thread(action=...)` MCP tool already
    # keep. The console is the operator's own surface, so every write here is
    # `analyst:operator`, an operator actor by construction, and never needs a
    # provenance citation the way a fleet worker's own write would.
    @app.get("/backup-settings")
    async def get_backup_settings_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """Return the current backup configuration: vault path, timer schedule,
        and configured offload targets."""
        from src.orchestrator.backup_settings import get_backup_settings

        return await get_backup_settings(p)

    @app.post("/backup-settings")
    async def set_backup_settings_route(
        body: BackupSettingsBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Update one or more backup configuration fields. Only the fields
        included in the request body are changed; fields left out keep their
        current value."""
        from src.orchestrator.backup_settings import write_backup_settings

        fields: dict[str, Any] = {}
        if body.vault_path is not None:
            fields["vault_path"] = body.vault_path
        if body.timer_schedules is not None:
            fields["timer_schedules"] = body.timer_schedules
        if body.offbox_repositories is not None:
            fields["offbox_repositories"] = body.offbox_repositories
        if body.offload_targets is not None:
            fields["offload_targets"] = body.offload_targets
        return await write_backup_settings(
            p, actor="analyst:operator", because=body.because, **fields)

    # THE SETTINGS MENU'S OWN REST ENDPOINT: mirrors the MCP `settings(action=...)`
    # tool one-for-one, same split as /backup-settings above: both wrap the SAME
    # orchestrator functions, never one calling the other. Every write here is
    # `analyst:operator` for the identical reason /backup-settings's own comment gives:
    # the console has no other identity to offer today.
    @app.get("/settings")
    async def list_settings_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        from src.config.settings_words import for_page
        from src.orchestrator.settings_service import list_settings

        async def build() -> dict[str, Any]:
            return for_page(await list_settings(p))

        return await request.app.state.warm.get("settings", build)  # type: ignore[no-any-return]

    @app.post("/settings")
    async def write_setting_route(
        body: SettingsWriteBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        from src.orchestrator.settings_service import write_setting

        return await write_setting(
            p, body.key, body.value, actor="analyst:operator", because=body.because,
            scope_id=body.scope_id)

    # THE KEY ENDPOINT'S OWN REST ROUTES: mirror `osiris soul-key <action>`
    # one-for-one, both calling `src.orchestrator.soul_key`'s own three functions
    # directly, never one wrapping the other (same split /backup-settings and
    # /settings above already hold). OPERATOR-ONLY AUTHORITY LAW: the console is
    # localhost and the operator's own hands (same reasoning /backup-settings's own
    # comment gives); there is deliberately no MCP tool for any of this (an agent
    # minting/rotating the soul-store key, or reading its filesystem facts, is exactly
    # the shape this whole endpoint exists to refuse; see soul_crypto.py's own module
    # docstring). `/soul-key/init` alone never touches Postgres (`soul_key_init` is
    # pool-free by design).
    # THE AT HOME PANEL's two NAS routes (src/orchestrator/at_home_nas.py): the first offload as a
    # stream of lines, and the restore-test result. Operator-only like the key routes above.
    @app.post("/at-home/nas/{which}")
    async def at_home_nas_route(which: str, p: asyncpg.Pool = Depends(get_pool)) -> Any:
        """Run the NAS first offload (`which` = run) or only its read-only check (`check`),
        streaming one JSON line per step."""
        from fastapi import HTTPException

        from src.orchestrator import nas_first_offload
        from src.orchestrator.at_home_nas import stream_nas

        if which not in ("check", "run"):
            raise HTTPException(status_code=404, detail="Use check or run.")

        async def runner(say: Any) -> int:
            return await nas_first_offload.command(
                pool=p, check_only=which == "check", say=say)

        return StreamingResponse(stream_nas(runner), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/at-home/restore-test")
    async def at_home_restore_test_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """The restore test's last result against the NAS target."""
        from src.orchestrator.at_home_nas import restore_test_summary
        from src.orchestrator.backup_settings import get_backup_settings
        from src.orchestrator.nas_first_offload import pick_target
        from src.orchestrator.soul_key import restore_drill_receipts

        settings = await get_backup_settings(p)
        target, _why = pick_target(settings.get("offload_targets") or [], None)
        receipt = restore_drill_receipts().get(str((target or {}).get("path_or_url") or "")) or {}
        return restore_test_summary(target, receipt)

    @app.post("/at-home/restore-test/run")
    async def at_home_restore_test_run_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> Any:
        """Run the bounded restore test against the NAS now (the panel's button), ignoring the
        six hour wait after a failed attempt. Loopback only, home-network proof first, holds the
        offload lock; streams one JSON line per step and saves the result the panel and
        `osiris at-home` read."""
        from src.orchestrator import restore_test_run
        from src.orchestrator.at_home_nas import stream_nas

        if (denied := _envelope_guard(request)) is not None:
            return denied

        async def runner(say: Any) -> int:
            return await restore_test_run.command(pool=p, say=say)

        return StreamingResponse(stream_nas(runner), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store"})

    # THE WEEKLY TIDY-UP OF THE NAS HISTORY (osiris repo-thin): the plan the timer made, a fresh
    # plan, and applying a REVIEWED plan by its id. Loopback only; it removes backup history.
    @app.get("/backup/thinning")
    async def backup_thinning_state_route(request: Request) -> JSONResponse:
        """The latest plan in plain numbers (never the id lists) and the last run."""
        from src.orchestrator import repo_thinning

        if (denied := _envelope_guard(request)) is not None:
            return denied
        state = repo_thinning.read_state()
        plan = state.get("last_plan") or {}
        return _envelope_reply({
            "plan": ({"id": plan.get("id"), "at": plan.get("at"), "snapshots": plan.get("total"),
                      "to_forget": len(plan.get("remove") or []),
                      "dumps_to_drop": len(plan.get("drop_dumps") or []),
                      "freed_bytes": plan.get("freed_bytes"),
                      "prune_freed_bytes": plan.get("prune_freed_bytes"),
                      "uncovered": plan.get("uncovered"), "problems": plan.get("problems") or [],
                      "text": repo_thinning.desk_line(repo_thinning.Plan(**plan))}
                     if plan else None),
            "last_run": state.get("last_run")})

    @app.post("/backup/thinning/{which}")
    async def backup_thinning_run_route(
        which: str, request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> Any:
        """`plan`: make a fresh plan (a dry run, about 4 minutes). `apply` with `{plan_id}`: apply
        that reviewed plan (it refuses one that is not the latest or is over a day old). Streams one
        JSON line per step like the other At home routes."""
        import re as _re

        from fastapi import HTTPException

        from src.orchestrator import repo_thinning
        from src.orchestrator.at_home_nas import stream_nas

        if which not in ("plan", "apply"):
            raise HTTPException(status_code=404, detail="Use plan or apply.")
        if (denied := _envelope_guard(request)) is not None:
            return denied
        plan_id = None
        if which == "apply":
            plan_id = (await _envelope_body(request)).get("plan_id")
            if not isinstance(plan_id, str) or not _re.fullmatch(r"[0-9a-f]{12}", plan_id):
                return _envelope_reply({"error": "say which plan to apply"}, 400)

        async def runner(say: Any) -> int:
            return await repo_thinning.command(pool=p, apply_id=plan_id, say=say)

        return StreamingResponse(stream_nas(runner), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/backup/restore-points")
    async def backup_restore_points_route(p: asyncpg.Pool = Depends(get_pool)) -> JSONResponse:
        """The console's backup line: last backup, next expected, the oldest restorable point, the
        stretches that can be rewound to any moment, the gaps between them, and the repository's
        size. Read from the saved restore map and the local records, so it answers at once from
        anywhere (the map itself is rebuilt on the home network by `osiris repo-thin`)."""
        from src.orchestrator import restore_points

        return JSONResponse(await restore_points.live_status(p),
                            headers={"Cache-Control": "no-store"})

    # THE AT HOME PANEL's plaintext-copy routes (src/orchestrator/plaintext_copy.py has the design):
    # the operator's choice, the encrypted backup of the old NAS copy as a stream of lines, and its
    # removal after a second confirm. Loopback-only like the key routes (`_envelope_guard`): one of
    # them removes 280 GB. There is deliberately NO route for the rebuild probe: it writes into
    # ~/.claude/projects and spends a model call, so it stays a command at a terminal.
    async def _plaintext_target(p: asyncpg.Pool) -> tuple[dict[str, Any] | None, bytes | None, str]:
        from src.orchestrator.backup_settings import get_backup_settings
        from src.orchestrator.nas_first_offload import pick_target
        from src.orchestrator.restic_credential import ResticPasswordMissing, get_restic_password

        settings = await get_backup_settings(p)
        target, why = pick_target(settings.get("offload_targets") or [], None)
        if target is None:
            return None, None, f"{why}."
        try:
            return target, get_restic_password(), ""
        except ResticPasswordMissing:
            return None, None, "the backup repository's password could not be read."

    @app.get("/at-home/plaintext-copy")
    async def at_home_plaintext_state_route(request: Request) -> JSONResponse:
        """The recorded choice, the last proof that the backup holds everything, and the phrases
        removal asks for. Read-only."""
        from src.orchestrator import at_home, plaintext_copy

        if (denied := _envelope_guard(request)) is not None:
            return denied
        return _envelope_reply({
            "choice": plaintext_copy.read_choice(), "coverage": at_home.read_coverage(),
            "confirm": {"encrypt_then_remove": plaintext_copy.CONFIRM_REMOVE,
                        "delete": plaintext_copy.CONFIRM_DELETE}})

    @app.post("/at-home/plaintext-copy/choice")
    async def at_home_plaintext_choice_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """Record the operator's choice (`{choice: keep | encrypt_then_remove | delete}`) as an
        operator-authorized decision, and answer with the refreshed checklist."""
        from src.orchestrator import at_home, plaintext_copy

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        out = await plaintext_copy.record_choice(p, body.get("choice"))
        if "error" in out:
            return _envelope_reply(out)
        return _envelope_reply({**out, "at_home": at_home.checklist(await at_home.real_sources(p))})

    async def _plaintext_stream(p: asyncpg.Pool, which: str, confirm: object = None) -> Any:
        from src.orchestrator import plaintext_copy
        from src.orchestrator.at_home_nas import stream_nas

        async def runner(say: Any) -> int:
            target, password, why = await _plaintext_target(p)
            if target is None or password is None:
                say(f"STOPPED: {why}")
                return 1
            deps = plaintext_copy.real_deps()
            if which == "encrypt":
                return await plaintext_copy.encrypt(target, password, deps, say=say)
            rc = await plaintext_copy.remove(target, password, deps, confirm=confirm, say=say)
            if rc == 0:
                await plaintext_copy.close_thread(p)
            return rc

        return StreamingResponse(stream_nas(runner), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store"})

    @app.post("/at-home/plaintext-copy/encrypt")
    async def at_home_plaintext_encrypt_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> Any:
        """Back the old plaintext NAS copy up into the restic repository (on the NAS, over ssh,
        home LAN only) and prove it holds every file; streams one JSON line per step and about
        every 15 seconds of progress. Needs the recorded choice `encrypt_then_remove`. Run it
        again after a stop: it resumes."""
        if (denied := _envelope_guard(request)) is not None:
            return denied
        return await _plaintext_stream(p, "encrypt")

    @app.post("/at-home/plaintext-copy/remove")
    async def at_home_plaintext_remove_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> Any:
        """Remove the old plaintext NAS copy: `{confirm}` must be the phrase for the recorded
        choice (see GET /at-home/plaintext-copy). Under `encrypt_then_remove` it re-proves, just
        now, that nothing is only in the copy; under `delete` it needs the typed phrase."""
        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return await _plaintext_stream(p, "remove", body.get("confirm"))

    # THE TIME MACHINE's routes (src/orchestrator/time_machine_console.py): open a past moment in
    # a throwaway database, browse it read-only, and restore ONE item from it into the live graph.
    # Operator-only like the key routes: loopback, no-store, hand-parsed bodies, a sentence for
    # every error, and no agent tool for any of it. `apply` is the only write.
    def _tm_guard(request: Request) -> JSONResponse | None:
        host = request.client.host if request.client else ""
        if host in ("127.0.0.1", "::1", "localhost", "testclient"):
            return None
        return _envelope_reply({"error": "the time machine only answers on the machine it "
                                         "runs on"}, 403)

    @app.get("/time-machine/moments")
    async def time_machine_moments_route(request: Request) -> JSONResponse:
        """The past moments that can be opened, newest first."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.moments())

    @app.get("/time-machine/status")
    async def time_machine_status_route(request: Request) -> JSONResponse:
        """The open throwaway (state, plain text, time left) or null. Poll this."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.status())

    @app.post("/time-machine/start")
    async def time_machine_start_route(request: Request) -> JSONResponse:
        """`{moment, at?}` (a moment id; `at` is the time to open, for a point-in-time moment):
        begin opening it. Answers at once; the restore runs on its
        own for about two minutes, so poll /time-machine/status."""
        from src.orchestrator import time_machine_console as tmc

        if (denied := _tm_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(await tmc.start(body.get("moment"), body.get("at")))

    @app.post("/time-machine/extend")
    async def time_machine_extend_route(request: Request) -> JSONResponse:
        """Add one more two hours to the open throwaway. Once only."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.extend())

    @app.post("/time-machine/teardown")
    async def time_machine_teardown_route(request: Request) -> JSONResponse:
        """Remove the throwaway and everything it made."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.teardown())

    @app.get("/time-machine/browse/types")
    async def time_machine_types_route(request: Request) -> JSONResponse:
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.types())

    @app.get("/time-machine/browse/objects")
    async def time_machine_objects_route(
        request: Request, type: str | None = None, q: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> JSONResponse:
        """Objects of that moment, newest first; `q` searches (literal, case blind)."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(
            await tmc.objects(type_=type, q=q, limit=limit, offset=offset))

    @app.get("/time-machine/browse/object/{ref}")
    async def time_machine_object_route(ref: str, request: Request) -> JSONResponse:
        """One object: its assertions (the superseded ones marked) and links both ways. `ref`
        is a uuid, a hex id prefix (6+), or the exact canonical."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(await tmc.detail(ref))

    @app.get("/time-machine/browse/sessions")
    async def time_machine_sessions_route(
        request: Request, q: str | None = None, limit: int = 50, offset: int = 0,
    ) -> JSONResponse:
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(
            await tmc.sessions(q=q, limit=limit, offset=offset))

    @app.get("/time-machine/browse/session/{anchor_sid}/lines")
    async def time_machine_lines_route(
        anchor_sid: str, request: Request, tail: int = 100, harness: str = "claude-code",
    ) -> JSONResponse:
        """The last `tail` lines (max 1000) of one stored session, decrypted for reading."""
        from src.orchestrator import time_machine_console as tmc

        return _tm_guard(request) or _envelope_reply(
            await tmc.lines(anchor_sid, tail=tail, harness=harness))

    @app.post("/time-machine/plan")
    async def time_machine_plan_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """`{ref}`: what restoring that item would do. Writes nothing. Carries a `digest`."""
        from src.orchestrator import time_machine_console as tmc

        if (denied := _tm_guard(request)) is not None:
            return denied
        return _envelope_reply(await tmc.plan(p, (await _envelope_body(request)).get("ref")))

    @app.post("/time-machine/apply")
    async def time_machine_apply_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """`{ref, digest, resolutions?, links?, note?}`: restore that item as the operator.
        `digest` is the one the plan showed; `resolutions` maps each conflict to keep or
        restore (default keep); `links` lists the planned links to bring back (default all)."""
        from src.orchestrator import time_machine_console as tmc

        if (denied := _tm_guard(request)) is not None:
            return denied
        return _envelope_reply(await tmc.apply(p, await _envelope_body(request)))

    @app.get("/soul-key/status")
    async def soul_key_status_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """Return the status of the encryption key that protects the data
        store: whether a key exists, which backend holds it, and its
        filesystem path. Never returns the key material itself."""
        from src.orchestrator.soul_key import soul_key_status

        return await soul_key_status(p)

    @app.post("/soul-key/init")
    async def soul_key_init_route(body: SoulKeyInitBody) -> dict[str, Any]:
        """Create the encryption key that protects the data store. This is a
        one-time setup step and fails if a key already exists. Set
        `restart: true` to restart the dependent services automatically once
        the key is created."""
        from src.cli import _SOUL_KEY_RESTART_UNITS, _real_restart_services
        from src.ingest.soul_crypto import soul_key_init

        out = soul_key_init(
            owner=body.owner, path=body.path, backend=body.backend,
            print_recovery=body.print_recovery)
        if "error" in out:
            return out
        out["restart_units"] = _SOUL_KEY_RESTART_UNITS
        restart_cmd = f"systemctl --user restart {' '.join(_SOUL_KEY_RESTART_UNITS)}"
        if body.restart:
            code, log = await _real_restart_services(_SOUL_KEY_RESTART_UNITS)
            out["restarted"] = code == 0
            out["restart_hint"] = (
                f"`{restart_cmd}` -> exit {code}" + (f": {log.strip()}" if code else ""))
        else:
            out["restarted"] = False
            out["restart_hint"] = (
                f"The key was created, but the osiris-mcp and osiris-worker services "
                f"will not see it until they restart. Run `{restart_cmd}`, or call "
                f"this endpoint again with restart: true.")
        return out

    @app.post("/soul-key/rotate")
    async def soul_key_rotate_route(
        body: SoulKeyRotateBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Rotate the encryption key: generate a new key and re-encrypt
        existing data under it. Call again with `finish: true` to remove the
        previous key once the rotation is confirmed complete."""
        from src.orchestrator.soul_key import soul_key_rotate

        return await soul_key_rotate(
            p, finish=body.finish, print_recovery=body.print_recovery)

    @app.post("/soul-key/restore-drill")
    async def soul_key_restore_drill_route(
        body: SoulKeyRestoreDrillBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Run a restore drill against one or more backup repositories to
        confirm the current key can decrypt existing backups. Makes no
        changes."""
        from src.orchestrator.soul_key import soul_key_restore_drill

        return await soul_key_restore_drill(p, repo_url=body.repo_url)

    # THE ENCRYPT-EXISTING ROUTE (the readiness stepper's "existing data encrypted"
    # step's own action): scripts/osiris_encrypt_soul_lines.py --apply, over HTTP,
    # real writes. The whole migration runs inside this one call (batched
    # internally, see soul_key_encrypt_existing's own docstring); the returned
    # counts are the progress readout, same report the CLI script prints.
    @app.post("/soul-key/encrypt-existing")
    async def soul_key_encrypt_existing_route(
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Encrypt every soul-store row still stored in plain text under the
        current encryption key. Refuses if no key is set up yet."""
        from src.orchestrator.soul_key import soul_key_encrypt_existing

        return await soul_key_encrypt_existing(p)

    # THE BROWSER RECOVERY MATERIAL ENDPOINTS: NEW routes only, no edits to the
    # soul-key routes above; see
    # src/orchestrator/soul_key_recovery_material.py's own module docstring for the
    # full design. Same OPERATOR-ONLY AUTHORITY LAW the key endpoints above state
    # (console is localhost, the operator's own hands); no MCP tool for any of this
    # either, same reason.
    @app.post("/soul-key/recovery-material")
    async def soul_key_recovery_material_route(
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Issue recovery material for enrolling a browser-based recovery
        credential. This is the first step in registering a hardware
        security key or platform authenticator as a way to recover the
        encryption key."""
        from src.orchestrator.soul_key_recovery_material import issue_recovery_material

        return await issue_recovery_material(p)

    @app.post("/soul-key/recovery-material/complete")
    async def soul_key_recovery_material_complete_route(
        body: SoulKeyRecoveryMaterialCompleteBody,
    ) -> dict[str, Any]:
        """Complete browser-based recovery enrollment by submitting the
        wrapped key material the browser produced, using the token issued by
        the recovery-material request."""
        from src.orchestrator.soul_key_recovery_material import write_recovery_blob

        return write_recovery_blob(
            token=body.token, credential_id=body.credential_id, salt=body.salt,
            wrapped_key=body.wrapped_key, key_fingerprint=body.key_fingerprint,
            rp_id=body.rp_id)

    @app.get("/soul-key/recovery-blob")
    async def soul_key_recovery_blob_route(
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Return the stored recovery blob needed to recover the encryption
        key using a previously enrolled browser credential."""
        from src.orchestrator.soul_key_recovery_material import read_recovery_blob

        return await read_recovery_blob(p)

    @app.post("/soul-key/recover-from-browser")
    async def soul_key_recover_from_browser_route(
        body: SoulKeyRecoverFromBrowserBody,
    ) -> dict[str, Any]:
        """Complete key recovery using the raw key a browser unwrapped
        locally from an enrolled recovery credential."""
        from src.orchestrator.soul_key_recovery_material import recover_from_browser

        return recover_from_browser(
            raw_key_b64=body.raw_key, key_fingerprint=body.key_fingerprint,
            resolved_path=body.resolved_path, backend=body.backend)

    # THE ENVELOPE PANEL'S ROUTES (src/orchestrator/envelope_console.py has the design and
    # where each secret lives): who the soul key is sealed to, the per-recipient drill, adding
    # and removing a
    # recipient, and the at-home checklist. Same OPERATOR-ONLY AUTHORITY LAW as every /soul-key*
    # route, plus a loopback check, because these answer with a recovery code or change who can
    # open the key. A security key's touch happens in the browser; the PRF output it makes (the
    # recipient's wrapping secret) and a typed recovery code arrive in the BODY and are parsed by
    # hand: FastAPI's own validation errors echo the request body, which here is a secret. Every
    # response is `Cache-Control: no-store`, an error is `{"error": "<sentence>"}`.
    def _envelope_reply(payload: dict[str, Any], status: int = 200) -> JSONResponse:
        if "error" in payload and status == 200:
            status = 404 if str(payload["error"]).startswith("no recipient") else 400
        return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store"})

    def _envelope_guard(request: Request) -> JSONResponse | None:
        from src.api.read_guard import from_this_machine

        h = request.headers
        if from_this_machine(
                request.client.host if request.client else "", h.get("host"), h.get("origin"),
                h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
                page_load_ok=request.method in ("GET", "HEAD")):
            return None
        return _envelope_reply(
            {"error": "the key panel only answers on the machine it runs on"}, 403)

    async def _envelope_body(request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 - a malformed body is a plain sentence, never its text
            return {}
        return body if isinstance(body, dict) else {}

    @app.get("/soul-key/envelope")
    async def soul_key_envelope_route(request: Request) -> JSONResponse:
        """Who the soul key is sealed to, when each last proved it opens the key and the
        envelope's own structural check. Read-only: nothing is opened."""
        from src.orchestrator import envelope_console

        return _envelope_guard(request) or _envelope_reply(envelope_console.state())

    @app.get("/soul-key/envelope/{recipient_id}/challenge")
    async def soul_key_envelope_challenge_route(
        recipient_id: str, request: Request,
    ) -> JSONResponse:
        """What the browser needs to evaluate one recipient's key, with a single-use token."""
        from src.orchestrator import envelope_console

        return _envelope_guard(request) or _envelope_reply(
            envelope_console.challenge(recipient_id))

    @app.post("/soul-key/envelope/{recipient_id}/drill")
    async def soul_key_envelope_drill_route(
        recipient_id: str, request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """Prove one recipient opens the key, with the answer the person gave in the body
        (`{nonce, prf}` for a security key, `{nonce, code}` for a recovery code)."""
        from src.orchestrator import envelope_console

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(await envelope_console.drill(
            p, recipient_id, nonce=body.get("nonce"), prf=body.get("prf"),
            code=body.get("code")))

    @app.post("/soul-key/envelope/add-code")
    async def soul_key_envelope_add_code_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """Seal the key to a new recovery code, after a proof (`proof`: the touch of a security
        key already in it, or one of its codes). The code is in this response ONCE and stored
        nowhere."""
        from src.orchestrator import envelope_console

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(await envelope_console.add_code(
            body.get("label"), body.get("proof"), p))

    @app.post("/soul-key/envelope/add-key/begin")
    async def soul_key_envelope_add_key_begin_route(request: Request) -> JSONResponse:
        """Options for the browser to create a new credential with the PRF extension, and a
        single-use token."""
        from src.orchestrator import envelope_console

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(envelope_console.add_key_begin(body.get("label")))

    @app.post("/soul-key/envelope/add-key/finish")
    async def soul_key_envelope_add_key_finish_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """Seal the key to the credential the browser created, after a proof:
        `{token, credential_id, prf, proof}`."""
        from src.orchestrator import envelope_console

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(await envelope_console.add_key_finish(
            body.get("token"), body.get("credential_id"), body.get("prf"), body.get("proof"), p))

    @app.post("/soul-key/envelope/remove")
    async def soul_key_envelope_remove_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """Remove one recipient (never the last, never the last security key unless told), after
        the same proof as an add. Removing does not revoke a copy already taken: only rotating the
        key does."""
        from src.orchestrator import envelope_console

        if (denied := _envelope_guard(request)) is not None:
            return denied
        body = await _envelope_body(request)
        return _envelope_reply(await envelope_console.remove(
            body.get("recipient"), allow_no_hardware=body.get("allow_no_hardware") is True,
            proof=body.get("proof"), pool=p))

    @app.get("/soul-key/at-home")
    async def soul_key_at_home_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> JSONResponse:
        """What waits only on the operator being there: the same checklist `osiris at-home
        --json` prints. Read-only."""
        from src.orchestrator import at_home

        if (denied := _envelope_guard(request)) is not None:
            return denied
        return _envelope_reply(at_home.checklist(await at_home.real_sources(p)))

    # THE RESTIC-KEY STATUS ROUTE (the Settings pane's own Readiness section): a
    # genuinely thin endpoint. No REST route existed at all for `osiris
    # restic-key status`'s own facts before this (only the CLI, src/cli.py's own
    # cmd_restic_key). Same OPERATOR-ONLY AUTHORITY LAW the key endpoints above
    # state (console is localhost, the operator's own hands); NEVER the password
    # bytes themselves, restic_key_status's own docstring guarantee.
    @app.get("/restic-key/status")
    async def restic_key_status_route() -> dict[str, Any]:
        """Return the status of the backup encryption credential used by the
        backup tool: whether a credential exists and which backend holds it.
        Never returns the credential itself."""
        from src.ingest.soul_crypto import soul_key_recovery_facts
        from src.orchestrator.restic_credential import restic_key_status

        out = restic_key_status()
        # the backup password also rides inside the security-key recovery enrollment
        out["recovery_wrapped"] = soul_key_recovery_facts()["restic_wrapped"]
        return out

    # THE RESTIC-KEY INIT ROUTE: matches the console's own GUI parity goal of doing
    # every key/backup operation from the browser, not just the CLI. Mirrors `osiris
    # restic-key init` exactly (same restic_credential.restic_key_init, same custody
    # chain, same refusal when a credential already exists, same receipt shape). Same
    # OPERATOR-ONLY AUTHORITY LAW as every other /soul-key* and /restic-key* route.
    @app.post("/restic-key/init")
    async def restic_key_init_route(body: ResticKeyInitBody) -> dict[str, Any]:
        """Create the backup encryption credential used by the backup tool.
        Fails if a credential already exists."""
        from src.orchestrator.restic_credential import restic_key_init

        return restic_key_init(path=body.path, backend=body.backend)

    # THE OFFLOAD-RUNNER TICK ROUTE: the SAME tick `osiris-offload.timer`'s own
    # ExecStart runs (`run_offload_tick`), on demand from the console's own "Run
    # offload now" button. Bounded (every restic call underneath carries its own
    # subprocess timeout), never blocks on an absent target, never fails the caller,
    # same behavior the timer's own tick already holds.
    # No `because`/`actor` to carry: this EXECUTES the already-configured targets,
    # it never reconfigures anything (the CLI's own cmd_offload_runner carries
    # neither either); the write route that DOES need `because` is /backup-settings
    # itself (offload_targets), already gated there.
    @app.post("/offload-runner/tick")
    async def offload_runner_tick_route(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """Run one offload cycle immediately against the currently
        configured offload targets. Does not change configuration; configure
        targets with POST /backup-settings."""
        from src.orchestrator.offload_runner import run_offload_tick

        return await run_offload_tick(p)

    # THE DEPLOY-STATUS ROUTE: no read endpoint existed for "deploy snapshot sha vs
    # deployed.sha" before this; see
    # src/orchestrator/deploy_status.py's own module docstring for the full design.
    @app.get("/deploy-status")
    async def deploy_status_route() -> dict[str, Any]:
        """Return the currently deployed build compared with the latest
        available build, so a caller can tell whether a deploy is
        pending."""
        from src.orchestrator.deploy_status import get_deploy_status

        return await get_deploy_status()

    # THE FIRST-RUN STEPPER'S OWN ROUTE (readiness.py's module docstring): a thin
    # assembly over facts every other route here already exposes separately
    # (soul-key status, restic-key status, backup settings' own offload targets with
    # their live presence already attached, the offload runner's receipts, the
    # restore-drill's own receipts), plus one live systemctl check this route alone
    # needs (whether osiris-mcp/osiris-worker have actually restarted since the key
    # was minted -- `soul_key.py` stays pool-and-filesystem only, on purpose, so this
    # lives here instead). readiness.compute_readiness_steps does the actual
    # ordering/flag logic, unit-tested with synthetic inputs, no DB, no systemctl.
    @app.get("/readiness")
    async def readiness_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """Return the first-run stepper's ordered step list: what's done, what's
        missing, what needs attention, and which step to act on next. Several seconds of
        process and file reads, so done once and kept ready (see warm_cache.py)."""
        from src.missing import capabilities, full_adds, words_only

        got = await request.app.state.warm.get("readiness", lambda: _readiness_steps(p))
        # what this install can do, yes or no each, so the page offers only what can work
        can = await asyncio.to_thread(capabilities, get_settings().redis_url)
        return {**got, "can": can, "full_adds": await asyncio.to_thread(full_adds, can),
                "words_only": await asyncio.to_thread(words_only, can)}

    async def _readiness_steps(p: asyncpg.Pool) -> dict[str, Any]:
        from src.orchestrator.backup_settings import get_backup_settings
        from src.orchestrator.offload_runner import offload_receipts
        from src.orchestrator.readiness import compute_readiness_steps
        from src.orchestrator.restic_credential import restic_key_status
        from src.orchestrator.soul_key import restore_drill_receipts, soul_key_status

        soul_key = await soul_key_status(p)
        restic_key = await asyncio.to_thread(restic_key_status)
        settings = await get_backup_settings(p)
        receipts = await asyncio.to_thread(offload_receipts)
        offload_targets = [dict(t, **receipts.get(t.get("name"), {}))
                          for t in settings.get("offload_targets", [])]
        services_restarted = await _services_restarted_since_key(
            soul_key.get("created_age_seconds") if soul_key.get("present") else None)
        from src.orchestrator.offload_staleness import stale_offload_targets
        from src.orchestrator.settings_service import settings_with_overlay

        overlay = await settings_with_overlay(p)
        stale_days = int(overlay.osiris_offload_stale_days)
        stale = stale_offload_targets(
            settings.get("offload_targets", []), receipts, now=datetime.now(UTC),
            stale_days=stale_days) if stale_days > 0 else []
        from src.orchestrator.wal_backlog import wal_backlog

        try:
            backlog: dict[str, Any] | None = await asyncio.to_thread(wal_backlog)
        except Exception:  # noqa: BLE001 - an unreadable vault must not fail the stepper
            backlog = None
        from src.orchestrator.seats import roster as seat_roster

        try:
            roster_rows = (await seat_roster(p))["seats"]
            untrusted = sorted({d for r in roster_rows for d in r["workspace_trust"]["untrusted"]})
            captured = [{"seat": r["seat"], **r["captured"]} for r in roster_rows
                        if r.get("captured")]
        except Exception:  # noqa: BLE001 - the stepper never fails over this extra
            untrusted, captured = [], []
        steps = compute_readiness_steps(
            soul_key=soul_key, restic_key=restic_key, offload_targets=offload_targets,
            restore_drill_receipts=await asyncio.to_thread(restore_drill_receipts),
            services_restarted=services_restarted, stale_offload=stale,
            stale_days=stale_days, wal_backlog=backlog,
            wal_limit_gb=int(overlay.osiris_wal_backlog_gb),
            untrusted_workspaces=untrusted, captured_seats=captured)
        from src.orchestrator.disk_brake import brake_state

        try:
            storage_brake = await brake_state(p)
        except Exception as exc:  # noqa: BLE001 - the stepper never fails over this extra
            storage_brake = {"error": str(exc)}
        return {"steps": steps, "storage_brake": storage_brake}

    # THE REPAIRS PANEL'S OWN REST ENDPOINT: mirrors the `backfill` MCP tool and the
    # `osiris backfill` CLI command one-for-one, all three calling
    # orchestrator.backfill.run_backfill, never one wrapping another. A dry-run request
    # (the panel's own default) is never authority-gated (read-only, no write); an
    # apply request (`dry_run=False`) runs `check_apply_authority` first, the same
    # operator_or_ruling shape /settings' own write route uses, PLUS the
    # operator_charter carve-out (refused here regardless of caller authority, never
    # merely hidden in the UI; see that function's own docstring).
    @app.post("/backfill")
    async def backfill_route(
        body: BackfillBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        from src.orchestrator.backfill import (
            BACKFILL_TARGETS,
            check_apply_authority,
            run_backfill,
        )

        if body.target not in BACKFILL_TARGETS:
            return {"error": f"unknown target {body.target!r}",
                    "valid_targets": sorted(BACKFILL_TARGETS)}
        if not body.dry_run:
            auth_error = await check_apply_authority(
                p, body.target, actor="analyst:operator", ruling=body.ruling,
                surface="ui")
            if auth_error:
                return {"error": auth_error}
            because = (body.because or "").strip()
            if not because:
                return {"error": "because is required to apply: a backfill write is "
                                 "testimony, same discipline every other repair route "
                                 "in this house holds"}
        return await run_backfill(
            p, body.target, actor="analyst:operator", dry_run=body.dry_run,
            because=body.because or None, only_bases=body.only_bases)

    @app.get("/proposals")
    async def proposals_pending(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """The miner's pending proposals, numbered soonest-to-lapse first (the same list
        `osiris proposals` prints). A read: nothing is judged here."""
        from src.orchestrator.proposal_queue import pending
        items = await pending(p)
        return {"count": len(items), "items": items}

    @app.post("/proposals/judge")
    async def proposals_judge(
        body: ProposalJudgeBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """ACCEPT or REJECT proposals from the desk. The human's own click, signed
        analyst:operator, through the existing proposal accept/reject action (same audit
        trail and refusals as `osiris proposals` and the MCP tool). Acts on stable proposal
        refs, never list positions, so a list that changed since it was drawn cannot make a
        click land on a different proposal."""
        from src.orchestrator.proposal_queue import judge
        if body.decision not in ("accept", "reject"):
            return {"error": "decision must be accept or reject"}
        results = await judge(p, "analyst:operator", body.decision, body.refs[:200],
                              reason=body.reason)
        return {"decision": body.decision, "results": results,
                "done": sum(1 for r in results if r["ok"]), "asked": len(results),
                "by": "operator"}

    @app.post("/proposals/reopen")
    async def proposals_reopen(
        body: ProposalReopenBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """UNDO a rejection from the desk: the human's own click, signed analyst:operator,
        through proposals.reopen (same supersession path as the rejection; the history stays
        and the rejection's reason is marked withdrawn)."""
        from src.orchestrator.proposal_queue import reopen_one
        res = await reopen_one(p, "analyst:operator", body.ref, body.reason)
        return {"ok": res["ok"], "ref": body.ref, "by": "operator",
                **({"error": res["error"]} if "error" in res else {})}

    @app.post("/act")
    async def act(body: ActBody, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """THE GENERIC ACTION-BINDING INVOCATION: any composition-rendered row carrying
        `_action` fires here through ONE shared route, instead of one bespoke endpoint
        per verb family (/threads/triage, /desk/settle). Same write-safety those two
        already established, just no longer per-route: `action` is looked up in a
        CLOSED registry (actions.ACTION_VERBS), an unknown name refuses, never falls
        through to anything dynamic; each registry entry reads only its own named
        `args` keys and hardcodes `source="analyst:operator"` itself: this route never
        trusts the request body for WHO is acting, only WHAT."""
        from src.api.actions import ACTION_VERBS
        verb = ACTION_VERBS.get(body.action)
        if verb is None:
            return {"error": f"unknown action {body.action!r}: "
                             f"must be one of {sorted(ACTION_VERBS)}"}
        return await verb(p, body.args)

    # ---- the shared console cursor (real-time Claude/front sync) -------------
    @app.get("/home", response_model=None)
    async def home_route(
        request: Request, since: datetime | None = None, happened: bool = True,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Running sessions, what is stopped until the operator acts, and what happened since
        `since` (see orchestrator/home.py). Read-only, and private: this console on this
        machine only, since it carries what agents say and what is waiting on the operator.
        `happened=no` leaves out what happened: the agent list shows none of it."""
        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        # read every few seconds by every open tab: the part that is the same for every reader is
        # kept ready once for all of them (see warm_cache.py), so a reader with a 'since' of their
        # own (what they have not seen yet) does not make it cold; only `happened` is theirs
        return await _warm_home(p, since, with_happened=happened)

    @app.get("/first-day")
    async def first_day_route(
        request: Request, agent: str | None = None, stamp: str | None = None,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """The Agents page of an install with no seats: the programs that worked here and what
        they wrote (see orchestrator/first_day.py). {"small": false} on a large installation.
        `no_map`, on either, is why this install cannot draw the map; not there where it can."""
        import json

        from src.missing import no_map
        from src.orchestrator.first_day import read_first_day

        s = get_settings()
        if await p.fetchval("SELECT EXISTS (SELECT 1 FROM links WHERE type='holds')"):
            # one cheap look: a large installation never asks again
            return {"small": False, **({"no_map": why} if (why := no_map()) else {})}
        from src.orchestrator.disk_warning import current as disk_warning

        # it may ask Docker, up to three seconds: beside the loop, or every other page waits too.
        # Shown at the top; in the stamp, so a page that is already up to date still hears of it
        full_soon = await asyncio.to_thread(disk_warning)
        mark = json.dumps(await graph_watermark(p), sort_keys=True, default=str) + (
            f"|{full_soon}" if full_soon else "")
        if stamp == mark:
            return {"unchanged": True}   # nothing written since the page last read: no list query
        got = await read_first_day(
            p, mcp_url=f"http://{s.osiris_mcp_host}:{s.osiris_mcp_port}/mcp", agent=agent)
        return {**got, "stamp": mark, **({"disk": full_soon} if full_soon else {}),
                **({"no_map": why} if (why := no_map()) else {})}

    @app.get("/resolve")
    async def resolve_ref_route(ref: str, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, str]:
        """The whole id of a decision or promise named by its first characters (old records hold
        only the beginning of the id of the one that replaced them); 404 for none or several."""
        import re

        if not re.fullmatch(r"[0-9a-f-]{8,36}", ref):
            raise HTTPException(404, "not an id")
        rows = await p.fetch(
            "SELECT id FROM objects WHERE type IN ('Decision', 'Thread') "
            "AND id::text LIKE $1 || '%' LIMIT 2", ref)
        if len(rows) != 1:
            raise HTTPException(404, "no single match")
        return {"id": str(rows[0]["id"])}

    @app.get("/first-day/item")
    async def first_day_item_route(ref: str, p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """One entry of the first-day page in full (see orchestrator/first_day.py)."""
        from src.orchestrator.first_day import read_item

        return await read_item(p, ref)

    @app.get("/global")
    async def global_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """The bar at the bottom of every page: agents working and idle, what needs the operator,
        unread letters, the plan's use, the last backup and the last copy off this computer, and
        which services are down. Each part on its own (see orchestrator/global_bar.py); one that
        cannot be read says so. Kept ready for every open tab (see warm_cache.py)."""
        from src.orchestrator.global_bar import read_global
        from src.orchestrator.needs import read_needs

        async def needs() -> dict[str, Any]:
            # the one "needs you" figure, kept ready for every reader (see needs.py)
            return await request.app.state.warm.get(  # type: ignore[no-any-return]
                "needs", lambda: read_needs(p, children=False, home=_kept_home))

        got = await request.app.state.warm.get("global", lambda: read_global(
            p, needs=needs, list_sessions=_listed_lately))
        # which build is running now, from memory: an open tab older than this offers to reload
        return {**got, "build": request.app.state.build}

    @app.post("/home/visit")
    async def home_visit_route(body: VisitBody) -> dict[str, bool]:
        """The page the operator just opened, noted in a local file."""
        from src.orchestrator.home import record_visit

        await asyncio.to_thread(record_visit, body.page)
        return {"noted": True}

    def _home_guard(request: Request, *, reading: bool = False) -> JSONResponse | None:
        """These speak to agents as the operator, so only a page of this console on this
        machine may call them: another site open in the same browser could otherwise post here.
        A `reading` call (a GET of private text, which the ReadGuard middleware already covers)
        has no body to type-check; a post must also say it is JSON."""
        from src.api.read_guard import from_this_machine

        h = request.headers
        ok = from_this_machine(
            request.client.host if request.client else "", h.get("host"), h.get("origin"),
            h.get("sec-fetch-site"), h.get("sec-fetch-mode"), h.get("sec-fetch-dest"),
            page_load_ok=reading)
        if ok and (reading or h.get("content-type", "").startswith("application/json")):
            return None
        return JSONResponse({"ok": False, "detail": "This only works from the console, on the "
                             "machine it runs on."}, status_code=403)

    async def _conversation_of(
        job: str, helper: str | None = None,
    ) -> tuple[dict[str, Any], Path] | JSONResponse:
        from src.orchestrator import agent_status, conversation

        state = await asyncio.to_thread(conversation.find_job, job)
        if state is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        if helper is not None:
            found = await asyncio.to_thread(agent_status.helper_transcript, state, helper)
            if found is None:
                return JSONResponse({"ok": False, "detail": "There is no such helper."},
                                    status_code=404)
            return state, found[0]
        path = await asyncio.to_thread(conversation.find_transcript, state)
        if path is None:
            return JSONResponse({"ok": False, "detail": "This session has no conversation "
                                 "recorded on this machine."}, status_code=404)
        return state, path

    @app.get("/sessions/{job}/commands", response_model=None)
    async def session_commands_route(
        job: str, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """The slash commands this session takes, for the message box to offer. Names and one
        line each, never a file's text. Private: this machine, this console only."""
        from src.orchestrator import conversation, slash

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        if state is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        return await asyncio.to_thread(slash.for_session, state)

    @app.get("/sessions/{job}/conversation", response_model=None)
    async def session_conversation_route(
        job: str, request: Request, limit: int = 60, before: str | None = None,
        helper: str | None = None, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One page of a session's conversation, newest page first (orchestrator/conversation.py
        has the shape). Private: this machine, this console only."""
        from src.orchestrator import agent_status, conversation, pasted

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job, helper)
        if isinstance(found, JSONResponse):
            return found
        state, path = found
        try:
            cursor = conversation.parse_cursor(before)
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)

        def read() -> dict[str, Any]:
            page = conversation.read_page(
                path, before=cursor, limit=limit, intent=str(state.get("intent") or ""),
                helper=helper is not None)
            return page | {"items": pasted.with_names(page["items"])}

        async def described() -> dict[str, Any]:
            """The same row Home has, from the reading that is kept ready: the words of the
            conversation do not wait for a list of all sessions that was read a moment ago."""
            home = request.app.state.warm.ready("home-core")
            row = next((s for s in (home or {}).get("sessions", []) if s["id"] == job), None)
            return conversation.describe(state, row) if row else await conversation.header(
                p, job, state, _listed)

        page, head = await asyncio.gather(asyncio.to_thread(read), described())
        about = (await asyncio.to_thread(agent_status.helper_facts, state, helper)
                 if helper else None)
        await _mark_not_delivered(p, page["items"])
        return {**head, **page, **({"helper_info": about} if about else {})}

    @app.get("/seats/{seat}/conversation", response_model=None)
    async def seat_conversation_route(
        seat: str, request: Request, limit: int = 60, before: str | None = None,
        agent: str | None = None, after: str | None = None,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One page of the conversation of an agent that does not run, read from its file or from
        Osiris's own store, newest first, the cursor going on into the session before
        (orchestrator/inside.py). Reading starts nothing. Private: this machine, this console."""
        from src.orchestrator import inside

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        try:
            inside.parse_joint(before)
            inside.parse_joint(after)
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)
        sessions = await inside.seat_sessions(p, seat)
        if after is not None:          # reading on, towards the newest
            more = await inside.seat_forward(p, seat, after=after, limit=limit, sessions=sessions)
            if more is None:
                return JSONResponse(
                    {"ok": False, "detail": "That place is not in this conversation."},
                    status_code=404)
            return more
        if agent and not before:       # one generation's own place: its newest session
            before = inside.start_of(sessions, agent) or before
        page = await inside.seat_page(p, seat, before=before, limit=limit, sessions=sessions)
        if page is None:
            return JSONResponse(
                {"ok": False, "detail": "Osiris has no conversation of this agent to show: no "
                 "session is linked to it, and none was found in its folder.",
                 "seat": seat}, status_code=404)
        return {**page, "last_at": inside.last_at(sessions)}

    @app.post("/seats/{seat}/conversation/find", response_model=None)
    async def seat_conversation_find_route(
        seat: str, request: Request, body: SeatFindBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One piece of a search through the conversation of an agent that does not run, over all
        its sessions (orchestrator/inside.py). The words travel in the body, never in the address.
        Private: this machine, this console only."""
        from src.orchestrator import inside

        if (denied := _home_guard(request, reading=False)) is not None:
            return denied
        return await inside.find(p, seat, body.q, body.next)

    @app.get("/sessions/{job}/own", response_model=None)
    async def session_own_route(
        job: str, request: Request, before: str,
    ) -> dict[str, Any] | JSONResponse:
        """The person's newest own message before this place, `own`, or None (orchestrator/
        own_last.py). Private: this machine, this console only."""
        from src.orchestrator import conversation, own_last, pasted

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job)
        if isinstance(found, JSONResponse):
            return found
        state, path = found
        try:
            cursor = conversation.parse_cursor(before) or 0
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)
        own = await asyncio.to_thread(
            own_last.newest_own, path, cursor, str(state.get("intent") or ""))
        return {"own": pasted.with_names([own])[0] if own else None}

    @app.post("/find/conversations", response_model=None)
    async def find_conversations_route(
        body: TalkSearchBody, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """One piece of a search through what was said in conversations (talk_search.py).
        The words travel in the body, never in the address, so no access log holds them. Private:
        this machine, this console only, as the conversation page itself."""
        import threading

        from src.orchestrator import inside, talk_search

        if (denied := _home_guard(request, reading=False)) is not None:
            return denied
        pool = getattr(request.app.state, "pool", None)   # no database: the running ones only
        more = await inside.search_rows(pool) if pool is not None else []
        talk_search.begin(body.run)
        gone = threading.Event()

        async def watch() -> None:
            while not gone.is_set():
                if await request.is_disconnected():
                    gone.set()
                    return
                await asyncio.sleep(0.2)

        watcher = asyncio.create_task(watch())
        try:
            return await asyncio.to_thread(
                talk_search.search_piece, body.q, body.next, run=body.run, cancelled=gone,
                extra_rows=more)
        finally:
            watcher.cancel()

    @app.post("/sessions/{job}/helper/{helper}/say", response_model=None)
    async def helper_say_route(
        job: str, helper: str, request: Request, body: HelperSayBody,
    ) -> dict[str, Any] | JSONResponse:
        """The operator writes to a helper. The harness has no door to a helper but the agent that
        started it, so the words go to that agent, marked as the operator's and as meant for the
        helper, and it is asked to pass them on. Never claims more than the hand-over."""
        import time

        from src.orchestrator import agent_status, conversation
        from src.orchestrator.home_actions import send

        if (denied := _home_guard(request)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        found = (await asyncio.to_thread(agent_status.helper_transcript, state, helper)
                 if state is not None else None)
        if state is None or found is None:
            return JSONResponse({"ok": False, "detail": "There is no such helper."},
                                status_code=404)
        if not body.stop and not body.text.strip():
            return JSONResponse({"ok": False, "detail": "There is nothing to send."},
                                status_code=400)
        way = await asyncio.to_thread(agent_status.helper_way, state, helper)
        at = time.time()
        ok, detail = await send(job, agent_status.helper_words(
            found[1], helper, body.text, way, stop=body.stop), list_sessions=_listed,
            person=False)       # for the helper: never the answer to its agent's question
        return {"ok": ok, "detail": detail, "at": at}

    @app.get("/sessions/{job}/helper/{helper}/handoff", response_model=None)
    async def helper_handoff_route(
        job: str, helper: str, request: Request, since: float = 0,
    ) -> dict[str, Any] | JSONResponse:
        """Where words to a helper stand, read from the two records (agent_status.py)."""
        from src.orchestrator import agent_status, conversation

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        if state is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        return await asyncio.to_thread(agent_status.helper_handoff, state, helper, since)

    @app.get("/sessions/{job}/conversation/stream", response_model=None)
    async def session_conversation_stream(
        job: str, request: Request, after: str | None = None, helper: str | None = None,
        brief: bool = False,
    ) -> StreamingResponse | JSONResponse:
        """The same items as they happen, from the cursor a page gave as `latest`. `brief`: what
        there is now, and the end; the browser asks again after a second by itself, so a page
        that got no lasting connection (livestream.js) still hears everything."""
        from src.orchestrator import conversation, pasted

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job, helper)
        if isinstance(found, JSONResponse):
            return found
        state, path = found
        # a browser that reconnects a dropped stream keeps the old ?after= but says where it got
        # to in Last-Event-ID: that one wins, or everything since the page opened comes again
        resume = request.headers.get("last-event-id") or after
        try:
            start = conversation.parse_cursor(resume)
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)
        size = (await asyncio.to_thread(path.stat)).st_size
        if start is None:
            start = size
        intent = str(state.get("intent") or "")
        too_far = size - start > conversation.AFTER_REACH or start > size

        async def gen() -> AsyncIterator[str]:
            if too_far:
                # asked to replay more than a stream should: the page reloads its newest page
                yield "event: reset\ndata: {}\n\n"
                return
            if brief:
                yield "retry: 1000\n\n"
            cursor, looked, quiet, waiting, commands = start, -1, 0, {}, {}
            follow = conversation.follow_queue(path, intent, helper is not None)
            while (not request.app.state.shutting_down.is_set()
                   and not await request.is_disconnected()):
                try:
                    now = (await asyncio.to_thread(path.stat)).st_size
                except OSError:
                    return
                if now < cursor:
                    yield "event: reset\ndata: {}\n\n"
                    return
                events: list[tuple[str, dict[str, Any], int]] = []
                if now != looked:       # only its size is asked for while nothing is written
                    looked = now
                    events, cursor = await asyncio.to_thread(
                        conversation.events_after, path, cursor, intent, helper is not None,
                        follow)
                for kind, body, resume in events:
                    if kind == "item":
                        # once, when the message comes: a quiet stream reads no names
                        body, = await asyncio.to_thread(pasted.with_names, [body])
                        if body["tool"] is not None:
                            waiting[body["id"]] = body["tool"]["detail"]
                            commands[body["id"]] = body["tool"].get("command") or ""
                    elif kind == "sent":      # more is known of a message sent while it worked
                        kind = "update"
                        if "text" in body:
                            body, = await asyncio.to_thread(pasted.with_names, [body])
                    else:
                        call = body["id"]
                        # the same facts a reload gives: a test run's own summary, if it has one
                        ran = run_outcome(commands.pop(call, ""), body["ok"], body["text"])
                        body = {"id": call, "tool": {"ok": body["ok"], "detail": conversation._cut(
                            f"{waiting.pop(call)}\n\n{body['text']}" if call in waiting
                            else body["text"]), "ended": body.get("ended"),
                            "view": body.get("view", {}), **({"test": ran} if ran else {})}}
                    yield (f"id: {resume}\nevent: {kind}\n"
                           f"data: {_json.dumps(body, ensure_ascii=False)}\n\n")
                if brief:
                    return
                quiet = 0 if events else quiet + 1
                if quiet and quiet % 150 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.1)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    async def _files_answer(
        job: str, request: Request, read: Any,
    ) -> Any:
        from src.orchestrator import conversation

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        if state is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        path = await asyncio.to_thread(conversation.find_transcript, state)
        return await asyncio.to_thread(read, state, path)

    @app.get("/sessions/{job}/files", response_model=None)
    async def session_files_route(job: str, request: Request, tree: str = "") -> Any:
        """The folder this session works in now and what is changed there (orchestrator/
        session_files.py has the rules and the shapes). `tree`, here and below, is another
        worktree of the same repository. Read only; this console only."""
        from src.orchestrator import session_files

        return await _files_answer(
            job, request, lambda s, t: session_files.changes(s, t, tree=tree))

    async def _worktrees(request: Request, here: list[str]) -> dict[str, Any]:
        """The worktrees of the repositories these sessions work in, with every running agent that
        works in one of them."""
        from src.orchestrator import conversation, session_files

        try:
            rows = (await _kept_home(request.app.state.pool))["sessions"]
        except Exception:  # noqa: BLE001 - who else works there is a nicety, the list is not
            rows = []
        names = {str(r["id"]): str(r["name"]) for r in rows}
        up = [str(r["id"]) for r in rows if r["state"] not in ("finished", "stopped")]

        def read() -> dict[str, Any]:
            def worker(job: str) -> session_files.Worker | None:
                state = conversation.find_job(job)
                return None if state is None else (
                    job, names.get(job, job), state, conversation.find_transcript(state))

            return session_files.worktrees(
                [w for w in map(worker, here) if w], others=[w for w in map(worker, up) if w])

        return await asyncio.to_thread(read)

    @app.get("/sessions/{job}/files/worktrees", response_model=None)
    async def session_worktrees_route(job: str, request: Request) -> Any:
        """The worktrees of the repository this session works in: name, branch, who works there and
        how many files are not committed (orchestrator/session_files.py worktrees). Read only."""
        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        from src.orchestrator import conversation

        if await asyncio.to_thread(conversation.find_job, job) is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        return await request.app.state.warm.cached(
            ("worktrees", job), lambda: _worktrees(request, [job]), ttl=4.0)

    @app.get("/worktrees", response_model=None)
    async def project_worktrees_route(request: Request, project: str) -> Any:
        """The same for every repository the sessions of one project work in."""
        if (denied := _home_guard(request, reading=True)) is not None:
            return denied

        async def read() -> dict[str, Any]:
            rows = (await _kept_home(request.app.state.pool))["sessions"]
            return await _worktrees(
                request, [str(r["id"]) for r in rows if r["project"] == project])

        return await request.app.state.warm.cached(("worktrees-of", project), read, ttl=4.0)

    @app.get("/sessions/{job}/files/find", response_model=None)
    async def session_files_find_route(
        job: str, request: Request, q: str = "", tree: str = "",
    ) -> Any:
        """Files of that folder whose names hold every word of `q`, best first."""
        from src.orchestrator import session_files

        return await _files_answer(
            job, request, lambda s, t: session_files.find(s, t, q, tree=tree))

    @app.get("/sessions/{job}/files/words", response_model=None)
    async def session_files_words_route(
        job: str, request: Request, q: str = "", tree: str = "",
    ) -> Any:
        """Lines of that folder's files that hold `q` as it is typed, by file."""
        from src.orchestrator import file_words

        return await _files_answer(
            job, request, lambda s, t: file_words.search(s, t, q, tree=tree))

    @app.get("/sessions/{job}/files/commits", response_model=None)
    async def session_files_commits_route(
        job: str, request: Request, skip: int = 0, tree: str = "",
    ) -> Any:
        """The last commits of the branch it works on, newest first."""
        from src.orchestrator import session_files

        return await _files_answer(
            job, request, lambda s, t: session_files.commits(
                s, t, min(skip, 100_000), tree=tree))

    @app.get("/sessions/{job}/files/commits/{commit}", response_model=None)
    async def session_files_commit_route(
        job: str, commit: str, request: Request, tree: str = "",
    ) -> Any:
        """The files one of those commits changed."""
        from src.orchestrator import session_files

        got = await _files_answer(
            job, request, lambda s, t: session_files.commit_files(s, t, commit, tree=tree))
        return got if got is not None else JSONResponse(
            {"ok": False, "detail": "That commit is not part of this work."}, status_code=404)

    @app.get("/sessions/{job}/files/history", response_model=None)
    async def session_file_history_route(
        job: str, request: Request, path: str, skip: int = 0, tree: str = "",
    ) -> Any:
        """The commits that touched one file of that folder, newest first, also by the names it
        had before."""
        from src.orchestrator import file_history

        got = await _files_answer(
            job, request, lambda s, t: file_history.history(
                s, t, path, min(skip, 100_000), tree=tree))
        return got if got is not None else JSONResponse(
            {"ok": False, "detail": "That file is not in the folder this agent works in."},
            status_code=404)

    @app.get("/sessions/{job}/files/diff", response_model=None)
    async def session_files_diff_route(
        job: str, request: Request, path: str, commit: str = "", tree: str = "",
    ) -> Any:
        """One changed file of that folder as the rows a step of the conversation is drawn with:
        against the main branch, by one `commit`, or not committed yet (`now`)."""
        from src.orchestrator import session_files

        got = await _files_answer(
            job, request, lambda s, t: session_files.diff(s, t, path, commit, tree=tree))
        return got if got is not None else JSONResponse(
            {"ok": False, "detail": session_files.NOT_CHANGED}, status_code=404)

    @app.get("/sessions/{job}/file", response_model=None)
    async def session_file_route(
        job: str, request: Request, path: str, page: int | None = None, raw: bool = False,
        helper: str | None = None, download: bool = False, files: bool = False,
        tree: str = "",
    ) -> Any:
        """One file a session's conversation named, for the chat to show (orchestrator/
        chat_files.py has the rules and the shape). `raw=1` is the picture itself, only for
        images. `files=1` reads the path from the folder the agent works in now, or from that
        `tree` of the same repository, and only from there. Read only, private: this machine,
        this console only."""
        from src.orchestrator import chat_files, pasted, session_files

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job, helper)
        if isinstance(found, JSONResponse):
            return found
        state, transcript = found
        cwd = Path(str(state["cwd"])) if isinstance(state.get("cwd"), str) else None
        place: session_files.Place | str = ""
        if files:
            place = await asyncio.to_thread(session_files.place_in, state, transcript, tree)
            if isinstance(place, str):
                return JSONResponse({"ok": False, "detail": place}, status_code=404)
            cwd, transcript = place.folder, Path(os.devnull)    # what was said opens nothing here
        if download:
            # a PDF is never opened by this page: the browser is told to save it, not to show it
            pdf = await asyncio.to_thread(
                chat_files.read_pdf_bytes, path, cwd=cwd, transcript=transcript)
            if pdf is None:
                return JSONResponse({"ok": False, "detail": "That is not a PDF this page may "
                                     "hand over."}, status_code=404,
                                    headers={"X-Content-Type-Options": "nosniff"})
            return Response(pdf, media_type="application/octet-stream", headers={
                "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                "Content-Security-Policy": chat_files.SVG_POLICY,
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Disposition": 'attachment; filename="document.pdf"'})
        if raw:
            got = await asyncio.to_thread(
                chat_files.read_image_bytes, path, cwd=cwd, transcript=transcript)
            if got is None:
                return JSONResponse({"ok": False, "detail": "That is not a picture this page "
                                     "may show."}, status_code=404,
                                    headers={"X-Content-Type-Options": "nosniff"})
            data, mime = got
            return Response(data, media_type=mime, headers={
                "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                "Content-Security-Policy": chat_files.SVG_POLICY,
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Disposition": "inline"})
        out = await asyncio.to_thread(
            chat_files.read_file, path, cwd=cwd, transcript=transcript, page=page)
        if files and out.get("kind") == "folder" and not isinstance(place, str):
            out = await asyncio.to_thread(session_files.mark_ignored, place, path, out)
        if isinstance(out.get("path"), str) and (
                given := await asyncio.to_thread(pasted.name_of, out["path"])):
            out["given_name"] = given        # what a sent document was called when it was sent
        if out.get("kind") == "image":
            out["image_url"] = (f"/sessions/{job}/file?raw=1&path={quote(path, safe='')}"
                                + (f"&helper={quote(helper, safe='')}" if helper else "")
                                + (f"&files=1&tree={quote(tree, safe='')}" if files else ""))
        return JSONResponse({"ok": True, **out}, headers={"X-Content-Type-Options": "nosniff",
                                                          "Cache-Control": "private, no-store"})

    @app.get("/sessions/{job}/sent", response_model=None)
    async def session_sent_route(
        job: str, request: Request, ref: str, helper: str | None = None,
    ) -> Any:
        """One picture or video the agent sent the person, by the place of the call that sent it
        (orchestrator/sent_files.py has the rules). A video comes in parts (Range). Read only,
        this console only."""
        from src.orchestrator import chat_files, sent_files

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job, helper)
        if isinstance(found, JSONResponse):
            return found
        state, transcript = found
        cwd = Path(str(state["cwd"])) if isinstance(state.get("cwd"), str) else None
        got = await asyncio.to_thread(
            sent_files.open_sent, transcript, ref, cwd=cwd, helper=helper is not None)
        if isinstance(got, str):
            return JSONResponse({"ok": False, "detail": got}, status_code=404,
                                headers={"X-Content-Type-Options": "nosniff"})
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                   "Content-Security-Policy": chat_files.SVG_POLICY, "ETag": got.tag,
                   "Cross-Origin-Resource-Policy": "same-origin", "Accept-Ranges": "bytes",
                   "Content-Encoding": "identity",    # packed again, a part would not fit its range
                   "Content-Disposition": "inline"}
        asked = request.headers.get("range")
        if request.headers.get("if-range", got.tag) != got.tag:
            asked = None                    # the file changed since: from the beginning again
        part = sent_files.part(asked, got.size)
        if part is False:
            got.file.close()
            return Response(status_code=416, headers=headers | {
                "Content-Range": f"bytes */{got.size}"})
        first, last = part if isinstance(part, tuple) else (0, got.size - 1)
        headers["Content-Length"] = str(last - first + 1)
        if isinstance(part, tuple):
            headers["Content-Range"] = f"bytes {first}-{last}/{got.size}"
        return StreamingResponse(
            sent_files.read(got, first, last), media_type=got.mime, headers=headers,
            status_code=206 if isinstance(part, tuple) else 200)

    @app.get("/sessions/{job}/image", response_model=None)
    async def session_image_route(
        job: str, request: Request, ref: str, helper: str | None = None,
    ) -> Any:
        """One picture a conversation carries inside itself, by the `ref` its item names. Only
        a picture block of that line; read only, this console only."""
        from src.orchestrator import conversation

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await _conversation_of(job, helper)
        if isinstance(found, JSONResponse):
            return found
        got = await asyncio.to_thread(conversation.read_image_ref, found[1], ref)
        if got is None:
            return JSONResponse({"ok": False, "detail": "That is not a picture in this "
                                 "conversation."}, status_code=404,
                                headers={"X-Content-Type-Options": "nosniff"})
        return Response(got[0], media_type=got[1], headers={
            "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
            "Cross-Origin-Resource-Policy": "same-origin", "Content-Disposition": "inline"})

    @app.get("/sessions/{job}/shells/{shell}", response_model=None)
    async def session_shell_route(
        job: str, shell: str, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """The end of what one background command of this session printed."""
        from src.orchestrator import agent_status, conversation

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        out = state and await asyncio.to_thread(agent_status.shell_output, state, shell)
        return out or JSONResponse({"ok": False, "detail": "That output is no longer there."},
                                   status_code=404)

    @app.post("/sessions/{job}/shells/{shell}/stop", response_model=None)
    async def session_shell_stop_route(
        job: str, shell: str, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """The operator's click on Stop for a running command: its agent is asked to stop it
        (the harness has no other door to a background command). Nothing else is sent."""
        import time

        from src.orchestrator import agent_status, conversation
        from src.orchestrator.home_actions import send

        if (denied := _home_guard(request)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        found = (await asyncio.to_thread(agent_status.shell_output, state, shell)
                 if state is not None else None)
        if found is None:
            return JSONResponse({"ok": False, "detail": "There is no such command."},
                                status_code=404)
        if not found["running"]:
            return {"ok": False, "detail": "It has already finished.", "at": time.time()}
        at = time.time()
        ok, detail = await send(job, agent_status.shell_stop_words(found["name"], shell),
                                list_sessions=_listed, person=False)
        return {"ok": ok, "detail": detail, "at": at}

    @app.get("/agents/status", response_model=None)
    async def agents_status_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Each session's context, usage, helpers and shells (orchestrator/agent_status.py),
        and its generation on its seat: {number, rests_on_offset, seat, agent}, or null when the
        session never mounted or its agent never held a seat."""
        from src.orchestrator import agent_status
        from src.orchestrator.harness_process import runs
        from src.orchestrator.trigger import HarnessListUnreadable

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        async def read() -> dict[str, Any]:
            try:
                running = {str(r.get("id") or str(r.get("sessionId"))[:8])
                           for r in await _listed_lately() if runs(r)}
            except HarnessListUnreadable:
                running = None
            out = await asyncio.to_thread(agent_status.read_status, running)
            from src.orchestrator import generations

            try:
                numbers = await generations.for_jobs(p, list(out["sessions"]))
            except Exception:  # noqa: BLE001 - a number that cannot be read is left out
                numbers = {}
                _log.exception("generation numbers could not be read")
            for job, row in out["sessions"].items():
                row["generation"] = numbers.get(job)
            try:
                from src.orchestrator import condense_points

                await asyncio.to_thread(condense_points.marks_for, out["sessions"])
            except Exception:  # noqa: BLE001 - a mark that cannot be drawn is left out
                _log.exception("the mark of the condense point could not be read")
            return out

        # the list, the details and the bar ask within the same seconds, each spawning the
        # process list: done once for all of them (see warm_cache.py)
        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            "agents-status", read, ttl=4.0)

    @app.get("/agents/lineage", response_model=None)
    async def agents_lineage_route(
        request: Request, ref: str, limit: int = 20, before: int | None = None,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The line of holders a seat has had, newest first, one page (orchestrator/
        generations.py). `ref` is an agent or a seat; `before` is a generation number."""
        from src.orchestrator import generations

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        got = await generations.lineage(p, ref, limit=limit, before=before)
        if got is None:
            return JSONResponse({"error": "That is not an agent or a seat that held one."},
                                status_code=404)
        return got

    @app.post("/home/resume", response_model=None)
    async def home_resume_route(
        request: Request, body: HomeResumeBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Bring stopped sessions back; one result per session."""
        from src.orchestrator.home_actions import resume

        return _home_guard(request) or {"results": await resume(p, body.sessions)}

    @app.post("/program/look-again", response_model=None)
    async def program_look_again_route(request: Request) -> dict[str, Any] | JSONResponse:
        """Ask again about the login and the version of the program, now: what was kept is not
        believed. One person's click on this machine; it changes nothing and only reads."""
        from src.orchestrator import program_notes

        if (denied := _home_guard(request)) is not None:
            return denied
        lines = await program_notes.refresh(again=True)
        return {"ok": True, "detail": "Looked again: " + (
            "nothing needs doing." if not lines else "what it says is above.")}

    @app.get("/home/restart", response_model=None)
    async def home_restart_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """After the computer restarted: when, and who was at work before it. Read only, private:
        this console on this machine only."""
        from src.orchestrator import restart_notice

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return {"restart": await restart_notice.read_restart(p)}

    @app.post("/home/restart/start", response_model=None)
    async def home_restart_start_route(
        request: Request, body: RestartStartBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Start the chosen agents again, one after another, on the operator's click only. The reply
        comes at once; each agent's progress is read from /home/restart."""
        from src.orchestrator import restart_notice

        if (denied := _home_guard(request)) is not None:
            return denied
        restart_notice.begin(p, body.boot, body.sessions)
        return {"ok": True, "started": len(set(body.sessions))}

    @app.post("/home/restart/later", response_model=None)
    async def home_restart_later_route(
        request: Request, body: RestartLaterBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Put the line about the restart off. Only this console on this machine."""
        from src.orchestrator import restart_notice

        return _home_guard(request) or await restart_notice.put_off(p, body.boot)

    @app.post("/home/send", response_model=None)
    async def home_send_route(
        request: Request, body: HomeSendBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Say something to a running session, as if typed in its own window. With `from` (an
        agent on the roster) it is that agent's words, shown under its name, never as You."""
        from src.orchestrator.home_actions import known_agent, send

        if (denied := _home_guard(request)) is not None:
            return denied
        sender = None
        if body.sender is not None:
            sender = await known_agent(p, body.sender)
            if sender is None:
                return {"ok": False, "detail": "That is not an agent on the roster."}
        ok, detail = await send(body.session, body.text, sender=sender, list_sessions=_listed,
                                person=sender is None, typed=sender is None)
        return {"ok": ok, "detail": detail}

    @app.post("/agents/trust", response_model=None)
    async def agents_trust_route(
        request: Request, body: AgentTrustBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator trusts one folder of one seat. Only this console on this machine."""
        from src.orchestrator import home_start

        return _home_guard(request) or await home_start.trust(p, body.seat, body.folder)

    @app.post("/agents/stop", response_model=None)
    async def agents_stop_route(
        request: Request, body: AgentActBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Stop a session; its conversation stays. Only this console on this machine."""
        from src.orchestrator import agent_acts

        return _home_guard(request) or await agent_acts.stop(p, body.session)

    @app.post("/agents/restart", response_model=None)
    async def agents_restart_route(
        request: Request, body: AgentActBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Restart a session onto the newest Claude Code. Refused while a turn is running
        unless `interrupt` is true. Only this console on this machine."""
        from src.orchestrator import agent_acts

        return _home_guard(request) or await agent_acts.restart(
            p, body.session, interrupt=body.interrupt)

    @app.get("/wakes/periods", response_model=None)
    async def wake_periods_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Every wake period that stands, for the page. This console on this machine only."""
        from src.orchestrator import wake_periods

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        from src.orchestrator.harness_process import ClaudeAdapter

        plan = await asyncio.to_thread(ClaudeAdapter().limits, absent_ok=True)
        return {"periods": await wake_periods.live(p),
                "plan": {k: plan[k] for k in ("five_hour", "seven_day")} if plan.get("known")
                else None}

    @app.post("/wakes/periods", response_model=None)
    async def wake_periods_set_route(
        request: Request, body: WakePeriodBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Make or change the wake period of one agent. The person's click: only this console on
        this machine; an agent changes its own through its own tool."""
        from src.orchestrator import wake_periods

        return _home_guard(request) or await wake_periods.set_period(
            p, seat=body.agent, every_secs=body.every_secs, brief=body.brief,
            by=wake_periods.OPERATOR, start_if_stopped=body.start_if_stopped)

    @app.post("/wakes/periods/{period}/{act}", response_model=None)
    async def wake_periods_act_route(
        request: Request, period: int, act: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Pause, resume, stop, or wake now one wake period. The person's click: only this console
        on this machine."""
        from src.orchestrator import wake_periods

        if (denied := _home_guard(request)) is not None:
            return denied
        acts = {"pause": wake_periods.pause, "resume": wake_periods.resume,
                "stop": wake_periods.stop, "now": wake_periods.wake_now}
        if act not in acts:
            return JSONResponse({"ok": False, "detail": "That is not something to do with it."},
                                status_code=404)
        return await acts[act](p, period, wake_periods.OPERATOR)

    @app.get("/condense/points", response_model=None)
    async def condense_points_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Where chats are asked to condense, for each model in use and for single agents, with the
        program's own point beside it. This console on this machine only."""
        from src.orchestrator import condense_points

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await condense_points.view(p)

    @app.get("/condense/chat", response_model=None)
    async def condense_chat_route(
        request: Request, session: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The point of one chat for the row 'Condense at' in This chat. Reads only."""
        from src.orchestrator import condense_points

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await condense_points.chat_view(p, session)

    @app.post("/condense/points", response_model=None)
    async def condense_points_set_route(
        request: Request, body: CondensePointBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Set Osiris's point for one model or one agent. The person's click only; it condenses
        nothing now. This console on this machine only."""
        from src.orchestrator import condense_points

        return _home_guard(request) or await condense_points.set_point(
            p, scope=body.scope, key=body.key, tokens=body.tokens, held=body.held)

    @app.post("/condense/program", response_model=None)
    async def condense_program_route(
        request: Request, body: CondenseProgramBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Change the program's own point for one model: one key of its settings file, the old
        file kept beside. The person's click only."""
        from src.orchestrator import condense_points

        return _home_guard(request) or await condense_points.set_program_point(
            p, model=body.model, tokens=body.tokens)

    @app.post("/condense/program/undo", response_model=None)
    async def condense_program_undo_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Put the program's settings file back as it stood before the last change."""
        from src.orchestrator import condense_points

        return _home_guard(request) or await condense_points.undo_program_point(p)

    @app.post("/agents/effort", response_model=None)
    async def agents_effort_route(
        request: Request, body: AgentEffortBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Ask a running session to think at another level from its next turn on. Refused in words
        in the middle of a turn. One click of the person: only this console on this machine."""
        from src.orchestrator import agent_terminal

        return _home_guard(request) or await agent_terminal.set_effort(p, body.session, body.level)

    @app.get("/computer/connected", response_model=None)
    async def computer_connected_route(
        request: Request, folder: str | None = None,
    ) -> dict[str, Any] | JSONResponse:
        """The tools and plugins connected to the program on this computer, to look at. Read only,
        nothing is started to ask. This console on this machine only."""
        from src.orchestrator import agent_terminal

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await agent_terminal.connected(folder)

    @app.post("/agents/compact", response_model=None)
    async def agents_compact_route(
        request: Request, body: AgentCompactBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Ask a running session to condense its chat now, keeping what `keep` says. Refused in
        words while it is in a turn. One click of the person: only this console on this machine,
        and nothing else calls it."""
        from src.orchestrator import condense_act

        return _home_guard(request) or await condense_act.start(
            p, body.session, body.keep, cut=body.in_turn)

    @app.post("/agents/compact/anyway", response_model=None)
    async def agents_compact_anyway_route(
        request: Request, body: AgentActBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Condense without a hand-over, after the hand-over did not come. The person's word."""
        from src.orchestrator import condense_act

        return _home_guard(request) or await condense_act.go_on(p, body.session)

    @app.post("/agents/compact/leave", response_model=None)
    async def agents_compact_leave_route(
        request: Request, body: AgentActBody,
    ) -> dict[str, Any] | JSONResponse:
        """Leave it: the line goes and nothing is condensed."""
        from src.orchestrator import condense_act

        return _home_guard(request) or condense_act.leave(body.session)

    @app.get("/agents/continue/plan", response_model=None)
    async def agents_continue_plan_route(
        request: Request, session: str, at: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Where a copy from this message would end, for the question before the click. Writes
        nothing. This console on this machine only."""
        from src.orchestrator import agent_chat

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await agent_chat.continue_plan(p, session, at)

    @app.post("/agents/continue", response_model=None)
    async def agents_continue_route(
        request: Request, body: AgentContinueBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """A new chat from a message of this one: the chat is copied up to the end of that turn,
        the running one is stopped after the copy is checked, the copy starts. One click of the
        person: only this console on this machine, and nothing else calls it."""
        from src.orchestrator import agent_chat

        return _home_guard(request) or await agent_chat.continue_from(p, body.session, body.at)

    @app.post("/agents/new-chat", response_model=None)
    async def agents_new_chat_route(
        request: Request, body: AgentNewChatBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """A new chat in the same place: the running one is stopped (never mid-turn) and stays
        readable, another starts in its folder. Only this console on this machine."""
        from src.orchestrator import agent_chat

        return _home_guard(request) or await agent_chat.new_chat(p, body.session, mode=body.mode)

    @app.get("/agents/models", response_model=None)
    async def agents_models_route(
        request: Request, current: str | None = None, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any]:
        """The models that can be offered, from what this computer has really used (see
        orchestrator/agent_model.py). Read only; the read guard covers it."""
        from src.orchestrator import agent_model

        offered = await agent_model.models_offered(p)
        return {"models": offered, **agent_model.menu(offered, current)}

    @app.post("/agents/model", response_model=None)
    async def agents_model_route(
        request: Request, body: AgentModelBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Change the model of a session or a seat, now or at its next start. Refused while a
        turn is running unless `interrupt` is true. Only this console on this machine."""
        from src.orchestrator import agent_model

        if (denied := _home_guard(request)) is not None:
            return denied
        return await agent_model.change(
            p, model=body.model, when=body.when, session=body.session, seat=body.seat,
            interrupt=body.interrupt)

    @app.get("/sessions/{job}/harness", response_model=None)
    async def session_harness_route(
        job: str, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """What the program this session runs in can tell about it: mode, helpers, tasks, recap,
        effort (orchestrator/harness_panel.py has the shape). A part not known is missing."""
        from src.orchestrator import agent_mode, conversation
        from src.orchestrator.trigger import HarnessListUnreadable

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        state = await asyncio.to_thread(conversation.find_job, job)
        if state is None:
            return JSONResponse({"ok": False, "detail": SESSION_GONE},
                                status_code=404)
        try:
            rows = await _listed_lately()
        except HarnessListUnreadable:
            rows = []
        row = next((r for r in rows if r.get("id") == job), None)
        from src.orchestrator.harness_process import ClaudeAdapter

        out = await asyncio.to_thread(
            lambda: ClaudeAdapter().panel(state, row))
        if "mode" in out:
            out["mode"] |= agent_mode.waiting(job)
        levels = ClaudeAdapter().effort_levels()
        if levels:
            out["effort_levels"] = levels
        from src.orchestrator import turn_cut

        out["cut"] = {"wait_minutes": int(turn_cut.FREE_WAIT // 60),
                      "mark": await asyncio.to_thread(turn_cut.mark_of, job),
                      "watches": turn_cut.watches_of(state)}
        return out

    @app.post("/agents/mode", response_model=None)
    async def agents_mode_route(
        request: Request, body: AgentModeBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Change how much a running session may do without asking (orchestrator/agent_mode.py).
        One person's click: only this console on this machine, and nothing else calls it. With
        `later` it waits for the turn to end, ten minutes at most."""

        from src.orchestrator.harness_process import ClaudeAdapter

        return _home_guard(request) or await ClaudeAdapter().change_mode(
            p, body.session, body.mode, later=body.later)

    @app.post("/agents/mode/take-back", response_model=None)
    async def agents_mode_back_route(
        request: Request, body: AgentModeBackBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Drop a mode change that still waits for the turn to end."""
        from src.orchestrator import agent_mode

        return _home_guard(request) or await agent_mode.take_back(p, body.session)

    @app.post("/agents/remove", response_model=None)
    async def agents_remove_route(
        request: Request, body: AgentActBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Remove a session that is not running, and its working folder; the conversation
        stays. Claude Code refuses when the folder holds unpushed work, and that is said
        plainly. Only this console on this machine."""
        from src.orchestrator import agent_acts

        return _home_guard(request) or await agent_acts.remove(p, body.session)

    @app.get("/permissions", response_model=None)
    async def permissions_route(request: Request) -> dict[str, Any] | JSONResponse:
        """Sessions stopped on a permission question: the ones the console can answer, with
        what they want in full, and the ones it cannot. Read only, and private: this console
        on this machine only."""
        from src.orchestrator import permissions

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        # never an answer from before: only those who ask while it is being read share the reading
        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            "permissions", permissions.read, ttl=0.0)

    @app.post("/permissions/answer", response_model=None)
    async def permissions_answer_route(
        request: Request, body: PermissionAnswerBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Pass on one person's answer, `allow` (this once) or `deny`, to one question that is
        waiting. Only this console on this machine."""
        from src.orchestrator import permissions

        return _home_guard(request) or await permissions.answer(p, body.id, body.answer)

    @app.get("/sessions/{job}/question", response_model=None)
    async def session_question_route(
        job: str, request: Request,
    ) -> dict[str, Any] | JSONResponse:
        """The question with choices, or the plan, this session waits on now: {waiting: {id, ask,
        way, command}} or {waiting: null}. Always read afresh."""
        from src.orchestrator import questions

        return _home_guard(request, reading=True) or await questions.waiting(job)

    @app.post("/sessions/{job}/question", response_model=None)
    async def session_question_answer_route(
        job: str, request: Request, body: QuestionAnswerBody,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The person's own answers to that question, from their press. Only this console on
        this machine; nothing else calls it."""
        from src.orchestrator import questions

        return _home_guard(request) or await questions.answer(
            p, job, body.id, body.answers, body.plan)

    @app.get("/home/startable", response_model=None)
    async def home_startable_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Every seat with nobody running it, most recently worked first. Read only, and
        private: this console on this machine only."""
        from src.orchestrator.home_start import startable

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return {"seats": await startable(p)}

    @app.post("/home/start", response_model=None)
    async def home_start_route(
        request: Request, body: HomeStartBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Start an agent, with an optional first message, through the same launch path as
        `osiris launch`. Only this console on this machine."""
        from src.orchestrator.home_start import start

        if (denied := _home_guard(request)) is not None:
            return denied
        if body.pictures:
            from src.api.pictures import start_with_files

            return await start_with_files(p, body)
        return await start(p, body.seat, body.text)

    @app.post("/home/new/agent/preview", response_model=None)
    async def home_new_agent_preview_route(
        request: Request, body: NewAgentBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """What adding this agent would do, in plain words. Writes nothing."""
        from src.orchestrator.create_forms import check_agent

        if (denied := _home_guard(request)) is not None:
            return denied
        return await check_agent(p, body.name, body.folder, body.project)

    @app.post("/home/new/agent", response_model=None)
    async def home_new_agent_route(
        request: Request, body: NewAgentBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Add an agent through the same write as `osiris new`. Only this console, this machine."""
        from src.orchestrator.create_forms import create_agent

        if (denied := _home_guard(request)) is not None:
            return denied
        return await create_agent(p, body.name, body.folder, body.project)

    @app.post("/home/new/project/preview", response_model=None)
    async def home_new_project_preview_route(
        request: Request, body: NewProjectBody,
    ) -> dict[str, Any] | JSONResponse:
        """What adding this project would do, in plain words. Writes nothing."""
        from src.orchestrator.create_forms import plan_project

        if (denied := _home_guard(request)) is not None:
            return denied
        return plan_project(body.name, body.because)

    @app.post("/home/new/project", response_model=None)
    async def home_new_project_route(
        request: Request, body: NewProjectBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Add a project through the same write as `osiris create-project`. Only this console."""
        from src.orchestrator.create_forms import create_project_form

        if (denied := _home_guard(request)) is not None:
            return denied
        return await create_project_form(p, body.name, body.because)

    @app.post("/home/answer", response_model=None)
    async def home_answer_route(
        request: Request, body: HomeAnswerBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Answer an agent's request to the operator."""
        from src.orchestrator.home_actions import answer

        if (denied := _home_guard(request)) is not None:
            return denied
        ok, detail = await answer(p, body.request, body.text)
        return {"ok": ok, "detail": detail}

    @app.get("/messages", response_model=None)
    async def messages_route(
        request: Request, which: str = "mine", project: str | None = None, q: str | None = None,
        before: int | None = None, limit: int = 40, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator's and the agents' mail as exchanges (orchestrator/messages.py)."""
        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        try:
            return await request.app.state.warm.cached(  # type: ignore[no-any-return]
                ("messages", which, project, q, before, limit, await change_stamp(p)),
                lambda: messages.list_exchanges(
                    p, _names(), which=which, project=project, q=q, before=before, limit=limit),
                ttl=LIST_KEPT)
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)

    def _names() -> messages.Names:
        names: messages.Names | None = getattr(app.state, "message_names", None)
        if names is None:
            names = app.state.message_names = messages.Names()
        return names

    app.state.names = _names

    @app.get("/messages/people", response_model=None)
    async def messages_people_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Everyone the operator can write to."""
        return _home_guard(request, reading=True) or {"people": await messages.people(p)}

    @app.get("/messages/{exchange}", response_model=None)
    async def messages_read_route(
        exchange: int, request: Request, before: int | None = None, limit: int = 40,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One exchange, oldest message first. Reading it settles nothing."""
        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await messages.read_exchange(p, _names(), exchange, before=before, limit=limit)
        return found or JSONResponse({"ok": False, "detail": "There is no such exchange."},
                                     status_code=404)

    @app.post("/messages/send", response_model=None)
    async def messages_send_route(
        request: Request, body: MessageSendBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Write to an agent, or into an exchange."""
        if (denied := _home_guard(request)) is not None:
            return denied
        ok, detail = await messages.write(p, body.text, to=body.to, exchange=body.exchange)
        return {"ok": ok, "detail": detail}

    @app.post("/messages/done", response_model=None)
    async def messages_done_route(
        request: Request, body: MessagesDoneBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator has dealt with these exchanges."""
        return _home_guard(request) or {"ok": True, "settled": await messages.done(
            p, body.exchanges)}

    @app.get("/conversations", response_model=None)
    async def conversations_route(
        request: Request, level: str = "all", project: str | None = None,
        agent: str | None = None, q: str | None = None, before: int | None = None,
        limit: int = 100, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Conversations at three levels (everything, a project, one agent), newest first."""
        from src.orchestrator import conversation_reads as cr
        from src.orchestrator.mailbox import _name_to_address

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        async def read() -> dict[str, Any]:
            who = agent
            if who and not who.startswith(("agent:", "seat:")):
                who = await _name_to_address(p, who)
            return await cr.list_conversations(p, _names(), level=level, project=project,
                                               agent=who, q=q, before=before, limit=limit)

        try:
            return await request.app.state.warm.cached(  # type: ignore[no-any-return]
                ("conversations", level, project, agent, q, before, limit,
                 await change_stamp(p)), read, ttl=LIST_KEPT)
        except ValueError as exc:
            return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)

    @app.get("/talks", response_model=None)
    async def talks_route(
        request: Request, agent: str | None = None, project: str | None = None,
        notices: bool = False, limit: int = 300, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Every talk, one for each pair of people (whichever projects), each group of people and
        each project, newest first. A message is in exactly one."""
        from src.orchestrator import talks
        from src.orchestrator.mailbox import _name_to_address

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        who = agent
        if who and not who.startswith(("agent:", "seat:")):
            try:
                who = await _name_to_address(p, who)
            except ValueError as exc:
                return JSONResponse({"ok": False, "detail": str(exc)}, status_code=400)
        return await talks.list_talks(p, _names(), agent=who, project=project,
                                      notices=notices, limit=max(1, min(limit, 500)))

    @app.get("/talks/{key}", response_model=None)
    async def talk_read_route(
        key: str, request: Request, before: int | None = None, limit: int = 40,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One talk, oldest message first. The number of an old conversation leads to its talk."""
        from src.orchestrator import talks

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await talks.read_talk(p, _names(), key, before=before, limit=limit)
        return found or JSONResponse({"ok": False, "detail": "There is no such talk."},
                                     status_code=404)

    @app.post("/talks/{key}/write", response_model=None)
    async def talk_write_route(
        key: str, request: Request, body: ConversationWriteBody,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator writes into a talk."""
        from src.orchestrator import talks

        if (denied := _home_guard(request)) is not None:
            return denied
        ok, detail, more = await talks.write_talk(p, _names(), key, body.text)
        if not ok:
            return JSONResponse({"ok": False, "detail": detail}, status_code=400)
        return {"ok": True, **more}

    @app.get("/projects/{name}/conversation", response_model=None)
    async def project_conversation_route(
        name: str, request: Request, look: bool = False, said: bool = False,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The number of a project's conversation (made when it is first asked for). `look` only
        looks: a page read ahead makes nothing. `said`: with its newest messages, as the page
        shows them, so a first visit asks once."""
        from src.orchestrator import conversation_reads as cr
        from src.orchestrator import conversations as conv

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        if (project := await conv.known_project(p, name)) is None:
            return JSONResponse({"ok": False, "detail": "There is no such project."},
                                status_code=404)
        cid = (await conv.standing_of(p, project) if look
               else await conv.standing(p, project, "console"))
        words = await cr.read_conversation(p, _names(), cid, bare=True) if said and cid else None
        return {"id": cid, "project": project, **({"said": words} if words else {})}

    @app.get("/conversations/{cid}", response_model=None)
    async def conversation_read_route(
        cid: int, request: Request, before: int | None = None, limit: int = 40,
        thread: int | None = None, bare: bool = False, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """One conversation, oldest message first (or one of its threads). Reading settles
        nothing. `bare`: its messages alone, for a page that shows only these."""
        from src.orchestrator import conversation_reads as cr

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await cr.read_conversation(p, _names(), cid, before=before, limit=limit,
                                          thread=thread, bare=bare) \
            if cid <= _MAX_NUMBER else None
        return found or JSONResponse({"ok": False, "detail": "There is no such conversation."},
                                     status_code=404)

    @app.post("/conversations", response_model=None)
    async def conversation_start_route(
        request: Request, body: ConversationStartBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Start a conversation with some people."""
        from src.orchestrator import conversation_writes as cw

        if (denied := _home_guard(request)) is not None:
            return denied
        ok, detail, cid, more = await cw.start(
            p, body.title, body.people, body.text, body.project, everyone=body.everyone,
            names=_names())
        if not ok:
            return JSONResponse({"ok": False, "detail": detail}, status_code=400)
        return {"ok": True, "id": cid, **more}

    @app.post("/conversations/{cid}/write", response_model=None)
    async def conversation_write_route(
        cid: int, request: Request, body: ConversationWriteBody,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator writes into a conversation; names in `to` are asked."""
        from src.orchestrator import conversation_writes as cw

        if (denied := _home_guard(request)) is not None:
            return denied
        if cid > _MAX_NUMBER:
            return JSONResponse({"ok": False, "detail": "There is no such conversation."},
                                status_code=404)
        ok, detail, more = await cw.write_into(
            p, cid, body.text, body.to, names=_names(), answers=body.answers,
            thread=body.thread)
        if not ok:
            return JSONResponse({"ok": False, "detail": detail}, status_code=400)
        return {"ok": True, **more}

    @app.post("/conversations/{cid}/state", response_model=None)
    async def conversation_state_route(
        cid: int, request: Request, body: ConversationStateBody,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Finish a conversation, or open it again."""
        from src.orchestrator import conversation_writes as cw

        if (denied := _home_guard(request)) is not None:
            return denied
        if cid > _MAX_NUMBER:
            return JSONResponse({"ok": False, "detail": "There is no such conversation."},
                                status_code=404)
        ok, detail = await cw.set_state(p, cid, body.state)
        if not ok:
            return JSONResponse({"ok": False, "detail": detail}, status_code=400)
        return {"ok": True}

    @app.post("/conversations/{cid}/done", response_model=None)
    async def conversation_done_route(
        cid: int, request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The operator has dealt with what this conversation asks of them."""
        from src.orchestrator import conversation_writes as cw

        if (denied := _home_guard(request)) is not None:
            return denied
        if cid > _MAX_NUMBER:
            return JSONResponse({"ok": False, "detail": "There is no such conversation."},
                                status_code=404)
        return {"ok": True, "settled": await cw.done(p, cid)}

    @app.get("/work", response_model=None)
    async def work_route(
        request: Request, project: str | None = None, pile: str | None = None, limit: int = 50,
        before: str | None = None, who: str | None = None, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Everything still open, sorted into what needs the operator and what can go (see
        orchestrator/work.py). Read only, and private: this console on this machine only."""
        from src.orchestrator import work

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied

        if pile is not None and pile not in {k for k, _ in work.PILES}:
            return JSONResponse({"ok": False, "detail": "That is not one of the piles."},
                                status_code=400)
        # one reading of all open threads, kept ready while anybody looks, serves every project,
        # pile and owner: moving from one to the next asks the database only for the headlines
        items = await request.app.state.warm.get("work-items", lambda: work.read_items(p))
        return await work.read_work(p, project=project, pile=pile, limit=limit, before=before,
                                    who=who, items=items)

    @app.get("/console/list", response_model=None)
    async def console_list_read_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The saved agent list view (pins, order, filter, sort), shared by every browser here."""
        from src.orchestrator.settings_service import get_setting

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        got = await get_setting(p, "console.list")
        return {"list": got.get("value") or {}}

    @app.post("/console/list", response_model=None)
    async def console_list_write_route(
        request: Request, body: ConsoleListBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Save the agent list view. Only this console on this machine."""
        from src.orchestrator.settings_service import write_setting

        if (denied := _home_guard(request)) is not None:
            return denied
        out = await write_setting(p, "console.list", body.list, actor="analyst:operator",
                                  because="the agent list view, saved from the console")
        if "error" in out:
            return {"ok": False, "detail": str(out["error"])}
        return {"ok": True}

    async def _roles(p: asyncpg.Pool, read_roles: Any) -> dict[str, Any]:
        return {"roles": await read_roles(p)}

    @app.get("/agents/roles", response_model=None)
    async def agent_roles_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Leader, worker or on its own, per running session (orchestrator/agent_roles.py)."""
        from src.orchestrator.agent_roles import read_roles

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            "agents-roles", lambda: _roles(p, read_roles), ttl=4.0)

    @app.get("/needs", response_model=None)
    async def needs_route(
        request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> Response | JSONResponse:
        """Everything that needs the operator across all projects, once each: Home's live
        prompts and Work's open threads in one list (orchestrator/needs.py). Read only, private."""
        from src.orchestrator.needs import read_needs

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        # the same answer the bar at the bottom (/global) keeps ready: one reading for the list, the
        # bar and the details, instead of one each every few seconds (see warm_cache.py)
        # one reading for the list, the bar and the details; the notes and the possible duplicates
        # come as their counts (children_pending) and are read when a row is opened: /needs/children
        body = await request.app.state.warm.get(
            "needs", lambda: read_needs(p, children=False, home=_kept_home))
        return _unchanged_or_whole(request, body)

    def _unchanged_or_whole(request: Request, body: Any) -> Response:
        """The answer, with a tag made of its words. A page that asks again and holds the same
        words gets a short "not changed" and keeps what it had (the browser does this by itself for
        a tagged answer that must be checked each time): the list of what needs the person is some
        25 KB and changes a few times an hour, and it was sent whole at every reading."""
        from fastapi.encoders import jsonable_encoder

        raw = _json.dumps(jsonable_encoder(body), separators=(",", ":"), sort_keys=True,
                          ensure_ascii=False).encode()
        tag = '"' + hashlib.blake2b(raw, digest_size=12).hexdigest() + '"'
        headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
        if tag in [x.strip() for x in request.headers.get("if-none-match", "").split(",")]:
            return Response(status_code=304, headers=headers)
        return Response(raw, media_type="application/json", headers=headers)

    @app.get("/story", response_model=None)
    async def story_route(
        request: Request, ref: str = "", guesses: bool = False,
        p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The story of one decision, commit, mail or work item in one answer: what was asked,
        what was answered or decided, what changed, how long it took and what the same agent did
        just before and after (orchestrator/story.py). Every project. The graph's guesses stand
        in only where `guesses=true` asks for them. Read only, private."""
        from src.orchestrator.story import read_story

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        if not ref.strip():
            return JSONResponse({"ok": False, "detail": "Say which one: a decision, a commit, "
                                 "a mail (message:123) or a work item."}, status_code=400)
        found = await read_story(p, ref, guesses=guesses)
        if found is None:
            return JSONResponse({"ok": False, "detail": "Nothing is called that."},
                                status_code=404)
        from src.orchestrator.story_moment import story_with_moment

        # the moment in the conversation where the thing was made: with the story where it is
        # read within 50 ms, otherwise `moment_pending` and GET /story/moment finishes it
        return await story_with_moment(p, found, request.app.state.moments)

    @app.post("/story/known", response_model=None)
    async def story_known_route(
        body: StoryNamesBody, request: Request, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Which of the names a chat uses (a decision, a work item, a commit or a mail number) are
        things the graph knows, in one read, and what to open each story with. The names travel
        in the body, never in the address. Read only, private."""
        from src.orchestrator.story_names import known

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return {"known": await known(p, body.names)}

    @app.get("/story/moment", response_model=None)
    async def story_moment_route(
        request: Request, ref: str = "", p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The moment of one story (session, time, line, how sure) and the person's words found
        with it, after the first answer. No moment where it is not sure. Read only, private."""
        from src.orchestrator.story import read_story
        from src.orchestrator.story_moment import second_call

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        found = await read_story(p, ref) if ref.strip() else None
        if found is None:
            return JSONResponse({"ok": False, "detail": "Nothing is called that."},
                                status_code=404)
        return await second_call(p, found, request.app.state.moments)

    @app.get("/needs/children", response_model=None)
    async def needs_children_route(
        request: Request, kind: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The words of one folded row of Needs you ('notes' or 'duplicates'), read when it is
        opened. Read only, private."""
        from src.orchestrator.needs import read_folded

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        if kind not in ("notes", "duplicates"):
            return JSONResponse({"ok": False, "detail": "kind is notes or duplicates."},
                                status_code=400)

        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            ("needs-children", kind), lambda: read_folded(p, kind), ttl=POLL_KEPT)

    @app.get("/needs/item", response_model=None)
    async def needs_item_route(
        request: Request, source: str, id: str, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """The whole text of one entry of /needs in one read. Read only, private."""
        from src.orchestrator.needs import item_text

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        return await item_text(p, source, id)

    @app.get("/needs/since", response_model=None)
    async def needs_since_route(
        request: Request, since: datetime | None = None, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Per project: commits, decisions and threads closed since `since`. Read only, private."""
        from src.orchestrator.needs import since_looked

        if (denied := _home_guard(request, reading=True)) is not None:
            return denied
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        return await request.app.state.warm.cached(  # type: ignore[no-any-return]
            ("needs-since", since.isoformat() if since else None),
            lambda: since_looked(p, since), ttl=POLL_KEPT)

    @app.post("/needs/later", response_model=None)
    async def needs_later_route(
        request: Request, body: NeedsLaterBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Put items on the Needs you list off until a time or until they change. Only this
        console on this machine, by the operator's own click (orchestrator/later.py)."""
        from src.orchestrator import later
        from src.orchestrator.needs import flat, read_needs

        if (denied := _home_guard(request)) is not None:
            return denied
        live = flat(await read_needs(p))
        wanted = {f"{i.source}:{i.id}" for i in body.items}
        picked = [e for e in live if wanted & set(later.keys_of(e))]
        missing = sorted(wanted - {k for e in picked for k in later.keys_of(e)})
        got = await later.put_off(p, picked, kind=body.when, tz_name=body.tz, day=body.date)
        got["failed"] += [{"id": k, "why": "That is not on the list any more."} for k in missing]
        return got

    @app.post("/needs/decide", response_model=None)
    async def needs_decide_route(
        request: Request, body: NeedsBackBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Hand the choice back to the agent that asked ("You decide"). Only this console on
        this machine, by the operator's own click; refused where the item's words suggest
        deleting, money, publishing, permissions or merging people (orchestrator/decide.py)."""
        from src.orchestrator import decide, later
        from src.orchestrator.needs import flat, read_needs

        if (denied := _home_guard(request)) is not None:
            return denied
        live = flat(await read_needs(p))
        wanted = set(body.keys)
        picked = [e for e in live if wanted & set(later.keys_of(e))]
        got = await decide.decide(p, picked)
        got["left"] += [{"key": k, "why": "That is not on the list any more."}
                        for k in sorted(wanted - {k for e in picked for k in later.keys_of(e)})]
        return got

    @app.post("/needs/later/undo", response_model=None)
    async def needs_back_route(
        request: Request, body: NeedsBackBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Bring items that were put off back to the list at once. Only this console."""
        from src.orchestrator import decide, later
        from src.orchestrator.needs import read_needs

        if (denied := _home_guard(request)) is not None:
            return denied
        # an item handed to its agent is taken back by telling the agent; the rest just return
        off = (await read_needs(p))["put_off"]
        handed = [e for e in off if (e.get("put_off") or {}).get("until") == "report"
                  and set(body.keys) & set(later.keys_of(e))]
        taken = {k for e in handed for k in later.keys_of(e)}
        got = await later.bring_back(p, [k for k in body.keys if k not in taken])
        if handed:
            back = await decide.take_back(p, handed)
            got = {"done": got["done"] + back["done"], "failed": got["failed"] + back["failed"],
                   "told": back["told"], "words": back["words"]}
        return got

    @app.post("/work/act", response_model=None)
    async def work_act_route(
        request: Request, body: WorkActBody, p: asyncpg.Pool = Depends(get_pool),
    ) -> dict[str, Any] | JSONResponse:
        """Close, give, answer, keep or reopen threads, as the operator. Only this console on this
        machine."""
        from src.orchestrator import work

        if (denied := _home_guard(request)) is not None:
            return denied
        return await work.act(p, body.ids, body.act, to=body.to, text=body.text)

    @app.get("/console")
    async def console_get(p: asyncpg.Pool = Depends(get_pool)) -> dict[str, Any]:
        """The current shared cursor: room / composition / view / focused object."""
        return await get_console(p)

    @app.post("/console")
    async def console_set(
        body: ConsoleBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Move the shared cursor. Both the browser (by='human') and Claude (by='claude')
        write here; `rev` + `updated_by` let each side ignore its own echo."""
        fields = body.model_dump(exclude={"by"}, exclude_unset=True)
        return await set_console(p, by=body.by, **fields)

    @app.get("/console/stream")
    async def console_stream() -> Response:
        """Nothing more: the page reads /console every few seconds instead. Kept for tabs that were
        opened before that change: 204 tells their EventSource to stop for good, so they no longer
        take one of the browser's six connections each."""
        return Response(status_code=204)

    @app.post("/subscriptions")
    async def create_subscription_route(
        body: SubscriptionBody, p: asyncpg.Pool = Depends(get_pool)
    ) -> dict[str, Any]:
        """Save a WATCH: a kind='watch' composition whose `select` spec is the beat. The
        same spec runs as a lens (current members) and drives the tripwire (alert on a new
        member). The posted criteria (object_type + where) become that select spec."""
        wid = await save_watch(
            p, body.name, body.criteria.get("object_type"),
            body.criteria.get("where", []) or [], webhook_url=body.webhook_url,
            room_id=body.room_id,
        )
        return {"id": str(wid), "name": body.name}

    @app.get("/subscriptions")
    async def list_subscriptions(p: asyncpg.Pool = Depends(get_pool)) -> list[dict[str, Any]]:
        """The active watches. `criteria` is reconstructed from the select spec so the
        watch console keeps its shape; the storage is a composition underneath."""
        rows = await p.fetch(
            "SELECT id, name, spec, webhook_url, active, created_at "
            "FROM compositions WHERE kind='watch' ORDER BY created_at DESC"
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            spec = _coerce_json(r["spec"]) or {}
            out.append({
                "id": str(r["id"]), "name": r["name"],
                "criteria": {"object_type": spec.get("object_type"),
                             "where": spec.get("where", [])},
                "webhook_url": r["webhook_url"], "active": r["active"],
                "created_at": r["created_at"].isoformat(),
            })
        return out

    # THE MEMBRANE ROUTE IS RETIRED: THE INBOX (src/api/inbox/) is :8011's new primary
    # entry point, mounted below. render_membrane's own module (src/api/membrane.py)
    # stayed in the tree, unrouted, for one deploy cycle deliberately, so nothing depended
    # on it live before removal; that cycle has long since passed; the module and its
    # test are gone, its three still-live names (_CSS/_age/_e) folded directly into
    # chrome.py, which was already their only caller.

    # /live-desk RETIRED: its own docstring already said "this page has
    # no bespoke filtering of its own, only the composition + the generic renderer", a pure
    # duplicate of the "live-desk" composition already roomed in /ui, through the SAME
    # chrome.render_composition. Verified live before deletion: opened "live-desk" in /ui,
    # confirmed the owed/decisions/drift-alarm bands and real `_action` buttons render there
    # identically to what this route produced.

    # /roadmap RETIRED: a thin wrapper over the "roadmap" composition
    # through chrome.render_composition, no bespoke logic of its own beyond a `?p=` project
    # default/lookup. Verified live before deletion: focused the "osiris" SoftwareProject
    # in /ui, ran "roadmap", confirmed the same open/resolved-by-arc/owner bands this route
    # produced. Losing the auto-default-to-osiris convenience (a manual focus click in /ui
    # replaces it) is a UX nuance, not a filter/scope/band/count the composition itself lacks.

    # /canon RETIRED. The route had become a pure pass-through
    # (run_composition("docs") then render_composition then page())
    # with no bespoke logic left. Its `?p=` param was already decorative: the "docs"
    # composition is not project-scoped, so every project rendered the identical canon. Its
    # one real capability, the fixed topic order, became ENGINE VOCABULARY in DOCS's own
    # `sequence` (commit 5987df5) rather than a route-level re-sort, verified live in /ui
    # before this deletion. Deleting it also retires
    # chrome.render_composition and its whole _comp_* helper chain, a SECOND generic
    # composition renderer in Python, duplicating osiris.js client-side, counted as debt by
    # the render-hygiene ratchet and never to be revived. The lens lives in /ui, the
    # vocabulary lives in the op-tree, and nothing here rendered anything unique.

    # every GET is private to this machine's console unless read_guard.OPEN_ROUTES says otherwise
    from src.api.body_limit import BodyLimit
    from src.api.read_guard import ReadGuard

    app.add_middleware(BodyLimit)       # added first, so the guard below answers before it reads
    app.add_middleware(ReadGuard)
    from src.api.unchanged import Unchanged

    app.add_middleware(Unchanged)       # a list the page already holds is not sent again
    from src.api.sent_once import SentOnce

    app.add_middleware(SentOnce)        # a message sent again after a lost answer is not done twice
    # Text over the wire is compressed: the page's scripts and styles are about 970 kB raw and went
    # out uncompressed (JSON answers too). Event streams are left alone by the middleware itself.
    # Level 5, not the default 9: the cost is the server's, on every request.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

    from src.api.build import (
        JOINED,
        Joined,
        compute_build,
        join_scripts,
        render_index,
        version_assets,
    )

    asset_build: dict[str, Any] = {"at": 0.0, "value": ""}

    def _fresh_build() -> str:
        """The files' own build for the addresses in the page, looked at again at most every 5 s.
        (The build in the page's meta tag stays the one the server started with: that is how an open
        tab knows it is old.)"""
        now = time.monotonic()
        if now - asset_build["at"] > 5.0:
            asset_build.update(at=now, value=compute_build(_UI_DIR))
        return str(asset_build["value"])

    app.state.build = compute_build(_UI_DIR)        # from memory: worked out once, at start
    joined_of: dict[str, Joined | None] = {}
    joining = threading.Lock()

    def _joined() -> tuple[Joined | None, str]:
        """The page's scripts as one file, and the build they are of: made at the start, and again
        when a file changed. It reads some sixty files, so the pages ask for it in a thread."""
        with joining:
            now = _fresh_build()
            if now not in joined_of:
                html = render_index(_UI_DIR, app.state.build)
                made = None if html is None else join_scripts(_UI_DIR, html)
                joined_of.clear()
                joined_of[now] = made
            return joined_of[now], now

    def _page(files: bool) -> str | None:
        html = render_index(_UI_DIR, app.state.build)
        if html is None:
            return None
        joined, now = _joined()
        return version_assets(html if files or joined is None else joined.html, now)

    _joined()

    @app.get(JOINED, include_in_schema=False)
    async def console_scripts(request: Request, v: str = "") -> Response:
        got, now = await asyncio.to_thread(_joined)
        if got is None:
            return Response("The console's scripts are not here.", status_code=404)
        # only the address that names this very build may be kept for good
        headers = {"X-Content-Type-Options": "nosniff", "Vary": "Accept-Encoding", "Cache-Control":
                   f"public, max-age={365 * 24 * 3600}, immutable" if v == now else "no-cache"}
        packed = "gzip" in request.headers.get("accept-encoding", "")
        if packed:
            headers["Content-Encoding"] = "gzip"
        return Response(got.packed if packed else got.script, headers=headers,
                        media_type="text/javascript; charset=utf-8")

    @app.get("/ui/", include_in_schema=False)
    @app.get("/ui/index.html", include_in_schema=False)
    async def console_page(request: Request, files: bool = False) -> Response:
        """The console's page with its build in it, so an open tab can tell it is older than the
        server (src/api/build.py). Never from a cache. Its scripts come as one file; `?files=1`
        gives the page as it is written, each script a file of its own."""
        html = await asyncio.to_thread(_page, files)
        if html is None:
            return Response("The console's page is not here.", status_code=404)
        tag = '"' + hashlib.sha256(html.encode()).hexdigest()[:20] + '"'
        headers = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff", "ETag": tag}
        if request.headers.get("if-none-match") == tag:   # the same page: no body over a slow link
            return Response(status_code=304, headers=headers)
        return Response(html, media_type="text/html; charset=utf-8", headers=headers)

    if _UI_DIR.is_dir():
        app.mount("/ui", _RevalidatingStaticFiles(directory=str(_UI_DIR), html=True), name="ui")

    # What is left of the old inbox: GET / redirects to /ui/ (its page, stream and actions went).
    from src.api.inbox.app import router as inbox_router

    app.include_router(inbox_router)
    from src.api.object_links import router as object_links_router

    app.include_router(object_links_router)

    from src.api.story_links import router as story_links_router

    app.include_router(story_links_router)
    from src.api.find import router as find_router

    app.include_router(find_router)
    from src.api.merge_ui import router as merge_router

    app.include_router(merge_router)
    from src.api.looked import router as looked_router

    app.include_router(looked_router)
    from src.api.file_save import router as file_save_router

    app.include_router(file_save_router)
    from src.api.pictures import router as pictures_router

    app.include_router(pictures_router)
    from src.api.global_map import router as global_map_router

    app.include_router(global_map_router)
    from src.api.leftovers import router as leftovers_router

    app.include_router(leftovers_router)
    return app




# The git backbone, made viewable: a Commit's "content" is its diff. Resolve the short sha
# from the canonical and `git show` it in the tracked repo (the same repo gitlog ingested).
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_REPO_DIR = os.environ.get("OSIRIS_REPO_DIR", ".")


def _snapshot_cache(app: FastAPI, build: Any = None) -> SnapshotCache:
    """The app's one snapshot cache, made on first use so an app whose lifespan never ran
    (the test fixtures) still has one."""
    cache = getattr(app.state, "graph_snapshots", None)
    if cache is None:
        cache = app.state.graph_snapshots = SnapshotCache(
            persist_path=snapshot_file_path(), build=build)
    return cache


async def _services_restarted_since_key(key_created_age_seconds: float | None) -> bool | None:
    """The readiness stepper's own "services restarted with the key" check: did
    osiris-mcp AND osiris-worker each last (re)start AFTER the key was minted, off
    `systemctl --user show -p ActiveEnterTimestamp` -- same best-effort, UNAVAILABLE-
    not-fabricated law compositions._backup_timer_live_state already holds (a dev
    worktree or a systemd-less box returns None, never a false yes/no). None also
    covers "no key yet" (nothing to have restarted for) and "systemctl says n/a"
    (the unit was never started under this boot, which prior code elsewhere never
    had to parse since it only ever asked for LastTriggerUSec/NextElapseUSecRealtime,
    not a real start timestamp)."""
    if key_created_age_seconds is None:
        return None
    from src.cli import _SOUL_KEY_RESTART_UNITS
    from src.orchestrator import programs

    key_created_at = datetime.now(UTC).timestamp() - key_created_age_seconds
    for unit in _SOUL_KEY_RESTART_UNITS:
        try:
            out = await programs.printed(
                "systemctl", "--user", "show", unit, "-p", "ActiveEnterTimestamp", limit=5.0)
        except (OSError, TimeoutError):
            return None
        line = out.decode().strip()
        value = line.removeprefix("ActiveEnterTimestamp=") if "=" in line else ""
        if not value or value == "n/a":
            return None
        try:
            started_at = datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S %Z").replace(
                tzinfo=UTC).timestamp()
        except ValueError:
            return None
        if started_at <= key_created_at:
            return False
    return True


async def _git_says(*words: str) -> str | None:
    from src.orchestrator import programs

    try:
        proc = await programs.start("git", "-C", _REPO_DIR, *words)
        out, _ = await proc.read(30.0)
    except (OSError, TimeoutError):
        return None
    return out.decode("utf-8", "replace")[:200_000] if proc.returncode == 0 else None


async def _git_show(sha: str) -> str | None:
    if not _SHA_RE.match(sha):
        return None
    return await _git_says("show", "--stat", "-p", "--no-color", sha)


async def _git_file(ref: str) -> str | None:
    """`git show <ref>` for a file (e.g. HEAD:README.md): the repo node's own doc."""
    if not re.match(r"^[\w./:-]+$", ref):
        return None
    return await _git_says("show", ref)


# Friendly labels for provenance display: generic over every source/class, no vertical.
_SOURCE_LABELS = {
    "harris_county_clerk": "Harris County Clerk",
    "edgar": "SEC EDGAR", "harris_county_clerk_demo": "Harris County Clerk",
}
_HOW_LABELS = {
    "authoritative_api": "authoritative record",
    "self_declared": "self-declared",
    "direct_observation": "directly observed",
    "co_occurrence": "co-occurrence (unconfirmed)",
    "derived": "inferred",
    "corroborated": "corroborated by ≥2 sources",
}
# strength order so a card's provenance reports its STRONGEST evidence (mirrors evidence.py).
_EC_STRENGTH = {"co_occurrence": 0, "derived": 1, "direct_observation": 2,
                "authoritative_api": 3, "self_declared": 4, "corroborated": 5}


async def _object_card(p: asyncpg.Pool, object_id: uuid.UUID) -> dict[str, Any] | None:
    """Render ANY object as a generic sourced card: its type, a title, its current
    graded properties as key/values, and a provenance block (sources · how · date ·
    confidence). The renderer is type-driven: it knows nothing about foreclosures or
    any vertical; the domain shows through entirely from the data."""
    o = await p.fetchrow("SELECT type, canonical FROM objects WHERE id=$1", object_id)
    if o is None:
        return None
    rows = await p.fetch(
        "SELECT DISTINCT ON (name) name, value #>> '{}' AS v, source_id, evidence_class, "
        "  confidence, observed_at FROM current_assertions WHERE object_id=$1 "
        "ORDER BY name, observed_at DESC, id DESC",
        object_id,
    )
    props: list[dict[str, Any]] = []
    label_props: dict[str, Any] = {}
    sources: set[str] = set()
    strongest: str | None = None
    confidence: float | None = None
    observed: datetime | None = None
    demo = False
    for r in rows:
        name = r["name"]
        if name == "tag":
            continue
        if name == "demo":
            demo = str(r["v"]).lower() == "true"
            continue
        label_props[name] = r["v"]
        if name != "name":
            props.append({"name": name, "value": r["v"]})
        if r["source_id"]:
            sources.add(r["source_id"])
        ec = r["evidence_class"]
        if ec and (strongest is None or _EC_STRENGTH.get(ec, -1) > _EC_STRENGTH.get(strongest, -1)):
            strongest = ec
        if r["confidence"] is not None:
            confidence = max(confidence or 0.0, float(r["confidence"]))
        if r["observed_at"] and (observed is None or r["observed_at"] > observed):
            observed = r["observed_at"]
    title = resolve_label(o["type"], label_props, o["canonical"]).label
    return {
        "object_id": str(object_id), "type": o["type"], "title": title,
        "properties": props,
        "provenance": {
            "source": ", ".join(sorted(sources)) or None,
            "source_label": ", ".join(_SOURCE_LABELS.get(s, s) for s in sorted(sources)) or None,
            "how": _HOW_LABELS.get(strongest or "", strongest or "unknown"),
            "evidence_class": strongest,
            "confidence": confidence,
            "observed": observed.isoformat() if observed else None,
            "demo": demo,
        },
    }


async def _label(p: asyncpg.Pool, object_id: uuid.UUID) -> dict[str, str]:
    """An object's display label (resolve_label's rule/chain/canonical) + type, for
    review/list rendering."""
    r = await p.fetchrow("SELECT o.type, o.canonical FROM objects o WHERE o.id=$1", object_id)
    if r is None:
        return {"label": str(object_id), "type": "?"}
    props = (await fetch_label_props(p, [object_id])).get(object_id, {})
    return {"label": resolve_label(r["type"], props, r["canonical"]).label, "type": r["type"]}


def _coerce_json(v: Any) -> Any:
    """asyncpg returns jsonb as a str unless a codec is set; normalize for responses."""
    return _json.loads(v) if isinstance(v, str) else v


class NewCaseBody(BaseModel):
    name: str
    budgets: dict[str, Any] | None = None
    room_id: uuid.UUID | None = None


class IntakeBody(BaseModel):
    raw: str
    type: str | None = None


class PropertyBody(BaseModel):
    name: str
    value: Any


class TagBody(BaseModel):
    tag: str
    scope: str = "case"


class SubjectBody(BaseModel):
    case_id: uuid.UUID




class CasePatch(BaseModel):
    name: str | None = None
    budgets: dict[str, Any] | None = None


class ResolveBody(BaseModel):
    decision: str  # 'merged' | 'rejected'


class PostbackBody(BaseModel):
    result: dict[str, Any]


class SubscriptionBody(BaseModel):
    name: str
    criteria: dict[str, Any]
    webhook_url: str | None = None
    room_id: uuid.UUID | None = None


class CompositionBody(BaseModel):
    name: str
    spec: dict[str, Any]
    kind: str = "lens"
    room_id: uuid.UUID | None = None


class RunCompositionBody(BaseModel):
    subject: str | None = None


class RunSpecBody(BaseModel):
    spec: dict[str, Any]
    subject: str | None = None
    name: str | None = None


class ThreadTriageBody(BaseModel):
    """`assign` needs `owner` (the project/agent taking it); `defer` needs `days`."""
    ids: list[str]
    verb: str  # resolve | obligation | question | task | assign | defer
    because: str | None = None
    owner: str | None = None
    days: int = 30


class ProposalJudgeBody(BaseModel):
    """The operator accepting or rejecting the miner's proposals from the desk: his click."""
    decision: str
    refs: list[str]
    reason: str = ""


class ProposalReopenBody(BaseModel):
    """The operator undoing a rejection he did not mean, from the desk."""
    ref: str
    reason: str = "undone from the desk"




class BackupSettingsBody(BaseModel):
    """Partial update to the backup configuration. Only the fields included
    in the request are changed; every field is optional except `because`,
    which records the reason for the change."""
    because: str
    vault_path: str | None = None
    timer_schedules: dict[str, str] | None = None
    offbox_repositories: list[dict[str, Any]] | None = None
    offload_targets: list[dict[str, Any]] | None = None


class SettingsWriteBody(BaseModel):
    """THE SETTINGS MENU's own write body: one key at a
    time, generalizing BackupSettingsBody's own partial-update shape over the
    registry. `because` is optional here (some specs opt out via
    `requires_because=False`); `write_setting` itself enforces the spec's own rule."""
    key: str
    value: Any = None
    because: str = ""
    scope_id: str = ""


class BackfillBody(BaseModel):
    """THE REPAIRS PANEL's own body: one of the eight
    backfill targets, dry-run by default. `dry_run=False` (apply) is refused outright
    for `operator_charter` at the orchestrator layer regardless of `ruling`/authority;
    see `backfill.check_apply_authority`'s own docstring."""
    target: str
    dry_run: bool = True
    because: str = ""
    only_bases: list[str] | None = None
    ruling: str | None = None


class SoulKeyInitBody(BaseModel):
    """Request body for creating the encryption key. All fields are
    optional. `owner` and `path` default to the current user's standard
    location. `backend` defaults to automatic selection among the available
    backends (TPM2, host credential store, or file); set it explicitly to
    override that choice. Set `restart: true` to restart the dependent
    services automatically once the key is created, instead of restarting
    them by hand afterward."""
    owner: str | None = None
    path: str | None = None
    backend: str | None = None
    print_recovery: bool = False
    restart: bool = False


class SoulKeyRotateBody(BaseModel):
    """Request body for rotating the encryption key. `finish: false` (the
    default) generates a new key and re-encrypts existing data under it now.
    `finish: true` is the second step: it removes the previous key once the
    rotation result is confirmed clean. `print_recovery` optionally prints a
    recovery code; it defaults to off, since enrolling a hardware security
    key is the primary recovery path."""
    finish: bool = False
    print_recovery: bool = False


class SoulKeyRestoreDrillBody(BaseModel):
    """Request body for a restore drill. `repo_url` targets one specific
    backup repository; if omitted, every configured offload repository is
    tested."""
    repo_url: str | None = None


class SoulKeyRecoveryMaterialCompleteBody(BaseModel):
    """Request body completing browser-based recovery enrollment. `token` is
    the value returned by the matching `/soul-key/recovery-material` call.
    `credential_id`, `salt`, and `wrapped_key` are base64url-encoded
    (unpadded) values produced by the browser. `key_fingerprint` is the
    SHA-256 fingerprint of the raw key, computed locally by the browser.
    `rp_id` is the relying party ID the credential was created against."""
    token: str
    credential_id: str
    salt: str
    wrapped_key: str
    key_fingerprint: str
    rp_id: str


class SoulKeyRecoverFromBrowserBody(BaseModel):
    """Request body completing key recovery using an enrolled browser
    credential. `raw_key` is the key the browser unwrapped locally, and
    `key_fingerprint` is its fingerprint, confirmed locally by the browser.
    `resolved_path` is the key's logical path, obtained from a prior call to
    `/soul-key/status`. `backend` optionally overrides automatic backend
    selection; omit it to auto-select."""
    raw_key: str
    key_fingerprint: str
    resolved_path: str
    backend: str | None = None


class HomeResumeBody(BaseModel):
    sessions: list[str]


class SeatFindBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: str = Field(max_length=200)
    next: dict[str, Any] | None = None


class RestartStartBody(BaseModel):
    boot: str
    sessions: list[str]


class RestartLaterBody(BaseModel):
    boot: str


async def _mark_not_delivered(pool: asyncpg.Pool, items: list[dict[str, Any]]) -> None:
    """Under a message this agent sent to another that has not been opened after five minutes: the
    reason, in plain words ("Not delivered yet: ..."). It goes by itself once the mail is read."""
    sent = {int(i["tool"]["view"]["sent_id"]): i for i in items
            if isinstance((((i.get("tool") or {}).get("view")) or {}).get("sent_id"), int)}
    if not sent:
        return
    try:
        from src.orchestrator import undelivered

        for ident, reason in (await undelivered.lines(pool, list(sent))).items():
            sent[ident]["not_delivered"] = reason
    except Exception:  # noqa: BLE001 - a line the page can do without never fails the page
        pass


class HelperSayBody(BaseModel):
    text: str = ""
    stop: bool = False   # a click on Stop: no words, the agent is asked to stop it


class HomeSendBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    session: str
    text: str
    sender: str | None = Field(default=None, alias="from")


class MessageSendBody(BaseModel):
    text: str
    to: str | None = None
    exchange: int | None = None


_MAX_NUMBER = 2**62     # a number past this is no conversation (and would not fit the database)


class ConversationWriteBody(BaseModel):
    text: str
    to: list[str] = []
    answers: list[int] | None = None   # the questions the page said these words answer
    thread: int | None = None   # the exchange these words are typed under


class ConversationStartBody(BaseModel):
    title: str
    people: list[str] = []
    text: str
    project: str | None = None
    everyone: bool = False


class ConversationStateBody(BaseModel):
    state: str


class MessagesDoneBody(BaseModel):
    exchanges: list[int] = Field(max_length=200)


class AgentTrustBody(BaseModel):
    seat: str
    folder: str


class QuestionAnswerBody(BaseModel):
    id: str
    answers: dict[str, str | list[str]] = {}
    plan: str | None = None         # "" is "go ahead", words are what should be different


class PermissionAnswerBody(BaseModel):
    id: str
    answer: str


class AgentActBody(BaseModel):
    session: str
    interrupt: bool = False


class AgentContinueBody(BaseModel):
    session: str
    at: str


class WakePeriodBody(BaseModel):
    agent: str
    every_secs: int
    brief: str | None = None
    start_if_stopped: bool | None = None


class CondensePointBody(BaseModel):
    scope: str = "model"
    key: str
    tokens: int | str | None = None
    held: int | None = None


class CondenseProgramBody(BaseModel):
    model: str
    tokens: int | str | None = None


class AgentNewChatBody(BaseModel):
    session: str
    mode: str | None = None


class AgentEffortBody(BaseModel):
    session: str
    level: str


class AgentCompactBody(BaseModel):
    session: str
    keep: str = ""
    in_turn: bool = False       # the button: in the middle of a turn, stop it at a free moment


class ConsoleListBody(BaseModel):
    list: dict[str, Any]


class AgentModeBody(BaseModel):
    session: str
    mode: str
    later: bool = False


class AgentModeBackBody(BaseModel):
    session: str


class AgentModelBody(BaseModel):
    model: str
    when: str = "now"
    session: str | None = None
    seat: str | None = None
    interrupt: bool = False


class NewAgentBody(BaseModel):
    name: str
    folder: str | None = None
    project: str | None = None


class NewProjectBody(BaseModel):
    name: str
    because: str


class HomeStartBody(BaseModel):
    seat: str
    text: str | None = None
    # pictures and documents that go with the words (base64), as for a running session
    pictures: list[str] | None = None
    names: list[str] | None = None
    kinds: list[str] | None = None
    numbers: list[int] | None = None
    allow_keys: bool = False


class WorkActBody(BaseModel):
    ids: list[str]
    act: str
    to: str | None = None
    text: str | None = None


class NeedsLaterItem(BaseModel):
    source: str
    id: str


class NeedsLaterBody(BaseModel):
    items: list[NeedsLaterItem]
    when: str
    tz: str
    date: str | None = None


class NeedsBackBody(BaseModel):
    keys: list[str]


class HomeAnswerBody(BaseModel):
    request: int
    text: str




class ResticKeyInitBody(BaseModel):
    """Request body for creating the backup encryption credential. `path`
    and `backend` are both optional; `backend` defaults to automatic
    selection when omitted."""
    path: str | None = None
    backend: str | None = None




class ObjectIdsBody(BaseModel):
    ids: list[uuid.UUID] = Field(max_length=500)


class LiveObjectsBody(BaseModel):
    """`new_ids` are objects the caller has never drawn: their incoming relationships are
    returned too. The two lists together are capped at 500."""
    ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    new_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _together(self) -> LiveObjectsBody:
        if len(self.ids) + len(self.new_ids) > 500:
            raise ValueError("ids and new_ids together are limited to 500")
        return self


async def _object_list_rows(
    p: asyncpg.Pool, rows: list[Any]
) -> list[dict[str, Any]]:
    """The browse table's row shape, shared by /objects and /objects/batch."""
    props_by_id = await fetch_label_props(p, [r["id"] for r in rows])
    items = [
        {"id": r["id"], "type": r["type"], "canonical": r["canonical"],
         "status": r["status"],
         "created_at": r["created_at"].isoformat() if r["created_at"] else None,
         "props": props_by_id.get(r["id"], {}),
         "name": resolve_label(r["type"], props_by_id.get(r["id"], {}),
                               r["canonical"]).label}
        for r in rows
    ]
    disp = disambiguate_labels([(str(it["id"]), it["name"], it["canonical"]) for it in items])
    for it in items:
        it["display_label"] = disp[str(it["id"])]
    return items


class ResolveCanonicalsBody(BaseModel):
    """THE CANONICAL-RESOLVE ENDPOINT: a raw canonical string
    (`seat:xxxx`, `agent:xxxx`, `repo:xxxx`, ...) is an id, not a name. A console table
    showing one bare has nowhere to get the reader-facing handle from without this.
    `canonicals` is capped at 500 per call (a reader-facing table's own row count, never
    a bulk-export shape) and deduped server-side before querying."""
    canonicals: list[str]


class ActBody(BaseModel):
    """The generic action-binding invocation: a
    composition-declared control's own click, POSTed exactly as `_action` named it. `action`
    is looked up in `actions.ACTION_VERBS` (a closed registry); `args` is whatever that
    specific row's own `row_action` template resolved to server-side (see
    `compositions._table`). The client never constructs `args` itself, only echoes what the
    row it clicked already carried."""
    action: str
    args: dict[str, Any] = {}


class VisitBody(BaseModel):
    # the pages in SURFACES (console.js); tests/test_home.py holds the two together
    page: Literal["home", "work", "conversations", "messages", "browse", "backups", "settings"]


class ConsoleBody(BaseModel):
    """A partial move of the shared cursor. `by` is who moved (claude / human); only the
    fields actually set are written (exclude_unset), so a focus-only move keeps the rest."""
    by: str = "human"
    room_id: uuid.UUID | None = None
    composition: str | None = None
    view: str | None = None
    focused_object_id: uuid.UUID | None = None
    working_spec: dict[str, Any] | None = None


class FederateBody(BaseModel):
    helper_id: str
    object_id: uuid.UUID


class PromoteBody(FederateBody):
    case_id: uuid.UUID
    selected: list[str] | None = None


async def _federation_ctx(request: Request, body: FederateBody) -> tuple[Any, Any, Any]:
    manifest = request.app.state.manifests.get(body.helper_id)
    connector = request.app.state.connectors.get(body.helper_id)
    if manifest is None or connector is None:
        raise HTTPException(404, f"no federatable helper {body.helper_id!r}")
    input_object = await load_input_object(request.app.state.pool, body.object_id)
    return manifest, connector, input_object


app = create_app()
