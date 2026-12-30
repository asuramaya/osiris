from __future__ import annotations

import asyncio
import contextlib
import contextvars
import faulthandler
import http.server
import os
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
import redis.asyncio as aioredis
from alembic import command
from alembic.config import Config
from psycopg import sql
from src.actions.core import Actions
from src.db.pool import create_pool
from src.db.redis import create_redis
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from tests import host_containers, real_state_guard
from tests.host_containers import start_postgres, start_redis

real_state_guard.install()

# rooms/cases/objects/assertions are DELIBERATELY ABSENT: the `actions` fixture below
# resets everything in THIS tuple first, then handles those four separately (scoped
# deletes for objects/assertions, plain DELETEs for cases/rooms), sparing the
# persistent Type catalog. All four were in this set once; if you're re-adding any of
# them, you are almost certainly re-introducing one of two bugs already caught live:
#   (1) re-adding objects/assertions means the blanket reset wipes the Type rows
#       before the scoped delete runs (which then no-ops on an already-empty table):
#       every test raises UnknownTypeError.
#   (2) THE CASCADE LEAK (found independently, same night, two hops deep): even with
#       objects/assertions/cases correctly absent, TRUNCATE ... CASCADE (this set's
#       reset statement before the DELETE rewrite below) reached `assertions` via a
#       chain that starts somewhere that looks harmless: `rooms` (a normal, no-
#       preservation-needed table, easy to assume safe to leave in this set) has
#       `cases.room_id REFERENCES rooms(id)` pointing at it, so truncating `rooms`
#       cascaded to `cases` (a table this set already knew to exclude, but CASCADE
#       doesn't care what your own exclusion list intended), which then cascaded
#       again to `assertions` via `case_id REFERENCES cases(id)`. Confirmed
#       empirically via `conn.add_log_listener` on a live TRUNCATE: Postgres's own
#       NOTICE output said exactly this, "truncate cascades to table cases" then
#       "truncate cascades to table assertions". Lesson, still true under DELETE even
#       though the specific TRUNCATE-CASCADE mechanism is gone (see below): a later
#       migration can add a new FK to an old, innocent-looking table (0010_rooms.py
#       added cases.room_id years after cases was first created) and silently widen
#       what a reset touches. Don't reason this by hand: if a future migration adds a
#       new FK anywhere near objects/assertions/cases/rooms/_RESET_TABLES, re-verify
#       with a live query against pg_constraint (see _RESET_TABLES's own comment for
#       the exact query) rather than re-deriving the graph by reading CREATE TABLE
#       statements. `rooms` and `cases` are each cleared by a plain DELETE issued
#       after the scoped assertions/objects delete: `rooms`'s own referencing FKs
#       (cases.room_id, compositions.room_id, console_state.room_id) are all `ON
#       DELETE SET NULL`, which DELETE honors, so deleting rooms this way never
#       touches, let alone cascades into, anything else.
#
# This used to be one `TRUNCATE {_TABLES} RESTART IDENTITY CASCADE` statement.
# Measured live: TRUNCATE pays a fixed catalog/lock cost per table regardless of row
# count, about 270ms average even against empty tables, roughly 73-83% of the whole
# suite's 588s, dwarfing pool creation (~19ms) and everything else in this fixture
# combined. Since every one of these tables is nearly empty at reset time (a handful
# of rows a single test wrote, at most), DELETE beats TRUNCATE by roughly two orders
# of magnitude: DELETE's cost scales with row count, TRUNCATE's doesn't (about 9.88ms
# average against the same empty-table benchmark, roughly 27x). Sequential DELETEs
# need the FK-dependency order TRUNCATE's own CASCADE used to compute for you: get
# that order from Postgres itself, never by hand (the exact lesson bug (2) above
# already taught): `SELECT conrelid::regclass::text AS child,
# confrelid::regclass::text AS parent FROM pg_constraint WHERE contype = 'f'`,
# filtered to edges where both sides are in _RESET_TABLES, topologically sorted
# child-before-parent. Re-run that query and re-sort if a migration adds a new FK
# among these tables: a stale order fails loudly (a FK violation on the misordered
# DELETE), never silently, which is the one way this is safer than TRUNCATE CASCADE's
# silent-widening failure mode.
#
# ONE REAL BEHAVIOR CHANGE: DELETE does not reset sequences the way TRUNCATE RESTART
# IDENTITY did; bigserial ids climb across the whole session instead of restarting at
# 1 every test. Verified before landing this: no test anywhere in tests/ or src/
# asserts a literal id for any of these 31 tables (regex-swept, not just
# spot-checked; one incidental false positive, a UA-string, zero real hits).
#
# `backup_settings` joined here the same night it shipped: FK-free by construction (a
# singleton settings row, no REFERENCES at all), so no ordering constraint, added to
# this unordered group before it could repeat harness_messages'/soul_lines' own
# missing-from-day-one gap (found live: test_backup_settings_survives_a_wiped_singleton
# saw a previous test's rev leak across, the exact "assert 3 == 0" shape those two
# entries already named). `settings` joined here the same day for the identical
# reason: FK-free, no seeded row at all (unlike backup_settings' singleton), so a bare
# DELETE is a true no-op on an untouched test.
_RESET_TABLES = (
    "agent_mounts", "agent_wakes", "alerts", "audit_log", "backup_settings",
    "body_usage", "case_objects",
    "collection_jobs", "console_state", "cookie_leases", "dev_pulses", "handoffs",
    "settings", "wake_periods", "condense_points",
    # harness_messages joined its three siblings here, closing an open obligation. It
    # was missing from the day the table shipped: every OTHER harness_* table was
    # listed, so the omission read as deliberate rather than forgotten, and the only
    # symptom was test_cross_channel's recover-execute tests seeing rows a PREVIOUS
    # test had inserted (assert 3 == 0). FK-free by construction (anchor_sid/
    # from_agent are plain text, resolution is best effort), so it has no ordering
    # constraint and belongs in this unordered group.
    "harness_messages",
    "harness_telemetry", "harness_telemetry_files", "harness_turns", "helper_cache",
    "launch_tickets", "links", "llm_usage", "mcp_tool_stats", "merge_candidates",
    "message_recipients", "message_addressees", "conversation_people", "conversations",
    "graph_layout", "object_aliases", "object_events", "outbox", "pit_watch_alarms",
    "resource_leases",
    "search_log", "search_vectors",
    # session_reads joined here the same day it shipped, ahead of the
    # harness_messages/soul_lines gap this comment block already names twice: FK-only
    # to objects (like `links` above, same unordered position), so no ordering
    # constraint among this tuple's own members.
    "session_reads",
    # soul_lines/soul_sessions were missing from the day the table shipped, the exact
    # same shape as harness_messages' own gap above: FK-free by construction (neither
    # table declares a REFERENCES/FOREIGN KEY, a plain composite PK on each, no
    # relationship to anything else in this tuple), so no ordering constraint, but
    # their absence meant a wire-resume-to-store lane hit real cross-test
    # contamination: many test_trigger.py/test_cli.py fixtures reuse the same literal
    # session id constant (FULL_SID, _RESUME_SID) across dozens of DIFFERENT test
    # functions, each writing different transcript bytes under that id: `ingest_path`'s
    # own idempotent `ON CONFLICT (harness, anchor_sid, line_idx) DO NOTHING` means
    # whichever test ran first in a session permanently owns that anchor_sid's stored
    # content for every other test reusing the same id, silently, for the rest of the
    # run.
    "soul_lines", "soul_sessions",
    # soul_dicts (the trained compression dictionaries) is FK-free and holds sealed bytes; a
    # dictionary one test trained must never be the active one for the next
    "soul_dicts",
    # soul_lines_cold (the cold tier): the third instance of this exact omission
    # class, caught live while building the encryption key-rotation path:
    # rewrap_soul_lines_key's own dry-run census, run against the shared suite-wide
    # DB, found other tests' cold-tier rows (encrypted under the real conftest
    # OSIRIS_SOUL_KEY, undecryptable under a fresh per-test key never used to write
    # them) counted as "broken", failing a test that only ever touched its own rows.
    # FK-free by construction, same unordered position as its hot-tier sibling above.
    "soul_lines_cold",
    "sweep_ledger", "triggers", "watermarks",
    # agent_sessions, conversation_pointers, message_moves and seat_tokens were missing: a
    # session one test recorded was still there for the next (see
    # tests/test_reset_covers_every_table.py, which shows it and keeps the class out).
    # All four are FK-free, so they need no place in the order.
    "agent_sessions", "conversation_pointers", "message_moves", "seat_tokens",
    # these four must come LAST, in this order: each is the PARENT side of an
    # internal FK from a table above it in this tuple (alerts->compositions,
    # handoffs->helper_runs, harness_turns->harness_sessions,
    # message_recipients->fleet_messages), so a CHILD row can still reference it
    # while everything above deletes. Deleting a parent before its child violates
    # the FK: this order was wrong once already (caught live: the first version of
    # this tuple had the direction backwards, an inverted topological sort that a
    # timing-only benchmark against empty tables never exercised; the real suite's
    # FK violations on handoffs->helper_runs are what caught it). Everything above
    # this line has no FK to anything else in this tuple (verified via the
    # pg_constraint query above, then re-verified against real referencing rows, not
    # just an empty-table benchmark, for all four pairs before landing this fix) and
    # can run in any order relative to each other.
    "compositions", "fleet_messages", "harness_sessions", "helper_runs",
)


# PYTEST-XDIST PARALLELIZATION: pg_dsn used to be one session-scoped PostgresContainer
# per pytest PROCESS. Under `-n auto`, xdist runs each worker as its OWN process; that
# fixture, unmodified, would silently start N separate containers (one per worker),
# which is legal but exactly the "one container per run" docker load this build
# exists to keep flat, multiplied by worker count instead of collapsed to one. ONE
# container instead, shared by every worker, each worker with its OWN DATABASE inside
# it (test_gw0, test_gw1, ..., "test" itself, unchanged, outside xdist): parallelism
# at the pytest level, on top of (not instead of) the per-database ordered-DELETE
# isolation between tests within a worker.
#
# WHY HOOKS, NOT A FIXTURE, OWN THE CONTAINER: xdist's controller process never runs a
# test and never evaluates a test-scoped fixture; only worker processes do. A
# session-scoped fixture body only runs inside a worker, so nothing "session-scoped"
# can single-flight across workers; every worker would independently race to be the
# one that starts it. `pytest_configure`/`pytest_unconfigure` are different: real
# pytest hooks, and they DO fire once in the controller too. `hasattr(config,
# "workerinput")` is xdist's own documented way to tell a worker's pytest_configure
# from the controller's (or a plain non-xdist run's, which takes the same branch as
# the controller since it IS the only process either way): a worker's config carries
# that attribute, the others don't. So the controller starts the ONE container in its
# own pytest_configure and stops it in pytest_unconfigure; a worker's pytest_configure
# sees workerinput and does nothing.
#
# HANDOFF VIA workerinput, NOT A SHARED TEMP FILE: `pytest_configure_node(node)` is
# xdist's own controller-side hook, fired once per worker right before that worker
# starts, specifically for handing controller-computed data down
# (`node.workerinput[...] = ...`): the documented channel for exactly this, no
# polling and no lock file needed.
#
# NO RYUK-DISABLE NEEDED: testcontainers' default reaper ties a container's cleanup to
# the process that started it staying connected; that process here is the controller,
# which by construction stays alive for the whole run (xdist's controller doesn't
# finish until every worker has finished and reported back): the same lifetime
# invariant that already held before this change, now spanning N workers instead of
# one process's own tests.
_CONTAINER: dict[str, PostgresContainer | RedisContainer] = {}


# THE LIVE-DB GUARD: a reproduction harness once reached the LIVE fleet graph instead
# of an isolated fixture DB, the twin of dev_env.refuse_silent_live_db one layer over.
# That guard stops a bare SCRIPT invocation from silently defaulting to the live DSN;
# this one stops a pytest PROCESS from ever opening one at all, no matter how deep the
# call: a fixture, a script imported and driven by a repro test, a CLI/orchestrator
# function called directly. Same rule (never infer from cwd, key on the DSN itself):
# the only DSNs this process may ever open are THIS session's own testcontainer's
# host:port, learned once at container start and never trusted from an env var or a
# caller's own claim. Patches BOTH asyncpg entrypoints (create_pool:
# src.db.pool.create_pool's own primitive, and every scripts/*.py direct caller;
# connect: the bare-connection callers like osiris_stophook.py/osiris_fleet_glance.py)
# so nothing in this process can route around it by skipping src.db.pool. Installed
# once per process (the controller's own copy is inert dead weight under xdist, a
# controller never runs a test, but harmless to install there too; the worker's own
# copy, in its own process, is the one that matters).
def _dsn_host_port(dsn: str | None, host: object = None, port: object = None) -> tuple[str, str]:
    """Extract (host, port) the same way asyncpg itself would resolve a connection
    target: either a `dsn` string (the common case, every call site in this repo) or
    bare `host=`/`port=` kwargs (asyncpg.connect's own alternate calling form, unused
    today but a guard keyed only on `dsn` would silently miss it)."""
    from urllib.parse import urlsplit

    if dsn:
        parsed = urlsplit(dsn)
        return str(parsed.hostname), str(parsed.port)
    return str(host), str(port)


# THE ONE NAMED EXEMPTION: a test that deliberately dials a target nothing listens on
# (test_manager's "postgres is unreachable" probe dials 127.0.0.1:1) is not opening a
# live DB, but the guard cannot tell "dead port" from "live DSN" without a heuristic,
# and a heuristic is exactly what the live-DB guard forbids. So the exemption is an
# explicit act at the call site: `with unreachable_dsn_allowed(): ...`, visible in the
# test, greppable, and scoped to that block only. Never a global flag, never an env
# var.
_FOREIGN_DSN_ALLOWED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "osiris_test_foreign_dsn_allowed", default=False)


@contextlib.contextmanager
def unreachable_dsn_allowed() -> Iterator[None]:
    """Let THIS block open a non-testcontainer DSN, for tests that prove failure paths
    against a target nothing listens on. The name says what it is for; using it to reach
    a real database is the defect the guard exists to catch."""
    token = _FOREIGN_DSN_ALLOWED.set(True)
    try:
        yield
    finally:
        _FOREIGN_DSN_ALLOWED.reset(token)


def _install_live_db_guard(host: str, port: str) -> None:
    import asyncpg

    allowed = (host, str(port))
    real_create_pool = asyncpg.create_pool
    real_connect = asyncpg.connect

    def _refuse(kind: str, got: tuple[str, str]) -> None:
        raise RuntimeError(
            f"LIVE-DB GUARD: a pytest process tried {kind} against "
            f"{got[0]}:{got[1]}, not this session's own testcontainer ({allowed[0]}:"
            f"{allowed[1]}). Refused before any network attempt. Route through the "
            "`actions`/`pg_dsn` fixtures, never a hardcoded or env-sourced DSN inside "
            "a test, fixture, or a script called from one."
        )

    async def _guarded_create_pool(dsn: str | None = None, **kwargs: object) -> object:
        got = _dsn_host_port(dsn, kwargs.get("host"), kwargs.get("port"))
        if got != allowed and not _FOREIGN_DSN_ALLOWED.get():
            _refuse("asyncpg.create_pool", got)
        return await real_create_pool(dsn, **kwargs)  # type: ignore[arg-type]

    async def _guarded_connect(dsn: str | None = None, **kwargs: object) -> object:
        got = _dsn_host_port(dsn, kwargs.get("host"), kwargs.get("port"))
        if got != allowed and not _FOREIGN_DSN_ALLOWED.get():
            _refuse("asyncpg.connect", got)
        return await real_connect(dsn, **kwargs)  # type: ignore[arg-type]

    asyncpg.create_pool = _guarded_create_pool  # type: ignore[assignment]
    asyncpg.connect = _guarded_connect  # type: ignore[assignment]


def _install_tool_contract_ceiling_merge_driver() -> None:
    """Self-installs the merge driver for TOOL_CONTRACT_CEILING_CHARS into this repo's
    SHARED git config. `.gitattributes` alone names the driver, but a custom driver's
    own COMMAND is local config only (`git config merge.<name>.driver`), never
    version-controlled, so `.gitattributes` by itself is silent machinery a stranger
    would never find. Worktrees share ONE `.git/config` (confirmed: `git rev-parse
    --git-common-dir` is identical across every worktree here), so registering it from
    any ONE worktree's first pytest run arms it repo-wide.

    The registered command is deliberately WORKTREE-AGNOSTIC (no absolute path to this
    checkout, no `sys.executable`): it `cd`s to `$(git rev-parse --show-toplevel)` first,
    then runs a bare `python3` (stdlib-only script, no venv needed) against the
    repo-relative script path, correct no matter which worktree's merge invokes it,
    including one that didn't exist yet when this was registered.

    Idempotent (only writes when the registered value differs) and never fails the test
    run: a git-config write failure (e.g. read-only `.git`) degrades to a printed warning,
    not a collection error. This is a merge-time safety net, not a test-time one, so its
    own absence must never block the gate it doesn't touch.
    """
    import shlex
    import subprocess

    inner = (
        'cd "$(git rev-parse --show-toplevel)" && '
        'exec python3 scripts/reconcile_tool_contract_ceiling.py "$1" "$2" "$3" "$4"'
    )
    driver_cmd = f"sh -c {shlex.quote(inner)} -- %O %A %B %P"
    try:
        current = subprocess.run(
            ["git", "config", "--local", "--get", "merge.tool_contract_ceiling.driver"],
            capture_output=True, text=True,
        ).stdout.strip()
        if current != driver_cmd:
            subprocess.run(
                ["git", "config", "--local", "merge.tool_contract_ceiling.driver", driver_cmd],
                check=True, capture_output=True,
            )
    except Exception as exc:  # pragma: no cover - defensive, see docstring
        print(f"tool-contract-ceiling merge driver NOT installed: {exc}", file=sys.stderr)


def _install_product_voice_baseline_merge_driver() -> None:
    """Same registration shape as `_install_tool_contract_ceiling_merge_driver` above,
    for scripts/reconcile_product_voice_baselines.py (see that script's own docstring
    for the per-key-minimum rationale). Idempotent, never fails the test run."""
    import shlex
    import subprocess

    inner = (
        'cd "$(git rev-parse --show-toplevel)" && '
        'exec python3 scripts/reconcile_product_voice_baselines.py "$1" "$2" "$3" "$4"'
    )
    driver_cmd = f"sh -c {shlex.quote(inner)} -- %O %A %B %P"
    try:
        current = subprocess.run(
            ["git", "config", "--local", "--get", "merge.product_voice_baseline_min.driver"],
            capture_output=True, text=True,
        ).stdout.strip()
        if current != driver_cmd:
            subprocess.run(
                ["git", "config", "--local", "merge.product_voice_baseline_min.driver",
                 driver_cmd],
                check=True, capture_output=True,
            )
    except Exception as exc:  # pragma: no cover - defensive, see docstring
        print(f"product-voice-baseline merge driver NOT installed: {exc}", file=sys.stderr)


# AF_UNIX SOCKET PATH LENGTH: pytest's own default basetemp is
# "/tmp/pytest-of-<user>/pytest-<N>/", N an ever-growing counter shared across every
# pytest invocation on this box (already past 270 the night this was found, from
# overnight test-running alone), plus, under `-n auto`, xdist's own "popen-gwN/"
# worker segment, plus a long test function name (a tests/test_pty_broker.py socket
# test's tmp_path directory alone is its function name) comfortably exceeds AF_UNIX's
# ~108-byte sun_path limit on Linux. Confirmed live: 121 bytes for that file's two
# longest-named socket tests under -n auto; 111 even under BARE pytest once the
# counter climbs high enough: this was never xdist-exclusive, only newly exposed by
# the extra worker segment tipping an already-fragile path over the counter's current
# value (a length bug waiting to recur in bare pytest too, on a long-lived box, xdist
# or not). A short, PID-keyed basetemp, not pytest's own incrementing counter, which
# only grows and is shared across runs, and unrelated to _CONTAINER's per-run
# Postgres, buys back the byte budget without colliding with any other concurrent
# pytest invocation on this box (a PID is unique to the OS process that holds it,
# controller or worker alike, no coordination needed). Only applied when the caller
# hasn't already passed --basetemp themselves (CI or a human override always wins).
# THE OFFICE-ROOT SEAT-BELT: every one of offices.py's scaffold/sweep functions
# defaults to OSIRIS_OFFICE_ROOT when a caller passes no office_root of its own
# (offices._default_office_root(), re-read fresh on every call, never a module-level
# constant a monkeypatch could miss). Set here, once, before ANY test module imports
# the src package, so a NEW test that simply forgets office_root still lands in a
# throwaway directory instead of the real ~/.osiris/seats/, closed for every CURRENT
# and FUTURE test in this tree at once, rather than one call site at a time.
# PID-keyed (mirrors basetemp just above) so concurrent pytest invocations on this
# same box, another worktree's own run, never share, or race over, one directory.
_TEST_OFFICE_ROOT = Path(tempfile.mkdtemp(prefix=f"osiris-test-seats-{os.getpid()}-"))
os.environ["OSIRIS_OFFICE_ROOT"] = str(_TEST_OFFICE_ROOT)
# in-process test clients use made-up one-word host names; see src/api/read_guard.py
os.environ["OSIRIS_TEST_ANY_HOST"] = "1"
# No test may reach the memory server that runs on this machine: a command under test that calls
# it would read the live graph (four did, unnoticed, until the server could say which database it
# serves). Port 1 refuses at once; a test that needs a server starts its own and sets this itself.
os.environ["OSIRIS_MCP_PORT"] = "1"

# SOUL-STORE ENCRYPTION TEST KEY, FIXED: every soul_store write/read now goes through
# src.ingest.soul_crypto.get_soul_key(), whose real fallback ladder (OS keyring, then
# a 0600 file at /etc/osiris/soul.key) is wrong for a test run in every way: no
# permission to write /etc/osiris, and (the load-bearing reason for a FIXED key
# rather than one generated fresh here) xdist runs each test worker as its own OS
# process with its own `os.environ`, so a key minted per-process would make one
# worker's encrypted rows unreadable by any assertion running in another.
# `OSIRIS_SOUL_KEY` (the env override get_soul_key's own docstring names for exactly
# this) is pinned to one constant every worker agrees on, the same discipline
# `LeaseStore`'s own tests already use a fixed `KEY` constant for, adapted for a
# module with no per-call key param.
os.environ.setdefault("OSIRIS_SOUL_KEY", "nq4cGwKz9TMd_Nl8ZV8rrhonPw_P_KR7HqCZN_V6qVQ=")


def _default_basetemp() -> str:
    """THE ENOSPC INCIDENT'S OWN ROOT CAUSE (found while building its own early-warning
    instrument): this PID-keyed basetemp used to be a LITERAL "/tmp/..." path, never
    derived from `$TMPDIR`, so every gate run following the documented convention
    ("TMPDIR=/var/tmp/osiris-scratch .venv/bin/pytest ...") still wrote its basetemp
    (every tmp_path fixture's actual files) straight onto the constrained tmpfs
    regardless, uncleaned, forever (pytest's own retention-pruning only ever revisits
    its OWN auto-numbered default basetemp naming, never a caller-supplied one: a
    fresh PID every invocation means no run ever revisits, let alone prunes, a
    previous run's now-orphaned directory). Confirmed live: 92 leftover
    `/tmp/pt-<pid>` trees from one ordinary day of fleet activity already accounted
    for 233,279 of 235,301 files under /tmp (99.1%) at measurement time.

    `$TMPDIR` now WINS when the caller (gate_hook.py, or a human following the same
    convention) sets it, the same respect-for-caller-intent `pytest_configure` already
    gives an explicit `--basetemp`; absent that, `/var/tmp` (real disk, 507G free, no
    fixed inode ceiling the way tmpfs has) is the new default rather than `/tmp`, the
    same non-tmpfs choice gate_hook.py's own `_SAFE_TMPDIR` already encodes, now the
    UNCONDITIONAL default instead of something a caller has to remember to request.
    The PID-keyed shortening itself (the AF_UNIX sun_path-length fix above) is
    unchanged: `/var/tmp` costs 4 more bytes than `/tmp`, comfortably inside the
    margin that fix bought back."""
    base = os.environ.get("TMPDIR") or "/var/tmp"
    return f"{base}/pt-{os.getpid()}"


# THE SESSION WATCHDOG (the deadlock fix): pytest-timeout's own per-test ceiling (see
# the ini `timeout` above) covers a test that hangs WHILE RUNNING; it does nothing for
# the shape one real incident actually was, an xdist CONTROLLER at 0% CPU in
# futex_do_wait with no worker processes visible at all (workers dead or hung, the
# controller waiting on a report that will never arrive; --max-worker-restart=2 above
# covers a worker that dies and gets replaced, this covers the controller's own wait
# never resolving either way). `_last_report_at` is a one-element mutable box (not a
# plain module global float) so `pytest_runtest_logreport` can rebind it from any
# thread without a `global` statement; started only in the SAME branch that starts the
# Postgres/Redis containers below (the controller, or this same process outside
# xdist; an actual xdist WORKER never reaches this point, `pytest_configure` returns
# before it). A daemon thread: it must never keep the process alive past a normal exit
# on its own.
_last_report_at = [0.0]
_watchdog_stop = threading.Event()
_WATCHDOG_SILENCE_LIMIT_S = 600  # ten minutes with no test report at all = hung, not slow
_WATCHDOG_POLL_S = 20


def _say_who_held_the_lock(nodeid: str) -> None:
    """A test failed on a lock timeout: write what the database's log says about waits for locks
    (who waited, who held), the one thing a rerun alone would not show. Controller side."""
    pg = _CONTAINER.get("pg")
    if pg is None:
        return
    try:
        out = pg.get_wrapped_container().logs(tail=400).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - this is only a help for reading the failure
        return
    lines = [ln for ln in out.splitlines() if "lock" in ln.lower() or "DETAIL" in ln
             or "STATEMENT" in ln][-40:]
    if lines:
        sys.stderr.write(f"\n[lock timeout in {nodeid}] the database's log about lock waits:\n"
                         + "\n".join(lines) + "\n")


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    """Fires for EVERY report (setup/call/teardown, every outcome) in the process that
    collects it: the controller too, under xdist, since it re-fires this hook for
    every report a worker forwards it (the documented channel; this is not a
    local-only hook). The watchdog thread (started only in the controller/standalone
    process, see `pytest_configure` below) reads this same box; a worker process
    rebinding it too is harmless, nothing there ever reads it, since no watchdog
    thread runs in a worker."""
    if report.failed and "lock timeout" in str(getattr(report, "longreprtext", "")):
        _say_who_held_the_lock(report.nodeid)
    _last_report_at[0] = time.monotonic()


def _stop_containers_quickly() -> None:
    """Before a hung run is ended hard: stop its containers, but wait for that no longer than
    twenty seconds (the library's cleaner still has them if it takes longer)."""
    def _stop() -> None:
        for name in list(_CONTAINER):
            box = _CONTAINER.pop(name, None)
            if box is not None:
                with contextlib.suppress(Exception):
                    box.stop()

    worker = threading.Thread(target=_stop, daemon=True)
    worker.start()
    worker.join(20)


def _watchdog_loop() -> None:
    while not _watchdog_stop.wait(_WATCHDOG_POLL_S):
        silent_for = time.monotonic() - _last_report_at[0]
        if silent_for > _WATCHDOG_SILENCE_LIMIT_S:
            sys.stderr.write(
                f"\n[session watchdog] no pytest_runtest_logreport in {silent_for:.0f}s "
                f"(limit {_WATCHDOG_SILENCE_LIMIT_S}s): controller-side hang presumed "
                "(dead/hung xdist workers, or a bare run stuck outside any single test's "
                "own per-test timeout). Dumping every thread's stack, then os._exit(3), "
                "because a hang here must never outlive this ceiling.\n")
            sys.stderr.flush()
            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
            sys.stderr.flush()
            _stop_containers_quickly()
            os._exit(3)  # not sys.exit: a wedged process needs a hard exit, and this
            # thread's own caller (pytest's own run loop) is exactly what's presumed stuck


def pytest_configure(config: pytest.Config) -> None:
    if config.option.basetemp is None:
        config.option.basetemp = _default_basetemp()
    if hasattr(config, "workerinput"):
        wi = config.workerinput  # type: ignore[attr-defined]
        _install_live_db_guard(str(wi["pg_host"]), str(wi["pg_port"]))
        return  # an xdist worker: the controller (or, outside xdist, this same
        # process, since it then takes this same branch itself) owns the containers
    _last_report_at[0] = time.monotonic()  # started fresh here, not at import time:
    # a slow container pull/start below must not already count against the silence budget
    threading.Thread(target=_watchdog_loop, name="osiris-session-watchdog",
                     daemon=True).start()
    _install_tool_contract_ceiling_merge_driver()
    _install_product_voice_baseline_merge_driver()
    pg = start_postgres()  # on the host's network: see tests/host_containers.py
    _CONTAINER["pg"] = pg
    _install_live_db_guard(pg.get_container_host_ip(), str(pg.get_exposed_port(5432)))
    # SAME PATTERN AS pg: one container, not one per xdist worker; redis_url used to
    # be plain session-scoped, so `-n auto` silently started N containers instead of
    # collapsing to one, exactly the pg_dsn defect fixed above. Workers get separate
    # DB INDICES inside the one container (`redis_url` fixture, below) rather than
    # separate containers, Redis's own per-connection SELECT, no CREATE DATABASE
    # equivalent needed. `--databases 64` raises the default 16-DB ceiling well past
    # any plausible `-n auto` worker count on this box, the same headroom reasoning
    # pg_dsn's per-worker CREATE DATABASE never had to make (postgres has no such
    # fixed ceiling).
    redis = start_redis(databases=64)
    _CONTAINER["redis"] = redis
    # a run that is told to stop (a time limit, a closed window) stops its containers itself
    host_containers.stop_on_signal(_CONTAINER)
    # and says, once, which test containers of earlier runs still stand (it removes none)
    for line in host_containers.describe_standing(
            host_containers.standing_containers(), time.time()):
        sys.stderr.write(f"[test containers left behind] {line}\n")


_TEMPLATE_DB = "osiris_migrated_template"
_template_made: list[bool] = []


def _make_migrated_template(host: str, port: int) -> None:
    """Migrate one database to head, once for the whole run, as the template that every worker's
    own database is copied from (creating a database from a template takes a fifth of a second;
    migrating one from nothing took 5 s on a quiet computer and up to 29 s on a busy one, once
    for each worker, all at the same time). Controller side only."""
    if _template_made:
        return
    admin_dsn = f"postgresql://test:test@{host}:{port}/test"
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(_TEMPLATE_DB)))
    before = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = f"postgresql://test:test@{host}:{port}/{_TEMPLATE_DB}"
    try:
        command.upgrade(Config("alembic.ini"), "head")
    finally:
        if before is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = before
    # the Type catalog too: the first test of every worker used to seed it (about 22 s on a busy
    # computer, four times at once); `actions` finds it there and skips it
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(_seed_template(f"postgresql://test:test@{host}:{port}/{_TEMPLATE_DB}"))
    finally:
        loop.close()
    _template_made.append(True)


async def _seed_template(dsn: str) -> None:
    from src.ontology.catalog import seed_catalog

    pool = await create_pool(dsn)
    try:
        await seed_catalog(Actions(pool))
        await pool.execute("DELETE FROM outbox")      # seeding is not an event a test's watch sees
    finally:
        await pool.close()


def pytest_configure_node(node: pytest.Item) -> None:  # xdist controller-only hook
    pg = _CONTAINER["pg"]
    _make_migrated_template(pg.get_container_host_ip(), int(pg.get_exposed_port(5432)))
    node.workerinput["pg_template"] = _TEMPLATE_DB  # type: ignore[attr-defined]
    node.workerinput["pg_host"] = pg.get_container_host_ip()  # type: ignore[attr-defined]
    node.workerinput["pg_port"] = pg.get_exposed_port(5432)  # type: ignore[attr-defined]
    redis = _CONTAINER["redis"]
    node.workerinput["redis_host"] = redis.get_container_host_ip()  # type: ignore[attr-defined]
    node.workerinput["redis_port"] = redis.get_exposed_port(6379)  # type: ignore[attr-defined]


def pytest_unconfigure(config: pytest.Config) -> None:
    _watchdog_stop.set()  # a normal finish must not leave the daemon thread polling,
    # harmless either way (daemon, dies with the process), but a clean stop is cheap
    pg = _CONTAINER.pop("pg", None)
    if pg is not None:
        pg.stop()
    redis = _CONTAINER.pop("redis", None)
    if redis is not None:
        redis.stop()
    shutil.rmtree(_TEST_OFFICE_ROOT, ignore_errors=True)


@pytest.fixture(scope="session")
def pg_dsn(request: pytest.FixtureRequest, worker_id: str) -> Iterator[str]:
    """The shared container's DSN for THIS worker's own database. `worker_id`
    ("master" outside xdist, "gw0"/"gw1"/... under it) is pytest-xdist's own
    fixture. Migrated to head once per worker process (session-scoped: once per
    worker under xdist, once total otherwise) since each worker's database starts
    empty. The Type catalog is seeded lazily by the `actions` fixture below (a cheap
    existence check, real seed only on the first test that needs it) rather than
    here: a session-scoped ASYNC fixture proved unreliable under pytest-asyncio's
    per-function event loop default (see `actions`'s own docstring); unaffected by
    this change, it already ran per-database, not per-container."""
    workerinput = getattr(request.config, "workerinput", None)
    if workerinput is not None:
        host, port = workerinput["pg_host"], workerinput["pg_port"]
    else:
        pg = _CONTAINER["pg"]
        host, port = pg.get_container_host_ip(), pg.get_exposed_port(5432)

    # "test" (the container's own default db) IS worker "master"'s database: matches
    # this fixture's exact pre-xdist behavior 1:1 when nobody passes -n. Only actual
    # xdist workers get a freshly CREATEd database.
    db_name = "test" if worker_id == "master" else f"test_{worker_id}"
    admin_dsn = f"postgresql://test:test@{host}:{port}/test"
    if db_name != "test":
        # no existence check needed: db_name is unique per (fresh, ephemeral)
        # container per worker, and this fixture body runs at most once per worker
        # process (session scope): nothing else can have created it first.
        template = (workerinput or {}).get("pg_template")
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            if template:      # copied from the one database the controller migrated
                conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(db_name), sql.Identifier(template)))
            else:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    else:
        template = None

    dsn = f"postgresql://test:test@{host}:{port}/{db_name}"
    os.environ["DATABASE_URL"] = dsn  # env.py reads this and converts to a sync psycopg URL
    if not template:
        command.upgrade(Config("alembic.ini"), "head")
    yield dsn


@pytest.fixture(autouse=True)
def _host_disk_is_not_a_test_input(monkeypatch: pytest.MonkeyPatch) -> None:
    """The bulk-rewrite jobs stop when the root disk is short of room (the disk and WAL
    brake), so a test that runs one of them would pass or fail by how full THIS machine's
    disk happens to be. Every test sees a roomy disk unless it sets its own figure
    (tests/test_disk_brake.py does, through the same attribute)."""
    from src.orchestrator import disk_brake

    monkeypatch.setattr(disk_brake, "disk_usage", lambda: (5 * 1024 ** 4, 10 * 1024 ** 4))


@pytest.fixture(autouse=True)
def _time_machine_reads_nothing_of_this_machines(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The time machine's three saved files (the open throwaway's record, the NAS restore map and
    the NAS dump map) and its vault live under this user's home, and a real `osiris
    time-machine refresh` run on this box writes the dump map: a test that read it would pass or
    fail by what the NAS held that day. Every test sees empty ones in its own directory, and the
    time machine's tests also see an empty vault; a test that needs one sets its own, which
    wins because it is set later."""
    own = tmp_path / "time-machine-state"
    monkeypatch.setenv("OSIRIS_TIME_MACHINE_STATE", str(own / "time_machine.json"))
    monkeypatch.setenv("OSIRIS_RESTORE_POINTS_FILE", str(own / "restore_points.json"))
    monkeypatch.setenv("OSIRIS_TM_RESTIC_FILE", str(own / "time_machine_restic.json"))
    monkeypatch.setenv("OSIRIS_TM_SCRATCH", str(own / "scratch"))
    monkeypatch.setenv("OSIRIS_TM_DRILL_FILE", str(own / "time_machine_drill.json"))
    monkeypatch.setenv("OSIRIS_CONDENSING_DIR", str(own / "condensing"))
    monkeypatch.setenv("OSIRIS_CONDENSE_ACTS_DIR", str(own / "condense-acts"))
    if request.module.__name__.rsplit(".", 1)[-1].startswith("test_time_machine"):
        from src.orchestrator import time_machine

        monkeypatch.setattr(time_machine, "VAULT_DIR", own / "vault")


@pytest.fixture(autouse=True)
def _the_worker_does_not_ask_the_real_program_about_itself(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker's pass keeps notes about the program's login and version for the operator's
    page (program_notes.py): asking starts the real `claude` and the page would read this
    machine's saved notes. Every test sees none kept, in its own file, and a pass that asks
    nothing; tests/test_program_notes.py asks for itself."""
    from src.orchestrator import program_notes

    monkeypatch.setattr(program_notes, "_path", lambda: tmp_path / "program-notes.json")
    if request.module.__name__.rsplit(".", 1)[-1] != "test_program_notes":
        async def nothing() -> bool:
            return False

        monkeypatch.setattr(program_notes, "refresh_when_due", nothing)


@pytest.fixture(autouse=True)
def _a_deploy_under_test_touches_no_real_socket_unit(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`osiris deploy` makes sure the socket units are listening (systemctl --user). A test of the
    deploy must not enable or start one on this machine: it sees none, unless it hands in its own
    (tests/test_console_socket.py asks for itself)."""
    if request.module.__name__.rsplit(".", 1)[-1] == "test_console_socket":
        return
    from src import cli

    async def none(root: object, systemctl: object = None) -> list[str]:
        return []

    monkeypatch.setattr(cli, "_real_ensure_sockets", none)


@pytest.fixture(autouse=True)
def _network_targets_are_not_resolved(monkeypatch: pytest.MonkeyPatch) -> None:
    """A network offload target is checked for a tunnel route (at home or away) by resolving
    its host and asking the kernel; a test must not depend on this machine's DNS or routes.
    Unresolvable means "tell by trying", which is what every offload test already assumed;
    tests/test_network_presence.py sets its own addresses and route text."""
    from src.orchestrator import network_presence

    monkeypatch.setattr(network_presence, "resolve_address", lambda host: None)


@pytest.fixture(autouse=True)
def _no_inherited_git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test inherits git's per-invocation GIT_* variables. Defence in depth.

    THE INCIDENT: git exports GIT_DIR and GIT_INDEX_FILE, both ABSOLUTE, into every
    hook it runs FROM A LINKED WORKTREE. The pre-commit gate runs in worktrees and
    spawned pytest with the ambient environment. GIT_DIR overrides repository
    discovery for the whole subprocess tree, and `git -C <dir>` does NOT rescope it:
    `-C` chdirs, nothing more. So every fixture in this suite that builds its own
    throwaway repo, all of them correctly `-C`-scoped, was writing into the shared
    repository: identity overwritten to test/test@test, HEADs repointed to a
    fabricated orphan branch, core.bare set on the main checkout, and both installed
    hooks replaced with stubs, which disarmed the gate and push_guard repo-wide,
    silently.

    scripts/gate_hook.py:_pytest_env() is the choke point and closes that path. THIS
    is the belt to its braces, and it covers what the choke point cannot: the suite
    run any OTHER way under a poisoned environment, a bare `pytest` from a shell that
    has GIT_DIR set, CI wired differently, a future hook that shells out to tests.
    Every one of those was hypothetical the day before the incident, and so was the
    incident.

    Deleted, never blanked: an empty GIT_DIR is not "unset", it is a git directory
    whose path is the empty string, which fails differently and just as wrongly.
    monkeypatch restores the real environment at teardown, so a test that
    deliberately sets GIT_* for its own subprocess is unaffected: this only removes
    what was INHERITED."""
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _strict_schema() -> Iterator[None]:
    """Enforce the semantic layer in CI: any object/link type a test emits that the
    catalog doesn't declare RAISES. Runtime stays warn-only. Flips BOTH the legacy
    ontology/schema.py flag (still consulted by not-yet-migrated callers: labels.py,
    app.py, mcp_server.py) and the new graph-backed catalog.py flag (actions/core.py's
    own write path): remove the schema.py half once every caller has migrated off it."""
    from src.ontology import catalog, schema

    schema.set_strict(True)
    catalog.set_strict(True)
    try:
        yield
    finally:
        schema.set_strict(False)
        catalog.set_strict(False)


@pytest.fixture(autouse=True)
def _no_ambient_deploy_gate_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """THE SELF-REFUTING FULL-SUITE DEPLOY GATE: arming
    OSIRIS_DEPLOY_FULL_SUITE_GATE/OSIRIS_DEPLOY_CHAOS_GATE via env for a real deploy
    makes `full_suite_gate`'s own spawned pytest subprocess INHERIT that exact env.
    Every `cmd_deploy` call anywhere in this suite that never explicitly injects its
    own `deploy_settings` (nearly all of them, 20+ call sites across test_cli.py and
    test_deploy_guard.py test something else entirely and were never meant to care
    about either flag) would otherwise read the ambient-armed value as True and try to
    invoke the REAL `_real_full_suite_gate`/`_real_chaos_gate` defaults: a pytest run
    recursively spawning itself, or a genuine SIGKILL chaos replay against live
    daemons, fired by a test that never asked for either. Scrubbed here,
    unconditionally, for every test in the suite: never a partial fix scoped to the
    handful of tests that happen to name these flags. A test that DOES want one armed
    passes its own explicit `deploy_settings=Settings(osiris_deploy_..._gate=True)`
    (`cmd_deploy`'s injectable Settings param: init kwargs beat env in
    pydantic-settings, so this fixture leaving the env scrubbed never overrides that
    test's own explicit construction)."""
    monkeypatch.delenv("OSIRIS_DEPLOY_FULL_SUITE_GATE", raising=False)
    monkeypatch.delenv("OSIRIS_DEPLOY_CHAOS_GATE", raising=False)


@pytest.fixture(autouse=True)
def _no_real_key_setup(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory,
                       ) -> None:
    """AUTOMATIC KEY SETUP MUST NEVER TOUCH A REAL CREDENTIAL STORE FROM A TEST: `osiris
    deploy` now mints the encryption key and backup password when they are absent
    (`src.cli._real_ensure_key_setup`), so every `cmd_deploy` call in this suite that does
    not inject its own `ensure_key_setup` would otherwise create real credentials on the
    machine running the tests. Replaced here, unconditionally, with a fake that reports a
    box already set up; a test of the setup step injects its own. The two state files the
    status readers use (the encryption progress record and the recovery-check receipt) are
    pointed at a scratch directory for the same reason: a stray real record on a developer's
    box must never colour a status assertion."""
    async def _already_set_up() -> dict[str, object]:
        return {"ok": True, "minted": False, "key": "present", "backup_password": "present"}

    monkeypatch.setattr("src.cli._real_ensure_key_setup", _already_set_up)
    state = tmp_path_factory.mktemp("key_state")
    monkeypatch.setenv("OSIRIS_SOUL_ENCRYPT_PROGRESS_FILE", str(state / "encrypt_progress.json"))
    monkeypatch.setenv(
        "OSIRIS_SOUL_RECOMPRESS_PROGRESS_FILE", str(state / "recompress_progress.json"))
    monkeypatch.setenv("OSIRIS_RECOVERY_VERIFY_RECEIPT_FILE", str(state / "verify_receipt.json"))
    # the off-box recovery copies and the scheduled restore drill (run from the offload tick)
    # write receipts and would run a real restic restore: redirected and stubbed the same way
    monkeypatch.setenv("OSIRIS_RECOVERY_COPIES_FILE", str(state / "recovery_copies.json"))
    # the user-level Claude config that deploy/onboard read (and deploy writes): never the
    # developer's own ~/.claude.json or ~/.claude/settings.json
    claude_home = tmp_path_factory.mktemp("claude_home")
    monkeypatch.setenv("OSIRIS_CLAUDE_HOME", str(claude_home))
    monkeypatch.setenv("OSIRIS_RESTORE_DRILL_RECEIPTS_FILE", str(state / "drill_receipts.json"))

    def _no_real_drill(repo_url: str) -> str | None:
        return "restore drills do not run inside tests unless a test injects its own"

    monkeypatch.setattr("src.orchestrator.scheduled_drill._real_run_drill", _no_real_drill)


@pytest.fixture(autouse=True)
def _no_loaded_soul_dictionaries() -> None:
    """A compression dictionary lives decrypted in process memory; one test's must never be
    the active one (or even known) in the next, or a later test would write a format its own
    database cannot read back."""
    from src.ingest import soul_crypto

    soul_crypto.clear_dictionaries()


@pytest.fixture(autouse=True)
def _no_real_home_state(monkeypatch: pytest.MonkeyPatch,
                        tmp_path_factory: pytest.TempPathFactory) -> None:
    """NO TEST MAY RESOLVE A CREDENTIAL OR STATE FILE UNDER THE REAL HOME: a deploy on a
    developer's machine mints a real encryption key and backup password into its own
    credential store, and a test that merely READS the default location then sees them
    (the "no backup password" tests failed on any box that had ever deployed). Every
    location those readers resolve is pointed at scratch, for every test: the XDG config and
    state roots (the credential store, the state files), and the explicit file overrides for
    the encryption key, the backup password, the offload receipts and the lease key. A test
    that needs a specific layout still sets its own values on top of these. The guard test
    in test_no_real_home_state.py proves the redirect is complete."""
    home = tmp_path_factory.mktemp("scratch_home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "state"))
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(home / "config" / "osiris" / "soul.key"))
    monkeypatch.setenv("OSIRIS_RESTIC_PASSWORD_FILE",
                       str(home / "config" / "osiris" / "restic.password"))
    monkeypatch.setenv("OSIRIS_OFFLOAD_RECEIPTS_FILE", str(home / "state" / "offload.json"))
    monkeypatch.setenv("OSIRIS_LEASE_KEY_FILE", str(home / "config" / "osiris" / "lease.key"))
    monkeypatch.setenv("OSIRIS_GRAPH_SNAPSHOT_FILE", str(home / "state" / "graph_snapshot.bin"))
    monkeypatch.setenv("OSIRIS_MAIL_BUMP_FILE", str(home / "state" / "mail-bump"))
    monkeypatch.setenv("OSIRIS_STATUSLINE_RENDER_DIR", str(home / "state" / "statusline-render"))
    for variable, name in {
        "OSIRIS_PRUNE_APPLIED_FILE": "prune_applied.json",
        "OSIRIS_PRUNE_HELD_FILE": "prune_held.json",
        "OSIRIS_ENVELOPE_DRILL_RECORD_FILE": "envelope_drill.json",
        "OSIRIS_AT_HOME_STATE_FILE": "at_home.json",
        "OSIRIS_AT_HOME_COVERAGE_FILE": "plaintext_coverage.json",
        "OSIRIS_AT_HOME_PLAINTEXT_CHOICE_FILE": "plaintext_choice.json",
        "OSIRIS_REPO_THINNING_FILE": "repo_thinning.json",
        "OSIRIS_PITR_RECEIPT_FILE": "pitr_drill_receipt.json",
    }.items():
        monkeypatch.setenv(variable, str(home / "state" / name))
    # this one has no variable of its own
    monkeypatch.setattr("src.orchestrator.context_disagreement.DEFAULT_LOG",
                        str(home / "state" / "context_pct_disagreements.jsonl"))


@pytest.fixture(autouse=True)
def _no_test_writes_the_real_state() -> Iterator[None]:
    """The files above are the known ones; this fails a test that writes any other file in this
    machine's own state or key folders (tests/real_state_guard.py)."""
    yield
    refused = real_state_guard.GUARD.take()
    assert not refused, "a test tried to change this machine's own state:\n" + "\n".join(refused)


@pytest.fixture(autouse=True)
def _reset_settings_overlay_cache() -> None:
    """The settings overlay (settings_service.py) caches the whole `settings` table
    in a module-level dict for a 30s TTL: real, load-bearing in production (one
    query, not one per registered key), but a genuine cross-test leak risk here: two
    tests writing the SAME key within that window in the same xdist worker would
    otherwise see each other's value. Reset before every test."""
    from src.orchestrator.settings_service import _invalidate_overlay_cache

    _invalidate_overlay_cache()


@pytest_asyncio.fixture
async def actions(pg_dsn: str) -> AsyncIterator[Actions]:
    pool = await create_pool(pg_dsn)
    async with pool.acquire() as conn, conn.transaction():
        # THE CATALOG SURVIVES THE RESET: every table in _RESET_TABLES is cleared
        # FIRST, in its own dependency order (see that tuple's comment); rooms/cases/
        # objects/assertions are excluded, same as before the TRUNCATE -> DELETE
        # change (see its own comment for the two-hop CASCADE leak this still avoids:
        # rooms -> cases -> assertions). Wrapped in one explicit transaction
        # (conn.transaction()) so 31 sequential DELETEs commit atomically together: a
        # mid-sequence failure now rolls back everything instead of leaving a
        # partially-reset database for the next test, which a single TRUNCATE
        # statement never risked but never needed either.
        for table in _RESET_TABLES:
            await conn.execute(f"DELETE FROM {table}")
        # objects/assertions: spare exactly the Type rows the catalog check below
        # seeds. assertions.id is bigserial and this scoped delete does NOT reset it
        # (DELETE never resets a sequence, unlike the old TRUNCATE ... RESTART
        # IDENTITY): checked before landing this, no test asserts a literal
        # assertions.id value (grepped tests/ + src/ for one; every read is by a
        # dynamically-fetched id, never a hardcoded literal).
        await conn.execute(
            "DELETE FROM assertions a USING objects o "
            "WHERE a.object_id = o.id AND o.type <> 'Type'")
        await conn.execute("DELETE FROM objects WHERE type <> 'Type'")
        # cases and rooms LAST, after the two deletes above: by now nothing in
        # `assertions` still holds a case_id (Type rows never carry one; every other
        # row is already gone), so plain DELETEs satisfy every FK with zero
        # referencing rows left to violate.
        await conn.execute("DELETE FROM cases")
        await conn.execute("DELETE FROM rooms")
    actions_ = Actions(pool)
    # SEED ONCE, CHEAPLY CHECKED EVERY TEST (not a session-scoped async fixture:
    # pytest-asyncio's per-function event loop default makes that scoping unreliable:
    # a session-scoped async fixture silently re-running, or not surviving, across
    # per-test loops is exactly the kind of framework interaction to verify rather
    # than trust). The scoped delete above preserves Type rows across every test's
    # reset, so after the real first-test seed this is one fast indexed existence
    # check, not a re-seed: cheap enough it was never worth the fixture-scoping risk
    # to avoid.
    from src.ontology.catalog import is_known_object_type, seed_catalog

    if not await is_known_object_type(pool, "Organization"):
        await seed_catalog(actions_)
    # THE LEAKING STATE: seed_catalog fires through the same Actions
    # writer as any domain call, so on whichever test draws the "first in this xdist
    # worker" seat, its own outbox reset above is immediately refilled with a thousand-
    # plus object_created/property_added/link_created rows for the Type catalog itself.
    # evaluate_watches' batch claim (LIMIT 500, ORDER BY id) then exhausts entirely on
    # that seeding noise before it ever reaches the test's OWN outbox rows, which land
    # at a far higher id -- order/worker-dependent, since every OTHER test in that worker
    # finds the catalog already seeded and skips this path. Catalog seeding is fixture
    # infrastructure, not a domain event any test's own watch should ever see: clear it
    # again here, unconditionally (cheap no-op when seeding didn't run this test).
    await pool.execute("DELETE FROM outbox")
    try:
        yield actions_
    finally:
        await pool.close()


@pytest_asyncio.fixture
async def case_id(actions: Actions) -> str:
    cid = await actions.pool.fetchval(
        "INSERT INTO cases (name, owner) VALUES ('test-case','analyst:test') RETURNING id"
    )
    return str(cid)


@pytest.fixture(scope="session")
def redis_url(request: pytest.FixtureRequest, worker_id: str) -> str:
    """The shared container's DSN for THIS worker's own DB INDEX: same shape as
    `pg_dsn` above, one container regardless of `-n auto` worker count, each worker
    isolated by a distinct Redis DB number rather than a distinct container.
    `worker_id` ("master" outside xdist, "gw0"/"gw1"/... under it) maps to index 0
    for master, 1+N for gwN, so a bare pytest run keeps using db 0 exactly like
    before this change."""
    workerinput = getattr(request.config, "workerinput", None)
    if workerinput is not None:
        host, port = workerinput["redis_host"], workerinput["redis_port"]
    else:
        redis = _CONTAINER["redis"]
        host, port = redis.get_container_host_ip(), redis.get_exposed_port(6379)
    db_index = 0 if worker_id == "master" else int(worker_id.removeprefix("gw")) + 1
    return f"redis://{host}:{port}/{db_index}"


@pytest_asyncio.fixture
async def redis_client(redis_url: str) -> AsyncIterator[aioredis.Redis]:
    client = create_redis(redis_url)
    # flushdb, never flushall: the container is now shared across xdist workers, each
    # on its own DB index; flushall would wipe every worker's data, not just this
    # connection's own selected DB.
    await client.flushdb()
    try:
        yield client
    finally:
        await client.aclose()


class _SiteHandler(http.server.BaseHTTPRequestHandler):
    """Tiny site: '/' sets a session cookie; '/protected' needs it (else a
    Cloudflare-ish 403). Lets co-browse capture a real cookie and prove reuse."""

    def log_message(self, *args: object) -> None:  # silence test noise
        pass

    def do_GET(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler API)
        if self.path == "/":
            self.send_response(200)
            self.send_header("Set-Cookie", "session=secret123; Path=/")
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<html><head><title>DPRK News</title></head><body>"
                b"<div id='subs'>12345</div><div id='desc'>state media mirror</div>"
                b"</body></html>"
            )
        elif self.path == "/protected":
            if "session=secret123" in self.headers.get("Cookie", ""):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><span id='secret'>topsecret</span></body></html>")
            else:
                self.send_response(403)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<title>Just a moment...</title>")
        else:
            self.send_response(404)
            self.end_headers()


@pytest.fixture
def local_site() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SiteHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@pytest.fixture(autouse=True)
def _no_wait_between_looks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Thirty tests spent 5 to 12 s each waiting between looks (for a session that the test
    never starts, for a launched window, for a runner to end). What they check is what a look
    finds, so the wait is nothing here; the same tests run, the same number of them."""
    for name, constants in (("src.orchestrator.trigger", ("_ADOPT_POLL_SECS", "_BRIEF_POLL_SECS")),
                            ("src.cli", ("_LAUNCH_POLL_SECS",)),
                            ("src.orchestrator.time_machine", ("_STOP_WAIT_SECS",))):
        mod = sys.modules.get(name)
        for constant in constants if mod is not None else ():
            monkeypatch.setattr(mod, constant, 0.0)


@pytest.fixture
def stack_dsn(pg_dsn: str) -> Iterator[str]:
    """An empty database of its own in this run's Postgres, for a test that starts a whole
    server (scripts/handoff_stack.py): the container start (about 7 s) is not paid again, and the
    test sees nothing of any other. Dropped afterwards."""
    import uuid

    name = f"stack_{uuid.uuid4().hex[:10]}"
    admin = pg_dsn.rsplit("/", 1)[0] + "/test"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield pg_dsn.rsplit("/", 1)[0] + "/" + name
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(name)))
