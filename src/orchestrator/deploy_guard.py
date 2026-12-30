"""deploy_guard: the code-ahead-of-schema alarm, plus the reboot-is-a-deploy confession.
Both are BOOT-TIME checks, not periodic ones. `osiris-preflight.timer` (the existing weekly
audit) is the wrong home for either: no systemd ordering ties it to a service's own boot, so
bolting on there would leave the identical class of gap open for up to 7 days (schema drift)
or indefinitely (an unreviewed reboot). This lives in each service's OWN startup.

LOUD ALARM, NEVER REFUSE-TO-SERVE: `osiris-mcp` is a fleet-wide single point of failure, one
process, one shared pool, the whole fleet's only entry point in. A FALSE POSITIVE from a
buggy check refusing to serve would self-inflict a total outage on every boot, forever,
strictly worse than the silent drift this guard exists to catch. A loud alarm carries no such
asymmetry: a false positive costs one spurious alarm, a true positive achieves exactly the
goal (unmissable, never silent-until-someone-looks) without new blast radius. So: any error
IN the check itself degrades to UNKNOWN, never to a refusal, the same fail-open discipline
as every other net in this codebase (mark_swept, sweep_route, the miner's own health read).

THE REBOOT LEG: on 2026-07-28 09:17 CDT the machine slept and woke, and systemd brought
osiris-mcp/worker/console up on whatever HEAD happened to be checked out. Three commits HELD
for executive review went live with no review, no gates, no smoke, no record. `osiris
deploy`'s own discipline (dirty-tree guard, migration gate, tool-delta narration) only runs
inside `osiris deploy`; a raw service restart or a reboot bypasses all of it. Two candidate
fixes were named: pin services to a deployed ref (a checkout/worktree `osiris deploy`
advances), or a boot-time guard that confesses the gap. THIS LEG IS THE CONFESSION ONLY,
cheap, ships first, never blocks. The ref-pin is a deliberate, un-closed gap: nothing here
prevents an unreviewed boot from serving, it only makes sure nobody can miss that it
happened."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import asyncpg
import httpx

from src.orchestrator.capture import open_or_annotate_persisting_alarm

if TYPE_CHECKING:
    from src.actions.core import Actions

_log = logging.getLogger("osiris.deploy_guard")

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The watermark key `osiris deploy` writes on a successful restart (src/cli.py's own
# `_real_record_deploy`) and this module's reboot guard reads back, the generic cursor
# store (`watermarks`, get_cursor/set_cursor) pulse.py's own `devhead:<repo>` already uses,
# not a new table. Deliberately a DIFFERENT namespace than pulse's `devhead:` key: that one
# tracks the last HEAD the developer-persona heartbeat happened to observe (a read-only
# sensor), a wholly different fact than "the last HEAD that went through the deploy ritual".
_DEPLOY_CURSOR_KEY = "deployed:osiris"


def schema_drift(
    db_version: str | None, code_head: str | None, *, db_version_known: bool | None = None,
) -> str | None:
    """Pure comparison, no IO, isolated-testable. Either side unknown (an empty
    alembic_version table, a script directory that failed to load) means "don't know", never
    drift: only a genuine, confident mismatch between two known values is reported.

    DIRECTION-AWARE: a bare mismatch used to read "code is running ahead of (or behind)",
    the same third-state collapse other checks in this codebase guard against elsewhere,
    just here between two populations with opposite severities. `db_version_known`
    (whether `db_version` exists as a script in
    THIS TREE's own alembic chain, from `check_schema_drift`'s IO half) tells them apart:
    CODE_AHEAD_OF_DB (db_version_known is True or None/undeterminable, the ordinary,
    BENIGN transient between a merge and the next `alembic upgrade head`, already
    migrate-before-restart guarded on `osiris deploy`) from
    DB_AHEAD_OF_TREE (db_version_known is False, this tree has never heard of that
    revision at all, meaning some OTHER branch ran a migration against this shared database
    before merging, the shape that blocked a whole deploy on 2026-08-13). Defaulting an
    undeterminable `db_version_known` to the CALM reading, never the alarm, matches this
    module's own fail-open discipline: a check that cannot tell direction must not manufacture the
    scarier one."""
    if not db_version or not code_head:
        return None
    if db_version == code_head:
        return None
    if db_version_known is False:
        return (f"DB_AHEAD_OF_TREE: DB is at revision {db_version!r}, which this tree's own "
               f"migrations do not recognize, meaning another branch likely ran "
               f"`alembic upgrade`/`osiris migrate` against this shared database before "
               f"merging. Do NOT run `alembic upgrade head`; find and merge the branch "
               f"that owns revision {db_version!r}, or the divergence persists.")
    return (f"CODE_AHEAD_OF_DB: code expects migration head {code_head!r}, DB is at "
           f"{db_version!r}, benign, the ordinary gap between a merge and the next "
           "`alembic upgrade head` (already migrate-before-restart guarded on `osiris "
           "deploy`).")


async def check_schema_drift(pool: asyncpg.Pool) -> str | None:
    """The IO half. ANY failure here, DB unreachable, alembic_version missing, the script
    directory failing to load, degrades to None ("unknown"), never to a refusal."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from alembic.util.exc import CommandError

        cfg = Config(str(_REPO_ROOT / "alembic.ini"))
        sd = ScriptDirectory.from_config(cfg)
        code_head = sd.get_current_head()
        db_version = await pool.fetchval("SELECT version_num FROM alembic_version")
        db_version_known: bool | None = None
        if db_version:
            try:
                sd.get_revision(db_version)
                db_version_known = True
            except CommandError:
                db_version_known = False
        return schema_drift(db_version, code_head, db_version_known=db_version_known)
    except Exception as exc:  # noqa: BLE001, a check that can't complete is UNKNOWN, not a refusal
        _log.warning("schema_drift check failed, treating as unknown: %r", exc)
        return None


async def alarm_schema_drift(pool: asyncpg.Pool, drift: str, *, service: str) -> None:
    """LOUD, never a refusal, and never something that can itself block a boot (callers wrap
    this in their own broad guard too, belt and suspenders on the one rule this whole module
    exists to keep). A durable Thread, idempotent on the drift's own text so a persistent gap
    across many restarts never mints a duplicate, plus a CRITICAL log line, plus an
    operator-desk brief with a generous dedup window (24h, not send_message's own 600s
    default), a schema drift can easily outlive ten minutes across restarts, and re-briefing
    the desk every single boot would be exactly the kind of noise that makes a real alarm
    easy to tune out.

    THE THREAD SUMMARY DELIBERATELY OMITS `service` (a fix for a boot-listener
    double-record bug): open_thread's idempotency is a hash of the summary TEXT
    (`_canon("thread", summary)`), so baking `{service}` into it made osiris-mcp and
    osiris-worker mint two separate Thread objects for the identical drift condition, one
    per listener, instead of converging on one. `service` still survives per-observation:
    the log line, the operator message body, and `source=f"boot:{service}"` (a
    per-assertion witness, not part of the canonical identity) all still name it."""
    from src.actions.core import Actions
    from src.orchestrator.mailbox import send_message

    _log.critical("%s booted against a drifted schema: %s", service, drift)
    actions = Actions(pool)
    # `drift` is now direction-aware and self-describing (schema_drift's own
    # CODE_AHEAD_OF_DB/DB_AHEAD_OF_TREE labels, each carrying its own correct action), so this
    # wrapper no longer hard-codes "run alembic upgrade head", which was actively WRONG
    # advice for the DB_AHEAD_OF_TREE case.
    await open_or_annotate_persisting_alarm(
        actions, f"SCHEMA DRIFT: {drift}",
        kind="obligation", arc="Fleet-Hygiene", severity="alarm", source=f"boot:{service}",
    )
    with contextlib.suppress(Exception):  # the desk being unreachable must not compound the alarm
        await send_message(
            pool, from_agent=f"system:{service}", from_project="osiris", to_project="operator",
            body=f"{service} booted with a drifted schema: {drift}",
            dedup_window_secs=86400,
        )


def _git_head(repo_root: Path) -> str | None:
    """The running code's own on-disk HEAD, same shape as pulse.py's own `_git_head`
    (that one takes a str path for a developer-persona sensor over arbitrary dev repos; this
    one is deploy_guard's own copy, scoped to a Path, so this module has no import-time
    dependency on `src.orchestrator.pulse`). None on any git failure, never raised:
    deploy_guard's fail-open discipline applies here too."""
    try:
        return subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def unreviewed_boot(running_head: str | None, last_deployed: str | None) -> str | None:
    """Pure comparison, no IO, same null-handling discipline as `schema_drift`: either side
    unknown means 'don't know', never a mismatch. A box that has never once run `osiris
    deploy` (no cursor yet) is not evidence of an unreviewed reboot, it's evidence this
    guard is new, or the box is fresh."""
    if not running_head or not last_deployed:
        return None
    if running_head == last_deployed:
        return None
    return (f"running HEAD {running_head!r} was never recorded by `osiris deploy` (last "
           f"recorded deploy: {last_deployed!r})")


async def check_unreviewed_boot(pool: asyncpg.Pool) -> str | None:
    """The IO half, same fail-open discipline as `check_schema_drift`: any failure (git
    missing, not a checkout, the watermark unreadable) degrades to None, never a refusal."""
    try:
        from src.orchestrator.monitor import get_cursor

        running = _git_head(_REPO_ROOT)
        last_deployed = await get_cursor(pool, _DEPLOY_CURSOR_KEY)
        return unreviewed_boot(running, last_deployed)
    except Exception as exc:  # noqa: BLE001, a check that can't complete is UNKNOWN, not a refusal
        _log.warning("unreviewed_boot check failed, treating as unknown: %r", exc)
        return None


def diverged_since_last_deploy(
    running_head: str | None, last_deployed: str | None, *, is_ancestor: bool | None,
) -> str | None:
    """Pure comparison, no IO, same null-handling discipline as `schema_drift`/
    `unreviewed_boot`. DISTINCT from `unreviewed_boot` (which fires on ANY difference,
    including a normal fast-forward advance): this fires ONLY when `last_deployed` is no
    longer an ancestor of `running_head`, the branch was rewritten, reset, or force-moved
    sideways since the last deploy, never just advanced. `is_ancestor=None` means the
    ancestry check itself could not run (a git failure, an unknown sha, a fresh box with no
    prior deploy), 'unknown', never a mismatch (this whole check exists because two
    independent agents, each acting on a locally-correct read, once moved the SAME ref out
    from under each other in the same night; a false alarm here would be exactly the noise
    that teaches a reader to stop looking)."""
    if not running_head or not last_deployed or running_head == last_deployed:
        return None
    if is_ancestor is None or is_ancestor:
        return None
    return (f"HISTORY DIVERGED SINCE THE LAST DEPLOY: {last_deployed!r} (what `osiris "
            f"deploy` last recorded) is no longer an ancestor of the current HEAD "
            f"{running_head!r}. This branch was rewritten, reset, or force-moved sideways, "
            f"not just advanced. If nobody meant to rewrite history, find out who else "
            f"touched this ref before trusting this deploy.")


def _is_ancestor(repo_root: Path, older: str, newer: str) -> bool | None:
    """True/False from `git merge-base --is-ancestor <older> <newer>`, exit 0 means
    `older` IS an ancestor of `newer` (a normal fast-forward), exit 1 means it is NOT (a
    rewrite/reset/force-move). Any OTHER outcome, git missing, not a repo, either sha
    unknown to this checkout (exit 128), is None, 'unknown', same fail-open discipline as every
    other check in this module: a check that cannot complete must never be read as a
    confident mismatch."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", older, newer],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return None
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    return None


def _merge_parents(repo_root: Path, sha: str) -> list[str] | None:
    """A commit's own parent shas, oldest-recorded-first (`git log -1 --format=%P`), None
    only on a git failure (fail open, same discipline as `_is_ancestor`), never mistaken for
    'confirmed zero parents'. THE STRONGEST POSSIBLE PROOF a merge claim is genuine: a
    commit's parent list is written into its own sha at creation, and unlike a branch ref
    (which moves, gets reused, gets deleted) it cannot be rewritten
    after the fact without changing the sha itself. A subject claiming 'merge X' on a
    commit with FEWER than two parents structurally never merged anything, the fd3a703
    shape, confirmed by the commit's own DAG rather than by comparing it against a branch
    name that may since have moved on."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "log", "-1", "--format=%P", sha],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    line = proc.stdout.strip()
    return line.split() if line else []


async def check_diverged_since_last_deploy(
    pool: asyncpg.Pool, *, repo_root: Path | None = None,
) -> str | None:
    """The IO half, same fail-open discipline as `check_unreviewed_boot`: any failure
    (git missing, not a checkout, the watermark unreadable) degrades to None, never a
    refusal. Deliberately NOT wired into service boot (unlike its two siblings above), since
    the race this exists to catch happens around `osiris deploy` time, when a human/agent
    is about to trust whatever ref is currently checked out, not at a service restart.

    `repo_root` MUST be the caller's own already-resolved deploy target when one is
    running a deploy (a live false positive caught on 2026-08-04, immediately before a
    second history rewrite): this house runs FIVE worktrees permanently, each an
    independent checkout with its OWN copy of this module on disk. `_REPO_ROOT`
    (module-level, derived from THIS FILE's own `__file__`) resolves to whichever worktree
    Python happened to import this module from, not necessarily the repo the deploy is
    actually acting on. Confirmed live: a deploy from the main checkout warned that the
    watermark '09bbd7c' was no longer an ancestor of HEAD '6af5eb3', when '6af5eb3' was
    a different worktree's own branch tip, not the deploying checkout's; `_REPO_ROOT` had
    resolved to that other worktree. `cmd_deploy` already resolves the correct
    `root` before this call (via `_find_repo_root()`/its own `repo_root` param); it must
    pass it through, never let this function guess. Falls back to `_REPO_ROOT` ONLY for
    a caller with no better answer (there is currently none, cmd_deploy always has one),
    so the signature stays callable standalone without silently becoming a no-op."""
    try:
        from src.orchestrator.monitor import get_cursor

        root = repo_root if repo_root is not None else _REPO_ROOT
        running = _git_head(root)
        last_deployed = await get_cursor(pool, _DEPLOY_CURSOR_KEY)
        ancestor = None
        if running and last_deployed and running != last_deployed:
            ancestor = _is_ancestor(root, last_deployed, running)
        return diverged_since_last_deploy(running, last_deployed, is_ancestor=ancestor)
    except Exception as exc:  # noqa: BLE001, a check that can't complete is UNKNOWN, not a refusal
        _log.warning("diverged_since_last_deploy check failed, treating as unknown: %r", exc)
        return None


async def alarm_unreviewed_boot(
    pool: asyncpg.Pool, drift: str, *, running_head: str, service: str,
    src_root: str | None = None,
) -> None:
    """LOUD, never a refusal, never blocking, the reboot-is-a-deploy confession. Same shape
    as `alarm_schema_drift`, including the same lesson already applied
    there: `service` stays OUT of the Thread summary (the canonical-identity text) so two
    services confessing the same unreviewed HEAD converge on one Thread, not two, it still
    survives per-observation via the log line, the operator DM, and `source`.

    `src_root` ( piece 2): the interpreter's own resolved `src.__file__`
    parent, printed BESIDE `running_head`, the venv-drift specimen means
    a boot's own git ref and the CODE it is actually running can disagree; naming both facts
    in the same alarm is what would have made that week-long drift visible on day one. Same
    OUT-OF-THE-THREAD-SUMMARY treatment as `service`: `venv_import_hygiene` is the intended
    home for a genuine drift alarm (it fires standalone, deploy-time, independent of whether
    this reboot guard also fires), folding a venv path into THIS Thread's dedup identity
    would mint a fresh Thread per differing path even when the underlying unreviewed-boot
    fact hasn't changed. Optional and appended-only: existing callers with no `src_root` to
    hand keep working unchanged.

    DEDUPS ON `running_head` ALONE, not the full `drift` text : `drift`
    also embeds `last_deployed`, which changes on every SUBSEQUENT successful `osiris
    deploy`, so the SAME unreviewed commit confessing across several restarts, with a
    different watermark each time, used to mint a fresh Thread per restart instead of
    converging on one. `running_head` alone is the actual fact worth deduping on: 'this
    exact commit is still unreviewed', regardless of what the ledger said it was compared
    against at the moment of each confession. `drift`'s fuller context (both shas) still
    reaches the log line and the operator brief, same as `service` does."""
    from src.actions.core import Actions
    from src.orchestrator.mailbox import send_message

    src_note = f" (src resolves from {src_root})" if src_root else ""
    _log.critical("%s booted on an unreviewed ref: %s%s", service, drift, src_note)
    # THE REGROWTH CURE: a new unreviewed HEAD for this
    # SAME service is itself the newer truth about its review state, resolve every OLDER
    # open UNREVIEWED BOOT alarm this service minted before adding a sibling, so the pile
    # can never again grow past one open alarm per service. Fail-open at the call site: a
    # resolver hiccup must never block the alarm this function exists to raise.
    with contextlib.suppress(Exception):
        await resolve_alarms_superseded_by_clean_boot(
            pool, service=service, running_head=running_head, dry_run=False)
    actions = Actions(pool)
    await open_or_annotate_persisting_alarm(
        actions,
        f"UNREVIEWED BOOT: running HEAD {running_head!r} was never recorded by `osiris "
        "deploy`. A service came up on code that never went through `osiris deploy`, "
        "most likely a raw service restart or a machine reboot picking up the working "
        "tree as-is, bypassing the dirty-tree guard and migration gate. Nothing was "
        "blocked; review what's actually running before trusting it, then run `osiris "
        "deploy` so the ledger and reality agree again.",
        kind="obligation", arc="Fleet-Hygiene", severity="alarm", source=f"boot:{service}",
        # this is the first real user of this escape hatch: this alarm fires with no ctx
        # and no mounted caller, a claim about the SERVICE's own deploy state, which has no
        # SoftwareProject to declare. Refusing an alarm because it can't name a repo would
        # make the write that fires when something has gone wrong the one write the gate
        # rejects; unlinked_because turns it into a DECLARED gap instead of a silent orphan.
        unlinked_because="service-scoped claim: a deploy-state alarm has no SoftwareProject",
    )
    with contextlib.suppress(Exception):  # the desk being unreachable must not compound the alarm
        await send_message(
            pool, from_agent=f"system:{service}", from_project="osiris", to_project="operator",
            body=f"{service} booted on an unreviewed ref: {drift}{src_note}. Review before "
                 "trusting it, then `osiris deploy` to re-sync the ledger.",
            dedup_window_secs=86400,
        )


_UNREVIEWED_BOOT_GRACE_S = 3600.0  # 60 minutes
_UNREVIEWED_BOOT_GRACE_KEY = "unreviewed_boot:grace"


async def check_and_alarm_unreviewed_boot(
    pool: asyncpg.Pool, *, service: str, running_head: str | None = None,
) -> str | None:
    """THE GRACE WINDOW (found on the operator's desk 2026-09-06: one condition folded
    42 deep, from osiris-mcp and osiris-worker alike, every one stale within minutes
    because `osiris deploy` recorded the same ref moments later). A bare check-then-alarm
    pair fired on the VERY FIRST restart after any new commit landed, even on a completely
    ordinary deploy where the ref was always going to be recorded seconds later, this is
    the same "warm-up curve mistaken for a state" shape, just on a boot watchdog instead
    of a metric.

    A single shared watermark (`_UNREVIEWED_BOOT_GRACE_KEY`, keyed across BOTH services:
    the whole point is one brief, not one per confessing service) tracks the CURRENT
    unrecorded ref's own first-sighting time and whether it has already been alarmed:
      - a clean boot (drift is None) clears the watermark, the NEXT genuinely new
        unrecorded ref starts its own grace window fresh, never an inherited stale clock.
      - the FIRST sighting of a given ref starts the clock and alarms nothing.
      - the SAME ref seen again before `_UNREVIEWED_BOOT_GRACE_S` has elapsed alarms
        nothing (an ordinary in-flight deploy, still well within its own normal cadence).
      - the SAME ref still unrecorded PAST the grace window returns the drift text on
        EXACTLY ONE call, this function never calls `alarm_unreviewed_boot` itself (the
        caller does, on a non-None return, same as it always has); it marks the watermark
        alarmed in the SAME call that returns non-None, so a further call as ANY service,
        on the SAME ref, sees `alarmed` already set and gets None back, quiet by
        construction, not by the caller remembering to check something extra.
      - a DIFFERENT ref appearing mid-window (a second deploy landed before the first was
        ever alarmed) resets the clock onto the new ref, `alarm_unreviewed_boot`'s own
        `running_head`-keyed dedup already handles the case where a ref that WAS already
        alarmed gets superseded (`resolve_alarms_superseded_by_clean_boot`).

    Best-effort, not a strict distributed lock (same fail-open discipline as every check in this
    module), a narrow race between two services crossing the grace threshold in the same
    instant could in principle both see the pre-flip state and both alarm; a spurious
    extra brief is a strictly smaller cost than the 42-fold noise this exists to cure, so
    no stronger primitive is worth it here. Returns the drift text on the ONE call the
    caller should pass to `alarm_unreviewed_boot`, None on every other outcome, clean
    boot, still inside the grace window, or someone else already alarmed this exact ref."""
    from src.orchestrator.monitor import get_cursor, set_cursor

    drift = await check_unreviewed_boot(pool)
    if drift is None:
        with contextlib.suppress(Exception):
            await set_cursor(pool, _UNREVIEWED_BOOT_GRACE_KEY, "")
        return None
    head = running_head or _git_head(_REPO_ROOT)
    if not head:
        return None  # can't name the ref to track, fail open, never a guessed alarm
    try:
        raw = await get_cursor(pool, _UNREVIEWED_BOOT_GRACE_KEY)
        seen_head, _, rest = (raw or "").partition("|")
        first_seen_iso, _, alarmed_flag = rest.partition("|")
        if seen_head != head:
            # a fresh ref (or no watermark yet), start its own clock, alarm nothing yet
            await set_cursor(pool, _UNREVIEWED_BOOT_GRACE_KEY,
                             f"{head}|{datetime.now(UTC).isoformat()}|0")
            return None
        if alarmed_flag == "1":
            return None  # this exact ref already alarmed, by this service or the other
        first_seen = datetime.fromisoformat(first_seen_iso)
        elapsed = (datetime.now(UTC) - first_seen).total_seconds()
        if elapsed < _UNREVIEWED_BOOT_GRACE_S:
            return None  # still inside the grace window, an ordinary in-flight deploy
        await set_cursor(pool, _UNREVIEWED_BOOT_GRACE_KEY,
                         f"{head}|{first_seen_iso}|1")
    except Exception as exc:  # noqa: BLE001, a watchdog failure must never itself alarm
        _log.warning("unreviewed-boot grace-window check failed, staying quiet: %r", exc)
        return None
    return drift


async def alarm_withheld_deploy_record(
    pool: asyncpg.Pool, *, running_head: str, reason: str,
) -> None:
    """THE WITHHELD-RECORD CONFESSION (the house's own standing rule: the ledger's default
    failure is not rot, it is unrecorded completion). `cmd_deploy`'s halcyon gate
    (`_real_check_false_mint_live`) can CORRECTLY refuse to record a deploy; a live
    specimen proved the code was genuinely restarted, healthy, and serving while the
    ledger record was withheld on a false-mint-live anomaly in ANOTHER house's identity,
    correctly left unrepaired since it wasn't this house's identity to rewrite. REFUSING
    TO RECORD WAS RIGHT. RECORDING NOTHING WAS NOT: the watermark `_DEPLOY_CURSOR_KEY`
    reads stale, so the next reader of it alone concludes `running_head` never shipped,
    the same disease as any record of completion that never gets written, except here a
    MECHANISM produces it on purpose rather than a row nobody updated. This is the
    confession that makes the silence speak, same family as `alarm_unreviewed_boot`
    above and this codebase's own inert-hatch pattern (`unlinked_because` recorded even
    when unenforced): a refusal that leaves no trace is functionally identical to a bug
    nobody can see.

    LOUD, NEVER A SECOND GATE: this never blocks, never retries the record, and never
    touches `_DEPLOY_CURSOR_KEY` itself: writing the watermark here would silently
    launder the very refusal this function exists to make visible, the same trap a
    "confession that quietly fixes what it's confessing" would be. `reason` is the
    caller's own already-composed refusal text (the exact lines `cmd_deploy` printed);
    this function does not re-derive or summarize it, matching `_real_check_false_mint_
    live`'s own contract that a query has no business writing prose and a deploy gate
    has no business abbreviating the prose it already wrote.

    IDEMPOTENT ON THE EXACT SUMMARY (`open_thread`'s own contract, no `repo` passed,
    same reason `alarm_unreviewed_boot` passes none: a deploy-ledger alarm has no
    SoftwareProject to declare): a repeated deploy attempt against the SAME
    `running_head` with the SAME unresolved refusal mints no second Thread; a NEW head
    or a changed reason (the anomaly was reconciled differently, or a different
    candidate now offends) is a genuinely new fact and gets its own."""
    from src.actions.core import Actions
    from src.orchestrator.mailbox import send_message

    _log.critical("deploy record withheld for HEAD %s: %s", running_head, reason)
    actions = Actions(pool)
    await open_or_annotate_persisting_alarm(
        actions,
        f"DEPLOY RECORD WITHHELD: HEAD {running_head!r} deployed successfully (restarted, "
        "healthy, liveness-probed clean) but `osiris deploy` refused to record it in the "
        f"ledger. Reason: {reason} The ledger's last recorded deploy is now stale, so a "
        "reader who trusts it alone will wrongly conclude this HEAD never shipped. It did. "
        "Reconcile the flagged anomaly, then either re-run `osiris deploy` (a no-op restart "
        "will still re-check and, once clean, record) or correct the watermark by hand so "
        "the ledger and reality agree again.",
        kind="obligation", arc="Fleet-Hygiene", severity="alarm", source="deploy:withheld",
        unlinked_because="service-scoped claim: a deploy-ledger alarm has no SoftwareProject",
    )
    with contextlib.suppress(Exception):  # the desk being unreachable must not compound the alarm
        await send_message(
            pool, from_agent="system:osiris-deploy", from_project="osiris", to_project="operator",
            body=f"osiris deploy withheld its ledger record for HEAD {running_head} even "
                 f"though the code deployed cleanly: {reason} The ledger is stale until "
                 "this is reconciled.",
            dedup_window_secs=86400,
        )


# --- the supersession mechanism (per standing policy, following the backlog measurement):
# an alarm thread is superseded by the next RECORDED deploy or clean boot of the SAME
# SERVICE; only the newest per service stays open. Two independent legs, both fail-open,
# neither a second gate: -----------------------

_ALARM_HEAD_RE = re.compile(r"HEAD '?([0-9a-f]{7,40})'?")


async def _open_alarms_by_actor(
    pool: asyncpg.Pool, *, actor: str | None, prefixes: tuple[str, ...],
    require_head: bool = True,
) -> list[dict[str, Any]]:
    """Every still-open Thread minted by a boot:{service}/deploy:withheld source whose
    summary starts with one of `prefixes`. `actor` scopes to one service's own
    `boot:{service}` source; omitted, scans every boot/withheld source at once.
    `require_head=True` (the boot-alarm shape, which embeds a real git HEAD in its own
    text) skips a row `_ALARM_HEAD_RE` can't parse; `require_head=False` (SCHEMA DRIFT,
    whose text carries alembic revision ids like '0040', never a git SHA, and never
    ancestry-comparable even if it were) returns every matching row with `head=None`."""
    clauses = [
        "o.type='Thread'", "o.status='active'",
        "(e.actor LIKE 'boot:%' OR e.actor='deploy:withheld')",
        "COALESCE((SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),"
        "'open')='open'",
    ]
    params: list[Any] = []
    if actor is not None:
        clauses.append("e.actor=$1")
        params.append(actor)
    where = " AND ".join(clauses)
    rows = await pool.fetch(
        "SELECT o.id, o.canonical, "
        "(SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        " AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "AS summary "
        "FROM objects o JOIN object_events e ON e.object_id=o.id AND e.event_type='create' "
        "WHERE " + where,
        *params,
    )
    out = []
    for r in rows:
        summary = r["summary"] or ""
        if not summary.startswith(prefixes):
            continue
        if not require_head:
            out.append({"id": r["id"], "canonical": r["canonical"], "head": None})
            continue
        m = _ALARM_HEAD_RE.search(summary)
        if not m:
            continue
        out.append({"id": r["id"], "canonical": r["canonical"], "head": m.group(1)})
    return out


async def _open_boot_alarms(
    pool: asyncpg.Pool, *, actor: str | None = None,
) -> list[dict[str, Any]]:
    """Every still-open UNREVIEWED BOOT / DEPLOY RECORD WITHHELD Thread, never SCHEMA
    DRIFT, which is a different axis (alembic migration head, not git HEAD) with its own
    resolver, `resolve_schema_drift_alarms_on_clean_check` below."""
    return await _open_alarms_by_actor(
        pool, actor=actor, prefixes=("UNREVIEWED BOOT", "DEPLOY RECORD WITHHELD"))


async def resolve_alarms_superseded_by_deploy(
    pool: asyncpg.Pool, *, repo_root: Path, new_head: str, dry_run: bool = True,
) -> dict[str, Any]:
    """THE DEPLOY LEG: called right after a real `osiris deploy` records `new_head` (cli.py's
    `_real_record_deploy`). Any still-open UNREVIEWED BOOT (any service) or DEPLOY RECORD
    WITHHELD alarm whose own `running_head` is now an ancestor of (or equal to) `new_head` is
    superseded, a real deploy has since shipped that state or a state past it, so the
    confession is stale. ANCESTRY, not equality or timestamp (measured live in the
    backlog's own dry run): time-ordering alone falsely marks a
    divergent-branch alarm as superseded; `_is_ancestor` is the only test that doesn't.
    `dry_run=True` (hard default, same discipline as `resolve_threads_bulk`): previews {resolved:
    [...], kept_open: [...]} and writes nothing; pass `dry_run=False` to actually close.
    Fail-open past this function's own boundary, a single bad row is skipped, logged, never
    raised, but WITHIN it, closes are exact: no thread is touched without a proven ancestry
    match."""
    from src.actions.core import Actions
    from src.orchestrator.capture import resolve_thread

    resolved: list[str] = []
    kept_open: list[str] = []
    failed: list[str] = []
    try:
        rows = await _open_boot_alarms(pool)
    except Exception as exc:  # noqa: BLE001, same fail-open rule as every check in this module
        _log.warning("resolve_alarms_superseded_by_deploy: could not enumerate alarms: %r", exc)
        return {"dry_run": dry_run, "resolved": resolved, "kept_open": kept_open,
                "failed": failed}
    for row in rows:
        old_head = row["head"]
        if old_head == new_head or _is_ancestor(repo_root, old_head, new_head):
            if dry_run:
                resolved.append(row["canonical"])
                continue
            # ONE BAD ROW MUST NEVER SILENTLY TRUNCATE THE BATCH (a live specimen: an early
            # ad hoc run against a pool with no jsonb codec crashed on item 42 of 180 and
            # returned as if the other 138 didn't exist, misread as "there were only 41
            # alarms" instead of "this run aborted"). Same REFUSE-only-the-bad-ROW posture
            # resolve_threads_bulk's own per-ref handling already gives a batch, never
            # refuse-whole-run here, since these rows are independent alarms, not a single
            # caller-named batch with one shared identity to get right.
            try:
                actions = Actions(pool)
                tid = await resolve_thread(
                    actions, str(row["id"]),
                    because=(f"superseded: `osiris deploy` recorded {new_head!r}, which "
                             f"supersedes {old_head!r}"),
                    artifact=new_head,
                )
            except Exception as exc:  # noqa: BLE001, this row's failure must not sink the rest
                _log.warning("resolve_alarms_superseded_by_deploy: %s failed: %r",
                             row["canonical"], exc)
                failed.append(row["canonical"])
                continue
            if tid:
                resolved.append(row["canonical"])
        else:
            kept_open.append(row["canonical"])
    return {"dry_run": dry_run, "resolved": resolved, "kept_open": kept_open, "failed": failed}


async def _has_other_boot_witness(
    pool: asyncpg.Pool, thread_id: Any, *, this_actor: str,
) -> bool:
    """True when a service OTHER than `this_actor` has also asserted this Thread's summary
    (open_thread's own multi-source convergence, decision/test
    `test_two_services_confessing_the_same_unreviewed_head_converge_on_one_thread`: two
    services booting on the identical unrecorded HEAD share ONE Thread object). `status` is
    SINGULAR (resolve_thread supersedes every open source's status, not just the resolving
    source's own), resolving a shared Thread closes it for every witness at once, so a
    per-service resolver must never touch one it doesn't exclusively own, or it would
    silently retract a DIFFERENT still-live service's own confession."""
    other = await pool.fetchval(
        "SELECT 1 FROM current_assertions a WHERE a.object_id=$1 AND a.name='summary' "
        "AND a.source_id LIKE 'boot:%' AND a.source_id != $2 LIMIT 1",
        thread_id, this_actor,
    )
    return other is not None


async def resolve_alarms_superseded_by_clean_boot(
    pool: asyncpg.Pool, *, service: str, running_head: str, dry_run: bool = True,
) -> dict[str, Any]:
    """THE CLEAN-BOOT LEG: called from each boot-check site (mcp_server.py's `_boot_check`,
    arq_worker's `startup`) right after `check_unreviewed_boot` comes back CONFIRMED CLEAN:
    `running_head == last_deployed`, both known; the caller must never invoke this on
    'unknown' (missing cursor, git failure), only on a proven match, same discipline
    `unreviewed_boot`'s own null-handling applies to alarming. A clean boot of `service` is
    itself the ground truth that supersedes every OLDER still-open UNREVIEWED BOOT alarm this
    SAME service minted, the later observation IS the newer truth about that service's
    review state, whether or not any earlier boot in between also alarmed. Scoped to
    `boot:{service}` alone (never `deploy:withheld`, which is not service-scoped, and never
    another service's alarms, a clean osiris-mcp boot says nothing about osiris-worker).
    `dry_run=True` hard default, same shape as the deploy leg."""
    from src.actions.core import Actions
    from src.orchestrator.capture import resolve_thread

    resolved: list[str] = []
    failed: list[str] = []
    try:
        rows = await _open_boot_alarms(pool, actor=f"boot:{service}")
    except Exception as exc:  # noqa: BLE001, same fail-open rule as every check in this module
        _log.warning("resolve_alarms_superseded_by_clean_boot: could not enumerate for %s: %r",
                     service, exc)
        return {"dry_run": dry_run, "resolved": resolved, "failed": failed}
    this_actor = f"boot:{service}"
    for row in rows:
        if row["head"] == running_head:
            continue  # this boot's OWN alarm (if it just fired), nothing to supersede
        try:
            if await _has_other_boot_witness(pool, row["id"], this_actor=this_actor):
                # a DIFFERENT service still confesses the identical head, not ours alone to close
                continue
        except Exception as exc:  # noqa: BLE001, an unproven ownership check must never resolve
            _log.warning("resolve_alarms_superseded_by_clean_boot: witness check failed for "
                         "%s: %r", row["canonical"], exc)
            failed.append(row["canonical"])
            continue
        if dry_run:
            resolved.append(row["canonical"])
            continue
        try:
            actions = Actions(pool)
            tid = await resolve_thread(
                actions, str(row["id"]),
                because=(f"superseded: {service} booted clean at {running_head!r}, "
                         "which this ledger now confirms was itself reviewed"),
                artifact=running_head,
            )
        except Exception as exc:  # noqa: BLE001, this row's failure must not sink the rest
            _log.warning("resolve_alarms_superseded_by_clean_boot: %s failed: %r",
                         row["canonical"], exc)
            failed.append(row["canonical"])
            continue
        if tid:
            resolved.append(row["canonical"])
    return {"dry_run": dry_run, "resolved": resolved, "failed": failed}


async def check_and_resolve_clean_boot(
    pool: asyncpg.Pool, *, service: str, dry_run: bool = False,
) -> dict[str, Any]:
    """The IO half boot-check sites actually call: re-derives running HEAD and the deploy
    cursor itself (same reads `check_unreviewed_boot` makes), and only proceeds to
    `resolve_alarms_superseded_by_clean_boot` when both are known AND equal, 'unknown' or
    'still drifted' must never resolve anything. `dry_run=False` default (unlike its two
    building blocks) because this IS the production call site; a caller wanting a preview
    passes `dry_run=True` explicitly. Fail-open, same discipline as `check_unreviewed_boot`."""
    try:
        from src.orchestrator.monitor import get_cursor

        running = _git_head(_REPO_ROOT)
        last_deployed = await get_cursor(pool, _DEPLOY_CURSOR_KEY)
        if not running or not last_deployed or running != last_deployed:
            return {"dry_run": dry_run, "resolved": [], "reason": "not a confirmed clean boot"}
        return await resolve_alarms_superseded_by_clean_boot(
            pool, service=service, running_head=running, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001, same fail-open discipline as check_unreviewed_boot
        _log.warning("check_and_resolve_clean_boot failed for %s: %r", service, exc)
        return {"dry_run": dry_run, "resolved": [], "reason": f"check failed: {exc!r}"}


async def _open_schema_drift_alarms(
    pool: asyncpg.Pool, *, service: str,
) -> list[dict[str, Any]]:
    """Every still-open SCHEMA DRIFT Thread sourced from `boot:{service}`. Unlike the boot
    alarms, no head is extracted here, SCHEMA DRIFT's own resolution rule (below) is not
    ancestry-based ('does this migration head descend from that one' is not even a coherent
    question for alembic revisions); it only needs to know THAT an alarm is open for this
    service, not what value it carried."""
    return [
        {"id": r["id"], "canonical": r["canonical"]}
        for r in await _open_alarms_by_actor(
            pool, actor=f"boot:{service}", prefixes=("SCHEMA DRIFT",), require_head=False)
    ]


async def resolve_schema_drift_alarms_on_clean_check(
    pool: asyncpg.Pool, *, service: str, dry_run: bool = False,
) -> dict[str, Any]:
    """SCHEMA DRIFT'S OWN SUPERSESSION RULE (a deliberate, explicit amendment of the
    earlier house rule that this alarm never auto-resolves): a
    LATER boot-time check of the SAME SERVICE reporting NO drift (migration head now
    matches) is itself the ground truth that supersedes every older still-open SCHEMA DRIFT
    alarm that service minted, the gap it confessed has since closed, whether by an
    `alembic upgrade` or by the code moving back in step. Re-runs `check_schema_drift`
    itself (same IO `check_schema_drift` already does) rather than trusting a caller-passed
    verdict, so a stale caller-side read can never wrongly resolve a still-live drift.
    `dry_run=False` default, same shape as `check_and_resolve_clean_boot`, this IS the
    production call site. Fail-open, same discipline as every check in this module; per-row
    failures are caught individually so one bad row cannot truncate the rest."""
    try:
        drift = await check_schema_drift(pool)
        if drift:
            return {"dry_run": dry_run, "resolved": [], "failed": [],
                    "reason": "still drifted, nothing to resolve"}
        rows = await _open_schema_drift_alarms(pool, service=service)
    except Exception as exc:  # noqa: BLE001, same fail-open discipline as check_schema_drift
        _log.warning("resolve_schema_drift_alarms_on_clean_check failed for %s: %r",
                     service, exc)
        return {"dry_run": dry_run, "resolved": [], "failed": [],
                "reason": f"check failed: {exc!r}"}
    from src.actions.core import Actions
    from src.orchestrator.capture import resolve_thread

    resolved: list[str] = []
    failed: list[str] = []
    for row in rows:
        if dry_run:
            resolved.append(row["canonical"])
            continue
        try:
            actions = Actions(pool)
            tid = await resolve_thread(
                actions, str(row["id"]),
                because=f"superseded: {service} booted clean, the migration heads now match",
            )
        except Exception as exc:  # noqa: BLE001, this row's failure must not sink the rest
            _log.warning("resolve_schema_drift_alarms_on_clean_check: %s failed: %r",
                         row["canonical"], exc)
            failed.append(row["canonical"])
            continue
        if tid:
            resolved.append(row["canonical"])
    return {"dry_run": dry_run, "resolved": resolved, "failed": failed}


_LS_REMOTE_SECS = 15


def _why(exc: BaseException) -> str:
    """A failed read in a few plain words: a timeout says how long it waited."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"gave no answer within {exc.timeout:g} seconds"
    if any(c.__name__ == "TimeoutException" for c in type(exc).__mro__):
        return "gave no answer in time"
    return str(exc)[:200] or type(exc).__name__


async def origin_visibility(repo_root: Path) -> str:
    """THE READ-SIDE ALARM (2026-08-15 incident): "NO SEAT PUSHES" was
    restated in every deploy report for over a day while origin sat PUBLIC with four
    branches and the operator's own email in six commit messages, because the rule lived
    only in prose and nobody ever ran `git ls-remote`, an instance of the general failure
    mode where a check cannot distinguish "nobody pushed" from "nobody looked", and reports
    the former. This measures origin's TRUE state, every deploy, so the report is an
    instrument again, not a restated assumption.

    NEVER REFUSES, NEVER BLOCKS (same fail-open discipline as `schema_drift`
    above): any read failure, no origin configured, `ls-remote` erroring, the network
    down, GitHub's API unreachable, degrades to an honest 'unknown' segment in the
    returned line, never a silent omission and never a raised exception that could hold up
    a deploy. A false alarm here costs one confusing report line; a refusal would strand
    every deploy on a network blip, exactly the asymmetry this module's own docstring
    already names.

    TWO INDEPENDENT READS, deliberately not one: `git ls-remote --heads origin` names
    every reachable branch, the actual blast radius of whatever has already been pushed,
    not what any seat MEANT to push. GitHub's own unauthenticated repos API confesses
    `private` directly; `ls-remote` alone cannot answer "can an outsider see this" because
    it succeeds identically whether the repo is public or merely one we hold credentials
    for. READ-ONLY BY CONSTRUCTION: no fetch, no clone, no write, a bare listing of what
    the network already advertises."""
    try:
        url = (await asyncio.to_thread(
            subprocess.run, ["git", "config", "--get", "remote.origin.url"], cwd=repo_root,
            capture_output=True, text=True, timeout=5, check=False)).stdout.strip()
    except (subprocess.TimeoutExpired, OSError) as exc:
        return (f"origin: could not read the remote's address ({_why(exc)}), "
                "branches/visibility UNKNOWN, not assumed clean")
    if not url:
        return "origin: no remote configured"

    try:
        ls = await asyncio.to_thread(
            subprocess.run, ["git", "ls-remote", "--heads", "origin"], cwd=repo_root,
            capture_output=True, text=True, timeout=_LS_REMOTE_SECS, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return (f"origin: ls-remote did not answer ({_why(exc)}), "
                "branches/visibility UNKNOWN, not assumed clean")
    if ls.returncode != 0:
        return (f"origin: ls-remote failed ({ls.stderr.strip()[:200]!r}), "
                "branches/visibility UNKNOWN, not assumed clean")
    branches = sorted(
        line.split("refs/heads/", 1)[1] for line in ls.stdout.splitlines()
        if "refs/heads/" in line)

    match = re.search(r"github\.com[:/]([^/]+)/([^/.]+?)(?:\.git)?/?$", url)
    visibility = "unknown (remote isn't a recognizable github.com owner/repo URL)"
    if match:
        owner, name = match.group(1), match.group(2)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(f"https://api.github.com/repos/{owner}/{name}")
            if resp.status_code == 200:
                visibility = "PUBLIC" if resp.json().get("private") is False else "private"
            elif resp.status_code == 404:
                visibility = "private-or-nonexistent (404, unauthenticated read)"
            else:
                visibility = f"unknown (GitHub API returned {resp.status_code})"
        except Exception as exc:  # noqa: BLE001, an unreachable check is UNKNOWN, never a silent PRIVATE
            visibility = f"unknown ({_why(exc)})"

    names = f": {', '.join(branches)}" if branches else ""
    return f"origin: {visibility}, {len(branches)} branch(es) reachable{names}"


async def local_ref_hygiene(repo_root: Path) -> str:
    """THE SECOND SURFACE OF THE SAME INCIDENT (found in a post-incident audit):
    `origin_visibility` reads what origin already carries; this reads what this LOCAL
    checkout would carry if someone ran `git push --mirror`, the exact mechanism that kept
    a pre-redaction object graph alive tonight. Five stray `refs/temp-main*` refs, left over
    from an earlier session, held 2,096 commits reachable, every CONTENT check on the real
    branches read clean; only the COMMIT COUNT disagreeing with what the intended branch set
    should carry gave it away. `--mirror` publishes every ref under `refs/`, not just
    `refs/heads/*` and `refs/tags/*` (git's own documented behavior), so any OTHER
    namespace present locally (a stray `refs/temp-main*`, a leftover `refs/original/*` from
    a past filter-repo run, anything unexpected) is exactly this exposure surface.

    NEVER REFUSES (same discipline as `origin_visibility`): any git failure
    degrades to an honest 'unknown' segment, never silently 'clean'.

    LOCAL-ONLY, NO NETWORK: everything here is `git for-each-ref`/`git rev-list` against
    this checkout's own refs, a read of what COULD be sent, not a read of origin itself
    (that's `origin_visibility`'s job). ORDINARY REMOTE-TRACKING REFS ARE NOT STRAY
    (`refs/remotes/*`, present in EVERY checkout that has ever fetched, and even though
    `--mirror` literally does republish them too, doing so only reflects origin's own
    already-public history back at itself, never undisclosed local-only content; flagging
    them would drown the real signal in noise present on every single checkout). "Stray"
    here means every ref OUTSIDE `refs/heads/*`, `refs/tags/*`, AND `refs/remotes/*`, the
    exact shape of tonight's specimen (`refs/temp-main*`, an ad-hoc local scratch namespace
    nobody currently uses for anything, not a remote-tracking ref). The commit-count
    comparison follows the same scope: "intended" is heads+tags+remotes (everything a
    normal checkout legitimately carries), so a non-zero "extra" means commits reachable
    ONLY through a genuinely stray ref, precisely the signature that caught tonight's
    incident, worth surfacing even when the stray ref's own name looks innocuous."""
    all_refs = await asyncio.to_thread(
        subprocess.run, ["git", "for-each-ref", "--format=%(refname)"], cwd=repo_root,
        capture_output=True, text=True, timeout=15, check=False)
    if all_refs.returncode != 0:
        return (f"ref hygiene: for-each-ref failed ({all_refs.stderr.strip()[:200]!r}), "
                "UNKNOWN, not assumed clean")
    refs = [line for line in all_refs.stdout.splitlines() if line]
    _ordinary = ("refs/heads/", "refs/tags/", "refs/remotes/")
    stray = sorted(r for r in refs if not r.startswith(_ordinary))

    intended = await asyncio.to_thread(
        subprocess.run,
        ["git", "rev-list", "--count", "--branches", "--tags", "--remotes"],
        cwd=repo_root, capture_output=True, text=True, timeout=15, check=False)
    everything = await asyncio.to_thread(
        subprocess.run, ["git", "rev-list", "--count", "--all"], cwd=repo_root,
        capture_output=True, text=True, timeout=15, check=False)
    if intended.returncode != 0 or everything.returncode != 0:
        counts_note = "commit counts UNKNOWN (rev-list failed)"
    else:
        try:
            n_intended = int(intended.stdout.strip())
            n_all = int(everything.stdout.strip())
        except ValueError:
            counts_note = "commit counts UNKNOWN (unparseable rev-list output)"
        else:
            extra = n_all - n_intended
            counts_note = (
                f"{n_all} commits reachable from ALL local refs, {n_intended} from "
                f"heads+tags+remotes, {extra} extra reachable only via a stray ref"
                if extra else f"{n_all} commits reachable, all of it via heads+tags+remotes")

    stray_note = (f"{len(stray)} ref(s) outside refs/heads|tags|remotes: {', '.join(stray)}"
                  if stray else "no refs outside refs/heads, refs/tags, or refs/remotes")
    return f"ref hygiene: {stray_note}; {counts_note}"


_MERGE_SUBJECT_BRANCH = re.compile(
    r"^merge\s+([^\s:]+)(?:\s+\(([0-9a-f]{7,40})\))?", re.IGNORECASE)
# CASE-INSENSITIVE since 2026-09-01: this
# house's OWN commit-subject convention drifted from "merge <branch>" to "Merge <branch>"
# sometime before that date; a fresh sample that day found the 9 MOST RECENT merges
# capital-M, the other 50 in the trailing window lowercase. Every capital-M merge since the
# drift went unverified by this check, silently, because the lowercase-only literal simply
# never matched; see merge_claim_hygiene's own docstring for why the no-match branch was
# ALSO wrong (it read the miss as "nothing to verify" rather than "could not parse").
#
# group 1 stops at whitespace OR a directly-attached colon ("merge foo: did the thing"),
# both shapes appear in this house's own log. group 2, OPTIONAL, is the parenthetical
# commit sha this house's own convention cites right after the branch name in the majority
# of recent merges ("merge <branch> (<sha>), ..."): found live in a dry run against this
# repo's own history's ranged walk. A reused branch name, `sekhmet-150-backlog`, was
# reused across TWO separate merges weeks apart; checking the branch's CURRENT tip against
# the OLDER merge commit false-flags it as unverified the moment the branch moves on to a
# second round of work, even though the historical merge was completely genuine (the cited
# sha from that merge IS an ancestor). The cited sha, when present, is TIME-STABLE proof a
# branch's own current tip can never be, preferred over the branch-tip check below, which
# `_verify_one_merge_claim` now also strengthens directly for the case no sha was cited.


def _resolve_imported_src_root() -> Path:
    """Sync helper (ASYNC240, this codebase's own ruff gate: filesystem resolution stays out
    of async function bodies). `import src; Path(src.__file__).resolve().parent.parent` is
    the SAME resolution every daemon's own `_REPO_ROOT`-style derivation goes through (this
    module's own `_REPO_ROOT` included)."""
    import src as _src

    src_file = getattr(_src, "__file__", None)
    if not src_file:
        raise ValueError("`src` has no __file__ (namespace package?)")
    return Path(src_file).resolve().parent.parent


def _resolve_path(p: Path) -> Path:
    """Sync helper (ASYNC240): `Path.resolve()` stays out of the async caller's own body."""
    return p.resolve()


async def venv_import_hygiene(repo_root: Path) -> str:
    """THE VENV-DRIFT SPECIMEN (confirmed 2026-08-18):
    `~/code/osiris/.venv`'s editable-install pointer
    (`_editable_impl_osiris.pth`, a raw directory string Python's site-packages loader
    resolves `src.*` imports through) had pointed at a different worktree instead of
    self-referencing this repo since 2026-08-11 17:26, over a week. Every daemon sharing
    that venv (`ExecStart=.../.venv/bin/...`) was silently running whatever that other
    worktree happened to have checked out, not the tree `osiris deploy` believed it was
    deploying. A daemon must never run a worktree's code under main's name unknowingly.

    NEVER REFUSES (same fail-open discipline as every check beside it): an
    import failure, a namespace package with no `__file__`, or any other surprise degrades
    to 'unknown', never a blocked deploy, this is read-only corroboration, not a gate."""
    try:
        resolved_src_root = await asyncio.to_thread(_resolve_imported_src_root)
    except Exception as exc:  # noqa: BLE001, an import failure is UNKNOWN, never a refusal
        return (f"venv import: could not import `src` to check ({exc!r}), unknown, "
                "not assumed clean")

    try:
        resolved_repo_root = await asyncio.to_thread(_resolve_path, repo_root)
    except OSError as exc:
        return f"venv import: could not resolve repo_root ({exc!r}), unknown, not assumed clean"

    if resolved_src_root == resolved_repo_root:
        return (f"venv import: clean, `src` resolves inside the deploying tree "
                f"({resolved_src_root})")
    return (f"venv import: ⚠ `src` resolves to {resolved_src_root}, NOT the deploying tree "
            f"{resolved_repo_root}. The venv's editable-install pointer names a different "
            "checkout (the same shape as a prior cross-worktree venv-drift incident); "
            "every daemon sharing this venv is running THAT tree's code, not this one's")


async def _verify_one_merge_claim(
    repo_root: Path, sha: str, branch: str, cited: str | None = None,
) -> str:
    """One commit's own claim, checked in isolation, shared by BOTH the ranged walk and
    the HEAD-only fallback below (unified 2026-09-01: the two legs used to carry separate
    inline copies specifically so an earlier fix's wording stayed byte-for-byte unchanged;
    a second, SUBSTANTIVE change to the verification logic itself is exactly the case that
    copy was always going to have to be kept in sync by hand, so it stops being two copies
    here). Three outcomes, never a fourth: VERIFIED, UNVERIFIABLE (the named branch no
    longer exists locally, or a check couldn't complete), or FAILED.

    STRUCTURAL PROOF FIRST: a commit's PARENT LIST cannot be rewritten after the fact
    without changing its own sha, unlike a branch ref, which moves, gets reused, or gets
    deleted. Fewer than two parents means the subject claims a merge that never
    structurally happened at all: FAILED outright, the fd3a703 shape confirmed by the DAG
    itself, needing no branch or cited sha to prove.

    `cited` (the subject's own parenthetical sha, when present) is checked next, preferred
    over the branch's current tip, the branch-reuse specimen the module's own comment
    names: a branch's tip is not time-stable, the cited sha is.

    THE BRANCH-TIP CHECK, TWO DIRECTIONS KEPT BOTH (per the standing rule: if a check turns
    out to have a case an earlier check covers and it does not, name it and keep both,
    never silently drop a check). OLD direction: is the branch's CURRENT tip an ancestor of
    `sha`? This holds when the branch was never touched again after merging, but
    false-positives the moment it was reused for further work (a live specimen from
    2026-09-01: a live branch simply kept moving forward after a completely genuine merge).
    NEW direction: is `sha`'s own SECOND PARENT (the immutable thing this merge actually
    incorporated) an ancestor of the branch's current tip? This holds whether or not the
    branch was reused afterward, but would miss the rarer case of a branch WOUND BACKWARD
    to an earlier point that is still validly an ancestor of the merge (the old direction's
    own strength). VERIFIED if EITHER direction confirms; FAILED only when BOTH definitively
    disagree, a genuine mismatch in every direction there is."""
    parents = await asyncio.to_thread(_merge_parents, repo_root, sha)
    if parents is not None and len(parents) < 2:
        return (f"{sha[:8]} ⚠ subject claims a merge of {branch!r} but this commit has "
                f"only {len(parents)} parent(s), not a real merge, the fd3a703 shape "
                "confirmed structurally (needs no branch or cited sha to prove)")
    second_parent = parents[1] if parents else None

    if cited:
        proof = await asyncio.to_thread(_is_ancestor, repo_root, cited, sha)
        if proof is True:
            return f"{sha[:8]} {branch!r} verified (cites {cited[:8]}, an actual ancestor)"
        if proof is False:
            return (f"{sha[:8]} ⚠ names {branch!r}, cites {cited[:8]}, but it is NOT "
                    "an ancestor")
        # proof is None (the cited sha itself is unresolvable, a truncated/garbled
        # parenthetical, or history since rewritten): fall through to the branch-tip check
        # below rather than reporting 'inconclusive' on a sha that may simply be malformed.
    exists = await asyncio.to_thread(
        subprocess.run, ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo_root, capture_output=True, text=True, timeout=5, check=False)
    if exists.returncode != 0:
        if second_parent is not None:
            return (f"{sha[:8]} names {branch!r} (branch no longer exists locally), the "
                    f"merge itself is structurally real (2 parents, incorporated "
                    f"{second_parent[:8]}); the NAME can't be confirmed without the branch "
                    "or a cited sha, but this is not the fd3a703 shape either, "
                    "unverifiable, not assumed false")
        return (f"{sha[:8]} names {branch!r} but that branch no longer exists locally, "
                "unverifiable, not assumed false")
    old_proof = await asyncio.to_thread(_is_ancestor, repo_root, branch, sha)
    new_proof = (await asyncio.to_thread(_is_ancestor, repo_root, second_parent, branch)
                if second_parent is not None else None)
    if old_proof is True or new_proof is True:
        if old_proof is True:
            basis = "an ancestor of the merge"
        else:
            assert second_parent is not None  # new_proof is only ever True when it was set
            basis = f"a descendant of what this merge actually incorporated ({second_parent[:8]})"
        return f"{sha[:8]} {branch!r} verified: its current tip is {basis}"
    if old_proof is False and new_proof is False:
        assert second_parent is not None  # new_proof is only ever False when it was set
        return (f"{sha[:8]} ⚠ names {branch!r} but its current tip is neither an ancestor "
                f"of the merge nor a descendant of what it actually incorporated "
                f"({second_parent[:8]}), a genuine mismatch")
    if old_proof is False and new_proof is None:
        return f"{sha[:8]} ⚠ names {branch!r} but it is NOT an ancestor"
    return f"{sha[:8]} names {branch!r}: ancestry check inconclusive, unknown, not assumed"


async def merge_claim_hygiene(repo_root: Path, *, since: str | None = None) -> str:
    """THE UNVERIFIED CLAIM: commit fd3a703's own subject line claimed a merge of a branch
    whose tip was never actually an ancestor of fd3a703; the merge claimed a branch it never
    contained. This house's merge commits follow one convention: the subject starts `merge
    <branch-name>` (case varies, see below), so the claim is MECHANICALLY CHECKABLE: `git
    merge-base --is-ancestor <branch> HEAD` is either true or it isn't, no prose-reading
    required.

    RESAMPLED 2026-09-01 (dated, unlike the frozen sample this replaces, which read
    "sampled 20 recent: every single one" and stayed load-bearing for weeks after the
    convention it described had already drifted): 59 of the 60 most recent merge commits
    begin `merge`/`Merge ` case-insensitively; the one exception is a raw git-generated
    "Merge commit '<sha>' into <branch>" message, not this house's own convention at all.
    THE CASE ITSELF DRIFTED, lowercase for the older majority, capital-M for the 9 most
    recent at sampling time, which is exactly why `_MERGE_SUBJECT_BRANCH` is
    case-insensitive now: every capital-M merge before this fix silently matched nothing,
    and the no-match branches below used to read that silence as "nothing to verify" rather
    than "could not parse" (retro-verified clean: 8 of those 9 check out as genuine merges,
    1 is the non-convention exception above, zero real mis-claims went through the blind
    window).

    THE LEDGER-WALK GAP (found by a deploy on 2026-08-18): checking only HEAD's own subject
    blinds this check whenever the standard "merge, raise ratchet, deploy" sequence rides
    TWO real merges under one final ratchet commit, since the ratchet commit's own subject
    never claims a branch at all ("HEAD's subject doesn't name a branch, nothing to
    verify"), so the merge commits underneath it, the ones actually carrying a claim, went
    unchecked. `since` (the PREVIOUSLY deployed ref, read by the caller BEFORE
    `_real_record_deploy` overwrites the cursor to the new HEAD; this function never reads
    the cursor itself, same non-guessing discipline `check_diverged_since_last_deploy`'s
    own docstring already established for `repo_root`) turns this from "check the tip" into
    "check every commit that arrived since the fleet last trusted a ref", the actual blast
    radius of one `osiris deploy`.

    `since=None` (no prior deploy recorded, or the caller has no better answer) falls back
    to the ORIGINAL HEAD-only check, unchanged; first-deploy-on-a-fresh-cursor stays
    exactly as permissive as before this fix.

    NEVER REFUSES (same fail-open discipline as `origin_visibility`/
    `local_ref_hygiene` beside it): a git failure, no commit in range claiming a merge, or
    a named branch no longer existing (deleted after merging, the common case) all degrade
    to a quiet 'nothing to verify' or 'unknown', never a blocked deploy; this is read-only
    corroboration of claims already made, not a gate on making one.

    ONLY THE FIRST NAMED BRANCH per commit is checked: the convention names exactly one
    real branch per merge (a multi-branch batch commit still only merges ONE branch as its
    actual second git parent, the rest of the subject is prose about a ratchet or a batch,
    not more branches), and the original specimen was a single mis-claim, not a list."""
    head = await asyncio.to_thread(
        subprocess.run, ["git", "rev-parse", "HEAD"], cwd=repo_root,
        capture_output=True, text=True, timeout=5, check=False)
    if head.returncode != 0:
        return "merge claim: HEAD unknown, nothing to verify"
    head_sha = head.stdout.strip()

    if since:
        known = await asyncio.to_thread(
            subprocess.run, ["git", "cat-file", "-e", since], cwd=repo_root,
            capture_output=True, text=True, timeout=5, check=False)
        if known.returncode != 0:
            since = None  # a ref this checkout has never heard of, degrade to HEAD-only,
            # never guess a range against a sha that isn't here (a fresh clone, a rewritten
            # history, or simply the first deploy this checkout has ever recorded)

    if since and since != head_sha:
        log = await asyncio.to_thread(
            subprocess.run, ["git", "log", f"{since}..{head_sha}", "--format=%H%x1f%s"],
            cwd=repo_root, capture_output=True, text=True, timeout=15, check=False)
        if log.returncode != 0:
            return (f"merge claim: could not walk {since[:8]}..{head_sha[:8]} "
                    f"({log.stderr.strip()[:150]!r}), unknown, not assumed clean")
        commits = [line.split("\x1f", 1) for line in log.stdout.splitlines() if line]
        claims = [(sha, m.group(1), m.group(2)) for sha, subj in commits
                 if (m := _MERGE_SUBJECT_BRANCH.match(subj))]
        if not claims:
            return (f"merge claim: {len(commits)} commit(s) since last deploy "
                    f"({since[:8]}..{head_sha[:8]}), none matched the expected `merge "
                    "<branch>` subject shape (CONFESSION, not a clean bill: this could be "
                    "genuinely merge-free history, or a convention this parser can no "
                    "longer recognize, the exact gap the case-sensitivity drift left open "
                    "before 2026-09-01)")
        results = [await _verify_one_merge_claim(repo_root, sha, branch, cited)
                  for sha, branch, cited in claims]
        failed = [r for r in results if "⚠" in r]
        if failed:
            return (f"merge claim: {len(claims)} merge claim(s) since last deploy "
                    f"({since[:8]}..{head_sha[:8]}), ⚠ {len(failed)} FAILED: "
                    + "; ".join(failed))
        return (f"merge claim: {len(claims)} merge claim(s) since last deploy "
                f"({since[:8]}..{head_sha[:8]}): " + "; ".join(results))

    # No usable `since` (no prior deploy recorded, or the caller has no better answer):
    # the original HEAD-only check, now sharing `_verify_one_merge_claim` with the ranged
    # walk above (unified 2026-09-01) rather than carrying its own inline copy of the same
    # ancestry/structural logic.
    subject = (await asyncio.to_thread(
        subprocess.run, ["git", "log", "-1", "--format=%s"], cwd=repo_root,
        capture_output=True, text=True, timeout=5, check=False)).stdout.strip()
    match = _MERGE_SUBJECT_BRANCH.match(subject)
    if not match:
        return (f"merge claim: HEAD's subject ({subject[:80]!r}) did not match the expected "
                "`merge <branch>` shape (CONFESSION, not a clean bill: this could be a "
                "genuinely non-merge HEAD, or a convention this parser can no longer "
                "recognize), nothing checked")
    branch, cited = match.group(1), match.group(2)
    result = await _verify_one_merge_claim(repo_root, head_sha, branch, cited)
    # every _verify_one_merge_claim return starts "{sha[:8]} " (8 hex chars, one space);
    # HEAD's own report names it plainly instead, its own warning symbol (if any) intact.
    return "merge claim: HEAD " + result[9:]


# ═══ THE LANDING AUDITOR ═══
#
# Three times a lane was declared "accepted into the merge batch" in prose (a message, a
# Decision summary) and never actually reached main, found, each time, only by a HAND SWEEP
# (`git branch --no-merged main`), never by anything that runs on its own. `merge_claim_
# hygiene` above already answers "does a REAL merge commit's own subject tell the truth";
# this answers the complementary question a prose claim can dodge entirely: "is the branch
# actually IN main, full stop", and separately, "does anything in the GRAPH'S OWN TEXT
# (a Decision, a Task) claim a branch landed that git disagrees with."

# `git log main` as (author time, subject), for the newest main seen; and what was already found
# out about a tip against that main. Both stay true for good: a commit id never changes.
_MAIN_COMMITS: dict[tuple[str, str], frozenset[str]] = {}
_IN_MAIN: dict[tuple[str, str, str], bool] = {}


def _already_in_main(repo_root: Path, refs: list[str]) -> set[str]:
    """Those of `refs` whose every own commit is in main under ANOTHER commit id. Work reaches
    main by cherry-pick and by rebase, and the history was rewritten once: each gives a commit a
    new id, so "is it an ancestor of main" says no for work that landed long ago (26 of 34 old
    branches here, 2026-12-25). The author's time and the subject survive all three. A branch
    with a commit that is not found there is never listed, nor one git cannot answer for."""
    def git(*args: str) -> str | None:
        try:
            out = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True,
                                 timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout if out.returncode == 0 else None

    main = (git("rev-parse", "--verify", "--quiet", "refs/heads/main") or "").strip()
    if not main:
        return set()
    here = (str(repo_root), main)
    landed: set[str] = set()
    for ref in refs:
        tip = (git("rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
               or "").strip()
        if not tip:
            continue
        key = (*here, tip)
        if key not in _IN_MAIN:
            if here not in _MAIN_COMMITS:
                log = git("log", "--format=%at %s", main)
                if log is None:
                    return landed
                _MAIN_COMMITS.clear()
                _IN_MAIN.clear()
                _MAIN_COMMITS[here] = frozenset(log.splitlines())
            own = git("log", "--no-merges", "--format=%at %s", f"{main}..{tip}")
            if own is None:
                continue
            _IN_MAIN[key] = all(c in _MAIN_COMMITS[here] for c in own.splitlines())
        if _IN_MAIN[key]:
            landed.add(ref)
    return landed


# A text CLAIMS a landing only when it has the form of a merge commit's subject: `merge <branch>
# (<commit>)` or `merge <branch>: ...`. "ready to merge X", "merge X next" is a request or a plan:
# a branch that is simply not joined yet, which `stale_unmerged_branches` tells once it is old.
_NOT_YET = re.compile(r"\b(?:to|not|never|please|then|can|could|should|will|would|must|may|might|"
                      r"cannot|before|after|and|or|if|when|until|you)\s+$|n['\u2019]t\s+$", re.I)


def _claims_in(text: str) -> list[tuple[str, str | None]]:
    """(branch, cited commit or None) for each merge this text says has happened."""
    out: list[tuple[str, str | None]] = []
    for m in _MERGE_CLAIM_IN_TEXT.finditer(text):
        if m.group(2) is None and text[m.end():m.end() + 1] != ":":
            continue
        if _NOT_YET.search(text[max(0, m.start() - 20):m.start()]):
            continue
        out.append((m.group(1).rstrip(",.;:"), m.group(2)))
    return out


_MERGE_CLAIM_IN_TEXT = re.compile(r"\b" + _MERGE_SUBJECT_BRANCH.pattern.removeprefix("^"))
# THE SAME PARSER, UNANCHORED: reusing the cited-sha parser above rather than writing a
# second one. `_MERGE_SUBJECT_BRANCH` is anchored to a commit SUBJECT's own start; graph prose
# carries the identical "merge <branch>(<sha>)" shape anywhere mid-paragraph (a decision
# quoting a commit's own message), so this strips the `^` and lets `.finditer` find every
# occurrence rather than only a string-initial one. Same two capture groups, same meaning.


async def stale_unmerged_branches(
    repo_root: Path, *, claimed: set[str], min_age_hours: float = 48.0,
) -> list[dict[str, Any]]:
    """`git branch --no-merged main`, minus anything already named by an OPEN held-work
    Thread (`claimed`, the caller's own `capture.open_held_work()` branch set, this
    function never queries the graph itself) and anything younger than `min_age_hours`, a
    fresh branch mid-build is not yet a specimen of anything. THIS is the exact sweep that
    actually rediscovered all three named specimens above (by hand); nothing above
    catches a branch that never even attempted a merge-shaped commit.

    NEVER REFUSES: a git failure, an unparseable date, or a non-repo root all
    degrade to an empty list, a courtesy sweep, not a gate on anything."""
    out = await asyncio.to_thread(
        subprocess.run,
        ["git", "branch", "--no-merged", "main",
         "--format=%(refname:short)%09%(committerdate:iso-strict)"],
        cwd=repo_root, capture_output=True, text=True, timeout=10, check=False)
    if out.returncode != 0:
        return []
    now = datetime.now(UTC)
    stale: list[dict[str, Any]] = []
    for line in out.stdout.splitlines():
        if "\t" not in line:
            continue
        branch, _, iso = line.partition("\t")
        branch = branch.strip()
        if not branch or branch == "main" or branch in claimed:
            continue
        try:
            tip_at = datetime.fromisoformat(iso.strip())
        except ValueError:
            continue
        age_hours = (now - tip_at).total_seconds() / 3600.0
        if age_hours >= min_age_hours:
            stale.append({"branch": branch, "age_hours": round(age_hours, 1),
                         "committed_at": iso.strip()})
    landed = await asyncio.to_thread(
        _already_in_main, repo_root, [f"refs/heads/{s['branch']}" for s in stale])
    return [s for s in stale if f"refs/heads/{s['branch']}" not in landed]


async def _verify_graph_claim(
    repo_root: Path, main_sha: str, branch: str, cited: str | None,
) -> str | None:
    """One graph-text mention, checked against `main`'s current tip (not an enclosing
    commit, prose has none): None for anything unverifiable (branch gone, sha unresolvable,
    a spurious non-branch match like "merge batch") so a caller only ever sees a PROVEN
    mismatch, never noise from this regex's own false-positive surface. Cited sha preferred
    over the branch's own tip, same reasoning as `_verify_one_merge_claim`'s docstring."""
    if cited:
        proof = await asyncio.to_thread(_is_ancestor, repo_root, cited, main_sha)
        if proof is False:
            return f"names {branch!r}, cites {cited[:8]}, but it is NOT an ancestor of main"
        if proof is True:
            return None  # verified, nothing to flag
    exists = await asyncio.to_thread(
        subprocess.run, ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo_root, capture_output=True, text=True, timeout=5, check=False)
    if exists.returncode != 0:
        return None  # not a real local branch (or long since deleted), unverifiable, not false
    proof = await asyncio.to_thread(_is_ancestor, repo_root, branch, main_sha)
    if proof is not False:
        return None  # True (verified) or None (inconclusive), neither is a proven mismatch
    return f"names {branch!r} but it is NOT an ancestor of main"


def _batch_claim_notes(
    repo_root: Path, main_sha: str, claims: list[tuple[str, str | None]],
) -> dict[tuple[str, str | None], str | None] | None:
    """`_verify_graph_claim` for MANY claims with two git processes in all, not two to four per
    claim. The graph holds hundreds of "merge <branch> (<sha>)" mentions and `fleet` paid a
    process spawn per ancestry test: 3.5 to 4.8 s of every call (measured, fleet step timings).

    One `git rev-list <main>` gives every ancestor of main; one `git cat-file --batch-check`
    resolves each claim's names the way `merge-base --is-ancestor` and `rev-parse --verify`
    would (`<name>^{commit}` for the commit tests, the full `refs/heads/<name>` for existence).
    A name resolving to a commit is an ancestor exactly when it is in that set. Same three
    answers as the per-claim path (proven ancestor / proven not / unknown) and the same notes.
    None means git failed and the caller must use the per-claim path. A claim whose name could
    be read as an option (a leading "-": prose like "merge --no-ff" parses to one) is simply
    left OUT of the result, and the caller asks the per-claim path about it alone. (Declining the
    whole batch for one such claim sent every audit down the slow path: the live journal showed
    git_batch=0 and 1.7 s of per-claim git, because the graph's text carries such mentions.)"""
    claims = [(b, c) for b, c in claims if not (b.startswith("-") or (c or "").startswith("-"))]
    if not claims:
        return {}
    try:
        walked = subprocess.run(
            ["git", "-C", str(repo_root), "rev-list", main_sha],
            capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if walked.returncode != 0:
        return None
    ancestors = set(walked.stdout.split())
    queries: list[str] = []
    seen_q: set[str] = set()
    for branch, cited in claims:
        for q in ((f"{cited}^{{commit}}",) if cited else ()) + (
                f"refs/heads/{branch}", f"{branch}^{{commit}}"):
            if q not in seen_q:
                seen_q.add(q)
                queries.append(q)
    try:
        checked = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "--batch-check"],
            input="\n".join(queries) + "\n", capture_output=True, text=True, timeout=60,
            check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = checked.stdout.splitlines()
    if checked.returncode != 0 or len(lines) != len(queries):
        return None
    resolved: dict[str, str | None] = {}
    for q, line in zip(queries, lines, strict=True):
        parts = line.split()
        # "<oid> <type> <size>" when it resolves; "<input> missing" / "<input> ambiguous" else
        resolved[q] = parts[0] if len(parts) == 3 and len(parts[0]) in (40, 64) else None

    def ancestor(name: str) -> bool | None:
        oid = resolved.get(f"{name}^{{commit}}")
        return None if oid is None else (oid in ancestors)

    out: dict[tuple[str, str | None], str | None] = {}
    for branch, cited in claims:
        if cited:
            proof = ancestor(cited)
            if proof is False:
                out[(branch, cited)] = (
                    f"names {branch!r}, cites {cited[:8]}, but it is NOT an ancestor of main")
                continue
            if proof is True:
                out[(branch, cited)] = None
                continue
        if resolved.get(f"refs/heads/{branch}") is None:
            out[(branch, cited)] = None  # not a real local branch: unverifiable, not false
            continue
        proof = ancestor(branch)
        out[(branch, cited)] = (
            f"names {branch!r} but it is NOT an ancestor of main" if proof is False else None)
    return out


async def audit_graph_merge_claims(
    pool: asyncpg.Pool, repo_root: Path,
) -> list[dict[str, Any]]:
    """Every Decision/Thread whose own summary or rationale contains a "merge <branch>
    (<sha>)"-shaped mention, checked against `main`'s CURRENT tip. Returns only PROVEN
    mismatches (`_verify_graph_claim` swallows everything unverifiable), each a dict with
    `canonical` (the graph object naming the claim) and `note`. NEVER REFUSES: a git or DB
    failure degrades to an empty list."""
    laps: dict[str, int] = {}
    mark = [time.monotonic()]
    began = mark[0]

    def lap(step: str) -> None:
        now = time.monotonic()
        laps[step] = round((now - mark[0]) * 1000)
        mark[0] = now

    head = await asyncio.to_thread(
        subprocess.run, ["git", "rev-parse", "main"], cwd=repo_root,
        capture_output=True, text=True, timeout=5, check=False)
    lap("rev_main")
    if head.returncode != 0:
        return []
    main_sha = head.stdout.strip()
    try:
        rows = await pool.fetch(
            "SELECT o.canonical, a.value #>> '{}' AS text FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id "
            "WHERE o.type IN ('Decision','Thread') AND a.name IN ('summary','rationale') "
            "AND a.value #>> '{}' ILIKE '%merge %'")
    except Exception:  # noqa: BLE001, a DB hiccup is unknown, never a crash
        return []
    lap("query")
    seen: set[str] = set()
    pending: list[tuple[str, str, str | None]] = []
    for r in rows:
        text = r["text"] or ""
        for branch, cited in _claims_in(text):
            key = f"{r['canonical']}:{branch}:{cited or ''}"
            if key in seen:
                continue
            seen.add(key)
            pending.append((r["canonical"], branch, cited))
    lap("regex")
    # two git processes for every claim at once; the per-claim path remains the answer whenever
    # git cannot give the batch (and is what the batch is tested equal to)
    batch = await asyncio.to_thread(
        _batch_claim_notes, repo_root, main_sha, list({(b, c) for _, b, c in pending}))
    lap("git_batch")
    found: list[tuple[str, str, str]] = []
    for canonical, branch, cited in pending:
        if batch is not None and (branch, cited) in batch:
            note = batch[(branch, cited)]
        else:
            note = await _verify_graph_claim(repo_root, main_sha, branch, cited)
        if note is not None:
            found.append((canonical, note, cited or f"refs/heads/{branch}"))
    landed = await asyncio.to_thread(
        _already_in_main, repo_root, list(dict.fromkeys(ref for _, _, ref in found)))
    findings = [{"canonical": c, "note": n} for c, n, ref in found if ref not in landed]
    lap("notes")
    if time.monotonic() - began > 1.0:  # where a slow landing audit spends its time
        _log.info("merge-claim audit %.1fs over %d rows, %d claims; steps (ms): %s",
                  time.monotonic() - began, len(rows), len(pending),
                  ", ".join(f"{k}={v}" for k, v in sorted(laps.items(), key=lambda kv: -kv[1])))
    return findings


_AUDITOR = "landing-auditor"
_STALE_NOTE = re.compile(r"^LANDING AUDIT: branch '([^']+)' has sat unmerged")
_WAITING_NOTE = "LANDING AUDIT: branches wait to be landed in "
_CLAIM_NOTE = re.compile(
    r"^LANDING AUDIT: (\S+) names '([^']+)'(?:, cites ([0-9a-f]{7,8}))?,? but it is NOT")


async def _no_longer_true(
    pool: asyncpg.Pool, repo_root: Path, note: str, claimed: set[str], listed: set[str],
) -> str | None:
    """Why this note of the landing audit no longer holds, in plain words, or None while it does
    or when that cannot be told for certain."""
    async def there(ref: str) -> bool | None:
        out = await asyncio.to_thread(
            subprocess.run, ["git", "show-ref", "--verify", "--quiet", ref],
            cwd=repo_root, capture_output=True, timeout=10, check=False)
        return {0: True, 1: False}.get(out.returncode)

    if await there("refs/heads/main") is not True:
        return None
    cited: str | None = None
    if note.startswith(_WAITING_NOTE):
        return "No branch waits any more."
    if (m := _STALE_NOTE.match(note)) is not None:      # from when each branch had its own
        branch = m.group(1)
        if branch in listed:
            return "It stands in the one note about all branches that wait."
        if branch in claimed:
            return "The branch belongs to a piece of open work now."
    elif (m := _CLAIM_NOTE.match(note)) is not None:
        canonical, branch, cited = m.group(1), m.group(2), m.group(3)
        texts = await pool.fetch(
            "SELECT a.value #>> '{}' AS v FROM current_assertions a JOIN objects o "
            "ON o.id=a.object_id WHERE o.canonical=$1 AND a.name IN ('summary','rationale')",
            canonical)
        if not any(b == branch and (c or "")[:8] == (cited or "")
                   for t in texts for b, c in _claims_in(t["v"] or "")):
            return "The text does not say that the branch was merged."
    else:
        return None
    ref = cited or f"refs/heads/{branch}"
    if cited is None and await there(ref) is False:
        return "The branch is gone."
    if (await asyncio.to_thread(_is_ancestor, repo_root, ref, "refs/heads/main") is True
            or ref in await asyncio.to_thread(_already_in_main, repo_root, [ref])):
        return "The work is in main."
    return None


async def _close_what_no_longer_holds(
    actions: Actions, repo_root: Path, claimed: set[str], still: set[str], listed: set[str],
) -> list[str]:
    """Close the audit's OWN open notes that are no longer true. A note an agent or the operator
    has reworded, given to somebody or opened again is theirs and stays."""
    from src.orchestrator.automatic import automatic_sql
    from src.orchestrator.capture import resolve_thread

    rows = await actions.pool.fetch(
        "WITH t AS (SELECT o.id, "
        "(SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        " AND a.name='summary' AND a.source_id=$1 "
        " ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS note, "
        "(SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        " AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        " AS status FROM objects o WHERE o.type='Thread' AND o.status='active' AND EXISTS "
        "(SELECT 1 FROM current_assertions a WHERE a.object_id=o.id AND a.name='summary' "
        " AND a.source_id=$1 AND starts_with(a.value #>> '{}', 'LANDING AUDIT: '))) "
        "SELECT t.id, t.note FROM t WHERE t.status='open' AND "
        + automatic_sql("t.id", ("status",)), _AUDITOR)
    closed: list[str] = []
    for r in rows:
        if r["note"] in still:
            continue
        with contextlib.suppress(Exception):
            why = await _no_longer_true(
                actions.pool, repo_root, r["note"], claimed, listed)
            if why is not None:
                await resolve_thread(actions, str(r["id"]), because=why, source=_AUDITOR)
                closed.append(str(r["id"]))
    return closed


async def _note_the_waiting(
    actions: Actions, folder: str, waiting: list[str], owner: str | None,
) -> tuple[str | None, str | None, set[str]]:
    """The one note about all branches that wait: opened at the first, its words brought up to
    date in place. Returns its id, the words it is known by and the branches it lists; no id
    when there is nothing to tell.

    Whoever closes the note by hand has seen the branches it lists, so they are not told again.
    A branch that comes to wait after that is told in a note of its own."""
    from src.orchestrator.capture import open_thread

    seen: set[str] = set()
    for n in range(1, 1000):
        known_by = f"{_WAITING_NOTE}{folder}" + (f" ({n})" if n > 1 else "")
        row = await actions.pool.fetchrow(
            "SELECT o.id, s.value #>> '{}' AS status, s.source_id AS by, "
            "  (SELECT b.value FROM current_assertions b WHERE b.object_id = o.id "
            "   AND b.name = 'branches' AND b.source_id = $2 "
            "   ORDER BY b.confidence DESC, b.observed_at DESC, b.id DESC LIMIT 1) AS had "
            "FROM objects o JOIN LATERAL (SELECT a.value, a.source_id FROM current_assertions a "
            "  WHERE a.object_id = o.id AND a.name = 'status' "
            "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) s ON true "
            "WHERE o.type = 'Thread' AND EXISTS (SELECT 1 FROM current_assertions w "
            "  WHERE w.object_id = o.id AND w.name = 'summary' AND w.source_id = $2 "
            "  AND w.value #>> '{}' = $1)", known_by, _AUDITOR)
        had = set(row["had"] or ()) if row else set()
        if row is None or row["status"] != "resolved" or row["by"] == _AUDITOR:
            break
        seen |= had
    now = sorted(set(waiting) - seen)
    is_open = row is not None and row["status"] != "resolved"
    if not now and not is_open:
        return None, None, set()
    if row is not None and is_open:
        tid: uuid.UUID = row["id"]
    else:
        tid = await open_thread(
            actions, known_by, kind="obligation", owner=owner, source=_AUDITOR)
    if row is None or set(now) != had:
        some = f"{len(now)} branch" + ("es wait" if len(now) != 1 else " waits")
        words = (f"{some} to be landed for more than two days, and no open work names "
                 f"{'them' if len(now) != 1 else 'it'}: {', '.join(now)}."
                 if now else "No branch waits to be landed any more.")
        for name, value in (
                ("branches", now), ("corrected_summary", words),
                ("headline", f"{some} to be landed" if now else words.rstrip("."))):
            await actions.assert_property(tid, name, value, _AUDITOR, datetime.now(UTC), 0.9,
                                          evidence_class="self_declared")
    return (str(tid) if now else None), (known_by if now else None), set(now)


async def landing_audit(actions: Actions, repo_root: Path) -> dict[str, Any]:
    """THE LANDING AUDITOR, composed: `stale_unmerged_branches` (extends the held-work
    surface, `capture.open_held_work()`, rather than a parallel one, its branch list is the
    'already claimed, not yet a specimen' exemption) plus `audit_graph_merge_claims`,
    telling them to the lead of the project this repository is registered for (to nobody by name
    where there is none). All branches that wait stand in one note, brought up to date in place
    (`_note_the_waiting`); each claim that does not hold has its own, by
    `open_or_annotate_persisting_alarm`, which finds the same note again by its words and never
    opens one that somebody else has closed. A repeated run tells nothing twice, so it is safe to
    call on every deploy.
    What it opened, it also closes once that is no longer true (`closed` lists them); it never
    touches a note that somebody else has made theirs.

    NEVER REFUSES: every sub-check already fails open to an empty result on its own; a
    thread-mint failure here is swallowed the same way `alarm_schema_drift`'s desk-brief
    is, rather than compounding one alarm into a second, louder failure."""
    from src.orchestrator.capture import _resolve_repo, link_repo, open_held_work
    from src.orchestrator.project_identity import project_name_for_disk_path
    from src.orchestrator.seats import project_coordinator_seat

    pool = actions.pool
    held = await open_held_work(pool)
    claimed = {h["branch"] for h in held if h.get("branch")}
    stale = await stale_unmerged_branches(repo_root, claimed=claimed)
    claims = await audit_graph_merge_claims(pool, repo_root)
    project = await project_name_for_disk_path(pool, str(repo_root))
    lead = None
    if project and (pid := await _resolve_repo(pool, project)) is not None:
        known = await pool.fetchval("SELECT canonical FROM objects WHERE id=$1", pid)
        lead = await project_coordinator_seat(pool, known.removeprefix("repo:"))
    minted: list[str] = []
    still: set[str] = set()
    listed: set[str] = set()

    async def file(tid: str) -> None:
        minted.append(tid)
        # linked afterwards, not opened with repo=: that is part of what a note is known by,
        # and every note there is would be opened a second time
        if project:
            await link_repo(actions, uuid.UUID(tid), project, datetime.now(UTC), source=_AUDITOR)

    with contextlib.suppress(Exception):
        # NEVER pass branch= here: open_held_work() treats ANY open Thread naming a `branch` as
        # a legitimate claim on it, so this note would exempt the very branches it lists.
        tid, known_by, listed = await _note_the_waiting(
            actions, repo_root.name, [x["branch"] for x in stale], lead)
        if tid and known_by:
            still.add(known_by)
            await file(tid)
    for c in claims:
        summary = f"LANDING AUDIT: {c['canonical']} {c['note']}"
        still.add(summary)
        with contextlib.suppress(Exception):
            await file(await open_or_annotate_persisting_alarm(
                actions, summary, kind="obligation", owner=lead, source=_AUDITOR))
    return {"stale_unmerged_branches": stale, "graph_claim_mismatches": claims,
            "obligations": minted,
            "closed": await _close_what_no_longer_holds(
                actions, repo_root, claimed, still, listed)}
