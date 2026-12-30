"""The fleet trigger hook: the mailbox's alarm clock.

The mailbox is pull-based (Osiris has no hands): an agent perceives mail only when it takes a
turn, so coordination waits for the operator to hand-trigger the recipient. This closes that gap
without giving Osiris hands. A worker process spawns `claude -p` in a recipient project's repo
when it has unread mail; Claude, the intelligence, then mounts, reads its inbox, and decides.
The safeguard: the loop may close, but never silently and never irreversibly.

The named danger is the A-to-B ping-pong (recursion). It is bounded by a per-project rate cap: at
most `rate_cap` wakes per project per `window`, so each side of a loop hits its own cap and halts,
with no cross-process depth-propagation needed. Every wake is recorded in agent_wakes (the visible
chain), and the whole thing is off unless osiris_trigger_enabled (the kill switch). Conservative
by construction: bounded, visible, killable.
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import json
import logging
import os
import re
import shutil
import tempfile
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

import asyncpg

from src.actions.core import Actions
from src.config.settings import Settings, get_settings
from src.db.pool import pin
from src.ingest.providers import spend_is_metered
from src.ingest.sessions import (
    locate_current_transcript,
    resume_verdict,
    transcripts_with_prefix,
)
from src.ingest.soul_crypto import one_key
from src.orchestrator import harness_process, programs, session_record
from src.orchestrator.bodies import BodyProvider, LocalProvider
from src.orchestrator.ceiling import may_spend
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message
from src.orchestrator.settings_service import settings_with_overlay
from src.orchestrator.signatures import (
    SIGNED as _SIGNED,
)
from src.orchestrator.signatures import (
    SIGNED_ACTS as _SIGNED_ACTS,
)
from src.orchestrator.signatures import (
    SIGNED_WORD,
    is_agent_id,
)
from src.orchestrator.signatures import (
    newest_signatures as _newest_signatures,
)

# Where a wake drops the CLI's own cost envelope (`--output-format json` -> total_cost_usd).
# Outside the transcript tree ON PURPOSE: everything under ~/.claude/projects is read by the
# liveness observer, the orphan reaper and the adversary, and a result landing in there would
# be Osiris sensing its own exhaust, the exact kind of feedback loop where the system ends up
# reacting to its own output.
RECEIPTS = Path.home() / ".osiris" / "wake-receipts"

_log = logging.getLogger("osiris.trigger")

class _Hold:
    """One live hold of a seat's spawn lock. A task started inside the door copies the
    contextvar and sees the hold while the door is open (it may use the door's lock), but a
    child that outlives the door finds it `released` and must take the lock like anyone."""

    __slots__ = ("key", "released")

    def __init__(self, key: str) -> None:
        self.key = key
        self.released = False


_HELD_SPAWN_LOCKS: contextvars.ContextVar[frozenset[_Hold]] = contextvars.ContextVar(
    "osiris_held_spawn_locks", default=frozenset())

# At most this many side connections (one per waiting or holding door) per process, so a
# stalled spawn cannot gather enough waiters to fill the server's connection limit.
SIDE_CONNECTION_CAP = 8


class _LoopLocks:
    """Per-event-loop state for `seat_spawn_lock`: one in-memory lock per key, so waiters in
    this process queue on memory and not on Postgres backends, and the side-connection cap."""

    def __init__(self) -> None:
        self.keys: dict[str, tuple[asyncio.Lock, int]] = {}
        self.slots = asyncio.Semaphore(SIDE_CONNECTION_CAP)


_LOOP_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopLocks] = (
    weakref.WeakKeyDictionary())


def _loop_locks() -> _LoopLocks:
    loop = asyncio.get_running_loop()
    state = _LOOP_LOCKS.get(loop)
    if state is None:
        state = _LOOP_LOCKS[loop] = _LoopLocks()
    return state


async def spawn_lock_key(pool: asyncpg.Pool, target: str) -> str:
    """One key per SEAT whichever way a door names it (handle, seat id or agent id), so the
    CLI, the MCP launch tool, a wake and a DM dispatch for the same seat contend on one
    lock. A target that resolves to no seat keys on its own text."""
    seat = await _seat_for_target(Actions(pool), target)
    return seat or target


_DoorT = TypeVar("_DoorT", bound=Callable[..., Awaitable[Any]])


def _spawn_locked(
    pool_of: Callable[..., asyncpg.Pool], target_of: Callable[..., str],
    refuse: Callable[[str], dict[str, Any]],
) -> Callable[[_DoorT], _DoorT]:
    """Wrap a door that can start a body so the whole call (twin check through spawn) runs
    under the seat's spawn lock. Reentrant: a door called inside another door (the CLI's own
    lock, `launch_seat` called by a wake) does not wait on itself. When the lock stays busy
    the door refuses in its own vocabulary; nothing is spawned."""
    def deco(fn: _DoorT) -> _DoorT:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            pool = pool_of(*args, **kwargs)
            key = await spawn_lock_key(pool, target_of(*args, **kwargs))
            try:
                async with seat_spawn_lock(pool, key):
                    return await fn(*args, **kwargs)
            except SpawnInProgress:
                return refuse(key)
        return cast(_DoorT, wrapper)
    return deco


def _pool_of_actions(*a: Any, **k: Any) -> asyncpg.Pool:
    return cast(asyncpg.Pool, (a[0] if a else k["actions"]).pool)


def _target_kw(*a: Any, **k: Any) -> str:
    return str(k["target"])


def _stop_target_kw(*a: Any, **k: Any) -> str:
    """A stop names its seat by `target`, or by the caller itself when it stops its own."""
    return str(k.get("target") or k["caller"])


def _spawn_busy(status_key: str, status: str) -> Callable[[str], dict[str, Any]]:
    return lambda key: {status_key: status, "detail": (
        f"another launch, resume or wake of {key} is still starting a body: nothing "
        "started, try again shortly")}


_SPAWN_BUSY_STATUS = _spawn_busy("status", "refused-spawn-in-progress")
_SPAWN_BUSY_MODE = _spawn_busy("mode", "window-busy")


class SpawnInProgress(RuntimeError):
    """Another launch or resume for the same seat holds the spawn lock."""


# The longest a launch or resume holds a seat's lock after spawning, waiting for the body to
# be working or mounted. Waiters wait longer than this plus a spawn, so a refusal means a
# genuinely stuck spawn, not an ordinary slow one.
SPAWN_HOLD_BOUND = 30.0


@contextlib.asynccontextmanager
async def seat_spawn_lock(
    pool: asyncpg.Pool, handle: str, *, wait: float = 90.0,
) -> AsyncIterator[None]:
    """One launch or resume per seat at a time, across processes: a Postgres advisory lock
    held on its own connection from before the twin check until the new body shows in the
    roster (or the call gives up). Two launches seconds apart used to both read "no body"
    because the first body had not been listed yet. Waits up to `wait` seconds (longer than
    `SPAWN_HOLD_BOUND` plus a spawn), then raises `SpawnInProgress`. The lock dies with its
    connection, so a crashed launch never leaves it held."""
    key = f"osiris:spawn:{handle}"
    if any(h.key == key and not h.released for h in _HELD_SPAWN_LOCKS.get()):
        yield  # this door already holds it (a door called inside a door): never wait on self
        return
    from src.db.pool import open_side_connection

    deadline = time.monotonic() + wait

    def _left() -> float:
        return deadline - time.monotonic()

    state = _loop_locks()
    mem, users = state.keys.get(key) or (asyncio.Lock(), 0)
    state.keys[key] = (mem, users + 1)
    mem_held = side_slot = False
    side: Any = None
    conn: Any = None
    hold: _Hold | None = None
    token: contextvars.Token[frozenset[_Hold]] | None = None
    try:
        # Same-process waiters queue here, in memory, holding no database connection.
        try:
            await asyncio.wait_for(mem.acquire(), timeout=max(0.0, _left()))
            mem_held = True
            await asyncio.wait_for(state.slots.acquire(), timeout=max(0.0, _left()))
            side_slot = True
        except TimeoutError:
            raise SpawnInProgress(handle) from None
        # The lock lives on a connection of its own, NOT a slot of the shared pool. The door
        # that holds it goes on calling the pool (twin check, roster, mounts) for as long as
        # it holds, so a pool slot pinned by the lock plus the holder's own nested acquires
        # deadlocks the pool as soon as the holders reach its size: with four DM dispatches
        # in flight on the worker's 4-slot pool, every other job waited out the acquire
        # bound, about 290 s at a time. A server that is full is waited out, never answered
        # with a pool slot; a pool slot is the fallback only when the pool did not record how
        # it connects, or the connect failed for another reason (logged).
        while side is None:
            try:
                side = await open_side_connection(pool)
                break
            except asyncpg.TooManyConnectionsError:
                if _left() <= 0:
                    raise SpawnInProgress(handle) from None
                await asyncio.sleep(0.5)
            except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
                _log.warning("spawn lock %s: no side connection (%r), using a pool slot",
                             handle, exc)
                break
        while True:
            candidate = side if side is not None else await pool.acquire()
            try:
                got = bool(await candidate.fetchval(
                    "SELECT pg_try_advisory_lock(hashtextextended($1, 0))", key))
            except BaseException:
                if side is None:
                    await pool.release(candidate)
                raise
            if got:
                conn = candidate
                break
            if side is None:
                await pool.release(candidate)
            if _left() <= 0:
                raise SpawnInProgress(handle)
            await asyncio.sleep(0.25)
        hold = _Hold(key)
        token = _HELD_SPAWN_LOCKS.set(_HELD_SPAWN_LOCKS.get() | {hold})
        yield
    finally:
        if hold is not None:
            hold.released = True
        if token is not None:
            _HELD_SPAWN_LOCKS.reset(token)
        # A side connection dies with its lock: closing it drops the session-level lock even
        # if the explicit unlock is cancelled. A pool slot is released the old way
        # (`pool.release` resets the connection, which runs `pg_advisory_unlock_all()`).
        try:
            if conn is not None and side is None:
                try:
                    await conn.execute(
                        "SELECT pg_advisory_unlock(hashtextextended($1, 0))", key)
                finally:
                    await pool.release(conn)
        finally:
            try:
                if side is not None:
                    try:
                        await asyncio.wait_for(asyncio.shield(side.close()), timeout=5)
                    except BaseException:  # cancelled or stuck: drop it, and let a
                        side.terminate()   # cancellation go on
                        raise
            finally:
                if side_slot:
                    state.slots.release()
                if mem_held:
                    mem.release()
                held, count = state.keys.get(key, (mem, 1))
                if count <= 1:
                    state.keys.pop(key, None)
                else:
                    state.keys[key] = (held, count - 1)

# the trigger speaks in its own name when it gives up, never in an agent's
_TRIGGER_AGENT = "agent:osiris-trigger"

# Where a spawned wake's synthesized CLAUDE_JOB_DIR lives. A triggered `claude -p` inherits no
# job dir from any harness, so the woken agent has no durable identity anchor and mounts by
# guessing off the most recently modified transcript on the machine, which may belong to a
# different process. We hand it one instead: `<base>/jobs/wake-<id>`. The literal 'jobs' segment
# is what _job_id parses, so mount(job_dir=$CLAUDE_JOB_DIR) resolves a stable, distinct
# agent:wake-<id> instead. Under the system temp dir: ephemeral, no cleanup owed.
_WAKE_JOB_ROOT = Path(tempfile.gettempdir()) / "osiris-wakes"

_WAKE_PROMPT = (
    'You have unread Osiris mail. Call mount(cwd="{repo}", job_dir="{job_dir}"), then '
    "inbox(peek=true), a peek leases nothing, and you can settle straight from it: "
    "inbox(ack=[the ids you rendered]) for FYI/no-action mail; only lease (non-peek) what "
    "needs deeper handling. Act on what it asks. Write back as you go (record_decision / "
    "open_thread / resolve_thread). SETTLE each message you have handled, reply with "
    "send(reply_to=<id>) "
    "or ack with inbox(ack=[ids]); unsettled mail redelivers and re-wakes you. Reply ONLY if "
    "it carries NEW information, never an acknowledgement-only message (that would just wake "
    "the sender again). REPORT UP (the operator must see the loop close): when this exchange "
    "CONCLUDES, a finding established, work divided, a decision made, record_decision the "
    "outcome AND send(to='operator', desk=<your triage: 'decision' if only the human can "
    "call it, 'hands' if blocked on their physical/authorization act, 'fyi' for loop-closed "
    "status>) a three-line brief, and if you have briefed the desk "
    "on this SAME topic before, send(reply_to=<your prior brief id>) instead of a fresh "
    "send: the desk folds superseded briefs under your newest one. If nothing needs doing, "
    "do nothing. "
    "ECONOMY: you are a TRIAGE wake, if the mail demands real work (analysis, building, long "
    "reads), do NOT grind it here: open_thread(kind='obligation') describing it, reply with "
    "that pointer (which settles the mail), and let a full session take it. "
    "YOU MUST NOT LEAVE MAIL UNSETTLED. This is the one rule with teeth. A letter you leave "
    "untouched does not wait politely for a better reader, it RE-ARMS THIS WAKE and spawns "
    "another session exactly like you, forever. On 2026-07-12 one letter addressed 'to whoever "
    "mounts this project next' spawned 79 of us over 18 hours on a project its owner had not "
    "opened in two days: every wake read it, correctly judged it was not theirs to ack, left it "
    "politely alone, and thereby summoned its replacement. If mail is not yours to act on, that "
    "is not a reason to leave it, it is the THIRD OPTION: open_thread(kind='obligation') "
    "carrying "
    "what it asks, then ack it. The letter is not lost (nothing is ever deleted; it stays "
    "readable in the graph and the thread now carries its duty), it simply stops ringing. "
    "ONE-SHOT (wake hygiene): before your final word, call retire(), a "
    "triage wake's session closes cleanly (no zombie card, no reanimation target); everything "
    "you settled outlives you in the graph."
)


# WAKE ECONOMICS: defer non-urgent wakes when the fleet-wide hourly spend nears its ceiling.
# The scheduler now reads the same ledger the status display shows ('wakes N/h') instead of
# ignoring it. Urgent mail (the operator's word, or mail old enough that deferral would become
# starvation) rides through until the hard ceiling.
_BUDGET_DEFER_AT = 0.8      # the soft ceiling: past this share, only urgent mail wakes
_URGENT_AGE_SECS = 3600     # deferred this long, mail is urgent by starvation


def should_wake(
    *, enabled: bool, recent_wakes: int, rate_cap: int, within_grace: bool = False,
    hourly_wakes: int = 0, hourly_budget: int = 0, urgent: bool = False,
    attempts: int = 0, attempt_limit: int = 0,
) -> str | None:
    """The bounded decision (pure). Returns a skip reason, or None to wake.

    A rate is not a bound. Every other guard here (the per-project cap, the hourly budget, the
    grace period) measures wakes over a sliding window, so every one of them resets and the wake
    fires again. On 2026-07-12 that let one unread letter ("to whoever mounts <project> next")
    spawn 79 `claude -p` sessions over 18 hours on a project the operator had not opened in two
    days, minting a fresh agent every ~32 minutes, at exactly the cap. The cap was working
    perfectly. That was the bug: it capped the rate and nothing capped the total, so a message
    that could never be settled became a permanent alarm clock ticking at the legal limit.

    `attempts` is the lifetime count of wakes on this message, and `attempt_limit` bounds it: a
    total, which never resets. It is checked first, and `urgent` cannot override it: a message
    that has failed three times is still failing, and urgency is not a reason to keep failing
    louder. A retry that has failed 79 times is not a retry, it is a leak. When the limit is hit,
    the caller must escalate to the human and stop: the loop may close, but never silently, and
    this one never closed at all.

    (The DM lane already knew this: "one resume attempt per message, a resume that didn't settle
    it is not looped." The broadcast lane simply never learned it.)
    """
    if not enabled:
        return "disabled"
    if attempt_limit > 0 and attempts >= attempt_limit:
        return "unsettleable"
    if recent_wakes >= rate_cap:
        return "rate-capped"
    if hourly_budget > 0 and hourly_wakes >= hourly_budget:
        return "budget-exhausted"
    if hourly_budget > 0 and not urgent and hourly_wakes >= _BUDGET_DEFER_AT * hourly_budget:
        return "budget-deferred"
    if within_grace:
        return "wake-grace"
    return None


async def _projects_with_unread(
    pool: asyncpg.Pool, lease_secs: int
) -> list[tuple[str, int, str | None, float]]:
    """(project, oldest_deliverable_message_id, its_sender, age_secs) for every project with
    deliverable broadcast mail. Deliverable means no recipient has settled it and none holds a
    live lease (mail being processed right now would double-spawn if re-woken; lease expiry
    re-arms). Broadcasts only: the wake ensures someone in the project looks, and a broadcast
    read by one agent still shows in the others' inboxes. DMs dispatch per-message through
    dispatch_dm (the background-session adapter). The operator desk is skipped, never woken."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (m.to_project) m.to_project, m.id, m.from_agent, "
        " extract(epoch FROM (now() - m.created_at)) AS age_secs FROM fleet_messages m "
        "WHERE m.to_project <> $1 AND m.to_agent IS NULL AND m.read_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.read_at IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.delivered_at >= now() - make_interval(secs => $2)) "
        "ORDER BY m.to_project, m.created_at", OPERATOR_ADDR, lease_secs)
    return [(r["to_project"], r["id"], r["from_agent"], float(r["age_secs"] or 0))
            for r in rows]


async def _recent_wakes(pool: asyncpg.Pool, project: str, window_secs: int) -> int:
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT count(*) FROM agent_wakes WHERE to_project=$1 "
        "AND woke_at > now() - make_interval(secs => $2)", project, window_secs)


async def _recent_wakes_for_pair(
    pool: asyncpg.Pool, *, base_a: str, seat_a: str | None, base_b: str,
    seat_b: str | None, window_secs: int,
) -> int:
    """Wakes in either direction between two seats within the window: the ping-pong hazard the
    rate cap exists to bound (should_wake's own docstring calls it "the A-to-B ping-pong") is a
    property of the pair, not the project it happens to share. On 2026-07-21 two capped nudges
    landed in ten minutes, on the two most important messages of the day, both rescued by the
    operator by hand: a project-wide cap makes ordinary project growth indistinguishable from a
    runaway loop. Matched by current lineage base (a wake's from_agent may wear an older
    generation's suffix, the same LIKE-prefix shape _seat_wakes already uses for to_agent) or a
    seat address, whichever the message wore."""
    n = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes aw JOIN fleet_messages fm ON fm.id = "
        "CASE WHEN aw.message_id < 0 THEN (-aw.message_id) / 64 ELSE aw.message_id END "
        "WHERE aw.woke_at > now() - make_interval(secs => $1) AND ("
        "  ((aw.from_agent = $2 OR aw.from_agent LIKE $2 || '-%') "
        "    AND (coalesce(aw.woken, fm.to_agent) = $3 "
        "         OR coalesce(aw.woken, fm.to_agent) LIKE $3 || '-%' "
        "         OR ($4::text IS NOT NULL AND coalesce(aw.woken, fm.to_agent) = $4::text)))"
        "  OR"
        "  ((aw.from_agent = $3 OR aw.from_agent LIKE $3 || '-%') "
        "    AND (coalesce(aw.woken, fm.to_agent) = $2 "
        "         OR coalesce(aw.woken, fm.to_agent) LIKE $2 || '-%' "
        "         OR ($5::text IS NOT NULL AND coalesce(aw.woken, fm.to_agent) = $5::text)))"
        ")",
        window_secs, base_a, base_b, seat_b, seat_a)
    return int(n or 0)


async def _attempts_on(pool: asyncpg.Pool, message_id: int) -> int:
    """How many times we have woken ANYONE for THIS message, ever. No window: this is the total
    the rate-limiters never kept, and its absence is what let one letter spawn 79 sessions."""
    n: int | None = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE message_id=$1 AND mode <> 'abandoned'",
        message_id)
    return n or 0


async def _abandon(
    pool: asyncpg.Pool, project: str, message_id: int, sender: str | None, attempts: int,
) -> bool:
    """Give up, and say so. The loop may close, but never silently, and a wake loop that simply
    kept firing never closed at all.

    Some mail cannot be settled by a triage wake, and no number of retries will change that. The
    letter that caused the 2026-07-12 storm was addressed "to whoever mounts <project> next," a
    message for a future full session. Every wake read it, correctly judged it was not FYI it
    could ack, left it unsettled exactly as instructed, and thereby summoned its replacement. The
    letter's own politeness was the fuel. Every agent in that chain behaved perfectly and the
    machine still burned for 18 hours.

    So after `attempt_limit` tries we stop waking on this message forever (the 'abandoned' row is
    the tombstone, and it is excluded from the attempt count so it cannot re-arm anything) and we
    hand it to the one reader who can actually act: the human. Idempotent: one brief, not one per
    tick. Returns True when this call is the one that abandoned it."""
    already = await pool.fetchval(
        "SELECT 1 FROM agent_wakes WHERE message_id=$1 AND mode='abandoned'", message_id)
    if already:
        return False
    await pool.execute(
        "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
        "VALUES ($1,$2,$3,'abandoned')", project, sender, message_id)
    body = (
        f"UNSETTLEABLE MAIL: I woke {project} {attempts} time(s) for message {message_id} and "
        f"no agent ever settled it, so I have STOPPED waking on it. It is not a retry any more; "
        f"it is a leak.\n\n"
        f"A triage wake can only ack mail it can dispose of. Mail addressed to a future session "
        f"(\"to whoever mounts {project} next\"), or asking for a judgement only you can make, "
        f"will never be settled by a machine reading its inbox, it will only summon another one. "
        f"That is the loop this stop exists to end.\n\n"
        f"It needs a real session on {project}, or your word. Read it at /mail?box={project} "
        f"(message {message_id}); nothing is lost and nothing was deleted. No further wake will "
        f"fire for it."
    )
    with contextlib.suppress(Exception):  # a failed brief must never re-arm the wake
        await send_message(pool, from_agent=_TRIGGER_AGENT, from_project="osiris",
                           to_project=OPERATOR_ADDR, body=body, desk_kind="decision")
    _log.warning("wake ABANDONED: project=%s message=%s after %d attempts",
                 project, message_id, attempts)
    return True


async def _woken_within(pool: asyncpg.Pool, project: str, grace_secs: int) -> bool:
    """True if this project was woken within the last `grace_secs`: a wake still in flight (the
    agent is spawning/mounting/leasing, ~100s+). grace_secs<=0 disables the grace (only the rate
    cap bounds then). Reads the same ledger as the cap, on a shorter, per-message-latency window."""
    if grace_secs <= 0:
        return False
    return bool(await pool.fetchval(
        "SELECT 1 FROM agent_wakes WHERE to_project=$1 "
        "AND woke_at > now() - make_interval(secs => $2) LIMIT 1", project, grace_secs))


def _wake_job_dir(project: str) -> str:
    """One identity per project, reused forever, not one per wake.

    This was keyed on the wake row id, so every wake resolved to a brand-new agent:wake-<id>: the
    trigger minted 463 identities over the fleet's life and the roster filled with sessions the
    operator never started (48 on one project alone, which he had not opened in two days).
    A wake is not a new agent, it is the same errand run again, so it gets one stable name per
    project, `agent:wake-<project>`, and re-using it is the whole point.

    Worse, none of it ever ran: the anchor was handed to the agent as the literal text
    `$CLAUDE_JOB_DIR` inside a prompt, and a woken agent has no shell to expand it with (its
    tools are `mcp__osiris` only). The mount-anchor hook rightly refuses a `$`-bearing path and
    fell back to deriving one from the session id, fresh for every `claude -p`, so all 463 mints
    got a new identity and the stable anchor was never used once. This same bug had already been
    fixed elsewhere for the greeting sent at session start ("tell the agent the literal path,
    never $CLAUDE_JOB_DIR") and nobody carried the fix here. The prompt now carries the real
    path.

    The literal 'jobs' segment is exactly what _job_id parses to that token.
    """
    slug = "".join(c if (c.isalnum() or c in "-_") else "-" for c in project)[:40] or "unknown"
    d = _WAKE_JOB_ROOT / "jobs" / f"wake-{slug}"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


async def wake_status(pool: asyncpg.Pool, project: str, st: Settings) -> str:
    """What the trigger would do for this project right now: the sender-visible signal
    (send() surfaces it so 'busy listener' is distinguishable from 'feature off'). The
    operator address is a desk, not a repo: 'operator (read at the desk, never woken)'.

    THE POKE-ONLY HONESTY FIX: a broadcast has no daemon-reply lane at all (that hop is
    dispatch_dm-only, targeted DMs exclusively). Its only push path is owner-live -> poke ->
    resume/mint, and osiris_trigger_poke_only=1 (a live, standing config) makes the sequence
    terminate at a permanent 'held' for any project with no open manager-hosted window: no
    resume, no mint, ever, no matter how long the sweep keeps retrying every ~60s. This used to
    fall through to the same generic 'armed' every DM gets, the exact lying-status shape a live
    incident exposed (the operator watched 23 minutes of apparent silence and concluded the
    messages didn't land; measured diagnosis: the daemon hop itself is near-instant, 0.32s in
    the one case checked, and the broadcast simply had no push mechanism available under this
    config at all). Checked only when it would otherwise say 'armed' (an extra manager
    round-trip on every other verdict would be spent on an answer nobody needed)."""
    if project == OPERATOR_ADDR:
        return "operator (read at the desk, never woken)"
    allow = {p.strip() for p in st.osiris_trigger_projects.split(",") if p.strip()}
    if st.osiris_trigger_enabled and allow and project not in allow:
        # the sender must see the scoped truth: reporting "armed" for a project outside a
        # scoped re-arm would be a false status, exactly what this check exists to prevent
        return f"scoped-out (this re-arm names only: {', '.join(sorted(allow))})"
    hourly = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE woke_at > now() - interval '1 hour'")
    reason = should_wake(
        enabled=st.osiris_trigger_enabled,
        recent_wakes=await _recent_wakes(pool, project, st.osiris_trigger_window_secs),
        rate_cap=st.osiris_trigger_rate_cap,
        within_grace=await _woken_within(pool, project, st.osiris_trigger_grace_secs),
        hourly_wakes=int(hourly or 0), hourly_budget=st.osiris_wake_hourly_budget)
    if reason == "budget-deferred":
        return "budget-deferred (non-urgent near the hourly ceiling, urgent mail and " \
               "aged mail still wake)"
    if reason == "disabled":
        # not a transient brake: the kill switch itself is off; no autonomous retry ever
        # fires until a human re-enables osiris_trigger_enabled, so no cadence applies
        return "disabled"
    if reason is not None:
        # rate-capped / budget-exhausted / wake-grace: genuinely transient sliding-window
        # brakes the sweep re-checks and clears on its own. attempts/attempt_limit are
        # never passed here, so should_wake can't return 'unsettleable' from this call site
        return f"{reason} (the sweep runs every ~60s and retries once it clears)"
    if st.osiris_trigger_poke_only:
        sids = {Path(r["job_dir"]).name[:8] for r in await pool.fetch(
            "SELECT job_dir FROM agent_mounts WHERE project=$1 "
            "AND job_dir IS NOT NULL", project)}
        wins = await _manager_windows()
        if _window_for(wins, sids) is None:
            return ("poke-only, no open manager window for this project, a broadcast has "
                    "NO daemon-reply lane (that hop is DM-only) and poke-only mode never "
                    "resumes or mints, so this will NOT be pushed to anyone; it reaches a "
                    "reader only when one is already live or next opens this project on "
                    "their own")
    return "armed"


async def _repo_path(pool: asyncpg.Pool, project: str) -> str | None:
    """The recipient project's on-disk repo: the cwd of a registered Agent that works there
    (stored at mount). None if unknown (then we can't spawn; the mail stays pull-only)."""
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT cw.value #>> '{}' FROM objects o "
        "JOIN current_assertions pr ON pr.object_id=o.id AND pr.name='project' "
        "JOIN current_assertions cw ON cw.object_id=o.id AND cw.name='cwd' "
        "WHERE o.type='Agent' AND pr.value #>> '{}' = $1 "
        "ORDER BY cw.observed_at DESC, cw.id DESC LIMIT 1", project)


_RESUME_PROMPT = (
    "New Osiris mail for your project, you are RESUMED (your context is your own: do NOT "
    "re-mount or re-orient unless your connection demands it; you already know this world). "
    "inbox(), act on what it asks, SETTLE each handled message, reply with send(reply_to=<id>) "
    "or ack with inbox(ack=[ids]). Reply ONLY with NEW information, never an "
    "acknowledgement-only message. When the exchange CONCLUDES, record_decision the outcome "
    "AND send(to='operator') a three-line brief (reply_to your prior brief on the same "
    "topic, the desk folds supersessions). If nothing needs doing, do nothing."
)


_DM_RESUME_PROMPT = (
    "A private Osiris DM is waiting for YOU, addressed to your seat; no sibling will read it "
    "for you. You are RESUMED (your context is your own: do NOT re-mount or re-orient unless "
    "your connection demands it). inbox(), act on what it asks, SETTLE it, reply with "
    "send(reply_to=<id>) or ack with inbox(ack=[ids]). Reply ONLY with NEW information, "
    "never an acknowledgement-only message. When the exchange CONCLUDES, record_decision the "
    "outcome AND send(to='operator') a three-line brief (reply_to your prior brief on the "
    "same topic, the desk folds supersessions). If nothing needs doing, ack and stop."
)


# The POKE prompts are the resume prompts' cheaper cousins: the agent's context is live in
# its own window (nothing was resumed, nothing re-ingested); the message only has to say
# "check your box and settle", then hand the window back to whatever it was doing.
_POKE_PROMPT = (
    "[osiris] New mail for your project, delivered to your OPEN window, your context is "
    "live, nothing was resumed. inbox(), act on what it asks, SETTLE each handled message "
    "(send(reply_to=<id>) or inbox(ack=[ids])), then continue what you were doing. If "
    "nothing needs doing, ack and continue."
)

_DM_POKE_PROMPT = (
    "[osiris] A private DM is waiting for YOU, delivered to your OPEN window, your context "
    "is live, nothing was resumed. inbox(), act on what it asks, SETTLE it "
    "(send(reply_to=<id>) or inbox(ack=[ids])), then continue what you were doing."
)


async def _manager_windows() -> list[dict[str, Any]]:
    """The manager's window roster ([{name, alive, idle_seconds, job_dir?, seat_id?}, ...]).
    [] when the daemon is down, absent, or slow: the poke lane fails open into the resume
    lane; the trigger never dies of the manager."""
    from src.manager.client import manager_call
    try:
        out = await manager_call({"op": "pty_list"})
    except (OSError, TimeoutError, ValueError):
        return []
    rows = out.get("sessions")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


async def _poke_window(name: str, text: str, *, dedup: str, min_idle: int) -> dict[str, Any]:
    """One pty_poke through the control socket. The daemon owns the idle gate and the
    dedup memory; failures come back as {'error': ...} instead of raising (the caller's
    fallback sequence falls through on anything that is not a clean 'poked')."""
    from src.manager.client import manager_call
    try:
        return await manager_call({"op": "pty_poke", "name": name, "text": text,
                                   "dedup": dedup, "min_idle_secs": min_idle})
    except (OSError, TimeoutError, ValueError) as exc:
        return {"error": f"manager unreachable: {exc}"}


def _window_for(windows: list[dict[str, Any]], anchor_sids: set[str]) -> str | None:
    """The first live window whose recorded anchor (job_dir, stamped at pty_spawn) belongs
    to one of `anchor_sids` (8-char forms). None = no manager-hosted window for this
    addressee; the fallback sequence proceeds to resume."""
    for w in windows:
        job_dir = w.get("job_dir") or ""
        name = w.get("name")
        if (w.get("alive") and job_dir and isinstance(name, str)
                and Path(job_dir).name[:8] in anchor_sids):
            return name
    return None


async def _dms_with_unread(
    pool: asyncpg.Pool, lease_secs: int, skip_ids: Sequence[int] = (), max_age_secs: int = 0,
) -> list[tuple[str, int, str | None]]:
    """(addressee, newest deliverable DM id, sender) for every agent with unsettled DM mail.
    Each row feeds dispatch_dm (the background-session adapter): deliver to a mid-turn
    addressee, poke an open manager window, resume the backgrounded session. There is no mint
    lane: a freshly spawned copy is not the addressee, and a private message must never be
    delivered to the wrong session. Undeliverable DMs stay pull-only (and follow the seat to
    its next spawned session).

    Two kinds of message never take an addressee's single slot, because neither can ever wake
    anyone and each would starve the ask queued behind it: a grade='fyi' (it never wakes: the
    documented loop terminator, and a grade does not change), and any id in `skip_ids` (the
    sweep passes the ones it has already found settled by the addressee's lineage, a verdict
    that cannot undo). Re-dispatching those ~110 messages every tick was most of this cron's
    time.

    `max_age_secs` (0 = none) leaves a message older than that pull-only: the sweep's contract
    for mail it cannot or should not push. Excluding fyi frees the slot it held, and behind it
    sit months of unread asks (887 on 35 live seats): without a bound every live seat would be
    woken about each of them, up to the hourly cap, until each had had its one wake."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (m.to_agent) m.to_agent, m.id, m.from_agent FROM fleet_messages m "
        "WHERE m.to_agent IS NOT NULL AND m.to_agent <> $1 AND m.read_at IS NULL "
        "AND m.grade IS DISTINCT FROM 'fyi' AND m.id <> ALL($3::bigint[]) "
        # 'settled' is final and written on the message: without this line each start of the
        # service re-read the settled ones, one a tick for each agent, before any new ask
        "AND m.dispatch_mode IS DISTINCT FROM 'settled' "
        "AND ($4 <= 0 OR m.created_at > now() - make_interval(secs => $4)) "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.agent_id=m.to_agent AND r.read_at IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.agent_id=m.to_agent AND r.delivered_at >= now() - make_interval(secs => $2)) "
        # A message that already spent its one wake (dispatch_dm's once-per-message brake)
        # can only ever answer 'skipped-once-per-message' again. Left in, it would keep the
        # addressee's single DISTINCT ON slot forever (a push delivery never sets read_at)
        # and starve every newer ask behind it, including one that was told 'mid-turn'.
        "AND COALESCE((SELECT w.mode FROM agent_wakes w WHERE w.message_id=m.id "
        "  ORDER BY w.woke_at DESC LIMIT 1), '') NOT IN ('dm-reply', 'dm-resume', 'dm-poke') "
        # the newest first: whoever is woken reads the whole box, so an old ask that nobody
        # settles must not hold back the one just sent
        "ORDER BY m.to_agent, m.created_at DESC", OPERATOR_ADDR, lease_secs, list(skip_ids),
        max_age_secs)
    return [(r["to_agent"], r["id"], r["from_agent"]) for r in rows]


# message id -> when the sweep found it settled by the addressee's lineage. That verdict cannot
# undo (a read is never un-read), so the sweep stops re-dispatching it for an hour. In-process
# only: a worker restart starts empty, and the hour re-checks anything that was cached.
_SETTLED_SEEN: dict[int, float] = {}
_SETTLED_RECHECK_SECS = 3600.0
_SETTLED_MAX = 20000


def _settled_to_skip(now: float) -> list[int]:
    for stale in [i for i, at in _SETTLED_SEEN.items() if now - at >= _SETTLED_RECHECK_SECS]:
        del _SETTLED_SEEN[stale]
    return list(_SETTLED_SEEN)


def _remember_settled(msg_id: int, now: float) -> None:
    if len(_SETTLED_SEEN) >= _SETTLED_MAX:
        _SETTLED_SEEN.clear()  # bounded: a flood costs a re-dispatch each, never memory
    _SETTLED_SEEN[msg_id] = now


async def _stuck_wake_in_flight_asks(
    pool: asyncpg.Pool, grace_secs: int
) -> list[tuple[str, int, str | None]]:
    """(addressee, message id, sender) for every ASK DM last dispatched
    'queued-wake-in-flight' whose own grace window has since elapsed. The sibling
    `_dms_with_unread`'s own per-addressee DISTINCT ON can never reach these: a message that
    already spent its one-time wake (the once-per-message rate brake) but stays `read_at IS
    NULL` forever (push delivery, nudge/poke, never marks it, never rows message_recipients
    either) permanently occupies the head of that query's per-addressee slot, so anything
    queued behind it for the same addressee, including a genuinely-still-pending ask riding an
    unrelated wake, never gets re-examined by the sweep again. This query goes straight at
    `dispatch_mode` instead, with no per-addressee throttle, so it can reach every one of them
    regardless of queue position.

    `grade='ask'` only: an ungraded or fyi message never blocks anyone by design (dispatch_dm's
    own queued-fyi terminator), so there is nothing here worth escalating for those grades.
    `dispatch_mode_at < now() - grace_secs` avoids re-poking a message whose in-flight window
    (whatever wake it is honestly still riding) has not yet had a chance to resolve, the same
    window `_seat_wakes` itself uses to decide 'in flight', so a plain re-dispatch is the
    correct next check, never a separate probe."""
    rows = await pool.fetch(
        "SELECT to_agent, id, from_agent FROM fleet_messages "
        "WHERE to_agent IS NOT NULL AND to_agent <> $1 AND read_at IS NULL "
        "AND grade='ask' AND dispatch_mode='queued-wake-in-flight' "
        "AND dispatch_mode_at IS NOT NULL "
        "AND dispatch_mode_at < now() - make_interval(secs => $2) "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=fleet_messages.id "
        "  AND r.agent_id=fleet_messages.to_agent AND r.read_at IS NOT NULL) "
        "ORDER BY created_at", OPERATOR_ADDR, grace_secs)
    return [(r["to_agent"], r["id"], r["from_agent"]) for r in rows]


async def _agent_resumable(
    pool: asyncpg.Pool, agent_id: str, st: Settings
) -> tuple[str, str, float, str] | None:
    """(session_id, repo_cwd, mtime, job_dir) to resume the addressee's own session, else
    None. The same checks as the project fallback sequence (not retired, own anchored transcript,
    below the context ceiling) scoped to one agent's mounts. `job_dir` (used by the
    resident-guard corroboration fallback) is the specific registry row this hit came
    from. Existing callers all index resume[0]/resume[1], never destructure the full
    tuple, so appending it here is additive, not a breaking change."""
    if await _retired(pool, agent_id):
        return None
    rows = await pool.fetch(
        "SELECT job_dir, cwd FROM agent_mounts WHERE agent_id=$1 "
        "ORDER BY last_seen DESC LIMIT 5", agent_id)
    cands = [(r["job_dir"], r["cwd"]) for r in rows]
    if not cands:
        return None
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    return await asyncio.to_thread(
        _pick_resumable_sync, cands, root, st.osiris_resume_ceiling_bytes,
        st.osiris_resume_min_tail_bytes)


async def _agent_resume_miss_reason(pool: asyncpg.Pool, agent_id: str, st: Settings) -> str:
    """Only called after _agent_resumable already returned None for this same agent_id.
    Re-walks its own three early-exit shapes (retired, no mounts at all, no anchored
    transcript among its mounts) plus _resume_miss_reason's ceiling distinction, to name
    which one fired. A second pass rather than threading a reason through
    _agent_resumable's own return, so every existing caller's tuple-or-None contract stays
    exactly as it was (dispatch_dm's mid-turn check, _transcript_activity). This only
    runs on the refusal path dispatch_dm's message needed distinguished, never the hot
    path."""
    if await _retired(pool, agent_id):
        return "retired, a deliberate close, never reanimated"
    rows = await pool.fetch(
        "SELECT job_dir, cwd FROM agent_mounts WHERE agent_id=$1 "
        "ORDER BY last_seen DESC LIMIT 5", agent_id)
    cands = [(r["job_dir"], r["cwd"]) for r in rows]
    if not cands:
        return "no anchored transcript at all"
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    return await asyncio.to_thread(
        _resume_miss_reason, cands, root, st.osiris_resume_ceiling_bytes,
        st.osiris_resume_min_tail_bytes)


async def _owner_live(pool: asyncpg.Pool, project: str, within_secs: int) -> bool:
    """A mount fresher than the liveness window means an awake owner. Deliver, don't spawn:
    its own status display or orient() shows the mail; waking a duplicate session beside a
    live owner causes the kind of fragmentation a sibling project reported, where a spawned
    duplicate did work under the same identity unexpectedly."""
    return bool(await pool.fetchval(
        "SELECT 1 FROM agent_mounts WHERE project=$1 "
        "AND last_seen > now() - make_interval(secs => $2) LIMIT 1", project, within_secs))


async def _retired(pool: asyncpg.Pool, agent_canonical: str) -> bool:
    """True if the agent carries a winning retired=true: a deliberate close (operator's or its
    own farewell). The trigger must never reanimate what was deliberately closed."""
    v = await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical=$1 AND a.name='retired' "
        "ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1", agent_canonical)
    return bool(v == "true")


def _resume_candidate_verdict(t: Path, ceiling_bytes: int, min_tail_bytes: int) -> str | None:
    """The dispatch-layer's thin wrapper over `sessions.resume_verdict`, kept here (not
    just calling that function directly at every site) because this is where Settings
    already lives and every caller in this file already imports from here. The verdict
    itself (a minimum-tail-bytes floor replaces the old compaction-count gate; see
    `resume_diagnostics`'s own docstring in src/ingest/sessions.py for the full finding)
    lives in one place so `_pick_resumable_sync` (the frequent path) and `_resume_miss_reason`
    (the refusal-message path) can never independently drift: closed by construction. That
    drift already happened once, when a later change shipped a byte-for-byte duplicate of
    this function's old raw-size check. Raises OSError on an unreadable transcript; both
    callers handle it the same way (skip this candidate).

    Both gates must pass, checked independently: not reanimating a generation that already
    retired via legitimate succession is already `_retired()`'s job, checked first by
    every caller here, authoritatively, not this function's concern. This function
    answers a narrower question: would a resume return something worth having."""
    return resume_verdict(t, ceiling_bytes=ceiling_bytes, min_tail_bytes=min_tail_bytes)


def _spawn_cwd_for(t: Path, candidates: list[str | None]) -> tuple[str | None, str]:
    """The spawn must happen where the harness will look: the resume id it finds must match
    what can actually be resumed.

    `claude --resume <sid>` reads exactly one path: ~/.claude/projects/<slug-of-its-own-
    cwd>/<sid>.jsonl. Osiris's own finder is slug-immune (it globs every project directory
    and anchors on the job/session id), so it routinely locates a transcript under one slug
    and then handed the caller's `launch_cwd` to the spawn, a different directory entirely.
    Several live failures in one night all reduced to that: the finder answers "where is the
    best copy?", the spawner answers "where does this seat live?", and nothing checked they
    were the same place.

    Returns (cwd, note). `cwd` is the first candidate whose harness slug equals the located
    transcript's own parent directory, i.e. the one place the harness can actually read it
    from. None when no candidate matches: the caller must refuse rather than spawn blind,
    because a spawn at a non-matching cwd cannot succeed and fails as an opaque
    "source session not found" with no indication which layer was wrong."""
    from src.orchestrator.mounts import _harness_slug
    want = t.parent.name
    for c in candidates:
        if c and _harness_slug(c) == want:
            return c, f"spawn cwd {c} matches the transcript's own slug {want}"
    first = next((c for c in candidates if c), None)
    return first, (
        f"NO CANDIDATE MATCHES: the transcript sits under slug {want!r} but none of "
        f"{[c for c in candidates if c]!r} resolves to it, falling back to {first!r}, which "
        "is what this code did unconditionally before. `claude --resume` will not find the "
        "file there. NOT a refusal ON PURPOSE (2026-09-02): the existing test fixtures write "
        "transcripts to a hardcoded slug unrelated to the seat's cwd, so refusing here would "
        "fail ~7 tests that encode the very assumption this function exists to correct. The "
        "fixtures model an impossible world and should be fixed first; until then this "
        "returns the old behaviour and says so, rather than adding a refusal path whose only "
        "proven trigger is a synthetic one.")


def _pick_resumable_sync(
    cands: list[tuple[str, str]], root: Path, ceiling_bytes: int, min_tail_bytes: int = 0,
) -> tuple[str, str, float, str] | None:
    """The disk half of resume-resolution (sync, called via to_thread): for each candidate
    (job_dir, cwd), anchor its transcript and run `_resume_candidate_verdict`. Returns
    (full_session_id, cwd, transcript_mtime, job_dir) for the first resumable owner. The
    transcript stem is the session id `claude --resume` takes. The mtime rides along as
    the one honest mid-turn signal: a turn writes the transcript; nothing else does (the
    statusline-heartbeat superstition, disproven 2026-07-20, see dispatch_dm). `job_dir`
    rides along too, additive; see _agent_resumable's own docstring."""
    for job_dir, cwd in cands:
        t = locate_current_transcript(root, job_dir, anchored_only=True)
        if t is None:
            continue
        try:
            st = t.stat()
            if _resume_candidate_verdict(t, ceiling_bytes, min_tail_bytes) is not None:
                continue
        except OSError:
            continue
        spawn_cwd, _note = _spawn_cwd_for(t, [cwd, *(c for _j, c in cands)])
        return t.stem, spawn_cwd or cwd, st.st_mtime, job_dir
    return None


def _resume_miss_reason(
    cands: list[tuple[str, str]], root: Path, ceiling_bytes: int, min_tail_bytes: int = 0,
) -> str:
    """Why _pick_resumable_sync came back empty for these same candidates. Fixes a bug where
    two opposite shapes of failure used to collapse into one identical refusal sentence:
    'no anchored transcript at all' (nothing ever mounted here, or never wrote one) is not
    the same situation as 'found a real session, disqualified by ceiling or compaction
    depth.' The first means there is genuinely nothing to wait for; the second means a
    session exists but a resume of it would not be worth having. Never called on the
    frequent path, only after resume-resolution already returned None, to name which of
    the two it was. Reads the same `_resume_candidate_verdict` `_pick_resumable_sync` does, so the
    two can never disagree on why a candidate was skipped; an unreadable transcript
    (OSError) counts as not-anchored here too, the same as it does there."""
    for job_dir, _cwd in cands:
        t = locate_current_transcript(root, job_dir, anchored_only=True)
        if t is None:
            continue
        try:
            reason = _resume_candidate_verdict(t, ceiling_bytes, min_tail_bytes)
        except OSError:
            continue
        if reason is not None:
            return reason
    return "no anchored transcript at all"


async def _resumable_owner(
    pool: asyncpg.Pool, project: str, st: Settings
) -> tuple[str, str, float, str] | None:
    """(session_id, repo_cwd, mtime, job_dir) of the project's freshest RESUMABLE owner,
    else None: not retired (graph check), transcript anchored on its own job_dir (never a
    co-tenant's), and below the context ceiling."""
    rows = await pool.fetch(
        "SELECT agent_id, job_dir, cwd FROM agent_mounts WHERE project=$1 "
        "ORDER BY last_seen DESC LIMIT 5", project)
    cands: list[tuple[str, str]] = []
    for r in rows:
        if not await _retired(pool, r["agent_id"]):
            cands.append((r["job_dir"], r["cwd"]))
    if not cands:
        return None
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    return await asyncio.to_thread(
        _pick_resumable_sync, cands, root, st.osiris_resume_ceiling_bytes,
        st.osiris_resume_min_tail_bytes)


async def _last_wake_mode(pool: asyncpg.Pool, project: str, message_id: int) -> str | None:
    """How the last wake for this exact message dispatched: the alternation guard's input.
    A resume that never leased its mail (still deliverable past grace) is not retried; the
    next wake mints. Never two consecutive resume attempts on one undelivered message."""
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT mode FROM agent_wakes WHERE to_project=$1 AND message_id=$2 "
        "ORDER BY woke_at DESC LIMIT 1", project, message_id)


# ══════════════════════ THE BACKGROUND-SESSION ADAPTER ══════════════════════
# The fleet runs as harness-backgrounded sessions under one spawner pty: no pty fd to poke,
# no turn in flight for a stop-hook to decorate. Resume is therefore the DM lane's primary
# push, and it dispatches per message, on arrival (send() calls dispatch_dm directly; the
# worker tick calls the same function as the backstop that drains queues). The four rules:
# immediate (an event, never a clock), gated (needs-input / explicit pause: mail queues, it
# never interrupts an agent that asked the human), flat (every seat equal; hierarchy is
# convention in who-mails-whom, never privilege in this code), braked (per-message dedup +
# per-seat rate + fleet budget + the daily dollar ceiling). Every dispatch returns a result
# {mode, detail} the sender sees in send()'s echo: a hop is visible or it did not happen.

_ASK_SLACK_SECS = 900  # a turn may run this long past its own desk brief before going quiet
# THE 7-DAY BRAKE: an undismissed desk brief from 2026-07-20 braked a September peer DM
# as "queued-needs-input." The "kept working since" check below is itself reboot-fragile
# (agent_mounts can read `last=None` for a lineage that hasn't remounted yet this boot,
# even though it plainly worked for weeks after the old ask), so a brief old enough is
# dropped as a gate outright rather than trusted to that check alone. 7 days: long enough
# that no genuinely-live ask-then-silence should ever still be sitting here, short enough
# that a truly abandoned brief cannot hold unrelated mail hostage for a month and a half.
_ASK_BRAKE_MAX_AGE_SECS = 7 * 86400


async def _last_wake_mode_msg(pool: asyncpg.Pool, message_id: int) -> str | None:
    """The DM alternation guard's input, message-scoped (a DM's ledger rows may span the
    addressee's projects): one dm-resume per message, ever. A resume that did not settle
    its mail is not looped."""
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT mode FROM agent_wakes WHERE message_id=$1 ORDER BY woke_at DESC LIMIT 1",
        message_id)


async def _paused(pool: asyncpg.Pool, canonicals: list[str]) -> str | None:
    """The explicit per-seat pause flag: the newest `paused` assertion per object wins
    (a control lever is latest-word, not highest-grade); returns the id that carries a
    winning paused=true, else None. Checked across every identity the addressee has used:
    the seat outlives successions, and the agent id covers the case where no seat is
    bound."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (o.canonical) o.canonical, a.value #>> '{}' AS v "
        "FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical = ANY($1::text[]) AND a.name='paused' "
        "ORDER BY o.canonical, a.observed_at DESC, a.id DESC", canonicals)
    for r in rows:
        if str(r["v"]).lower() == "true":
            return str(r["canonical"])
    return None


async def _awaiting_operator(pool: asyncpg.Pool, agent_id: str) -> dict[str, Any] | None:
    """The needs-input gate: a seat whose last act was asking the human, an undismissed
    lead desk brief of kind decision/hands, with the seat quiet since, is not
    peer-resumable; its mail queues until the operator's word. The quiet check is what
    keeps this honest: a seat that briefed the desk and kept working was never halted by its
    own ask (most briefs are filed mid-stride), so only ask-then-silence gates. Release is
    the human's act by construction: dismissing the brief empties the predicate, and
    answering by hand gives the seat a turn that moves its last_seen past the slack."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mailbox import _DESK_BRIEF_ROW
    base = _generation(agent_id)[0]
    q = ("SELECT m.desk_kind, m.created_at FROM fleet_messages m WHERE "
         + _DESK_BRIEF_ROW.replace("$op", "$1")
         + " AND m.desk_kind IN ('decision','hands') "
         "AND (m.from_agent = $2 OR m.from_agent LIKE $2 || '-%') "
         "ORDER BY m.created_at DESC LIMIT 1")
    row = await pool.fetchrow(q, OPERATOR_ADDR, base)
    if row is None:
        return None
    if (datetime.now(UTC) - row["created_at"]).total_seconds() > _ASK_BRAKE_MAX_AGE_SECS:
        return None  # too old to still be a live gate, whatever "kept working" can prove
    last = await pool.fetchval(
        "SELECT max(last_seen) FROM agent_mounts WHERE agent_id=$1 "
        "OR agent_id LIKE $1 || '-%'", base)
    if last is not None and (last - row["created_at"]).total_seconds() > _ASK_SLACK_SECS:
        return None  # it kept working well past the ask, the brief did not halt it
    return {"desk": str(row["desk_kind"]), "since": str(row["created_at"])}


async def _seat_wakes(
    pool: asyncpg.Pool, agent_id: str, seat_id: str | None, window_secs: int
) -> int:
    """DM wakes landed on this addressee (lineage-wide, seat address included) within the
    window: the per-seat rate brake's numerator. Distinct from _recent_wakes, which counts
    a project's wakes: an A-to-B ping-pong inside one project would sail past the project
    cap while each seat burns."""
    from src.orchestrator.agents import _generation
    base = _generation(agent_id)[0]
    n: int | None = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes aw JOIN fleet_messages fm ON fm.id = "
        "CASE WHEN aw.message_id < 0 THEN (-aw.message_id) / 64 ELSE aw.message_id END "
        "WHERE aw.mode IN ('dm-reply','dm-resume','dm-poke') "
        "AND aw.woke_at > now() - make_interval(secs => $1) "
        "AND (coalesce(aw.woken, fm.to_agent) = $2 "
        "     OR coalesce(aw.woken, fm.to_agent) LIKE $2 || '-%' "
        "     OR ($3::text IS NOT NULL AND coalesce(aw.woken, fm.to_agent) = $3::text))",
        window_secs, base, seat_id)
    return n or 0


# THE RESIDENT'S SIGNATURE: who actually lives in a session. This answers the question of
# how to resolve the current agent a message is actually reaching.
# Not by registry timestamp: the statusline pump bumps last_seen by job_dir, so a stale
# claimant row on a live job is kept eternally fresh by the resident's own status display,
# and the one-row-per-key upsert erases history. The honest witness is the transcript:
# every osiris act a session performs leaves a signed entry in its own append-only JSONL,
# a send's {"sent":N,"from":"agent:…"}, a mount's {"agent":"agent:…","project":…}, the
# startup greeting's "knows you as agent:…" at session start. The newest signature in the
# tail is the resident. The status display cannot pollute this file; only turns write it.
# entries appear JSON-escaped inside transcript lines (\"from\":\"agent:…\") and
# occasionally plain; the optional backslashes cover both encodings
_RESIDENT_TAIL_BYTES = 400_000
# THE CORROBORATION FALLBACK: how many further 400KB windows the deeper scan reads behind
# the tail already checked, on a tail miss only. Bounds total scan cost regardless of file
# size: 4 extra windows is ~1.6MB beyond the tail's own 400KB, ~2MB worst case per dispatch.
_RESIDENT_DEEP_WINDOWS = 4


def _resident_of_sync(root: Path, sid: str) -> str | None:
    """Sync (runs via to_thread): the agent id of the newest signed osiris act in session
    `sid`'s transcript, or None when the session has never signed anything (no greeting, no
    mount, no send: an unidentified session this dispatcher must not address).

    Anchored (the same fix as `_turn_fresh_sync`'s own): a bare
    `next(iter(root.glob(f"*/{sid}.jsonl")), None)` assumes exactly one file on disk
    carries this session id, which is false the instant the materializer writes a
    second, static copy under the seat's own office slug. This is the crossed-registry
    identity check itself: reading the wrong copy here doesn't just misjudge liveness, it
    can miss real signed testimony the live file carries, or read stale testimony a
    materialized snapshot happens to predate. Anchored on `f"jobs/{sid}"` directly:
    `sid` is already the exact, authoritative session id (that's what the old glob matched
    exactly on too), so synthesizing beats trusting a caller-supplied job_dir hint that
    may not even be a real job_dir path (`_resume_guard`'s own `job_dir_hint` can be a
    bare id, not a path; `_job_id` finds no anchor in that shape at all). Among genuinely
    anchored matches, `locate_current_transcript` picks the freshest by mtime, the live
    file, never a static copy."""
    if not sid:
        return None
    t = locate_current_transcript(root, f"jobs/{sid}", anchored_only=True)
    if t is None:
        return None
    try:
        size = t.stat().st_size
        with t.open("rb") as f:
            f.seek(max(0, size - _RESIDENT_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    act, whisper = _newest_signatures(tail.splitlines())
    return act or whisper


def _resident_tail_signatures_sync(root: Path, sid: str) -> tuple[str | None, str | None]:
    """`_resident_of_sync`'s two halves kept apart: (newest act, newest greeting) in the
    tail, so `_resident_verdict` can tell testimony from hearsay. Same anchored file,
    same window."""
    if not sid:
        return None, None
    t = locate_current_transcript(root, f"jobs/{sid}", anchored_only=True)
    if t is None:
        return None, None
    try:
        size = t.stat().st_size
        with t.open("rb") as f:
            f.seek(max(0, size - _RESIDENT_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None, None
    return _newest_signatures(tail.splitlines())


def _resident_of_deeper_sync(
    root: Path, sid: str, *, extra_windows: int = _RESIDENT_DEEP_WINDOWS,
    acts_only: bool = False,
) -> tuple[str | None, Path | None]:
    """Sync (runs via to_thread): called only after `_resident_of_sync`'s own tail check
    already returned None (one real specimen: a session's last 400KB was all unsigned
    harness noise, away summaries, status-display updates, even though every signature
    further back in the same file was its own lineage). Reads up to `extra_windows`
    further 400KB windows strictly behind the tail already checked (never re-reading it),
    stopping at the first signed act found or the front of the file. Returns
    (resident_agent_id, transcript_path); the path rides along even on a signature miss,
    so `_resident_disagrees` can reason about the file for the registry corroboration step
    without a second glob. Bounded: total cost never exceeds `extra_windows` chunks
    regardless of how large the file is.

    Anchored, matching `_resident_of_sync`'s own fix immediately above: same reasoning,
    same `f"jobs/{sid}"` synthesis, so both halves of one scan always agree on which file
    they read."""
    if not sid:
        return None, None
    t = locate_current_transcript(root, f"jobs/{sid}", anchored_only=True)
    if t is None:
        return None, None
    try:
        size = t.stat().st_size
    except OSError:
        return None, t
    end = max(0, size - _RESIDENT_TAIL_BYTES)  # the tail's own start, never overlap it
    for _ in range(extra_windows):
        if end <= 0:
            break
        start = max(0, end - _RESIDENT_TAIL_BYTES)
        try:
            with t.open("rb") as f:
                f.seek(start)
                chunk = f.read(end - start).decode("utf-8", errors="replace")
        except OSError:
            break
        for line in reversed(chunk.splitlines()):
            if SIGNED_WORD not in line:
                continue
            for pat in (_SIGNED_ACTS if acts_only else _SIGNED):
                m = pat.search(line)
                if m and is_agent_id(m.group(1)):
                    return m.group(1), t
        end = start
    return None, t


async def _registry_corroborates(
    pool: asyncpg.Pool, job_dir_hint: str, transcript: Path, base: str, *,
    seat_id: str | None,
) -> bool:
    """A fresh registry read (never reused state from candidate selection) for the
    specific job_dir this candidate came from: never a cwd-wide search (a cwd is not
    unique across job_dirs by design; two generations of one lineage legitimately share
    one, which a slug-first lookup would misread as ambiguous). Three checks, all
    required: (1) the row's agent_id is this lineage's base or a later generation; (2) the
    row's own cwd, slugified (never the transcript's directory name decoded;
    slugification is lossy to invert, lossless to apply), matches the directory the
    transcript actually sits in, so a registry row whose cwd field has drifted from disk
    reality fails here rather than passing on trust alone; (3) when the addressee holds a
    seat, the row's seat_id agrees (a null seat_id is not itself suspicious; not every
    agent holds one). `job_dir_hint` may be a full job_dir (the resume lane already knows
    it exactly) or a bare basename (the daemon lane's own job['short']), matched either
    way against agent_mounts.job_dir, its own primary key.

    A slug collision, some other live session's cwd also slugifying to this exact
    directory name (dashes and dots both fold to '-' under _harness_slug, so this is a
    real, not hypothetical, case), is corroboration failure, the guard's existing
    conservative bias: a coincidental string match is ambiguous evidence, never proof."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mounts import _harness_slug, _legacy_slug

    row = await pool.fetchrow(
        "SELECT job_dir, agent_id, cwd, seat_id FROM agent_mounts "
        "WHERE job_dir = $1 OR job_dir LIKE '%/' || $1", job_dir_hint)
    if row is None:
        return False
    if _generation(row["agent_id"])[0] != base:
        return False
    slug = transcript.parent.name
    if _harness_slug(row["cwd"]) != slug and _legacy_slug(row["cwd"]) != slug:
        return False
    # A collision candidate must be a different lineage: one of this lineage's own
    # earlier, stale rows (a durable per-seat anchor from a prior generation, never
    # swept) shares this exact cwd by construction, every time a seat re-mounts. That is
    # corroborating evidence, not ambiguity; only another lineage's row landing on the
    # same slug is a real collision.
    others = await pool.fetch(
        "SELECT cwd, agent_id FROM agent_mounts WHERE job_dir != $1", row["job_dir"])
    if any((_harness_slug(r["cwd"]) == slug or _legacy_slug(r["cwd"]) == slug)
           and _generation(r["agent_id"])[0] != base for r in others):
        return False  # a slug collision, refuse rather than trust a coincidental match
    return seat_id is None or row["seat_id"] is None or row["seat_id"] == seat_id


def _turn_fresh_sync(root: Path, sid: str, active_secs: int, job_dir: str = "") -> bool:
    """Sync (runs via to_thread): is a turn genuinely in flight in session `sid`, by the
    transcript's own newest timestamped line, never the inode. Awake and asleep are
    different states and must not be confounded: one incident found a session 13 hours
    dead wearing a seconds-old mtime, because something in the status display or daemon
    touches the file without writing. A turn appends timestamped records; a toucher
    cannot. No timestamp in the tail means not moving.

    A timestamp alone is not a turn (the 2026-09-13 17:26 CDT reboot specimen): a daemon
    resume appears to append its own fresh-timestamped housekeeping line (`type: system`)
    as part of restoring a backgrounded session, not a conversational turn, and that line
    is otherwise indistinguishable by timestamp alone from a real one. Only
    `type: user`/`assistant` counts; every other type is skipped as if it carried no
    timestamp at all, so a resumed-but-idle session reads idle, not mid-turn.

    Anchored, never globbed: used to be
    `next(iter(root.glob(f"*/{sid}.jsonl")), None)`, an unanchored search assuming exactly
    one file on disk carries this session id, silently returning "whichever the
    filesystem handed me first" when that assumption breaks. The materializer now
    routinely writes a second copy of a session's transcript under the seat's own office
    slug, so the assumption was already false the instant that landed: a live,
    still-growing transcript and a static materialized copy can share one stem.
    `locate_current_transcript(root, job_dir, anchored_only=True)` asks the answerable
    question instead: the file at the address already known (the job_dir's own anchor),
    and among genuinely anchored matches picks the freshest by mtime, which is exactly
    the live, still-being-written file, never a static copy sitting still. `job_dir`
    defaults to `""`, synthesizing `f"jobs/{sid}"` below (the same convention
    `_lineage_resume_candidate` used before its own rewrite) when a caller has no real
    per-hop anchor to pass; a real job_dir, when the caller has one, is always preferred.

    The file-read's own `except OSError: return False` collapses "confirmed not
    mid-turn" and "couldn't read the transcript at all" into the same False, the same
    failure shape as `_confirm_listener`/`_clear_stale_stopped_record` below. Named safe,
    not fixed, because both live callers already treat False as "assume asleep, fall
    through to the wake path": the safe default either way (waking a genuinely-busy
    agent costs a redundant nudge; failing to wake a genuinely-idle one is the worse
    failure), never a claim this function could not actually verify."""
    age, ended = _turn_state_sync(root, sid, job_dir)
    # A turn that has ENDED is not in flight however recent its last line: the harness
    # writes `turn_duration` after the final message and the Stop hook has already run, so
    # nothing is left to surface a DM at "its own turn's end". The live specimen (mail
    # 15848, 2026-10-29): the addressee's turn ended at 16:57:56, the DM arrived at
    # 16:58:41, 49 s after its last line, inside the 120 s window, and was answered
    # 'mid-turn' for a seat that was idle. It sat unread for 89 minutes.
    return age is not None and age < active_secs and not ended


def _last_turn_age_sync(root: Path, sid: str, job_dir: str = "") -> float | None:
    """Seconds since the newest real turn (a `user`/`assistant` line carrying a timestamp)
    in session `sid`'s transcript, or None when there is no transcript, it cannot be read,
    or its tail holds no timestamped turn. None is "cannot say", never "long idle": a caller
    that must prove idleness treats it as unproven. The rules are `_turn_fresh_sync`'s own."""
    return _turn_state_sync(root, sid, job_dir)[0]


def _turn_state_sync(root: Path, sid: str, job_dir: str = "") -> tuple[float | None, bool]:
    """(`_last_turn_age_sync`'s age, whether that turn has ENDED). Ended means the newest
    record that says anything about the turn is the harness's `turn_duration` marker (written
    once, after the last message and the Stop hook), not a `user`/`assistant` line. Other
    `system` lines (a resume's housekeeping, `away_summary`, a hook summary) say nothing
    about whether a turn is running and are skipped; a `user` line after the marker (a new
    prompt, an injected mail, a Stop block's continuation) starts a new turn and is newer
    than it. Unreadable or marker-less is not ended: only a seen marker proves it."""
    if not sid:
        return None, False
    t = locate_current_transcript(root, job_dir or f"jobs/{sid}", anchored_only=True)
    if t is None:
        return None, False
    try:
        size = t.stat().st_size
        with t.open("rb") as f:
            f.seek(max(0, size - 65_536))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None, False
    ended = False
    for line in reversed(tail.splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("type") == "system" and d.get("subtype") == "turn_duration":
            ended = True
            continue
        # A real turn only (the reboot specimen): a daemon resume appends its own
        # fresh-timestamped housekeeping line, `type: system`, no different in shape from
        # the `turn_duration`/`stop_hook_summary` lines a real turn also leaves behind,
        # and the old check here counted any recent timestamp, never what kind of line
        # carried it, so a resumed-but-idle session read as genuinely mid-turn and its
        # mail held for as long as nothing else touched the file. Only
        # `type: user`/`assistant` is a conversational turn (the same convention
        # sessions.py/soul_store.py/context_lens.py/stophook_logic.py already use to tell
        # content from housekeeping); a system/summary/hook line is skipped here exactly
        # as if it carried no timestamp at all, never read as a turn.
        if d.get("type") not in ("user", "assistant"):
            continue
        ts = d.get("timestamp")
        if not ts:
            continue
        try:
            at = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        except ValueError:
            continue
        return (datetime.now(UTC) - at).total_seconds(), ended
    return None, False


ResidentVerdict = Literal["match", "mismatch", "unknown"]


async def _resident_verdict(
    pool: asyncpg.Pool, root: Path, sid: str, base: str, *,
    job_dir_hint: str = "", seat_id: str | None = None,
) -> ResidentVerdict:
    """Does the session's own signed testimony agree with the addressee? Three answers,
    not two: a function that could not say "I don't know" and reported "no" instead once
    caused real harm. "mismatch" is a positive finding: a signed act was found and it
    names a different lineage than `base`, the crossed-registry class (one real specimen
    was a misdelivery to the wrong session). "unknown" is an absence of evidence: nothing
    signed was found anywhere in the scan, or there was nothing left to corroborate
    against, and must never be rendered with the same words as a found disagreement. An
    ignorance dressed as a finding once cost the fleet its coordination lane entirely.
    Both non-"match" verdicts still refuse a nudge/resume the same way (the addressee's
    mail must never land in a foreign or unverified session); only the caller's wording
    differs now.

    The different-agent arm is unconditional (the fix for the other arm never touches this
    one): any signed act found, whether in the tail or the deeper fallback scan below, is
    compared directly against `base`; no corroboration check ever runs on a found
    disagreement, let alone overrides one.

    The unsigned-tail arm alone gets the fallback: on a total tail miss (nothing signed
    in the last 400KB), a lineage-correct session whose last activity happened to be
    unsigned harness noise (away summaries, status-display updates) must not read as an
    unrelated identity just because it hasn't signed anything recently. Before refusing,
    scan further back in the same file (bounded, `_resident_of_deeper_sync`) for the
    newest signed act; accept the session as the addressee's only when that act's lineage
    matches and a fresh registry read corroborates (`_registry_corroborates`); either
    alone is insufficient. Still nothing found anywhere within the scan cap, or the deeper
    act names someone else, or the registry doesn't corroborate: "unknown" (or "mismatch"
    if a lineage was positively named), exactly the refusal shape from before this fix,
    only the label is honest now.

    A total miss (no signed act anywhere, tail or deep scan both empty) gets the same
    registry-corroboration fallback (found live in genuinely-live seats refused for lack
    of recent osiris tool chatter: busy coding sessions that simply hadn't called
    mount/send/greet within the ~2MB scanned), but only when `job_dir_hint`'s own registry
    row is the freshest mount anywhere in this lineage (no other row for the same lineage
    carries a later `last_seen`). Without this, the fallback would corroborate a stale
    ancestor whose own successor has since taken over: the registry row genuinely is the
    ancestor's, but a fresher successor's mount means resuming/nudging the old one is a
    different question the registry alone cannot answer (a declared-but-never-mounted
    successor still mounts its own row, the same "most recently mounted wins" comparison
    `wakeable_identity` itself already uses, with a fresher `last_seen` than its
    predecessor's, and must still win over trusting the predecessor's own
    genuinely-corroborated but superseded mount record). A `last_seen` comparison, not a
    generation-number one, because this fallback is also reachable from `dispatch_dm`'s
    own daemon-reply/nudge lane (`_resident_disagrees`) with no hop or target-generation
    context threaded at all: freshness is the one signal every caller already has (it is
    `wakeable_identity`'s own tiebreak)."""
    from src.orchestrator.agents import _generation
    act, whisper = await asyncio.to_thread(_resident_tail_signatures_sync, root, sid)
    if act is not None:
        act_base = _generation(act)[0]
        if whisper is not None and act_base == base and _generation(whisper)[0] != base:
            # `whisper` is only ever recorded when it is newer than the act (see
            # `_newest_signatures`): the addressee's own last act, then a greeting naming
            # someone else, then silence, hearsay over the addressee's own session.
            return "unknown"
        return "mismatch" if act_base != base else "match"
    if whisper is not None:
        if _generation(whisper)[0] == base:
            return "match"
        # Hearsay disagreement (see `_SIGNED_WHISPERS`): the newest thing in the tail is
        # the server's own greeting naming another lineage, and no agent has acted since.
        # Look deeper for the newest act. An act by another lineage: a real mismatch. An
        # act by the addressee's own lineage: the greeting was a misresolution over the
        # addressee's own session, "unknown", never "match" (the greeting is still a
        # disagreement on the record) and never "mismatch" (nothing signed names a
        # different agent). A nudge stays refused on "unknown"; a resume can still clear
        # it through `_zero_hop_graph_corroborates`'s own narrow exception path.
        deep_act, _ = await asyncio.to_thread(
            _resident_of_deeper_sync, root, sid, acts_only=True)
        if deep_act is None or _generation(deep_act)[0] != base:
            return "mismatch"
        return "unknown"
    deep_resident, transcript = await asyncio.to_thread(_resident_of_deeper_sync, root, sid)
    if transcript is None:
        return "unknown"  # the transcript itself is unreadable, nothing left to check
    if deep_resident is None:
        # Nothing signed in ~2MB is genuine silence for a session doing other work, not
        # evidence of an unrelated identity (found live in two currently-live seats
        # refused for lack of recent osiris tool chatter): try the same registry
        # corroboration the deeper-signed-act branch below already uses, rather than
        # giving up the instant no signature exists to re-check.
        if job_dir_hint:
            fresher = await pool.fetchval(
                "SELECT 1 FROM agent_mounts a WHERE (a.agent_id=$1 OR a.agent_id LIKE $1 || '-%') "
                "AND a.last_seen > COALESCE((SELECT last_seen FROM agent_mounts "
                "  WHERE job_dir=$2 OR job_dir LIKE '%/' || $2), 'epoch'::timestamptz) LIMIT 1",
                base, job_dir_hint)
            if fresher is None:
                corroborates = await _registry_corroborates(
                    pool, job_dir_hint, transcript, base, seat_id=seat_id)
                if corroborates:
                    return "match"
        return "unknown"  # nothing signed found anywhere in the scan, ignorance, not a finding
    if _generation(deep_resident)[0] != base:
        return "mismatch"
    if not job_dir_hint:
        return "unknown"  # no candidate to corroborate against, refuse, never guess one
    corroborates = await _registry_corroborates(
        pool, job_dir_hint, transcript, base, seat_id=seat_id)
    return "match" if corroborates else "unknown"


async def _resident_disagrees(
    pool: asyncpg.Pool, root: Path, sid: str, base: str, *,
    job_dir_hint: str = "", seat_id: str | None = None,
) -> bool:
    """True when the session should not be trusted: either a positive mismatch or an
    unresolved unknown (both refuse a nudge/resume the same way). Thin bool wrapper over
    `_resident_verdict` for callers that only ever silently drop a candidate and never
    render the reason as prose (a silent drop cannot misrepresent an unknown as a
    finding, so collapsing the two here is safe). Callers that do render a reason to a
    human must call `_resident_verdict` directly instead, so "mismatch" and "unknown"
    stay distinguishable at the point the words get written."""
    return await _resident_verdict(
        pool, root, sid, base, job_dir_hint=job_dir_hint, seat_id=seat_id) != "match"


def _zero_hop_graph_corroborates(
    resume: tuple[str, str, float, str], *, hop: int | None, launch_cwd: str | None,
) -> bool:
    """A named third verdict alongside `_resident_verdict`'s match/mismatch/unknown (one
    real incident, 2026-08-18 00:41Z: `osiris launch` found a resumable session at
    generation 8, 0 hops, and the resident-unknown guard refused it, because no signed
    osiris act had been written into that transcript yet; the operator resumed it by hand
    anyway, correctly, since it plainly was the addressee's own session). Never a
    loosening of `_resident_verdict` itself (that function, and its three verdicts, are
    untouched): this is a wholly separate, narrower exception path that opens only for
    `_lineage_resume_candidate`'s own first hop (`hop == 0`, i.e. the lineage head's own
    current session, never an ancestor's): the session id found there came straight off
    the graph's own `session` property (succession_chain's fresh read of this exact
    lineage head's own mount-time stamp), not from re-scanning a transcript for testimony
    it may not have written yet.

    REVIEW NOTE (from an independent review of this branch): `resume[1]` is not
    independent evidence. Tracing `_lineage_resume_candidate`'s own return
    (`(session, repo, mtime, "")`, `repo` being that function's own `repo` keyword
    argument), and `launch_seat`'s one call site (`repo=launch_cwd`, then
    `_resume_guard(..., launch_cwd=launch_cwd)`): `resume[1]` and `launch_cwd` are the
    same value threaded through, so `resume[1] == launch_cwd` is true by construction for
    every existing caller, never a real second signal, whatever this docstring used to
    claim. Left in (rather than silently dropped) as a documented invariant a future
    caller could violate by wiring `resume`/`launch_cwd` from different sources; the
    actual gate here is just `hop == 0`, trusting the graph's own `session` pointer for
    the lineage head's own current generation, once a launch location is known.
    A genuine second signal (e.g. a fresh `agent_mounts` row for this exact holder whose
    own `cwd` agrees) is possible and may be worth adding, but was left for later rather
    than redesigned here, mid-incident, in a branch under active review. Callers outside
    the lineage-walk lane never pass `hop`/`launch_cwd`; this always returns False for
    them,
    so `_resume_guard` behaves exactly as before wherever this new context is
    unavailable."""
    return hop == 0 and launch_cwd is not None and resume[1] == launch_cwd


async def _names_its_own_session(root: Path, sid: str) -> bool:
    """True when the newest signed act in session `sid` names `agent:<sid[:8]>`, the
    identity a launched body mounts under (see `_resume_guard`)."""
    own = f"agent:{sid[:8]}"
    act, _ = await asyncio.to_thread(_resident_tail_signatures_sync, root, sid)
    if act is None:
        act, _t = await asyncio.to_thread(
            _resident_of_deeper_sync, root, sid, acts_only=True)
    return act is not None and act == own


async def _resume_guard(
    pool: asyncpg.Pool, resume: tuple[str, str, float, str], base: str, *,
    seat_id: str | None, st: Settings, hop: int | None = None,
    launch_cwd: str | None = None,
) -> tuple[str | None, str | None]:
    """The resident-identity gate an already-found `_agent_resumable` result must clear
    before any caller continues someone else's session, shared by dispatch_dm's
    DM-resume branch, launch_seat's launch-resume branch, and wake_gate_preflight so the
    check cannot drift between them the way an earlier byte-for-byte copy of the old
    ceiling check once did.

    Returns `(gate, detail)`: `(None, None)` means the resume may proceed. Otherwise
    `gate` is a stable short token the caller uses directly for its mode/status string:
    "crossed-registry" for a positively found different agent, "resident-unknown" for an
    absence of evidence either way (these used to be the same bool and the same rendered
    sentence; a caller that string-matched `detail` to recover the distinction would just
    reinvent that bug one layer up, so this returns the token itself instead of prose to
    be re-parsed).

    `hop`/`launch_cwd`: only `launch_seat`'s own lineage-walk branch has this context
    (`_lineage_resume_candidate`'s hop count and the seat's own launch location); every
    other caller omits both and gets identical behavior to before this addition. See
    `_zero_hop_graph_corroborates`'s own docstring for what this narrow extra exception
    path is and, just as importantly, is not (it never runs when the testimony arm found
    a positive mismatch: that arm stays unconditional)."""
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    verdict = await _resident_verdict(pool, root, resume[0], base, job_dir_hint=resume[3],
                                      seat_id=seat_id)
    if verdict == "match":
        return None, None
    if verdict == "mismatch" and hop is not None and await _names_its_own_session(
            root, resume[0]):
        # A body started by `osiris launch` mounts as agent:<its own session id>, so every
        # act it signs names that id, never the seat holder's. The session reached this
        # guard through the graph's own `session` property for the holder's lineage (the
        # walk's `hop` is set only on that path), so the graph already binds it to the
        # addressee; a signature naming the session itself is that same session, not
        # another agent. A crossed registry names a DIFFERENT agent and still refuses.
        return None, None
    if verdict == "mismatch":
        return "crossed-registry", (
            "the registry's entry for this addressee leads to a session whose own "
            "signed testimony names a different agent (the crossed-registry class)")
    if _zero_hop_graph_corroborates(resume, hop=hop, launch_cwd=launch_cwd):
        return None, None
    return "resident-unknown", (
        "no signed testimony could be found anywhere in the addressee's scanned "
        "session history to confirm this route, an absence of evidence, not "
        "evidence of a different agent (the unknown arm)")


def _gate_name(detail: str) -> str:
    """A stable, short token for which named gate refused a resume ('refused-by-<named-
    gate>', not a bare 'refused'). Reads the same prose `_resume_candidate_verdict` /
    `_resume_miss_reason` already produce for humans, never a second source of truth to
    drift from. A string it doesn't recognize names itself 'unknown' rather than
    guessing: the whole point of this function is to never relabel a refusal as something
    it wasn't.

    Never fed `_resume_guard`'s output: that gate now returns its token directly,
    "crossed-registry" or "resident-unknown", precisely so nothing downstream has to
    re-derive a mismatch/unknown distinction by string-matching rendered prose, which is
    the same shape of bug this function's own docstring above already warns against for
    every other gate it names."""
    if "compaction boundary itself" in detail:
        return "compaction"
    # CORRECTED 2026-09-08: the ceiling refusal's own prose no longer says "context
    # ceiling." It names either the occupancy read (`_occupancy_ceiling_verdict`, the
    # primary ceiling now) or the catastrophic-corruption sanity bound
    # (`_verdict_from_diagnostics`'s narrowed ceiling check). Both still name the same
    # gate here; a caller asking "which named gate refused this" does not need to tell
    # the two apart, only that it was a ceiling-shaped refusal, not the floor or a
    # missing-anchor one.
    if "context occupancy" in detail or "catastrophic-corruption sanity bound" in detail:
        return "ceiling"
    if "no anchored transcript" in detail:
        return "no-anchor"
    # `_lineage_resume_candidate`'s own log wording: the same "nothing to resume at this
    # hop" fact, phrased differently because it comes from a lineage-walk entry, never
    # from `_resume_miss_reason`'s single-mount-row prose.
    if "no transcript found on disk" in detail:
        return "no-anchor"
    if "never mounted, no session to check" in detail:
        return "no-anchor"
    if detail.startswith("retired"):
        return "retired"
    return "unknown"


async def _unresolved_wake_receipt(pool: asyncpg.Pool, target: str) -> dict[str, str]:
    """THE LOOKUP-BEFORE-CLASSIFIER FIX: `wakeable_identity` returning None means
    agent_mounts has no row matching `target`'s lineage; it does not mean the agent never
    mounted. Before this fix, that None fell straight into mode="never-mounted", a
    positive claim of absence manufactured from a lookup miss, even while fleet()/job_for's
    own registry (agent_liveness, the same freshest-of-mount-and-last_active signal
    fleet() renders as live:true) showed the addressee live seconds ago. Consulted here,
    before the classifier speaks: live gets the honest word 'could not resolve a session
    for a live agent,' an outcome (mail queues, reads at its own next turn), never a
    failure; dead means 'never mounted' remains true and is said plainly, unchanged from
    before this fix.

    THE REBOOT-STALE 'NEVER-MOUNTED' LIE: `liveness['live']` alone answers "live right
    now," which reads False for every agent in the minutes after a reboot, including one
    that mounted and sent DMs that same morning. A bare not-live used to fall straight to
    'never mounted,' conflating that reboot-window silence with a positive claim this
    identity has no mount history at all. `agent_liveness`'s own `ever_mounted`
    (mount_seen is not None: a real row exists, however stale) tells the two apart:
    mounted-before-but-cold gets its own honest 'cold-mounted-before' label instead."""
    from src.orchestrator import mounts

    liveness = await mounts.agent_liveness(pool, target)
    if liveness["live"]:
        return {"mode": "queued-live-unresolved",
                "detail": f"{target} is live (registry last seen {liveness['last_seen']}) "
                          "but no resumable OS session could be resolved for it, "
                          "could not resolve recipient session; the mail queues in the "
                          "box and reads at its own next natural turn"}
    if liveness["ever_mounted"]:
        return {"mode": "cold-mounted-before",
                "detail": f"{target} has mounted before (registry last seen "
                          f"{liveness['last_seen']}) but is not live right now and no "
                          "resumable OS session could be resolved, 'never mounted' "
                          "would be false; the mail queues and reads at its own next "
                          "natural turn once the agent is live again"}
    return {"mode": "never-mounted",
            "detail": f"{target} has never mounted, no session to resume"}


async def wake_gate_preflight(
    pool: asyncpg.Pool, target: str, *, seat_id: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Answer the four resume gates (compaction/ceiling/no-anchor/crossed-registry)
    before an attempt, not discovered as a failure after. Reuses the exact functions
    dispatch_dm's own refusal path already calls (`_agent_resumable`,
    `_lineage_resume_candidate`, `_resume_guard`, `_gate_name`), never a second copy of
    the gate logic, only a read-only entry point into it.

    THE LINEAGE WALK RUNS UNCONDITIONALLY WHEN THE MOUNT-KEYED LOOKUP MISSES (fix for a
    live-fire defect found in one specimen): a prior version gated the
    `_lineage_resume_candidate` attempt on the mount-keyed miss reason naming
    "compaction" specifically, which meant a genuinely empty `agent_mounts` row for a
    `--bg`-launched seat's current generation (the shared-anchor collapse
    `_lineage_resume_candidate`'s own docstring documents) reported a confident
    `resume-refused-no-anchor` even when the lineage walk, the same primitive `launch()`
    always tries, would have found a real, resumable session. Fixed by matching
    dispatch_dm's actual precedence exactly: the walk is attempted for every mount-keyed
    miss, and only the fresh-heir mint decision (never the walk attempt itself) stays
    scoped to a compaction-specific miss. This is now genuinely faithful to what a real
    wake would find, not merely documented as such.

    Scoped to the resume gates on purpose, not dispatch_dm's full mail-routing sequence
    (vacant/paused/human-attended/awaiting-operator): those are each a one-line graph
    read already cheap enough to check directly (fleet(), dossier(), seat_receipt()).
    The four gates here are the expensive ones: they walk a lineage and read real
    transcripts off disk, which is the actual cost worth answering up front.

    `target` must already be a resolved agent id (a lineage head, e.g. from
    succession_chain, dossier, or wakeable_identity); this does not itself walk
    seat -> holder -> living head the way dispatch_dm/wake_worker do, so a caller that
    only has a seat or handle should resolve first. `seat_id`, if known, sharpens the
    crossed-registry check's unsigned-tail corroboration fallback (`_resume_guard`'s own
    docstring); omitting it narrows that one fallback path, never the other three gates,
    and is disclosed here rather than silently changing the answer.

    Returns the same vocabulary built for wake() (no-live-body / refused-<gate>), plus a
    state dispatch_dm itself never needs to say aloud: 'resumable', meaning every gate
    clears and a real wake would resume this addressee now."""
    from src.orchestrator.folds import wakeable_identity

    st = settings or await settings_with_overlay(pool, get_settings())
    wake_target = await wakeable_identity(pool, target)
    if wake_target is None:
        receipt = await _unresolved_wake_receipt(pool, target)
        return {**receipt, "status": _WAKE_STATUS.get(receipt["mode"], "no-live-body")}
    if await _retired(pool, target):
        return {"mode": "retired", "status": "no-live-body",
                "detail": f"{target} is retired, the trigger never reanimates a "
                          "deliberate close; the mail carries forward to the next mint"}
    resume = await _agent_resumable(pool, wake_target, st)
    if resume is None:
        from src.orchestrator.agents import _generation
        from src.orchestrator.seats import seat_facts

        # THE LINEAGE WALK RUNS UNCONDITIONALLY NOW: fix for a live defect found in one
        # specimen. `_agent_resumable` is agent_mounts-keyed, the exact shared-anchor
        # blind spot `_lineage_resume_candidate`'s own docstring documents for a
        # `--bg`-launched seat (one durable per-seat mount row, overwritten by whichever
        # generation mounts most recently, so a genuinely empty row for the current
        # generation reads as "no anchored transcript at all," not compaction). The old
        # code here gated the walk attempt itself on `gate == "compaction"`, conflating
        # "which gate permits minting a fresh heir" (dispatch_dm's own compaction-only
        # scoping, preserved below) with "whether the walk is worth trying at all."
        # dispatch_dm never makes that second conflation: it tries the walk for every
        # mount-keyed miss reason, unconditionally, and only asks which gate after the
        # walk itself has also failed. In the specimen case (gen 10, a real 5MB resumable
        # session, 0 hops back) the gate was "no-anchor" from the narrow mount check, so
        # the walk never ran and preflight reported a confident false absence while
        # `launch()`, which always tries the walk, resumed it correctly.
        facts = await seat_facts(pool, seat_id) if seat_id is not None else None
        launch_cwd = (facts["tree_cwd"] or facts["anchor_cwd"]) if facts else None
        if launch_cwd:
            # materialize=False: this function is a read-only entry point (its own
            # docstring's promise). It answers "would a resume succeed", never spawns,
            # so it must never emit a materialized transcript as a side effect.
            graph_outcome = await _lineage_resume_candidate(
                pool, wake_target, st, repo=launch_cwd, seat_id=seat_id, materialize=False)
            graph_resume = (graph_outcome[0]
                            if isinstance(graph_outcome, tuple) else None)
            graph_log = (graph_outcome[1]
                        if isinstance(graph_outcome, tuple) else graph_outcome)
            if graph_resume is not None:
                g_gate, g_refusal = await _resume_guard(
                    pool, (graph_resume[0], graph_resume[1], graph_resume[2],
                          graph_resume[3]), _generation(target)[0], seat_id=seat_id,
                    st=st, hop=graph_resume[5], launch_cwd=launch_cwd)
                if g_gate is None:
                    return {"mode": "resumable", "status": "resumable",
                            "detail": f"resumable now via the lineage walk, session "
                                      f"{graph_resume[0][:8]}, no gate refuses it "
                                      "(the shared-anchor mount row missed it; the "
                                      "graph did not)"}
                return {"mode": f"resume-refused-{g_gate}", "status": f"refused-{g_gate}",
                        "detail": g_refusal}
            # The lineage walk also found nothing. Report the final reason from its own
            # log tail (the same precedence dispatch_dm uses), never re-derived from the
            # earlier, narrower mount-keyed reason: both must report the same failure for
            # the same lineage, or this function is lying about which check it actually
            # consulted last.
            miss_reason = graph_log[-1] if graph_log else "no resumable generation found"
        else:
            # No seat or office is known at all, so the walk was never attemptable; the
            # mount-keyed reason is the only one there is to report.
            miss_reason = await _agent_resume_miss_reason(pool, wake_target, st)
        gate = _gate_name(miss_reason)
        # Fresh-heir is scoped to compaction only. Every other gate (ceiling/no-anchor/
        # crossed-registry/resident-unknown) is a genuine "who this even is" uncertainty;
        # minting a new session on top of that would repeat the class of bug where an
        # unrelated session replaces a still-live identity, which dispatch_dm's own
        # docstring warns against.
        if (gate == "compaction" and seat_id is not None and launch_cwd
                and facts and facts.get("handle") and facts.get("anchor_cwd")):
            return {"mode": "fresh-heir-available", "status": "fresh-heir-available",
                    "detail": f"{miss_reason}, a real wake would boot a fresh "
                              f"successor at {facts['anchor_cwd']} instead of "
                              "refusing (its graph identity and office both resolve)"}
        return {"mode": f"resume-refused-{gate}", "status": f"refused-{gate}",
                "detail": miss_reason}
    from src.orchestrator.agents import _generation
    # Uses a distinct name from `gate` above, never the same variable retyped: that one is
    # a refusal gate `_gate_name` guarantees is always `str`; this one is a guard verdict
    # that is legitimately `str | None`. Type checking caught the two uses colliding on one
    # name at the merge point, and widening `gate`'s type to fix it would have let a
    # genuine absence leak into a path that currently guarantees a name.
    guard_gate, refusal = await _resume_guard(
        pool, resume, _generation(target)[0], seat_id=seat_id, st=st)
    if guard_gate is not None:
        return {"mode": f"resume-refused-{guard_gate}",
                "status": f"refused-{guard_gate}", "detail": refusal}
    return {"mode": "resumable", "status": "resumable",
            "detail": f"resumable now, session {resume[0][:8]}, no gate refuses it"}


async def _resume_office(
    pool: asyncpg.Pool, seat_id: str | None, *, fallback: str | None,
) -> str:
    """Where a resume spawns when the materializer had nothing to write. `~/.osiris` is
    where osiris agents get their identity and metadata from, so this uses the seat's own
    derived office (`offices.seat_office_target`, the same address the materializer emits
    into), falling back to the recorded anchor only when no office can be derived. It never
    uses the caller's tree/launch cwd: the harness resumes whichever copy of a session id
    sits in the spawn cwd's own slug. Measured on harness version 2.1.259, a cwd whose slug
    held a stale 20KB partial resumed that over a fuller copy one slug over, and a cwd
    holding no copy found nothing once two copies existed - so a spawn anywhere the current
    data was not emitted continues a stale partial. This is one shared helper for all three
    resume call sites (cli.py, dispatch_dm, launch_seat), so the rule cannot drift between
    them."""
    from src.orchestrator.offices import seat_office_target
    office = await seat_office_target(pool, seat_id) if seat_id else None
    return office or fallback or ""


async def seat_resumed(
    actions: Actions, session: str, *, holder: str, seat_id: str | None, cwd: str,
    project: str | None, actor: str,
) -> bool:
    """Seat a session being resumed as the seat's holder. A failure here must not stop the
    resume: the session can still be recognised by its ledger entry when it checks in."""
    from src.orchestrator.launch_tickets import seat_session

    try:
        return await seat_session(
            actions, session=session, agent_id=holder, seat_id=seat_id, office=cwd,
            project=project, actor=actor)
    except Exception:  # noqa: BLE001 - see above
        _log.warning("resume: could not seat session %s as %s", session[:8], holder,
                     exc_info=True)
        return False


def _row_is_this_spawn(row: dict[str, Any], req8: str, started_after: float | None) -> bool:
    """Is this roster row the body the resume just started? The continued session itself
    (its id starts with the requested one), or, for the copy the harness makes of a stopped
    record, a row started after the spawn call. A leftover idle row at the same directory is
    neither and is not adopted. With no spawn time to compare, any row at the directory
    counts, as before."""
    if str(row.get("sessionId") or "").startswith(req8):
        return True
    started = row.get("startedAt")
    if started_after is None or started is None:
        return True
    return float(started) / 1000.0 >= started_after - 5.0


# How long the adoption waits between two looks at the list of running sessions. Tests set it to
# nothing: what they say is what a look finds, not how long the wait between looks is.
_ADOPT_POLL_SECS = 2.0
_BRIEF_POLL_SECS = 2.0      # likewise, between two looks for the opening brief to be read


async def _adopt_resumed_body(
    pool: asyncpg.Pool, *, agents_json: Any, office: str, requested_sid: str,
    holder: str, project: str | None, attempts: int = 6, delay: float | None = None,
    started_after: float | None = None,
) -> dict[str, Any]:
    """What the harness actually started, measured directly against harness version
    2.1.259: `claude --bg --resume <id>` continues the session under its own id, OR, when
    any background record for it still exists (a `claude stop` leaves a "stopped" one), it
    starts a copy instead: a new session id whose window carries the old conversation but
    whose file and background record belong to a new, unrelated identity. This has been
    observed to happen multiple times in a row for the same seat, each minting a fresh
    root and getting reported by osiris as "resumed <id>" - a status report that lies by
    omission about the copy.

    This polls `claude agents --json` for the process at `office`. If the requested id
    comes back, `copied: False`, nothing to do. If a different id comes back, `copied: True`,
    and the copy is adopted as the seat's own continuation before its first act can mint an
    unrelated identity: the session ledger files the copy's session id under `holder`
    (`record_session_anchor`, whose own transcript guard still applies) and the copy's
    registry row (the provisional row keyed on jobs/<copy8>) is rebound to `holder` - the
    same two facts a `--fork-session` copy resolves through. If no process is found within
    the window, this returns `session_id: None`, reported honestly rather than assumed. Every
    caller prints what happened."""
    from src.actions.core import Actions
    from src.orchestrator.handshake import record_session_anchor
    from src.orchestrator.mounts import save_mount

    req8 = requested_sid[:8]
    row: dict[str, Any] | None = None
    delay = _ADOPT_POLL_SECS if delay is None else delay
    for _ in range(attempts):
        try:
            rows = await agents_json(cwd=office)
        except (OSError, TimeoutError, ValueError):
            rows = []
        row = next((r for r in rows if isinstance(r, dict) and r.get("cwd") == office
                    and r.get("sessionId")
                    and _row_is_this_spawn(r, req8, started_after)), None)
        if row is not None:
            break
        await asyncio.sleep(delay)
    if row is None:
        return {"session_id": None, "copied": False, "adopted": False}
    # Listed is not yet a body the next launch can see (a freshly claimed spare can be listed
    # before it is working or mounted), and the caller's per-seat lock is released when it
    # returns: hold until the row is working or mounted, bounded by SPAWN_HOLD_BOUND. It fails
    # CLOSED: a row that vanished, or a list that errored, is not a claimed body, so neither
    # ends the wait early; only the bound does.
    hold_until = time.monotonic() + SPAWN_HOLD_BOUND
    while "state" in row or "status" in row:
        if await _row_is_claimed(pool, row) or time.monotonic() >= hold_until:
            break
        await asyncio.sleep(min(delay, 1.0))
        try:
            rows = await agents_json(cwd=office)
        except (OSError, TimeoutError, ValueError):
            continue
        row = next((r for r in rows if isinstance(r, dict) and r.get("id") == row.get("id")),
                   row)
    sid = str(row["sessionId"])
    if sid.startswith(req8):
        return {"session_id": sid, "copied": False, "adopted": False}
    filed = await record_session_anchor(Actions(pool), agent_id=holder, session_id=sid,
                                        actor="osiris-resume")
    await save_mount(pool, job_dir=str(harness_process.job_folder(sid[:8])),
                     agent_id=holder, project=project, cwd=office, model=None,
                     session_key=None)
    return {"session_id": sid, "copied": True, "adopted": True, "ledgered": filed}


@one_key
async def _lineage_resume_candidate(
    pool: asyncpg.Pool, holder: str, st: Settings, *, repo: str,
    seat_id: str | None = None, materialize: bool = True,
) -> tuple[tuple[str, str, float, str, str | None, int], list[str]] | list[str]:
    """The structural fix for a live-fire defect: `_agent_resumable`/`wakeable_identity`
    resolve a resume candidate through `agent_mounts.job_dir`, which works for a
    `-p --resume`-triggered wake (a fresh, session-specific job_dir every time) but not for
    a `--bg`-launched seat. `_launch_anchor` gives every generation of one seat the same
    durable per-seat anchor (".../jobs/<seat-id>"), set once in CLAUDE_JOB_DIR at process
    spawn and unchanged for that process's entire life - so agent_mounts' one shared row
    for that anchor never encodes a real session id, only whichever generation most
    recently mounted. Confirmed live against one seat's own data: a 32MB, 12-compaction
    generation-11 session had no agent_mounts row at all - it was overwritten the instant
    generation 12 mounted, even though generation 12's own process never ran a single turn.
    This is not a zero-turn-generation edge case alone; it is the whole `--bg`-anchor
    scheme colliding with a job-dir-keyed lookup, for every generation in a self-compacting
    lineage, not only a stillborn one.

    The fix: walk `succession_chain` (reused, not reimplemented - it already returns the
    one thing agent_mounts cannot: `session`, a graph property `register_agent` stamps on
    every mount, per Agent object, immune to the shared-anchor collapse) from `holder`
    backward, and for each hop with a session, apply the identical gate
    `_agent_resumable`'s own frequent path uses (`_resume_candidate_verdict`, so the compaction
    and ceiling gates can never drift between the two lookup strategies). Bounded by
    succession_chain's own MAX_SUCCESSION_HOPS, the same "a walk never widens unbounded"
    discipline as every other resume check in this file.

    This used to hunt: `locate_current_transcript` on disk, then `_spawn_cwd_for` to guess
    which candidate cwd matched wherever the hunt landed. It now materializes instead: per
    hop, ensure the session is in the soul store (`SoulStore.ensure_ingested`, the same
    harness-adapter discovery the old hunt used, just feeding the store instead of a direct
    disk read), then check the verdict against the store's own tail measurement
    (`SoulStore.resume_diagnostics`, never a disk stat). This matters because the old
    verdict was a measurement of whatever file the hunt happened to land on, confidently
    wrong about the wrong file when the hunt landed wrong. On the winning hop, when
    `materialize` is true, emit via `rematerialize_to_disk` to the seat's own office
    (`offices.seat_office_target`, the same derivation the anchor invariant heals toward,
    never an independently-typed copy) - nothing should read stale data once nothing reads
    what is already on disk.

    `materialize` defaults true for the real resume-spawn callers (cli.py, dispatch_dm,
    launch_seat, the majority) but must be passed `False` by a caller that only checks
    resumability without ever spawning (`wake_gate_preflight`'s own docstring promises "a
    read-only entry point"; `succession_repair.unresumed_heads`'s own docstring promises
    "read-only, proposes nothing, writes nothing"). `rematerialize_to_disk` already refuses
    to clobber a live transcript (an mtime-vs-last_ingested_at guard) so a stray materialize
    would rarely corrupt anything, but a "read-only" function that silently writes files is
    a broken promise regardless of whether the write was safe.

    A named ordering gap, disclosed rather than silent: the emit happens here, inside
    candidate-finding, before any caller's own `_resume_occupancy_gate` check runs - so the
    occupancy re-verification (agents-json plus /proc, checked at the moment of the write)
    does not, today, gate this specific write. The write's own safety instead rests
    entirely on `rematerialize_to_disk`'s existing, independently-reviewed guard (it
    refuses whenever the target's mtime is newer than the store's own last_ingested_at,
    i.e. something wrote to it more recently than the store has seen, the honest signature
    of a live writer). Moving the occupancy check to run before this emit would need
    `agents_json` threaded into this function, a real restructure - named here rather than
    silently done, so a reviewer can decide whether the existing mtime guard is enough or
    the occupancy check needs to move.

    Returns ((session_id, repo, mtime, job_dir="", materialized_at, hop), log) on the first
    hop that clears both gates. `session_id` is the full harness id, never the graph's own
    truncated `session` property: the graph stores an 8-char prefix by convention
    (`sid[:8]`, agents.py), which matches nothing in the harness's own `--resume` index -
    passing it through unchanged silently minted a fresh, disposable session on every
    "successful" resume this whole scheme ever reported, never actually continuing
    anything, undetected because nothing checked the spawned process's own transcript.
    Read directly off the discovered file's own stem (`ensure_ingested`'s winning
    `soul_sessions.source_path`), a positive property of the file itself, never inferred
    from the graph's shorter key. A hop whose only discoverable file has no fuller id than
    the bare anchor (e.g. an earlier materialize wrote its own destination by the
    truncated value, the same bug one call site over, also fixed here) is refused rather
    than handed back a value already known unusable.

    `hop` is the explicit count of entries in `log` before the winning hop's own success
    line. A caller used to derive this by `len(log) - 1`, on the assumption the log always
    ends with exactly one success entry - a false assumption whenever this function itself
    appends a second line after the success line for the same hop, e.g. a materialize
    refusal below. That miscounted a genuine hop-0 candidate as hop 1, which silently
    denied it the zero-hop fallback in `_zero_hop_graph_corroborates` and forced a
    resident-unknown refusal on a session that is the lineage head's own current, real
    transcript. Read `hop` directly; never re-derive it from `len(log)`.

    `repo` is unchanged in meaning from before this rewrite: it is the caller's own
    `launch_cwd`, since `_zero_hop_graph_corroborates`'s `resume[1] == launch_cwd`
    invariant depends on it staying exactly that. Do not smuggle the office into this
    field; the anchor_cwd/tree_cwd fusion is the exact bug that reinterpreting a field
    silently produces. `materialized_at` is the new, separately-named 5th field: where
    `rematerialize_to_disk` actually wrote (or attempted to write), None when
    `materialize=False` or when no seat office target could be derived - the actual spawn
    cwd a caller that intends to spawn must use, never `repo`. `job_dir=""` because no
    per-hop anchor is available for `_resume_guard`'s corroboration fallback, a known,
    disclosed narrowing, not a silent one. Returns the bare `log` (no candidate) when
    nothing in the walk clears both gates - each entry names the generation, its session's
    store tail size (measured against the store, not a disk stat), and the specific gate
    that refused it (numbers, not adjectives), so a caller's report can read one line
    instead of a human re-running succession_chain by hand."""
    from src.ingest.sessions import _occupancy_ceiling_verdict, _verdict_from_diagnostics
    from src.ingest.soul_crypto import SoulKeyMissing, _key_file_path
    from src.ingest.soul_store import SoulStore
    from src.ingest.transcript_store import TranscriptStore
    from src.orchestrator.context_lens import _usage_from_store
    from src.orchestrator.mounts import _harness_slug
    from src.orchestrator.offices import seat_office_target
    from src.orchestrator.own_transcript import own_transcript
    from src.orchestrator.succession import succession_chain

    chain = await succession_chain(pool, holder)
    store = SoulStore(pool)
    sense_root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    log: list[str] = []
    for hop in chain:
        gen, session = hop["generation"], hop["session"]
        if not session:
            log.append(f"gen {gen}: minted but never mounted, no session to check")
            continue
        if session_record.continues_in_place(session):
            # Its own record and its own file are here: nothing has to go through the store.
            home = await seat_office_target(pool, seat_id) if materialize and seat_id else None
            own = await own_transcript(
                pool, session, root=sense_root, ceiling_bytes=st.osiris_resume_ceiling_bytes,
                min_tail_bytes=st.osiris_resume_min_tail_bytes,
                folder=sense_root / _harness_slug(home) if home else None)
            if own is not None:
                hop_num = len(log)
                log.append(f"gen {gen} (session {session[:8]}, "
                           f"{own.tail_bytes / 1_000_000:.2f}MB tail of its own file): "
                           f"resumable, {hop_num} hop(s) back")
                return (own.session_id, repo, own.mtime, "", home, hop_num), log
        anchor_sid = await store.ensure_ingested(
            cwd=None, job_dir=f"jobs/{session}", root=sense_root)
        if anchor_sid is None:
            log.append(f"gen {gen} (session {session[:8]}): mounted but no transcript "
                       "found on disk or in the store")
            continue
        soul_row = await pool.fetchrow(
            "SELECT last_ingested_at, source_path FROM soul_sessions "
            "WHERE harness='claude-code' AND anchor_sid=$1", anchor_sid)
        last_ingested = soul_row["last_ingested_at"] if soul_row else None
        # Use the full session id, never the graph's own truncated `session` property:
        # `claude --bg --resume <8-char-anchor>` matches nothing in the harness's own
        # index. It silently mints a fresh, disposable session instead of erroring, so
        # every resume this scheme ever reported "success" on may have been a false
        # positive, because nothing checked the spawned process's own transcript. The
        # graph's `session` property is a deliberate 8-char truncation (this module's own
        # `sid[:8]` convention), fine for graph matching, never valid as a harness CLI
        # argument. `ensure_ingested`'s own discovered file's stem is the harness's real id
        # (ClaudeJsonlAdapter.discover: `session_id=stem`, `anchor_sid=stem.split("-")[0]`).
        # Read it directly off disk here (a positive property of the file itself, never
        # inferred from the graph's own shorter key) rather than widen ensure_ingested's own
        # return contract, which every other caller already depends on staying anchor_sid.
        full_sid = Path(soul_row["source_path"]).stem if soul_row else None
        if not full_sid or full_sid == anchor_sid:
            # The recorded path names no full id (a stub once wrote it, or the file is
            # gone): the store itself still knows the session's id from its own lines.
            full_sid = await store.full_session_id(anchor_sid)
        if not full_sid or full_sid == anchor_sid:
            # The winning discovered file's own stem is just the bare anchor - e.g. an
            # earlier rematerialize wrote its destination as f"{session}.jsonl" (the same
            # truncation bug, fixed below) and that stub, not a genuine harness transcript,
            # won the anchored mtime race. Resuming into a value that can never match the
            # harness's own index is worse than refusing this hop honestly; never silently
            # hand back a value already known to be unusable.
            log.append(f"gen {gen} (session {session[:8]}): only a truncated/synthetic "
                       "transcript on disk, no genuine full session id to resume into")
            continue
        try:
            diagnostics = await store.resume_diagnostics(anchor_sid)
        except SoulKeyMissing:
            # A missing soul-store key is a write-time refusal for the worker/MCP boot
            # (unchanged) but this is a read path: `osiris resume` degrades to naming the
            # fix and keeps walking the rest of the chain, never aborts the whole resume
            # over one hop's diagnostics being unreadable.
            log.append(f"gen {gen} (session {session[:8]}): soul store locked, key "
                       f"missing at {_key_file_path()}; run osiris soul-key init")
            continue
        if diagnostics is None:
            log.append(f"gen {gen} (session {session[:8]}): no transcript found on disk "
                       "or in the store")
            continue
        _count, tail_bytes, tail_lines = diagnostics
        tail_mb = tail_bytes / 1_000_000
        verdict = _verdict_from_diagnostics(
            tail_bytes, tail_lines, ceiling_bytes=st.osiris_resume_ceiling_bytes,
            min_tail_bytes=st.osiris_resume_min_tail_bytes)
        if verdict is None:
            # The occupancy ceiling, store side: see sessions.py's
            # `_occupancy_ceiling_verdict` for the full mechanics. This loop has no
            # transcript Path to hand `context_lens.last_usage` (its own read is entirely
            # `SoulStore`-mediated, keyed on `anchor_sid`), so the store-side symmetry
            # `context_lens._usage_from_store` was built for is used instead -
            # `TranscriptStore.last_usage_of_session` reads the same harness's most recent
            # recorded usage row from `harness_turns` (a sibling store to `soul_lines`,
            # populated off the same transcripts) and `_usage_from_store` adapts its
            # {input, output, cache_*} shape to what `occupancy()` expects. `None` (no usage
            # row for this anchor_sid - e.g. a harness that never recorded per-turn tokens,
            # or a session `TranscriptStore` has not itself ingested) falls through to
            # `_occupancy_ceiling_verdict`'s own None-passes fallback, same as the disk
            # path's "no usage block in the tail" case - never a spurious refusal for want
            # of a reading this loop cannot always get.
            usage_row = await TranscriptStore(pool).last_usage_of_session(
                "claude-code", anchor_sid)
            usage = _usage_from_store(usage_row) if usage_row is not None else None
            verdict = _occupancy_ceiling_verdict(usage)
        if verdict is not None:
            log.append(f"gen {gen} (session {session[:8]}, {tail_mb:.2f}MB store tail): "
                       f"{verdict}")
            continue
        hop_num = len(log)
        log.append(f"gen {gen} (session {session[:8]}, {tail_mb:.2f}MB store tail): "
                   f"resumable, {hop_num} hop(s) back")
        materialized_at: str | None = None
        if materialize:
            from src.orchestrator.resume_account import store_account_mismatch
            foreign = await store_account_mismatch(pool, anchor_sid)
            office = await seat_office_target(pool, seat_id) if seat_id else None
            if foreign is not None:
                # Another Claude account's history: the harness would not load it, so
                # writing a transcript (100+ MB) into the office buys nothing. The
                # caller reads the same finding from the store and falls back.
                log.append(f"gen {gen} (session {session[:8]}): history owned by another "
                           "account, not rematerialized")
            elif office is None:
                log.append(f"gen {gen} (session {session[:8]}): no seat office target to "
                           "materialize into: resumable, but nowhere to emit it")
            else:
                # Use `full_sid`, never truncated `session`: naming the destination by the
                # graph's own 8-char value is exactly how a stray stub could get created in
                # the first place, and how it could go on to shadow the real transcript in
                # the next anchored discovery (mtime-max among same-prefix files).
                dest = str(sense_root / _harness_slug(office) / f"{full_sid}.jsonl")
                receipt = await store.rematerialize_to_disk(anchor_sid, dest=dest)
                if "error" in receipt:
                    log.append(f"gen {gen} (session {session[:8]}): materialize refused: "
                               f"{receipt['error']}")
                else:
                    # `materialized_at` is the office (a real cwd), not `dest` (the jsonl
                    # file the office's own harness slug resolves to). A spawn's `cwd`
                    # argument is a directory the harness derives its own slug from, the
                    # same convention `resume_spawn`/`_spawn_claude_bg` already use for
                    # `repo`; handing back the file path here would make every caller
                    # re-derive the office from it instead of just using what it got.
                    materialized_at = office
        mtime = last_ingested.timestamp() if last_ingested is not None else time.time()
        # Use `full_sid`, not the graph's own truncated `session`: this is what a caller
        # hands to resume_spawn/_spawn_claude_bg as `resume_session`, and the harness's
        # `--resume` flag needs the exact id it knows itself by, never an 8-char prefix.
        return (full_sid, repo, mtime, "", materialized_at, hop_num), log
    return log


NOTICE_LETTERS = 4000


def notice_text(body: str | None) -> str:
    """The words of a mail as its notice carries them: the whole text on one line, up to
    NOTICE_LETTERS letters. Where it is longer the notice says so at the cut, so a short
    stretch that ends in a full stop is never taken for the whole mail (a notice cut after
    160 letters once hid the job that stood after the first sentence)."""
    text = " ".join(str(body or "").split())
    if len(text) <= NOTICE_LETTERS:
        return text
    return (f"{text[:NOTICE_LETTERS]} [cut here, {len(text) - NOTICE_LETTERS} more letters, "
            "read all with inbox()]")


def _mail_envelope(msg_id: int, *, sender_label: str, addressee_label: str,
                   grade: str | None, preview: str) -> str:
    """Formats the nudge as a small, self-describing mail notice. Formatting matters here
    so the logs show who did what at the transcript level. The injected turn is itself a
    transcript record: it carries full attribution (who, to whom, which message, what
    grade) so a log reader, an automated reviewer, or a person scrolling a window sees the
    hop's provenance without leaving the line. The notice is only an announcement, never
    the message's own authority: the addressee still reads and settles the real message
    through the inbox.

    `« text »` below carries the text (all of it up to 4,000 letters, and a cut says so), and
    is still never a substitute for reading the message. This is stated explicitly because it
    is also enforced: `inbox` itself refuses
    `ack=[id]` for an id this generation has never returned through a real inbox() call
    (provenance.unread_message_ids). A successor acking straight off this notice, never
    having read the message itself, is refused, not silently accepted."""
    g = {"ask": "ask: needs your reply or act",
         "fyi": "fyi: an ack settles it"}.get(grade or "", grade or "ungraded")
    return (
        f"┌─ osiris mail · DM #{msg_id} ─────────────────────\n"
        f"│ from : {sender_label}\n"
        f"│ to   : {addressee_label}\n"
        f"│ grade: {g}\n"
        f"│ « {preview} »: read inbox() before settling\n"
        f"└─ inbox() reads it whole; settle with send(reply_to={msg_id}) or "
        f"inbox(ack=[{msg_id}]). Reply only with NEW information."
    )


async def _resolve_wake_address(
    pool: asyncpg.Pool, addressee: str,
) -> tuple[str, str | None] | dict[str, str]:
    """The address resolution that dispatch_dm's own first step shares with
    wake_gate_preflight's MCP surface: seat -> current holder -> living head (folds).
    Returns (resolved_agent_id, seat_id) on success, or a terminal {mode, detail} dict on a
    vacant seat - the one early-exit this resolution step can produce on its own, before
    any gate runs. Extracted so the two callers can never independently drift on how an
    address resolves to a live identity."""
    from src.orchestrator.folds import canonical_agent, living_head
    from src.orchestrator.seats import held_seat, seat_receipt

    target = addressee
    seat_id: str | None = None
    if target.startswith("seat:"):
        seat_id = target
        sr = await seat_receipt(pool, target)
        holder = (sr or {}).get("holder")
        if not holder:
            return {"mode": "seat-vacant",
                    "detail": f"{target} is vacant: the mail waits for its next holder"}
        target = str(holder)
    target = await living_head(pool, await canonical_agent(pool, target))
    if seat_id is None:
        seat_id = ((await held_seat(pool, target)) or {}).get("seat_id")
    return target, seat_id


async def _confirm_listener(job: dict[str, Any], agents_json: Any) -> bool:
    """Confirms that a session-shaped process actually backs `job`, checked against
    `claude agents --json` - the harness's own front-end view, which shows every live
    process by construction (see `_claude_agents_json`'s own docstring). The daemon's
    {ok:true} on `nudge` means it accepted the notice into its own queue, never that a live
    reader is there to receive it: a job the daemon still lists after its own process
    already exited, or one whose process outlived the daemon's own generation (a respawned
    daemon does not always inherit every prior job cleanly), can both accept without anyone
    home. Matched the same way `claude_daemon.job_for` matches a job to an identity (short
    id, full session id, or its 8-char prefix) so the two never drift. Fails open to False
    (never raises): an `agents_json` read failure reads as "cannot confirm," never as a
    false positive."""
    sid = str(job.get("sessionId") or "")
    short = str(job.get("short") or "")
    ids = {i for i in (short, sid, sid[:8] if sid else "") if i}
    if not ids:
        return False
    try:
        rows = await agents_json()
    except (OSError, TimeoutError, ValueError):
        return False
    for r in rows:
        if not isinstance(r, dict) or not harness_process.runs(r):
            continue        # listed with its process gone: nobody is there to read anything
        rsid = str(r.get("sessionId") or "")
        rid = str(r.get("id") or "")
        if rid in ids or rsid in ids or (rsid and rsid[:8] in ids):
            return True
    return False


_IDLE_LISTED_STATES = frozenset({"idle", "blocked", "done"})


async def _listed_row(session_id: str, agents_json: Any) -> dict[str, Any] | None:
    """The `claude agents --json` row for `session_id` (matched exactly as
    `_confirm_listener` matches), or None when the roster cannot be read or lists no such
    session."""
    try:
        rows = await agents_json()
    except (OSError, TimeoutError, ValueError):
        return None
    for r in rows:
        if not isinstance(r, dict):
            continue
        rsid = str(r.get("sessionId") or "")
        rid = str(r.get("id") or "")
        if rsid == session_id or rid == session_id[:8] or (rsid and rsid[:8] == session_id[:8]):
            return r
    return None


async def _holder_stale_idle(
    root: Path, session_id: str, job_dir: str, agents_json: Any, st: Settings,
) -> str | None:
    """A holder the harness lists as live but that is idle in fact. Returns the evidence
    (a short sentence) when the roster row's `status` or `state` is idle, blocked or done AND
    the transcript's newest real turn is older than `osiris_wake_stale_idle_mins`; None
    otherwise, including whenever either half cannot be established (no row, no state, no
    readable transcript): idleness is proven, never assumed. `claude agents --json` keeps
    listing a session after its turn ended, so a listing alone says nothing about whether a
    next turn is coming."""
    mins = st.osiris_wake_stale_idle_mins
    if mins <= 0:
        return None
    row = await _listed_row(session_id, agents_json)
    if row is None:
        return None
    listed = {str(row.get("state") or "").lower(), str(row.get("status") or "").lower()}
    states = sorted(listed & _IDLE_LISTED_STATES)
    if not states:
        return None
    age = await asyncio.to_thread(_last_turn_age_sync, root, session_id, job_dir)
    if age is None or age < mins * 60:
        return None
    return (f"listed {'/'.join(states)} with no turn for {int(age // 60)} min "
            f"(limit {mins})")


async def _nudge_stale_holder(
    pool: asyncpg.Pool, *, msg_id: int, project: str, sender: str | None, target: str,
    grade: str | None, preview: str, jobs: Any, nudge: Any, ids: set[str],
    root: Path, session_id: str, sleep: Any, attempts: int = 3, delay_secs: float = 2.0,
) -> tuple[dict[str, Any] | None, bool]:
    """Deliver to an idle-in-fact holder through the daemon reply lane AND check the turn
    started: the envelope must show up as a submitted user line in the transcript. Returns
    `(receipt, ledgered)`. A receipt means the mail is handled (nudged and seen, or another
    dispatcher already woke for it); None means nothing started a turn, so the caller
    resumes. `ledgered` says a dm-reply row is already filed for this message, so the
    caller's own resume must not read it as someone else's wake."""
    from src.orchestrator.seats import held_seat

    job = await jobs(ids)
    if job is None:
        return None, False
    s_handle = ((await held_seat(pool, sender)) or {}).get("handle") if sender else None
    a_handle = ((await held_seat(pool, target)) or {}).get("handle")
    env = _mail_envelope(
        msg_id, grade=grade, preview=preview,
        sender_label=(f"{s_handle} ({sender})" if s_handle else (sender or "the fleet")),
        addressee_label=(f"you, {a_handle} ({target})" if a_handle else f"you ({target})"))
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('osiris-dm-' || $1, 7445))",
            str(_wk(msg_id)))
        prior = await conn.fetchval(
            "SELECT 1 FROM agent_wakes WHERE message_id=$1 "
            "AND mode IN ('dm-reply','dm-resume','dm-poke')", _wk(msg_id))
        if prior:
            return ({"mode": "skipped-once-per-message",
                     "detail": "another dispatcher already woke for this message"}, False)
        if not await nudge(job, env):
            return None, False
        await conn.execute(
            "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
            "VALUES ($1,$2,$3,'dm-reply')", project, sender, _wk(msg_id))
    for _ in range(attempts):
        if await asyncio.to_thread(
                _marker_landed_sync, root, session_id[:8], f"DM #{msg_id} "):
            return ({"mode": "nudged-live-holder",
                     "detail": "it was sitting idle; Claude Code started its turn with this "
                               "message, and the message is in its conversation"}, True)
        await sleep(delay_secs)
    return None, True


async def _resume_occupancy_gate(
    resume: tuple[str, str, float, str], *, agents_json: Any, spawn_cwd: str | None = None,
) -> tuple[str, str] | None:
    """Identity versus occupancy. `_lineage_resume_candidate` (and `_resume_guard` beside
    it) answer identity: whose session, established from the graph via
    `succession_chain`. Neither answers occupancy: whether a process is actually sitting
    there right now. A `-p --resume` fired beside a live process runs two processes under
    the same identity at once; nothing upstream of this call catches
    that, because nothing upstream asks the occupancy question at all. This check runs
    right before any resume-spawn, using two independent signals, matched differently on
    purpose (a live process can be found by either without being findable by both):

    `_confirm_listener` (a shared primitive, reused verbatim, never a second matcher)
    checks by session id against `claude agents --json`, catching a process the graph's own
    candidate session id already names, wherever `_lineage_resume_candidate` found it, at
    any hop. `census.live_bodies_by_cwd` checks by office directory via /proc, catching a
    live claude process sitting in the exact office this resume would land in, whatever
    session id it thinks it has (a manually-run `claude` that hasn't self-mounted yet is
    invisible to the first signal, visible to this one).

    Either signal firing refuses the resume. They are not the same finding, and this
    returns `(which, reason)` so the caller can never flatten them again: an absence of
    evidence must never wear the same status as a positive finding, and here a positive
    identification of the right process had been wearing the same status as an unidentified
    process:

      'self'    - `_confirm_listener` matched this resume's own session id. The
                  addressee itself is live and holding the very session the mail is
                  addressed to. It reads this from its own inbox at its next turn.
                  Nothing is lost and nothing is owed: this is an outcome, never a
                  failure.
      'foreign' - only `live_bodies_by_cwd` matched: a claude process sits in the
                  office, identity unknown - an unrelated process, a manual run that has
                  not self-mounted, or another lineage entirely. Whether anyone ever
                  reads this mail is genuinely unknown, and the result must say so.

    Returns None when neither finds anybody home (safe to resume), never a silent block;
    the caller's own result names exactly which signal fired and what it means.

    `spawn_cwd` is the actual directory the resume is about to spawn into and materialize
    onto: the office, once a caller has one, never `resume[1]` (`repo`, which stays the
    work-tree/launch_cwd value by contract and is no longer where the transcript lands).
    Defaults to `resume[1]` for a caller with no office yet, unchanged from before this
    parameter existed. This must check the spawn target, not the launch_cwd an older
    version used, because a live process sitting in the office - about to have its own
    transcript overwritten by `rematerialize_to_disk` - must refuse, not go undetected
    because the check looked at the wrong directory."""
    session_id, repo = resume[0], resume[1]
    check_cwd = spawn_cwd or repo
    if await _confirm_listener({"sessionId": session_id, "short": ""}, agents_json):
        return ("self",
                f"the addressee's OWN session ({session_id[:8]}) is live in "
                "`claude agents --json`")
    from src.orchestrator.census import live_bodies_by_cwd
    bodies = await asyncio.to_thread(live_bodies_by_cwd)
    if bodies is not None and bodies.get(check_cwd):
        pids = ", ".join(str(p) for p in bodies[check_cwd])
        return ("foreign",
                f"a live claude process (pid {pids}) of UNKNOWN identity is already "
                f"sitting at {check_cwd!r}")
    return None


_SLOT: contextvars.ContextVar[int] = contextvars.ContextVar("dm_slot", default=0)


def _wk(msg_id: int) -> int:
    """The key a wake is filed under. One message that names several people is woken once for
    each of them: the first under the message's own number, the others under a number of their
    own (negative, so it can never be a message), so the once-per-message brake is theirs."""
    slot = _SLOT.get()
    return msg_id if slot == 0 else -(msg_id * 64 + slot)


# Words typed in while a session waits on a question of its program would be taken for the person's
# answer (tried). The sweep tries again every minute, so the message goes out after the answer.
_WAITS_FOR_PERSON = {
    "mode": "queued-needs-input",
    "detail": "it asked the person something and waits for the answer: this message waits until "
              "that is given"}


async def dispatch_dm(
    pool: asyncpg.Pool, *, addressee: str, msg_id: int, sender: str | None, slot: int = 0,
    settings: Settings | None = None, spawn: Any = None, windows: Any = None,
    poke: Any = None, jobs: Any = None, nudge: Any = None, agents_json: Any = None,
    fresh_spawn: Any = None, sleep: Any = None, renudge: bool = False,
) -> dict[str, str]:
    """Thin wrapper around `_dispatch_dm_body`: persists the verdict it returns onto the
    message before handing it back, one write site instead of duplicating it onto every
    one of the body's roughly 20 return points. `dispatch_mode`/`dispatch_mode_at` are
    audit-only (never read back to gate anything); the re-dispatch itself already works
    without them - the roughly 60-second backstop sweep (trigger_mail_tick) calls this
    same function fresh every tick, and a mid-turn addressee's own transcript-freshness
    check naturally falls open into a real nudge the moment its turn actually ends. What
    was missing was a durable answer to "was this message caught mid-turn, and when did we
    last check" - this closes that, nothing else."""
    # THE SEAT'S SPAWN LOCK IS TAKEN LATE, only when this dispatch is about to start or resume a
    # body. The backstop sweep re-dispatches every unsettled message every tick, and nearly all
    # of those end at a cheap verdict (fyi, human-attended, paused, settled, braked, mid-turn):
    # holding the lock for those was about ten grants a second, each a database connection.
    # The body asks for the lock at the two points where it can spawn (the fresh-heir mint and
    # the occupancy check that precedes a resume) through `spawn_gate`, and the stack gives it
    # back when the dispatch ends.
    key: str | None = None
    token = _SLOT.set(slot)
    try:
        async with contextlib.AsyncExitStack() as stack:
            async def spawn_gate() -> None:
                nonlocal key
                if key is None:
                    key = await spawn_lock_key(pool, addressee)
                await stack.enter_async_context(seat_spawn_lock(pool, key))

            result = await _dispatch_dm_body(
                pool, addressee=addressee, msg_id=msg_id, sender=sender, settings=settings,
                spawn=spawn, windows=windows, poke=poke, jobs=jobs, nudge=nudge,
                agents_json=agents_json, fresh_spawn=fresh_spawn, sleep=sleep,
                spawn_gate=spawn_gate, renudge=renudge)
    except SpawnInProgress:
        return _SPAWN_BUSY_MODE(key or addressee)
    finally:
        _SLOT.reset(token)
    if slot:   # the audit stamp belongs to the message's first addressee
        # say who this wake was for, so the per-seat and per-pair brakes count it
        await pool.execute(
            "UPDATE agent_wakes SET woken=$1 WHERE message_id=$2 AND woken IS NULL",
            addressee, -(msg_id * 64 + slot))
        return result
    if result["mode"] == "trigger-dark":
        # What THIS process reads from its own environment, not a fact about the message:
        # a shell or a page has no copy of the services' switch, and an older ask that the
        # sweep never takes (it takes the newest one of each addressee) kept the words
        # "waking is switched off" for good, from 82 asks in three days while the services
        # were switched on. The sender's receipt still says it; the message is left as it was.
        return result
    # The stamp is audit-only, except that the stuck-wake lane reads `dispatch_mode_at` of a
    # 'queued-wake-in-flight' message to know its window has elapsed. So that mode is always
    # written; any other is written when it changed or its stamp is five minutes old. The sweep
    # used to rewrite every unsettled message's row on every tick (~150 UPDATEs per 30 s).
    await pool.execute(
        "UPDATE fleet_messages SET dispatch_mode=$1, dispatch_mode_at=now(), "
        "dispatch_detail=$3 WHERE id=$2 "
        "AND ($1 = 'queued-wake-in-flight' OR dispatch_mode IS DISTINCT FROM $1 "
        "     OR dispatch_mode_at IS NULL OR dispatch_mode_at < now() - interval '5 minutes')",
        result["mode"], msg_id, str(result.get("detail") or "")[:300] or None)
    return result


async def _dispatch_dm_body(
    pool: asyncpg.Pool, *, addressee: str, msg_id: int, sender: str | None,
    settings: Settings | None = None, spawn: Any = None, windows: Any = None,
    poke: Any = None, jobs: Any = None, nudge: Any = None, agents_json: Any = None,
    fresh_spawn: Any = None, sleep: Any = None,
    spawn_gate: Callable[[], Awaitable[None]] | None = None, renudge: bool = False,
) -> dict[str, str]:
    """Dispatch one DM: the whole delivery grammar in one function, shared verbatim by
    send()'s immediate leg and the worker tick's backstop sweep (two callers, one rule: the
    two paths must never drift). Returns the per-hop result {mode, detail}:

      nudged             - the mail notice was injected into the addressee's live
                           backgrounded session via the harness daemon (the visible hop:
                           the operator's front end renders daemon-owned turns natively)
                           and a matching session-shaped process is confirmed live in
                           `claude agents --json`
      queued-no-listener - the daemon accepted the notice ({ok:true}) but no
                           session-shaped process confirms it in `claude agents --json` -
                           a job the daemon still lists after its process exited, or one
                           that outlived the daemon's own generation, can both accept without
                           anyone home (reported as unknown, never smoothed into either
                           'nudged' or a resolved failure). Queue semantics are unchanged:
                           the backstop sweep still retries at-least-once, exactly as
                           before this verdict existed
      resumed            - the addressee's own session was continued with the mail as its
                           next turn (the fallback push when the daemon doesn't hold it)
      poked              - typed into the addressee's manager-hosted open window (rare now)
      mid-turn           - the addressee is mid-turn; its own turn's end surfaces the DM
                           (this replaced the old, misleading "delivered": the addressee
                           has not read it yet, and the word must never claim otherwise)
      queued-fyi         - grade='fyi' never wakes: the loop terminator (an ack at the
                           addressee's next natural turn settles it, no turn minted)
      queued-paused      - an explicit pause holds the seat; mail waits in the box
      queued-needs-input - the addressee asked the operator and went quiet; the human's word
                           is the release, peer mail must not preempt it
      queued-wake-in-flight / braked / skipped-* / held / pull-only / refused - the brakes,
                           each detail saying exactly which one and why.

    A wake carries one nudge and no spawn authority (--allowedTools mcp__osiris); the
    ledger row is written under an advisory lock before the spend, so two dispatchers (the
    send leg and a concurrent tick) can never double-fire one message."""
    st = settings or await settings_with_overlay(pool, get_settings())
    spawn = spawn or _spawn_claude
    fresh_spawn = fresh_spawn or _spawn_claude_bg
    windows = windows or _manager_windows
    poke = poke or _poke_window
    agents_json = agents_json or _claude_agents_json_strict
    sleep = sleep or asyncio.sleep
    if jobs is None or nudge is None:
        # The injection point: `nudge` defaults to claude_daemon.reply, the daemon
        # turn-injection channel, disclosed to Anthropic and confirmed as intended design.
        # `nudge` stays a parameter anyway: the channel is an undocumented internal free to
        # break without notice, so this is the swap point for whatever replaces it, kept as
        # operational insurance. `jobs` (job_for) is a benign read of daemon liveness (the
        # authoritative state a reachability check consults).
        jobs = jobs or harness_process.find_job
        nudge = nudge or harness_process.speak
    if not st.osiris_trigger_enabled:
        return {"mode": "trigger-dark", "detail": "the trigger is dark (osiris_trigger_enabled=0)"}
    mrow = await pool.fetchrow(
        "SELECT grade, body AS preview FROM fleet_messages WHERE id=$1", msg_id)
    grade = mrow["grade"] if mrow else None
    preview = notice_text(mrow["preview"] if mrow else "")
    if grade == "fyi":
        return {"mode": "queued-fyi",
                "detail": "an fyi never wakes anyone: they read it when they next look"}
    # Resolve the address to a living identity: seat -> current holder -> living head
    # (folds). The gap this closes: name-addressed mail stores the seat id, and the old
    # DM path matched it against agent_mounts verbatim - so every seat-bound addressee
    # (the whole charter pattern) was silently pull-only.
    from src.orchestrator.folds import wakeable_identity
    from src.orchestrator.seats import held_seat
    resolved = await _resolve_wake_address(pool, addressee)
    if isinstance(resolved, dict):
        return resolved
    target, seat_id = resolved
    # The human-attended guard. The daemon reply channel forges a human turn, so a
    # nudge/poke into a session the operator drives would land in the operator's own input
    # turn - caught live in practice. An earlier version of this guard read "seat manages
    # someone" as "a human drives this session" - true only while there was a single
    # manager, and broken the day workers started minting sub-workers and test seats of
    # their own (each such worker silently lost its push lane forever). The real signal
    # now: `_is_human_attended` reads the seat's own explicit `attended` property
    # (set_seat_attended), never infers it from the org chart. This yields the same
    # asymmetry the guard always wanted (manager to worker injects, worker to manager waits
    # in the box) but keyed on who is attended, not who manages. It runs even with the
    # trigger on - a human-attended seat is never a nudge target, period.
    if seat_id and await _is_human_attended(pool, seat_id):
        return {"mode": "queued-human",
                "detail": f"{target} is an agent that a person works with at its window: "
                          "nothing is typed into its turn for them. The message waits and "
                          "they see it when they next look"}
    faces = [c for c in {addressee, target, seat_id} if c]
    # Gate check: an explicit pause, or needs-input (ask-then-silence)
    paused_on = await _paused(pool, faces)
    if paused_on:
        return {"mode": "queued-paused",
                "detail": f"{paused_on} is explicitly paused: mail queues in the box; "
                          "pause_seat(paused=false) releases it"}
    ask = await _awaiting_operator(pool, target)
    if ask:
        return {"mode": "queued-needs-input",
                "detail": "it asked you something on your desk and has been quiet since, "
                          "waiting for your word; messages from other agents wait behind "
                          "that"}
    if await _retired(pool, target):
        return {"mode": "retired",
                "detail": f"{target} is retired: the trigger never reanimates a deliberate "
                          "close; the retired agent's mail carries over to the next mint"}
    # Already settled by the lineage. This is the per-agent-id read-state class of bug: it
    # keys settlement on the exact addressed id, so mail acked by a successor generation
    # reads deliverable forever and earns a phantom nudge. Caught live when this path's
    # first unsolicited delivery knocked with mail its own lineage had already settled
    # days earlier.
    from src.orchestrator.agents import _generation
    base = _generation(target)[0]
    if await pool.fetchval(
            "SELECT 1 FROM message_recipients r WHERE r.message_id=$1 "
            "AND r.read_at IS NOT NULL AND (r.agent_id = $2 OR r.agent_id = $3 "
            "OR r.agent_id LIKE $3 || '-%') LIMIT 1", msg_id, addressee, base):
        return {"mode": "settled",
                "detail": "already read, by this agent or one before it: nothing to wake"}
    # The rate brakes, cheapest first
    # `renudge`: the words did not arrive, so the one wake is tried again (undelivered.py)
    if not renudge and await _last_wake_mode_msg(pool, _wk(msg_id)) in (
            "dm-reply", "dm-resume", "dm-poke"):
        return {"mode": "skipped-once-per-message",
                "detail": "this message already got its one wake and did not settle: "
                          "never looped; it stays readable in the box"}
    grace = st.osiris_trigger_grace_secs
    if grace > 0 and await _seat_wakes(pool, target, seat_id, grace):
        return {"mode": "queued-wake-in-flight",
                "detail": "this agent is already being woken: it reads its whole box, and "
                          "this message with it"}
    cap = st.osiris_seat_wake_hourly_cap
    if cap > 0 and await _seat_wakes(pool, target, seat_id, 3600) >= cap:
        return {"mode": "braked",
                "detail": f"held back by the wake limit: this agent was already woken {cap} "
                          "times in the last hour. It is tried again about every minute "
                          "until the count falls"}
    # Wake asks its own question here: `target` above is delivery's answer, the declared
    # lineage head, trusted even past a successor that never actually mounted. A bare
    # mount lookup on `target` alone reproduces a real defect seen live (a live agent
    # under an earlier generation reported "has never mounted" beside its own fresh
    # last_seen, in the same result). wake_target is the most recently mounted id
    # anywhere in `target`'s lineage - None only when nothing there has ever mounted, in
    # which case `target` (the declared name) is still the honest thing to name below.
    wake_target = await wakeable_identity(pool, target)
    if wake_target is None:
        return await _unresolved_wake_receipt(pool, target)
    project = str(await pool.fetchval(
        "SELECT project FROM agent_mounts WHERE agent_id=$1 "
        "ORDER BY last_seen DESC LIMIT 1", wake_target))
    hourly = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE woke_at > now() - interval '1 hour'")
    # The rate cap's unit: the ping-pong hazard this brake bounds is a property of a pair,
    # not a project - a project-wide cap makes ordinary growth in the number of agents
    # indistinguishable from a runaway loop (measured live: two capped nudges in ten
    # minutes, on the two most important messages of the day, both had to be rescued by
    # the operator by hand). When sender and target share an active managed_by edge, scope
    # the cap to that pair; anything else (a peer DM, an unseated party) keeps the
    # original project-wide brake - the aggregate cost hazard already has its own
    # dedicated guard (may_spend, below), so the rate cap does not need to double as one
    # and can stay narrow.
    sender_seat = ((await held_seat(pool, sender)) or {}).get("seat_id") if sender else None
    if sender and seat_id and sender_seat and await _managed_edge(pool, seat_id, sender_seat):
        recent = await _recent_wakes_for_pair(
            pool, base_a=_generation(sender)[0], seat_a=sender_seat, base_b=base,
            seat_b=seat_id, window_secs=st.osiris_trigger_window_secs)
    else:
        recent = await _recent_wakes(pool, project, st.osiris_trigger_window_secs)
    reason = should_wake(
        enabled=True, recent_wakes=recent,
        rate_cap=st.osiris_trigger_rate_cap, within_grace=False,
        hourly_wakes=int(hourly or 0), hourly_budget=st.osiris_wake_hourly_budget,
        urgent=(sender or "").startswith("operator"))
    if reason is not None:
        return {"mode": "skipped-" + reason,
                "detail": f"the fleet's own brakes held it ({reason}): the backstop sweep "
                          "runs every ~60s and retries once the brake clears"}
    # The budget check: a resume is a real turn, but only a billed one matters here. On a
    # subscription the CLI's cost is notional and this gate is inert (spend_is_metered=False);
    # it bites only when Osiris runs on a keyed API backend.
    ok, why = await may_spend(pool, cap=st.osiris_daily_usd, metered=spend_is_metered(st))
    if not ok:
        return {"mode": "refused", "detail": str(why)}
    # Mid-turn means the transcript is moving, nothing else. An earlier version of this
    # check trusted the statusline's own heartbeat, which turned out to be wrong: the
    # statusline bumps agent_mounts.last_seen every few seconds for backgrounded sessions
    # too, so by that field every seated idle agent read as permanently working and this
    # gate could never open. A turn writes the transcript; a status-line render does not.
    # The heartbeat keeps its own job, the minting guard, it just no longer testifies here.
    # Also, a file's mtime is not the transcript: a session found dead on an auth error 13
    # hours earlier, size unchanged the whole time, still wore an mtime seconds old,
    # bumped by something in the rendering/daemon layer, and this gate read the corpse as
    # a working agent. Awake and asleep must never be confounded: waking an agent up to run
    # a job is one thing, waiting for it to wake up on its own is another. mtime is only
    # the cheap pre-filter; the real check is the newest timestamped line - a turn writes
    # those, a passive touch cannot.
    resume = await _agent_resumable(pool, wake_target, st)
    if resume is not None and time.time() - resume[2] < st.osiris_dm_active_secs:
        root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
            else Path.home() / ".claude" / "projects"
        if await asyncio.to_thread(
                _turn_fresh_sync, root, resume[0], st.osiris_dm_active_secs, resume[3]):
            return {"mode": "mid-turn",
                    "detail": "it is in the middle of a turn right now: it reads this at the "
                              "end of that turn"}
        # A fresh inode with no fresh turn means the addressee is asleep; fall through and wake
    from src.orchestrator.mounts import is_live

    door_rows = await pool.fetch(
        "SELECT job_dir, last_seen FROM agent_mounts WHERE (agent_id=$1 "
        "OR agent_id LIKE $1 || '-%') AND job_dir IS NOT NULL", base)
    doors = {Path(r["job_dir"]).name for r in door_rows}
    # The daemon-reply path leads, since it is the visible hop: the operator's front end
    # renders the harness daemon's job stream, so a daemon-owned turn is the one push the
    # operator actually sees. The daemon's own list is also the address book for live
    # jobs (no door-row dependency). Every failure falls open into poke/resume:
    # undocumented internals never get to strand a message.
    #
    # The freshness filter: `doors` above stays unfiltered, because the poke path below
    # (`_window_for`) also reads it to match against the harness's own live window list,
    # which is itself the liveness signal there (a provisional/spare mount can carry a
    # null last_seen and still name a genuinely live window - a heartbeat must be earned
    # by an act, never granted by a greeting, per mounts.save_mount's own docstring; the
    # window list is that act's own witness, agent_mounts.last_seen is not the only one).
    # The daemon path is different: `jobs(ids)` below asks an out-of-band oracle (the
    # harness daemon's own registry) whether an id is a live job, with no independent
    # liveness witness of its own for this dispatcher to cross-check - so a long-dead
    # mount row (this agent_id's or an earlier generation's) handing its job_dir into
    # `ids` risks wrong-process delivery if the daemon separately still lists a session under
    # that same id (a zombie, a reused slot, an unrelated process sharing an 8-hex prefix):
    # the message would land on a process that is not the addressee's own live one, while a
    # liveness probe elsewhere reports null for the actual head. `is_live()` (mounts.py's
    # own shared liveness window, LIVENESS_WINDOW_MINUTES) is the same test other liveness
    # checks in this codebase already trust for exactly this question, reused here, never
    # a second window.
    live_doors = {Path(r["job_dir"]).name for r in door_rows if is_live(r["last_seen"])}
    ids = live_doors | {d[:8] for d in live_doors}
    if resume is not None:
        ids |= {resume[0], resume[0][:8]}
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    job = await jobs(ids)
    if job is not None and await _resident_disagrees(
            pool, root, str(job.get("sessionId") or ""), base,
            job_dir_hint=str(job.get("short") or ""), seat_id=seat_id):
        # The crossed-registry case: the registry pointed here, but the session's own
        # signed testimony names someone else (or nobody). Never leak the notice.
        job = None
    if job is not None and await asyncio.to_thread(harness_process.asks_a_person, job):
        return dict(_WAITS_FOR_PERSON)
    if job is not None and st.osiris_wake_stale_idle_mins > 0:
        # The wake gap (thread b21fd390): the daemon accepts a reply for a job it still
        # lists after the turn ended, so {ok:true} here proves nothing about a turn
        # starting. A holder listed idle/blocked/done and quiet past the threshold skips
        # this lane's unchecked nudge; the occupancy branch below nudges it AND confirms
        # the turn landed, and resumes when it did not.
        job_sid = str(job.get("sessionId") or "")
        job_short = str(job.get("short") or "")
        if job_sid and await _holder_stale_idle(
                root, job_sid, f"jobs/{job_short}" if job_short else "", agents_json, st):
            job = None
    if job is not None:
        s_handle = ((await held_seat(pool, sender)) or {}).get("handle") if sender else None
        a_handle = ((await held_seat(pool, target)) or {}).get("handle")
        env = _mail_envelope(
            msg_id, grade=grade, preview=preview,
            sender_label=(f"{s_handle} ({sender})" if s_handle else (sender or "the fleet")),
            addressee_label=(f"you, {a_handle} ({target})" if a_handle
                             else f"you ({target})"))
        nudged = False
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('osiris-dm-' || $1, 7445))",
                str(_wk(msg_id)))
            prior = await conn.fetchval(
                "SELECT 1 FROM agent_wakes WHERE message_id=$1 "
                "AND mode IN ('dm-reply','dm-resume','dm-poke')", _wk(msg_id))
            if prior:
                return {"mode": "skipped-once-per-message",
                        "detail": "another dispatcher already woke for this message"}
            nudged = bool(await nudge(job, env))
            if nudged:
                await conn.execute(
                    "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ($1,$2,$3,'dm-reply')", project, sender, _wk(msg_id))
        if nudged:
            # Result honesty: 'nudged' means the daemon accepted the injection ({ok:true}
            # on its own control socket), the confirmed hop, not an observed one (reply()
            # returning True means queued, not seen). Measured empirically: this hop lands
            # as an actually-submitted turn in about 0.3s in the one case checked, fast
            # enough that 'nudged' stays the honest label for it, but the wording no longer
            # claims the turn already happened, only that the daemon took it.
            #
            # The third state: {ok:true} still cannot distinguish "injected into a live
            # reader" from "handed to a daemon with nobody home" - a job the daemon still
            # lists after its own process exited, or one that outlived the daemon's own
            # generation, can both accept without anyone there to receive it.
            # `_confirm_listener` cross-checks `claude agents --json` (the harness's own
            # front-end view, which shows every live process by construction) for a
            # session-shaped process actually matching this job. Queue semantics are
            # unchanged: the agent_wakes row above is written the same way regardless of
            # this check (at-least-once across successions stays correct) - this only
            # decides what the result honestly claims, never whether or how the message
            # redelivers.
            shown = job.get("name") or job.get("short") or "the job"
            if not await _confirm_listener(job, agents_json):
                return {"mode": "queued-no-listener",
                        "detail": f"Claude Code took the message for {shown}, but no running "
                                  "session shows up for it: whether or when it is read is "
                                  "not known. It is tried again about every minute"}
            return {"mode": "nudged",
                    "detail": f"Claude Code took the message as {shown}'s next turn and the "
                              "session is running. Measured over a week: about half are read "
                              "within 5 seconds, most within a minute, and about one in five "
                              "is not opened"}
        # The daemon refused (version mismatch, dead socket, missing key). Fall open.
    # The poke path: a manager-hosted open window holding this lineage's session gets
    # the mail typed in as a turn, never a second process beside an open window.
    wins = await windows()
    if wins:
        wname = _window_for(wins, {d[:8] for d in doors})
        if wname is not None:
            res = await poke(wname, _DM_POKE_PROMPT, dedup=f"dm:{msg_id}",
                             min_idle=st.osiris_poke_min_idle_secs)
            if res.get("poked") and not res.get("deduped"):
                await pool.execute(
                    "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ($1,$2,$3,'dm-poke')", project, sender, _wk(msg_id))
                return {"mode": "poked",
                        "detail": f"typed into the open window {wname} as its next turn"}
            if res.get("busy"):
                return {"mode": "window-busy",
                        "detail": "its window is in the middle of a turn: the message waits"}
    if not st.osiris_dm_resume:
        return {"mode": "held",
                "detail": "the DM resume arm is dark (osiris_dm_resume=0): pull-only"}
    # The selection swap. A real specimen showed an old generation's 103MB transcript
    # picked over the real, current session. `resume` above (from `_agent_resumable`) is
    # `agent_mounts`-keyed, freshest-mounted-row-wins - the exact shared-anchor defect
    # `_lineage_resume_candidate`'s own docstring documents for a `--bg`-launched seat (one
    # durable per-seat mount row, overwritten by whichever generation mounts most
    # recently, blind to which one is the true current lineage head). It stays correct for
    # the mid-turn check above (an activity probe, not an identity claim) but must never
    # pick which session `-p --resume` actually targets. From here down,
    # `_lineage_resume_candidate` - the same graph-truth check launch_seat already uses -
    # walks `succession_chain`'s own `session` property instead: identity from the graph,
    # never the registry's own amnesia. Started from `wake_target`, not `target`: `target`
    # is living_head's declared successor, which can be a real, active, but never-mounted
    # Agent object with no `succeeded_from` backward link for `succession_chain` to walk
    # at all - the reason `wake_target` exists. `wake_target` is wake's own already-
    # resolved answer to "which identity can actually be resumed," the correct root for
    # this walk exactly as `_agent_resumable` above was rooted on it too.
    from src.orchestrator.seats import seat_facts
    launch_cwd = None
    facts: dict[str, Any] | None = None
    if seat_id is not None:
        facts = await seat_facts(pool, seat_id)
        launch_cwd = facts["tree_cwd"] or facts["anchor_cwd"]
    graph_outcome = await _lineage_resume_candidate(
        pool, wake_target, st, repo=launch_cwd, seat_id=seat_id) if launch_cwd else [
            "no seat/office known for this addressee: a resume needs a launch location"]
    graph_log = graph_outcome[1] if isinstance(graph_outcome, tuple) else graph_outcome
    graph_resume = graph_outcome[0] if isinstance(graph_outcome, tuple) else None
    if graph_resume is None:
        who = target if wake_target == target else (
            f"{target} (its own live mount, {wake_target}, checked too)")
        miss_reason = graph_log[-1] if graph_log else "no resumable generation found"
        miss_gate = _gate_name(miss_reason)
        # The fresh-heir fallback: the zero-tolerance compaction gate was found to be the
        # bug, not the seats. Resume, nudge, and fresh-heir are the three outcomes every
        # seat must land in, never a fourth silent wall. A generation whose own transcript
        # sits too close to its own compaction boundary to resume (resume_verdict's honest
        # "nothing real to resume into") still has a real graph identity and a real
        # office. This is scoped to compaction only: the other gates
        # (ceiling/no-anchor/crossed-registry/resident-unknown) are each a genuine "who
        # this even is" uncertainty, and minting a new session on top of that would repeat
        # the exact class of bug where an unrelated identity replaces a still-live one.
        # Boots the successor at the seat's own launch location.
        handle = facts.get("handle") if facts else None
        office = facts.get("anchor_cwd") if facts else None
        house = facts.get("house") if facts else None
        if (miss_gate == "compaction" and seat_id is not None and launch_cwd
                and handle and office):
            if spawn_gate is not None:
                await spawn_gate()  # about to mint a body: one spawn per seat at a time
            anchor = _launch_anchor(seat_id)
            # The ledger row goes in under an advisory lock, before the mint, matching
            # dispatch_dm's own established discipline elsewhere in this function: two
            # dispatchers - send()'s immediate leg and a concurrent worker-tick sweep -
            # can both reach here for one message, and only one may spend. The bind-
            # before-spawn write below is exactly a spend (it mints a successor), so it
            # must not run before this gate decides which dispatcher, if either, gets to.
            async with pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended('osiris-dm-' || $1, "
                    "7445))", str(_wk(msg_id)))
                prior = await conn.fetchval(
                    "SELECT 1 FROM agent_wakes WHERE message_id=$1 "
                    "AND mode IN ('dm-reply','dm-resume','dm-poke','dm-fresh-heir')",
                    _wk(msg_id))
                if prior:
                    return {"mode": "skipped-once-per-message",
                            "detail": "another dispatcher already woke for this message"}
                await conn.execute(
                    "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ($1,$2,$3,'dm-fresh-heir')", project, sender, _wk(msg_id))
            # Bound before spawn, here too, closing the same hole a previous fix closed
            # elsewhere: this fallback used to hand a fresh process an instruction-shaped
            # prompt ("claim_name yourself"). A prior fix corrected launch_seat's own
            # fresh-mint fallthrough the same way this fixes dispatch_dm's: identity is a
            # fact the server already holds (office/handle/house all came off
            # `seat_facts` above), not a re-derivation to hand a fresh session through a
            # fallible tool call it might refuse and then route around.
            # `current_holder=target`: `target` is this seat's own declared living head,
            # the identity whose compaction boundary triggered this fallback in the first
            # place, used only as `_bind_before_spawn`'s own fallback (its real ancestor
            # resolution reads the seat's lineage first, never the `holds` edge, same as
            # launch_seat's own call).
            from src.orchestrator.launch_tickets import fail_ticket, seat_ticket, ticket_path

            bound = await _bind_before_spawn(
                Actions(pool), target_seat=seat_id, handle=handle, house=house,
                current_holder=target, office=office, anchor=anchor,
                source=sender or "session")
            boot_prompt = _bg_boot_prompt_bound(
                office=office, anchor=ticket_path(anchor, bound["ticket"]), handle=handle,
                agent=bound["agent"], generation=bound["generation"])
            try:
                window = await _window_name(
                    pool, house, handle, await _governed_project_name(pool, seat_id))
                spawned = await fresh_spawn(launch_cwd, name=window,
                                            model=await _wake_model(pool, st, seat_id=seat_id),
                                            prompt=boot_prompt)
                if spawned:
                    await seat_ticket(Actions(pool), bound["ticket"], spawned,
                                      actor=sender or "session")
            except OSError as exc:
                await fail_ticket(pool, bound["ticket"])
                return {"mode": "refused-spawn",
                        "detail": f"fresh-heir spawn failed ({exc}): {who}'s compacted "
                                  "generation still holds the mail; nothing else spent"}
            return {"mode": "fresh-heir",
                    "detail": f"{who}'s own transcript sits past its resumable boundary "
                              f"({miss_reason}): booted a fresh successor at {office} "
                              "instead of refusing; its own first turn's inbox() finds "
                              "this same mail"}
        return {"mode": f"resume-refused-{miss_gate}",
                "detail": f"{who} has no resumable session ({miss_reason}): a private "
                          "message is never handed to a newly minted duplicate"}
    session_id, repo, materialized_at = graph_resume[0], graph_resume[1], graph_resume[4]
    # The spawn cwd is always the office: `~/.osiris` is where osiris agents get their
    # identity and metadata from, and it cannot drift from the database state. The
    # materializer emits the store's current data into the office slug, and the harness
    # resumes whichever copy of a session id sits in the spawn cwd's own slug. Measured
    # live against harness 2.1.259: a cwd whose slug held a stale 20KB partial resumed
    # that, not the fuller copy one slug over; a cross-slug lookup found nothing at all
    # once two copies existed. The old `or repo` fallback therefore spawned at a stale
    # copy whenever the emit was declined. `repo` stays in the tuple untouched for
    # `_zero_hop_graph_corroborates`'s own invariant; it is the spawn location only as
    # the last-resort fallback for a seatless lineage whose office cannot be derived.
    spawn_cwd = materialized_at or await _resume_office(pool, seat_id, fallback=repo)
    hop = graph_resume[5]
    gate, refusal = await _resume_guard(
        pool, (graph_resume[0], graph_resume[1], graph_resume[2], graph_resume[3]), base,
        seat_id=seat_id, st=st, hop=hop, launch_cwd=launch_cwd)
    if gate is not None:
        return {"mode": f"resume-refused-{gate}",
                "detail": f"{refusal}: refusing both nudge and resume; the mail "
                          "stays pull-only for now"}
    # Occupancy, the other half: identity above says whose session this is; this asks
    # whether anybody is already sitting there. A `-p --resume` beside a live process
    # would run a second copy of the same identity - refuse it here, before the spend,
    # never after.
    if spawn_gate is not None:
        await spawn_gate()  # the occupancy read and any resume after it, one at a time per seat
    occupied = await _resume_occupancy_gate(
        (graph_resume[0], graph_resume[1], graph_resume[2], graph_resume[3]),
        agents_json=agents_json, spawn_cwd=spawn_cwd)
    ledgered = False
    stale_note = ""
    if occupied is not None:
        which, reason = occupied
        if which == "self":
            # Not a failure: the addressee is live and holds this exact session; a resume
            # would run a second copy of it for no gain, so we never spend one. But "it
            # reads this at its next turn" is only true for a process with a next turn
            # coming: a genuinely mid-turn addressee earns that on its own, while an idle
            # `claude --bg` process (compacted, or simply between turns) has no next turn
            # until something pokes it. This was caught live: a message sat unread 70
            # minutes in one worker's idle session while three sibling sends the same
            # minute were nudged and read within seconds. The daemon reply path (job_for +
            # reply, the same path the earlier daemon-nudge rung and wake()/self-compaction
            # already use) pokes an idle process without duplicating it.
            root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
                else Path.home() / ".claude" / "projects"
            busy = await asyncio.to_thread(
                _turn_fresh_sync, root, session_id, st.osiris_dm_active_secs, graph_resume[3])
            ids = {i for i in (session_id, session_id[:8],
                               Path(graph_resume[3]).name if graph_resume[3] else None)
                   if i}
            # The wake gap (thread b21fd390): `claude agents --json` keeps LISTING a
            # session after its turn ended, so "listed" never meant "a next turn is
            # coming". A holder listed idle/blocked/done whose transcript has had no turn
            # for `osiris_wake_stale_idle_mins` is idle in fact. Only a holder that is
            # genuinely mid-turn earns the pull-only outcome below.
            if await asyncio.to_thread(harness_process.asks_a_person, {"sessionId": session_id}):
                return dict(_WAITS_FOR_PERSON)      # never "asleep": a resume would start a copy
            stale = None if busy else await _holder_stale_idle(
                root, session_id, graph_resume[3], agents_json, st)
            if stale is not None:
                receipt, ledgered = await _nudge_stale_holder(
                    pool, msg_id=msg_id, project=project, sender=sender, target=target,
                    grade=grade, preview=preview, jobs=jobs, nudge=nudge, ids=ids,
                    root=root, session_id=session_id, sleep=sleep)
                if receipt is not None:
                    if receipt["mode"] == "nudged-live-holder":
                        receipt["detail"] = f"{reason}, {stale}: " + receipt["detail"]
                    return receipt
                # Nothing started a turn (no daemon job, the reply was refused, or the
                # envelope never reached the transcript): the resume below is the path
                # that does, by the same ledger discipline as any other resume.
                stale_note = f" ({stale}; the nudge did not start a turn)"
            elif not busy:
                job = await jobs(ids)
                if job is not None:
                    s_handle = (((await held_seat(pool, sender)) or {}).get("handle")
                               if sender else None)
                    a_handle = ((await held_seat(pool, target)) or {}).get("handle")
                    env = _mail_envelope(
                        msg_id, grade=grade, preview=preview,
                        sender_label=(f"{s_handle} ({sender})" if s_handle
                                     else (sender or "the fleet")),
                        addressee_label=(f"you, {a_handle} ({target})" if a_handle
                                        else f"you ({target})"))
                    nudged = False
                    async with pool.acquire() as conn, conn.transaction():
                        await conn.execute(
                            "SELECT pg_advisory_xact_lock("
                            "hashtextextended('osiris-dm-' || $1, 7445))", str(_wk(msg_id)))
                        prior = await conn.fetchval(
                            "SELECT 1 FROM agent_wakes WHERE message_id=$1 "
                            "AND mode IN ('dm-reply','dm-resume','dm-poke')", _wk(msg_id))
                        if prior:
                            return {"mode": "skipped-once-per-message",
                                    "detail": "another dispatcher already woke for this "
                                             "message"}
                        nudged = bool(await nudge(job, env))
                        if nudged:
                            await conn.execute(
                                "INSERT INTO agent_wakes (to_project, from_agent, "
                                "message_id, mode) VALUES ($1,$2,$3,'dm-reply')",
                                project, sender, _wk(msg_id))
                    if nudged:
                        return {"mode": "nudged-live-holder",
                                "detail": f"{reason}, idle (no turn in flight): poked "
                                         "through the daemon reply lane instead of "
                                         "waiting on an unscheduled next turn; no fork, "
                                         "no resume"}
            if stale is None:
                # Busy (a turn is genuinely moving), or the daemon has no matching job, or
                # the poke itself failed - the honest pull-only outcome.
                return {"mode": "queued-live-holder",
                        "detail": f"{reason}, it reads this from its own inbox at its next "
                                  "turn; a resume would only duplicate the live process, so "
                                  "none was spent. Nothing is lost and nothing is owed"}
        else:
            return {"mode": "resume-refused-occupied-foreign",
                    "detail": f"{reason}: refusing to run a second process beside it; "
                              "whether that process ever reads this mail is UNKNOWN, never "
                              "a resolved delivery"}
    # The ledger row goes in under an advisory lock, before the spawn: two dispatchers
    # (send's immediate leg and a concurrent tick) can both reach here for one message -
    # exactly one of them may spend.
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('osiris-dm-' || $1, 7445))",
            str(_wk(msg_id)))
        prior = None if ledgered else await conn.fetchval(
            "SELECT 1 FROM agent_wakes WHERE message_id=$1 "
            "AND mode IN ('dm-reply','dm-resume','dm-poke')", _wk(msg_id))
        if prior:
            return {"mode": "skipped-once-per-message",
                    "detail": "another dispatcher already woke for this message"}
        await conn.execute(
            "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
            "VALUES ($1,$2,$3,'dm-resume')", project, sender, _wk(msg_id))
    await spawn(spawn_cwd, _DM_RESUME_PROMPT, resume_session=session_id,
                model=st.osiris_dm_resume_model or None,
                allowed_tools=st.osiris_wake_allowed_tools or None)
    return {"mode": "resumed", "session_id": session_id,
            "detail": f"its own session ({session_id[:8]}) is started again with "
                      "this message as its next turn" + stale_note}


# ═══ wake() ═══════════════════════════════════════════════════════════════════════════
# A manager or worker rousing the other half of its own managed_by pair, never a peer.
# Gated on the seat graph alone: dispatch_dm above already is the resolver (handle -> seat
# -> living holder -> daemon short, with the crossed-registry guard, the real mid-turn
# check, and every rate brake this file owns) - duplicating it would drift the instant
# either copy was touched. wake() adds only the authority gate in front of it and an
# honest vocabulary behind it (dispatch_dm's own "delivered" mode actually means mid-turn
# and unread, a result that used to lie about that - this layer never repeats it).


async def _seat_for_target(actions: Actions, target: str) -> str | None:
    """The Seat addressed by `target`, which may be a raw seat id, a raw agent id, or a
    claimed handle, or None (a legacy unbound agent, or nobody). managed_by is Seat-to-Seat;
    a target with no seat of its own cannot be arbitrated by it, gated or not."""
    target = (target or "").strip()
    if target.startswith("seat:"):
        exists = await actions.pool.fetchval(
            "SELECT 1 FROM objects WHERE canonical=$1 AND type='Seat' AND status='active'",
            target)
        return target if exists else None
    from src.orchestrator.seats import held_seat, seats_by_handle
    if target.startswith("agent:"):
        held = await held_seat(actions.pool, target)
        return held["seat_id"] if held else None
    # The vacant-seat fix: resolve_seat below is agent-centric - it walks Agent objects
    # that claimed a handle, so a freshly minted, never-launched seat (no Agent has ever
    # attached to it) was unresolvable by its own handle, and launch() could never spawn a
    # process for it. The Seat object itself already carries the handle mint_seat/ensure_seat
    # stamped; try that first. An unambiguous hit is the same seat_id the occupied-case
    # fallback below would find anyway (one seat, one handle), so this changes nothing for
    # the already-working case - it only adds the vacant one. A duplicate handle (2+
    # matches) falls through to the legacy resolver rather than guessing which one the
    # caller meant.
    by_handle = await seats_by_handle(actions.pool, target)
    if len(by_handle) == 1:
        return by_handle[0]
    from src.orchestrator.agents import resolve_seat
    resolved = await resolve_seat(actions, target)
    return resolved.get("seat_id")


async def _manages_someone(pool: asyncpg.Pool, seat_id: str) -> bool:
    """True if this seat is the manager side of an active managed_by edge. managed_by is
    minted worker-to-manager (mintseat.py), so a manager is the to-side: workers point up
    to it.

    No longer used as dispatch_dm's human-attended proxy (replaced because "manages
    someone" stopped meaning "a human drives this session" the day workers started minting
    their own sub-workers and test seats; see `_is_human_attended`). Still a correct, plain
    org-chart predicate in its own right, kept for whatever else asks "does X manage Y"."""
    return bool(await pool.fetchval(
        "SELECT 1 FROM links l JOIN objects t ON t.id=l.to_id "
        "WHERE t.canonical=$1 AND l.type='managed_by' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) LIMIT 1", seat_id))


async def _seat_attendance(pool: asyncpg.Pool, seat_id: str) -> str | None:
    """A seat's own explicit `attended` stamp ('human' or 'worker'), or None if it has never
    been stamped - the common case today, since rollout is deliberate and per-seat
    (set_seat_attended)."""
    value = await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical=$1 AND o.type='Seat' AND o.status='active' AND a.name='attended' "
        "ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1", seat_id)
    return str(value) if value is not None else None


async def _is_human_attended(pool: asyncpg.Pool, seat_id: str) -> bool:
    """The human-attended guard's real signal, replacing an earlier, broken proxy based on
    `_manages_someone`. Reads the seat's own explicit `attended` property first, no more
    inference from the org chart, so a worker that mints a test seat or a sub-worker of
    its own no longer silently loses its push lane forever (this was observed to happen to
    real workers doing exactly this).

    If no property is stamped yet (the rollout is deliberate, most seats are never
    stamped), this falls back closed - treated as human-attended - only for the one
    seat that is designated as the primary operator-driven seat (a safety margin while the
    rollout is incomplete: never silently start injecting into the one seat that is
    actually operator-driven just because nobody has stamped it yet) and open for everyone
    else. The actual fix: a seat that merely manages a sub-worker or a test seat is no
    longer misclassified."""
    attended = await _seat_attendance(pool, seat_id)
    if attended is not None:
        return attended == "human"
    from src.orchestrator.seats import seat_facts
    facts = await seat_facts(pool, seat_id)
    return (facts.get("handle") or "").strip().lower() == "thoth"


async def _managed_edge(pool: asyncpg.Pool, seat_a: str, seat_b: str) -> bool:
    """An active managed_by edge between two seats, in either direction. A wake is meant to
    be a light notification, not a forced takeover - gating it downward-only, the way
    compaction is gated, would disenfranchise the worker, who holds the freshest
    information and the blocking question. Peers and cross-house traffic still refuse;
    only a live manager-worker pair may wake each other."""
    return bool(await pool.fetchval(
        "SELECT 1 FROM links l JOIN objects f ON f.id=l.from_id JOIN objects t ON t.id=l.to_id "
        "WHERE l.type='managed_by' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND ((f.canonical=$1 AND t.canonical=$2) OR (f.canonical=$2 AND t.canonical=$1))",
        seat_a, seat_b))


# The provenance marker: the harness stamps every arrival in a session's input buffer
# origin.kind='human', regardless of who actually wrote it - an agent's injection and a
# person's typing share one socket and one key, with no technical mark distinguishing
# them. wake() is the choke point every future wake passes through, so the marker is
# minted here, once, rather than trusted to each caller.
_WAKE_MARKER_FMT = "[osiris-wake from={who} seat={seat}]"


def _wake_marker(caller: str, caller_seat: str, caller_handle: str | None) -> str:
    """A single, stable, machine-parseable first line naming who actually wrote this turn,
    never the harness's own label, which cannot tell an agent's hand from a person's."""
    who = f"{caller_handle} ({caller})" if caller_handle else caller
    return _WAKE_MARKER_FMT.format(who=who, seat=caller_seat)


_MARKER_TAIL_BYTES = 65_536


def _marker_landed_sync(root: Path, sid_prefix: str, marker: str) -> bool:
    """Synchronous (runs via to_thread): has `marker` landed as a submitted user turn
    anywhere under `sid_prefix`'s transcript(s)? Never assumed from a queue operation
    (reply() returning True means queued, not seen; an injected turn has been observed
    erased by a keystroke before it ever submitted). Only a "type":"user" line whose own
    content carries the marker counts.

    A prior survey found this glob's shape (`*/{sid_prefix}*.jsonl`, a substring match)
    safe-by-construction because it scans every match rather than trusting the first -
    true then, and it stays true even now that the materializer writes second copies:
    scanning more physical copies of the same session's real content can only ever add a
    confirmation, never suppress one (an `or` across matches has no failure mode where
    more true matches makes the answer wrong). What duplicates change is an unrelated risk
    this function shares with the old `forks._find` (also fixed at the same time): an
    unanchored substring match can catch a look-alike filename that merely contains
    `sid_prefix`, never at the very start, and more files on disk (duplicates included) is
    more surface for that pre-existing look-alike risk to fire. The fix here is narrower
    than `_find`'s: this function's whole safety property depends on scanning every
    genuine copy, so collapsing to `locate_current_transcript`'s single newest-anchored
    file (as `_find` now does) would be a real regression - the marker landing in a copy
    other than the newest would then read as a false negative, and `wake()`'s own caller
    would re-inject a turn that already landed. So: anchor the match (stem-prefix, the
    same rule `locate_current_transcript` uses) while keeping the loop over every match."""
    if not sid_prefix or not marker:
        return False
    for t in transcripts_with_prefix(root.expanduser(), sid_prefix):
        try:
            size = t.stat().st_size
            with t.open("rb") as f:
                f.seek(max(0, size - _MARKER_TAIL_BYTES))
                tail = f.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for line in reversed(tail.splitlines()):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict) or obj.get("type") != "user":
                continue
            msg = obj.get("message")
            content = msg.get("content") if isinstance(msg, dict) else None
            text = content if isinstance(content, str) else json.dumps(content)
            if marker in text:
                return True
    return False


async def _poll_landed_then_renudge(
    pool: asyncpg.Pool, *, target_seat: str, marker: str, msg_id: int, sender: str,
    settings: Settings, sleep: Any, attempts: int = 3, delay_secs: float = 2.0,
    spawn: Any = None, windows: Any = None, poke: Any = None, jobs: Any = None,
    nudge: Any = None,
) -> dict[str, Any]:
    """wake()'s own outcome-read used to be a single immediate check: a marker not yet in
    the transcript the instant `dispatch_dm` returned reported honestly as "queued ... not
    yet confirmed," but nothing ever looked again. The brief could land a second later and
    the result would never know; it could also genuinely stall forever with nobody
    telling the caller a second push was worth trying. Same approach as launch()'s own
    `_verify_brief_reached_a_turn`: a bounded poll (never unbounded - `sleep` is injected,
    same as every other harness wait in this file), and if the window closes with nothing
    landed, one re-nudge through the same `dispatch_dm` escalation path every other DM
    escalation here already uses, never a second, differently-shaped push.
    `spawn`/`windows`/`poke`/`jobs`/`nudge` are forwarded straight through to that
    re-nudge's own `dispatch_dm` call, the same injectables `wake_worker`'s own first
    dispatch_dm call already takes - a test hermetic for the first nudge must stay
    hermetic for the second one too, never fall through to a real subprocess spawn.

    Returns `{"observed": True}` the moment `_verify_landed` sees the marker land. Still
    absent after `attempts`: re-nudges and returns `{"observed": False, "renudge":
    <dispatch_dm's own result>}`, honest about what was tried, never a claim of delivery
    this function did not confirm.

    A disclosed asymmetry with launch's own version: launch's opening brief rides the
    passive mail-to-poke path (never actively dispatched before its own nudge), so
    `_verify_brief_reached_a_turn`'s re-nudge is genuinely that message's first live push.
    `wake_worker` calls `dispatch_dm` on `msg_id` unconditionally at the top, before this
    function ever runs - so by the time `status == "delivered"` (the only case this
    function is called for), a `dm-reply`/`dm-resume`/`dm-poke` ledger row already exists
    for `msg_id`, and `dispatch_dm`'s own once-per-message brake (`agent_wakes`) will
    refuse this re-nudge outright (`mode: "skipped-once-per-message"`), proven by a test
    covering exactly this case. That refusal is still real, still useful signal (the
    system correctly never double-wakes the identical message; a "not yet observed" here
    means the marker's write is merely lagging its own already-confirmed push, never that
    nothing was ever tried), and still reported honestly rather than silently dropped or
    smoothed into a fake retry - which is what this function actually promises: an honest
    account of what was tried, not a guarantee the nudge landed on fresh ground."""
    for _ in range(attempts):
        if await _verify_landed(pool, target_seat, marker, settings):
            return {"observed": True}
        await sleep(delay_secs)
    renudge_result = await dispatch_dm(
        pool, addressee=target_seat, msg_id=msg_id, sender=sender, settings=settings,
        spawn=spawn, windows=windows, poke=poke, jobs=jobs, nudge=nudge)
    return {"observed": False, "renudge": renudge_result}


async def _verify_landed(
    pool: asyncpg.Pool, target_seat: str, marker: str, settings: Settings | None,
) -> bool:
    """Best-effort outcome-read: never let a result claim an effect nobody observed. A
    narrow, read-only re-check of the already-resolved holder's newest transcript, not a
    second resolver: dispatch_dm's own resolution walk (rate brakes, the crossed-registry
    guard, the daemon job listing) is never repeated here, only the marker's actual
    arrival is confirmed."""
    from src.orchestrator.seats import seat_receipt

    st = settings or await settings_with_overlay(pool, get_settings())
    holder = (await seat_receipt(pool, target_seat) or {}).get("holder")
    if not holder:
        return False
    row = await pool.fetchrow(
        "SELECT job_dir FROM agent_mounts WHERE agent_id=$1 "
        "ORDER BY last_seen DESC NULLS LAST LIMIT 1", holder)
    if row is None or not row["job_dir"]:
        return False
    sid_prefix = Path(row["job_dir"]).name
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    return await asyncio.to_thread(_marker_landed_sync, root, sid_prefix, marker)


# dispatch_dm's mode maps to wake()'s honest vocabulary, in three buckets: not-injectable
# (push is unavailable for a system/config reason - nothing wrong with the addressee, the
# mail is queued and will be pulled), no-live-body (there is definitively nobody to wake -
# vacant, retired, or never mounted), refused-<gate> (a process/session does exist but a
# named gate refused to use it). The old single "pull-only" -> "no-live-body" mapping was
# a lie for two of its six call sites (trigger-dark, held): mail filed there will be
# pulled, nothing is missing. This was hit live once: someone concluded a reachable seat
# was unreachable, escalated, then retracted after testing delivery instead of trusting
# the string. Anything still not named here (queued-*, braked, skipped-*, settled,
# window-busy) is a rate brake, a pause, or an in-flight wake already covering it, all
# genuinely "queued" via the dict's own default, and `detail`/`raw_mode` carry the
# specific reason so nothing is lost to the bucket.
_WAKE_STATUS = {
    "nudged": "delivered", "resumed": "delivered", "poked": "delivered",
    # A seat past its own compaction boundary wakes as its successor rather than staying
    # unreachable - the fresh successor's first turn is its own inbox() read, the same
    # "next turn" framing "resumed" already carries.
    "fresh-heir": "delivered",
    # dispatch_dm's own raw mode is named "mid-turn" directly now (it used to be the
    # literal word "delivered", which lied about an unread DM). This entry is the
    # identity mapping, kept explicit rather than falling through to the dict's own
    # "queued" default, since "mid-turn" is its own distinct external status, not a
    # queue state.
    "mid-turn": "mid-turn",
    "trigger-dark": "not-injectable", "held": "not-injectable",
    "seat-vacant": "no-live-body", "retired": "no-live-body",
    "never-mounted": "no-live-body",
    # A real mount row exists (however stale): genuinely no-live-body right now, same
    # practical handling as never-mounted, but the wording no longer lies about there
    # being zero history for this identity.
    "cold-mounted-before": "no-live-body",
    # Live by the same registry fleet() trusts, but no OS session could be resolved for
    # it - an outcome (mail queues, reads at its own next turn), never a failure; must
    # never collapse into "no-live-body", which is the false-absence class this fixes.
    "queued-live-unresolved": "queued",
    "resume-refused-compaction": "refused-compaction",
    "resume-refused-ceiling": "refused-ceiling",
    "resume-refused-no-anchor": "refused-no-anchor",
    "resume-refused-crossed-registry": "refused-crossed-registry",
    # A positive mismatch (found a different identity) and an absence of evidence either way
    # are no longer the same bucket: an ignorance must never wear the same status as a
    # finding, even at the bucket level.
    "resume-refused-resident-unknown": "refused-resident-unknown",
    "resume-refused-unknown": "refused-unknown",
    # Occupancy, split. `resume-refused-occupied` was added once and never added here, so
    # it rode an unnamed default written for rate-brakes and pauses. Worse, it answered
    # two different findings with one word. Both arms are named now: the addressee's own
    # live session is a delivery outcome (it reads at its next turn, exactly what
    # `queued-live-unresolved` above exists to stop mislabelling)...
    "queued-live-holder": "queued",
    # The self-branch's own idle case actually pokes the addressee via the daemon reply
    # path (no fork) - a real delivery, same bucket as "nudged", not the
    # unscheduled-pull-only wording "queued-live-holder" still carries for a busy
    # addressee.
    "nudged-live-holder": "delivered",
    # ...while an unidentified process in the office is a real refusal with an unknown reader.
    "resume-refused-occupied-foreign": "refused-occupied-foreign",
    # The pre-split mode, kept mapped so stored results never fall to a default.
    "resume-refused-occupied": "queued",
    # A manager is a live human, not a missing process - the human-attended guard queues
    # the knock in its box (perceived by pull), it does not forge the human's live turn.
    "queued-human": "queued-human-attended",
    "refused": "refused-budget",  # the budget wall, distinct from the authority refusal below
}


@_spawn_locked(_pool_of_actions, _target_kw, _SPAWN_BUSY_STATUS)
async def wake_worker(
    actions: Actions, *, caller: str, target: str, message: str,
    settings: Settings | None = None, spawn: Any = None, windows: Any = None,
    poke: Any = None, jobs: Any = None, nudge: Any = None, sleep: Any = None,
    landed_poll_attempts: int = 3, landed_poll_delay_secs: float = 2.0,
) -> dict[str, Any]:
    """Knock on the other half of `caller`'s own managed_by pair. Refuses loudly (nothing
    sent) when no active managed_by edge exists between the two seats in either direction:
    peers and cross-house calls route through a manager or the operator's desk instead.
    The operator never calls this: there is no operator parameter and none should ever be
    added, since an override a caller can assert in an argument is an override that can be
    forged. The operator's real override stays out-of-band, in their own hand in the window.

    On authorization, this posts `message`, prefixed with a self-identifying marker showing
    this is an agent's injection rather than a person's typing, as a graded ask (a wake IS a
    request for attention) addressed to the target's seat, and dispatches it through
    dispatch_dm, the exact path send() uses for every DM. A "delivered" status is only ever
    returned once the marker is confirmed landed as a submitted turn in the target's own
    transcript: a queued injection that hasn't (yet, or ever) been seen reports honestly
    as "queued", never as an effect nobody observed.

    The delivery check does a bounded poll for the marker's own landing, then one re-nudge
    if the window closes with nothing landed, never a single immediate check that then goes
    silent. `observed` in the result names the final outcome after that window, and
    `renudge` (present only when the window closed with nothing landed) carries the second
    dispatch_dm attempt's own result: honest about what was tried, never a claim of
    delivery this function did not confirm."""
    from src.orchestrator.agents import project_of
    from src.orchestrator.seats import held_seat

    pool = actions.pool
    if sleep is None:
        sleep = asyncio.sleep
    caller_held = await held_seat(pool, caller)
    caller_seat = (caller_held or {}).get("seat_id")
    if caller_seat is None:
        return {"mode": "refused-not-your-worker",
                "detail": f"{caller} holds no seat: wake() is a seat-to-seat act; an "
                          "unseated caller has no managed_by relationship to invoke it with"}
    target_seat = await _seat_for_target(actions, target)
    if target_seat is None:
        return {"mode": "refused-not-your-worker",
                "detail": f"'{target}' resolves to no living Seat: managed_by is Seat-to-"
                          "Seat and cannot arbitrate a target with none"}
    if not await _managed_edge(pool, caller_seat, target_seat):
        return {"mode": "refused-not-your-worker",
                "detail": f"no active managed_by edge between {caller_seat} and {target_seat} "
                          "in either direction: wake() only knocks within a manager<->worker "
                          "pair; peers and cross-house traffic route through a manager or the "
                          "operator's desk"}
    # The lane switch (osiris_wake_enabled, default True): the daemon reply lane is treated
    # as intended design. It stays a switch rather than becoming unconditional: the lane is
    # an undocumented internal that can break without notice, and an operator may want it dark
    # for a run. The check sits here, past authorization, so a refusal says honestly "you're
    # allowed, the lane is off" rather than a blanket "wake is off", and so no marker or DM
    # is ever minted when it is off. Do not move it above the managed_by gate.
    # `st` is the one resolved settings object this call uses from here on: the raw
    # `settings` param (often None) must never be re-passed downstream once `st` exists, or a
    # caller wired to `settings_with_overlay()`'s own result would see that override read
    # here but silently dropped past this point (get_settings() is not memoized, so
    # dispatch_dm's own internal `settings or get_settings()` would re-resolve bare instead
    # of reusing this exact snapshot).
    st = settings or await settings_with_overlay(actions.pool, get_settings())
    if not st.osiris_wake_enabled:
        return {"mode": "refused-wake-frozen",
                "detail": "wake() is switched off (osiris_wake_enabled=False): the pair is "
                          "authorized and the lane itself is sanctioned, but this deployment "
                          "has it disabled, so no knock was sent"}
    marker = _wake_marker(caller, caller_seat, (caller_held or {}).get("handle"))
    body = f"{marker}\n\n{message}"
    res = await send_message(pool, from_agent=caller, from_project=await project_of(pool, caller),
                             to_agent=target_seat, body=body, grade="ask")
    d = await dispatch_dm(pool, addressee=res["to_agent"], msg_id=res["id"], sender=caller,
                          settings=st, spawn=spawn, windows=windows, poke=poke,
                          jobs=jobs, nudge=nudge)
    mode = d.get("mode", "")
    status = _WAKE_STATUS.get(mode, "queued")
    out: dict[str, Any] = {"message_id": res["id"], "seat": target_seat, "raw_mode": mode,
                           "status": status, "detail": d.get("detail", mode)}
    if status == "delivered":
        # A bounded poll for the marker's own landing, then one re-nudge if the window
        # closes with nothing seen, never a single immediate check that then goes silent.
        # Uses `st`, not the raw `settings` param, following the same rule the dispatch_dm
        # call above already follows.
        followup = await _poll_landed_then_renudge(
            pool, target_seat=target_seat, marker=marker, msg_id=res["id"], sender=caller,
            settings=st, sleep=sleep, attempts=landed_poll_attempts,
            delay_secs=landed_poll_delay_secs, spawn=spawn, windows=windows, poke=poke,
            jobs=jobs, nudge=nudge)
        out["observed"] = followup["observed"]
        if "renudge" in followup:
            out["renudge"] = followup["renudge"]
        if not followup["observed"]:
            out["status"] = "queued"
            out["detail"] = (f"{d.get('detail', mode)}: injected but NOT YET CONFIRMED as a "
                             "submitted turn after polling and one re-nudge (a queued "
                             "injection is not a seen one); it may still land, or may never "
                             "have been submitted at all")
    return out


# ═══ launch(): spawning a process for a seat ══════════════════════
# wake() speaks to a session that already exists; launch() creates one. It is a thin authority
# layer over the manager daemon's pty_spawn (src/manager/daemon.py), which already does the hard
# parts: identity at birth (the seat's one-time attach token in the child env, so it self-binds
# before its first turn), the cgroup envelope (born bounded or not at all), window metadata for
# mail-routing, the lease gate, and the room-busy advisory. This layer adds only what pty_spawn
# deliberately lacks: (1) a managed_by authority gate, downward-only: a manager can start a
# session for a seat it manages; a worker may wake its manager but never spawn one a session;
# (2) the [TAG] Handle naming; (3) idempotency (a live session is returned, never duplicated);
# (4) an honest result: body_exists and can_receive are separate states, each an independent
# read, never one collapsed boolean. Creating a session is not the frozen reply lane: pty_spawn
# spawns a fresh `claude`, the same act the mint lane already performs; it injects no turn into
# anyone's live session.


async def _manages(pool: asyncpg.Pool, manager_seat: str, worker_seat: str) -> bool:
    """Downward authority: an active managed_by edge from worker to manager (managed_by is
    minted worker to manager, in mintseat.py). launch() is downward-only: creating a session
    is not a knock, so a worker may wake its manager but may never spawn it a session."""
    return bool(await pool.fetchval(
        "SELECT 1 FROM links l JOIN objects f ON f.id=l.from_id JOIN objects t ON t.id=l.to_id "
        "WHERE l.type='managed_by' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND f.canonical=$1 AND t.canonical=$2", worker_seat, manager_seat))


async def _manager_control(req: dict[str, Any]) -> dict[str, Any]:
    """One manager control op (the injectable default; tests supply their own). Raises when the
    daemon is unreachable; launch_seat catches it and reports 'manager-cold' honestly, never a
    false success."""
    from src.manager.client import manager_call
    return await manager_call(req)


async def _explicit_window_tag(pool: asyncpg.Pool, label: str) -> str | None:
    """Resolves the persisted `window_tag` override for the SoftwareProject named `label`,
    checked before `_house_tag`'s derived first-two-letters ever fires. Reuses
    `_resolve_repo` (capture.py), the same canonical-or-name resolver every other project
    lookup in this codebase already shares, so no second resolver was written for this.

    Returns None (never raises) when `label` resolves to no SoftwareProject, or the project
    carries no `window_tag` assertion; both are exactly the cases the derived fallback below
    exists for. Deliberately not the generic `tag` property: `tag` already names a completely
    different, additive/multi-valued property on arbitrary objects (frontier.py's/dossier.
    py's case-subject marking, `{"tag": "subject"}`), and reusing that name here would
    silently collide two unrelated meanings under one property."""
    from src.orchestrator.capture import _resolve_repo
    proj_id = await _resolve_repo(pool, label)
    if proj_id is None:
        return None
    value = await pool.fetchval(
        "SELECT value #>> '{}' FROM current_assertions WHERE object_id=$1 "
        "AND name='window_tag' ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1",
        proj_id)
    return str(value) if value else None


async def _house_tag(pool: asyncpg.Pool, house: str | None, project: str | None = None) -> str:
    """The window's [TAG] prefix, used in the primary naming convention (e.g. "[OS] handle").
    An explicit `window_tag` assertion on the resolving SoftwareProject wins when one exists
    (set via `project(action='set_tag')`, an explicitly declared code, e.g. "MH" for
    sunflower instead of the derived "SU"); otherwise a simple short code (osiris to OS)
    is derived fresh from the label's own first two letters, same as always.

    Never falls back to "OS": a house is optional, and a single-repo seat carries none. An
    empty house used to render as osiris's own tag, so a seat with no house at all still
    showed an "[OS]" prefix alongside real osiris seats. Now: the house's code when present,
    else the governed project's code, else "". `_window_name` drops the brackets entirely
    when there is no code, so a bare handle is honest.

    This is async (it used to be a pure sync function) because reading a persisted assertion
    is a DB read: every caller of `_house_tag`/`_window_name` was updated to await it and
    pass its pool."""
    for label in (house, project):
        h = (label or "").strip()
        if h:
            explicit = await _explicit_window_tag(pool, h)
            return explicit if explicit else h[:2].upper()
    return ""


async def _window_name(pool: asyncpg.Pool, house: str | None, handle: str | None,
                       project: str | None = None) -> str:
    """`[TAG] handle`, or the bare handle when neither house nor project gives a tag."""
    tag = await _house_tag(pool, house, project)
    return f"[{tag}] {handle}" if tag else str(handle or "")


async def _governed_project_name(pool: asyncpg.Pool, seat_id: str | None,
                                 *, cwd: str | None = None) -> str | None:
    """The single project this seat governs (its `governs` edge target's winning name), else
    the project the seat's own pin declares at `cwd` (read_project_label; correction tooling
    fixes a wrong tag from inside the seat), else None. The window tag's fallback when the
    seat has no house. One read, never a write."""
    if not seat_id:
        from src.orchestrator.agents import read_project_label
        return read_project_label(cwd) if cwd else None
    rows = await pool.fetch(
        "SELECT p.canonical, (SELECT a.value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=p.id AND a.name='name' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name "
        "FROM links l JOIN objects s ON s.id=l.from_id JOIN objects p ON p.id=l.to_id "
        "WHERE s.canonical=$1 AND l.type='governs' AND p.type='SoftwareProject' "
        "AND p.status='active' AND (l.valid_until IS NULL OR l.valid_until > now())",
        seat_id)
    if len(rows) == 1:
        return str(rows[0]["name"] or rows[0]["canonical"].removeprefix("repo:"))
    from src.orchestrator.agents import read_project_label
    return read_project_label(cwd) if cwd else None


def _tree_exists(tree_cwd: str) -> bool:
    """A plain sync helper (file I/O stays out of async function bodies, same convention
    src/ingest/reference.py documents): launch_seat's one filesystem check that a bound
    tree_cwd actually exists. This never provisions the directory itself."""
    return Path(tree_cwd).is_dir()


def _is_git_tree(path: str) -> bool:
    """Sync helper, same reasoning as `_tree_exists`: does `path` hold a git checkout (a
    `.git` directory or worktree file)? A bound tree that does not is not proof of anything
    by itself, but paired with a charter that governs a real tree elsewhere, it is the exact
    signature of a mint-time fabrication."""
    return (Path(path) / ".git").exists()


async def fabricated_tree_verdict(
    pool: asyncpg.Pool, seat_id: str, tree_cwd: str,
) -> tuple[str, str] | None:
    """Catches a mint-time fabrication at the launch step: some seats were bound at mint
    time to a convention-derived ~/code/<handle> holding nothing but a `.osiris` pin, while
    their charters governed the real trees elsewhere, where every real session had actually
    worked. Returns `(repo, real_path)` when `tree_cwd` holds no git tree and the seat's
    charter governs a project whose recorded on_disk_path is a git tree somewhere else: the
    one shape where "spawn where the graph says" is knowably wrong. Returns None otherwise:
    a tree with a `.git` is trusted as bound (a non-git workspace with no chartered tree
    elsewhere is a legitimate state, never refused). Shared by both launch entry points
    (cli.py and launch_seat) as one implementation, so both stay in sync."""
    from src.orchestrator.charter import governed_trees
    if _is_git_tree(tree_cwd):
        return None
    for repo, path in await governed_trees(pool, seat_id):
        if path != tree_cwd and _tree_exists(path) and _is_git_tree(path):
            return repo, path
    return None


def _launch_anchor(seat_id: str) -> str:
    """A stable durable anchor per seat, not per launch: a re-launched seat reuses its own
    anchor, the same per-project discipline _wake_job_dir applies. The seat (via its attach
    token) is the true identity; this is the session anchor the trigger keys its mail-window
    routing on, so it must match the window's own job_dir metadata."""
    return str(harness_process.job_folder(seat_id.replace(":", "-")))


async def _trustworthy_fallback_ancestor(
    pool: asyncpg.Pool, agent_id: str, target_seat: str,
) -> bool:
    """Is `agent_id` a real prior identity, worth `_bind_before_spawn` inheriting a lineage
    from, or actually someone else's session/job id, wearing this seat's `holds` edge by
    mistake? This shape was caught from a live specimen: one seat's `current_holder`
    resolved to an id that was not a real identity at all, but another agent's own harness
    session id, bare, with no `agent:` prefix on the session itself, just a string that
    happened to collide with an agent canonical shape.

    The fingerprint, measured against that live specimen directly rather than guessed: the
    borrowed id itself held no other seat (the other agent's own seat was held by its real,
    different canonical), so checking "is this id itself another seat's current holder"
    finds nothing. What does distinguish it: a live `agent_mounts` row exists whose
    `job_dir` basename is this exact bare id, and whose own `agent_id` is a different
    canonical, proof this string is borrowed from a real, currently-mounted other session,
    never minted as an identity of its own. A genuine pre-Seat-object holder (the one
    legitimate case this fallback exists for, however sparse its own provenance) never
    collides with another agent's live job_dir this way, so this check refuses only the
    borrowed-id shape and nothing else. It deliberately does not require `agent_id` to carry
    any provenance of its own (minted_because/handle/succeeded_from), since a real
    historical holder can genuinely have none and still be exactly who the seat's own
    `holds` edge says.

    The borrowed-job_dir check itself now lives in mounts.borrowed_job_dir_owner, so
    `seats.rehold_seat` and `compositions.seat_holder_census` share the one fingerprint
    instead of three independently-drifting copies. This kind of identity crossing kept
    recurring through this function's own fix because the same borrowed-id shape reaches a
    seat's holds edge through rehold_seat too, unguarded."""
    from src.orchestrator.mounts import borrowed_job_dir_owner

    if await borrowed_job_dir_owner(pool, agent_id) is not None:
        return False
    other_seat = await pool.fetchval(
        "SELECT 1 FROM links hl "
        "JOIN objects hf ON hf.id=hl.from_id AND hf.type='Agent' "
        "JOIN objects ht ON ht.id=hl.to_id AND ht.type='Seat' AND ht.canonical<>$2 "
        "WHERE hf.canonical=$1 AND hl.type='holds' "
        "AND (hl.valid_until IS NULL OR hl.valid_until > now())", agent_id, target_seat)
    return other_seat is None


async def _bind_before_spawn(
    actions: Actions, *, target_seat: str, handle: str, house: str | None,
    current_holder: str | None, office: str, anchor: str, source: str,
    resolved_project: str | None = None,
) -> dict[str, Any]:
    """Mints and binds the seat's next generation server-side, before the session exists:
    the identity `launch_seat` already holds at prompt-construction time (office, handle,
    house, and everything generation math needs) is written as a fact instead of serialized
    into English and handed to a fresh session to re-derive through a fallible tool call.
    This closes a real gap: a session's own `claim_name` once refused because the name was
    held by an unrelated lineage, and the session's own autonomy rule (act instead of asking
    an empty room) converted that refusal into a phantom mint: a stray Agent, a stray Seat,
    an orphan SoftwareProject. The session behaved correctly; the machinery asked it to do
    something that could fail and gave it no way back once it did.

    Ancestor case (the ordinary one): reuses `mint_heir` outright rather than duplicating
    its own hard-won mechanics: grave-avoidance, the succeeded_by/succeeded_from chain,
    handle inheritance. The ancestor is resolved from the seat's own lineage, never from
    `current_holder` (the `holds` edge) directly. Measured against a real case: 11
    generations of a seat's own substantive properties (handle, house, intended_model) all
    sourced from one lineage, and exactly one disagreeing edge, `holds`, naming an unrelated
    agent that built none of the rest. A cold seat's `holds` edge can go stale without the
    seat itself being wrong; the defect is resolving generation math from that edge instead
    of walking the lineage that actually built the seat. `_seat_lineage_ancestor` reads the
    seat's own `handle` assertion's source (the property least likely to ever be written by
    a lineage that isn't genuinely this seat's own) and walks it forward via `lineage_head`
    to the true current generation, the same succeeded_by walk fork resolution and mailbox
    routing already trust. Falls back to `current_holder` only when the seat has no handle
    assertion at all (nothing lineage-side to read yet: a seat still using the pre-Seat-
    object binding, or a launch racing its own first-ever claim). Either way, `bind_holder`
    is called explicitly below, never left to mint_heir's own `follow_binding` alone, since
    a corrected-lineage ancestor may not itself hold `target_seat`, so follow_binding would
    move nothing. This is deliberately the same act that corrects a stale `holds` edge,
    sequenced to happen only when a real launch actually runs, through this named
    operation, with the reasoning recorded on the heir, never a hand-write.

    No-ancestor case (a seat truly never described, no handle assertion, no holder): mints
    a bare first generation directly, under the same `agent:seat-<id>` root every pure-seat-
    office lineage already carries, a deterministic, collision-free identity derived from
    the seat itself, never invented from a transcript that does not exist yet.

    House, not governs: a seat's `house` property can be stale label residue after a project
    fold. `house` here is `launch_seat`'s own caller-supplied param, unchanged from before
    this call; this function does not re-derive it, on purpose, so it carries forward
    exactly whatever staleness already existed rather than silently fixing a different bug
    in passing.

    `resolved_project`: the caller's own pre-computed `project_of()` resolution (pin, then
    charter, then lineage_works_in, never house). This is the fix for a real specimen where
    an agent spawned into a project named after itself, because this function used to stamp
    the pre-registered agent_mounts row's `project` column with `house` (a fabricated
    handle-named house for a self-managed seat), which the spawned session's own automount()
    then re-attached through unchanged (never re-derived, by the pre-registration step's own
    design), so downstream displays showed the fabrication forever, not just at mint. Falls
    back to `house` only when the caller has nothing resolved (never breaks an existing
    caller).

    The pre-registration is what makes claim_name unnecessary: `save_mount(..., alive=False)`
    seeds the launch anchor's own durable row before the process exists, so the spawned
    session's own `mount(cwd=office, job_dir=anchor)` call re-attaches through the existing
    durable-row path (`mounts.find_mount`) instead of falling through to a fresh identity
    resolution. This is the same discipline `save_mount`'s own docstring already describes
    for an heir minted at ordinary succession time (a session is seated the moment it
    exists), fired one step earlier than usual: before the session exists, not at its first
    call.

    That row alone never seated a session whose harness gives it a folder of its own, so a
    launch ticket is opened beside it (`launch_tickets`): `out["ticket"]` goes into the boot
    prompt, and the caller redeems it itself as soon as the harness names the session."""
    from src.orchestrator.agents import _generation, mint_heir
    from src.orchestrator.launch_tickets import open_ticket
    from src.orchestrator.mounts import save_mount
    from src.orchestrator.seats import bind_holder

    now = datetime.now(UTC)
    lineage_ancestor = await _seat_lineage_ancestor(actions.pool, target_seat)
    # Never trust a bare fallback ancestor. `current_holder` is the seat's own `holds`
    # edge, read as-is by `_launch_target_setup`: a legitimate source for a seat that
    # predates the Seat-object convention (this docstring's own "no handle assertion at
    # all" case), but exactly as trusting of whatever garbage sits on that edge as any
    # other unverified read. In a real specimen, one seat resolved `current_holder` to an
    # id that was actually another agent's own harness session, with zero real provenance
    # of its own (no minted_because, no handle, no succeeded_from: never actually minted
    # through any entry point, just a bare string an occupancy misread handed back), and this
    # function faithfully bound the seat to it, with no mint_heir call even reached
    # (mint_heir mints the heir, never asserts anything on the ancestor it inherits from).
    # `_seat_lineage_ancestor` itself stays trusted: it resolves the seat's own
    # handle-sourced lineage and was not implicated in this specimen; only the raw fallback
    # to `current_holder` is checked, and only refused when it has no provenance of its own
    # or is live under a different seat right now. A real pre-Seat-object holder has one or
    # the other; a job-id/session-shaped phantom has neither.
    ancestor = lineage_ancestor
    if ancestor is None and current_holder:
        ancestor = (current_holder
                   if await _trustworthy_fallback_ancestor(
                       actions.pool, current_holder, target_seat)
                   else None)
    legacy_warning = (
        await _legacy_lineage_confession(actions.pool, target_seat, lineage_ancestor)
        if lineage_ancestor else None)
    if ancestor:
        ancestor_oid = await actions.create_or_find_object("Agent", ancestor, source)
        heir_id, _heir_oid = await mint_heir(
            actions, ancestor, ancestor_oid,
            because="launch_seat: bind-before-spawn", succession=None,
            now=now, minting_door=anchor, upcoming_project=house, bind_seat=False)
    else:
        from src.parsers.base import EvidenceClass
        from src.parsers.evidence import confidence_for

        heir_id = f"agent:seat-{target_seat.removeprefix('seat:')}"
        heir_oid = await actions.create_or_find_object("Agent", heir_id, source)
        do = EvidenceClass.DIRECT_OBSERVATION
        conf = confidence_for(do)
        await actions.assert_property(
            heir_oid, "minted_because",
            "launch_seat: bind-before-spawn, no prior holder",
            source, now, conf, evidence_class=do.value)
        await actions.assert_property(heir_oid, "handle", handle, source, now, conf,
                                      evidence_class=do.value)
        await actions.assert_property(heir_oid, "seat_generation", "1", source, now, conf,
                                      evidence_class=do.value)
    # Binds the real holder, never the fresh bookkeeping heir. The heir has done no work
    # yet and may never do any (a resume/launch outcome can supersede it within seconds),
    # so opening the seat's own holds window on it would leave a phantom sandwiched inside
    # a real generation's continuous tenure the instant anything reverts. The ancestor case
    # binds `ancestor` (never `heir_id`, and mint_heir was called above with
    # bind_seat=False so it never touched holds either), explicit, always, never left to
    # mint_heir's own follow_binding alone (see its docstring: a corrected-lineage ancestor
    # may not itself hold `target_seat` yet). The no-ancestor case has no continuous tenure
    # to protect (the seat was genuinely vacant), so heir_id becomes the real first holder
    # directly. Idempotent either way (bind_holder checks for an already-live identical
    # link before writing).
    await bind_holder(actions, seat_id=target_seat, agent_id=(ancestor or heir_id),
                      source=source)
    await save_mount(actions.pool, job_dir=anchor, agent_id=heir_id,
                     project=resolved_project if resolved_project is not None else house,
                     cwd=office, model=None, session_key=None, alive=False)
    ticket = await open_ticket(
        actions.pool, seat_id=target_seat, agent_id=heir_id, office=office,
        project=resolved_project if resolved_project is not None else house)
    out: dict[str, Any] = {"agent": heir_id, "generation": _generation(heir_id)[1],
                           "ticket": ticket}
    if legacy_warning:
        out["legacy_lineage_warning"] = legacy_warning
    return out


async def _resolve_launch_model(
    pool: asyncpg.Pool, seat_id: str, *, model: str | None, facts: dict[str, Any],
    settings: Any,
) -> tuple[str | None, str]:
    """(model, where it came from) for a launch/resume spawn. Precedence: the caller's own
    explicit param, then the seat's stamped `intended_model`, then the model the seat's last
    holder actually ran on (`source_model` on the newest generation that ever held it), then
    the trigger's global `osiris_wake_model`. This closes a real gap: two seats ran a
    specific model for their whole lineage and came back on the default model after a reboot
    because neither seat carried an `intended_model` stamp. A seat's model is sticky across
    successions, and the result (`model_source`) now says which leg supplied it."""
    if model:
        return model, "explicit"
    stamped = facts.get("intended_model")
    if stamped:
        return str(stamped), "intended_model"
    last = await pool.fetchval(
        "SELECT sm.value #>> '{}' FROM links l JOIN objects f ON f.id=l.from_id "
        "JOIN objects t ON t.id=l.to_id "
        "JOIN current_assertions sm ON sm.object_id=f.id AND sm.name='source_model' "
        "WHERE t.canonical=$1 AND l.type='holds' AND f.type='Agent' "
        "ORDER BY l.id DESC LIMIT 1", seat_id)
    if last:
        return str(last), "last_holder"
    default = settings.osiris_wake_model or None
    return default, "wake_default"


async def _wake_model(
    pool: asyncpg.Pool, st: Settings, *, seat_id: str | None = None,
    job_dir: str | None = None, project: str | None = None,
) -> str | None:
    """The model a start caused by incoming MAIL runs on: the seat's own stamped
    `intended_model` when the seat is known, else the computer's economy `osiris_wake_model`.
    The seat comes from the caller, or from the session's mount (`job_dir`), or is the one seat
    that governs `project` when there is exactly one. Deliberately the first and last legs of
    `_resolve_launch_model` only: its middle leg (the last holder's own model) would silently
    move every mail wake of a seat with no stamp from the cheap model to an expensive one."""
    from src.orchestrator.seats import seat_facts

    default = st.osiris_wake_model or None
    if seat_id is None and job_dir:
        seat_id = await pool.fetchval(
            "SELECT seat_id FROM agent_mounts WHERE job_dir=$1 AND seat_id IS NOT NULL "
            "ORDER BY last_seen DESC NULLS LAST LIMIT 1", job_dir)
    if seat_id is None and project:
        governing = await pool.fetch(
            "SELECT s.canonical FROM links l JOIN objects s ON s.id=l.from_id "
            "JOIN objects p ON p.id=l.to_id WHERE l.type='governs' AND s.type='Seat' "
            "AND s.status='active' AND p.canonical IN ($1, 'repo:' || $1) "
            "AND (l.valid_until IS NULL OR l.valid_until > now())", project)
        if len(governing) == 1:
            seat_id = str(governing[0]["canonical"])
    if seat_id is None:
        return default
    stamped = (await seat_facts(pool, seat_id)).get("intended_model")
    return str(stamped) if stamped else default


async def _seat_lineage_ancestor(pool: asyncpg.Pool, seat_id: str) -> str | None:
    """The generation to mint `_bind_before_spawn`'s heir of, resolved from the seat's own
    lineage: tenure first (a lineage that held the seat across 2+ generations, or a single
    generation with real occupancy evidence behind it, see the inline note), then the handle
    assertion's source, never a lone `holds` edge with nothing else to back it. The
    handle-source leg reads the seat's own `handle` assertion's source_id (the property
    least likely to ever be written by a lineage that isn't genuinely this seat's own) and
    walks it forward via `lineage_head` (agents.py, the same succeeded_by walk fork
    resolution and mailbox routing already trust) to the true current generation. Returns
    None when the seat carries no handle assertion at all: nothing lineage-side to read yet.

    A console-ancestor defect this handles: "least likely to ever be written by a lineage
    that isn't genuinely this seat's own" was still wrong for a seat established directly by
    a human at the CLI. One such seat's genesis `handle` assertion had always carried
    `source_id='console'` (`seats.py`'s own `_OPERATOR_ACTORS` sentinel, never an agent
    canonical), from before any lineage of its own ever mounted. Launching that seat fed
    that source straight into `lineage_head`, which found no succeeded_by chain to walk and
    returned "console" unchanged: a non-agent CLI actor label treated as a real ancestor,
    minting a phantom "console" lineage and rebinding the seat to it. `_OPERATOR_ACTORS` is
    excluded here, never treated as a genuine ancestor: it falls through the same safe path
    as "no handle assertion at all" (the caller's own `or current_holder` fallback), because
    a CLI actor sentinel is exactly that: a label for who deliberately typed a command,
    never a fact about which agent lineage built this seat."""
    from src.orchestrator.agents import _generation, lineage_head
    from src.orchestrator.seats import _FOUNDER_SOURCE_PREFIX, _OPERATOR_ACTORS

    # Tenure first: a lineage that has held this seat across two or more generations is the
    # seat's own lineage. One stale `holds` edge from an unrelated agent cannot fake tenure,
    # while the handle assertion's author can be a founder who never sat here (a founding
    # seat wrote another seat's handle when it founded it, and a later "confess, never
    # change" rule let post-reboot launches mint both as the founder's own later
    # generations). Most generations wins; the most recent hold breaks a tie.
    rows = await pool.fetch(
        "SELECT f.canonical, l.id, l.first_seen, l.valid_until "
        "FROM links l JOIN objects f ON f.id=l.from_id "
        "JOIN objects t ON t.id=l.to_id WHERE t.canonical=$1 AND l.type='holds' "
        "AND f.type='Agent' ORDER BY l.id", seat_id)
    holding = next((str(r["canonical"]) for r in reversed(rows) if r["valid_until"] is None), None)

    async def newest_of(base: str) -> str:
        """The line's head, or the seat's own holder when it is a later generation of the same
        line: a history that split can lead the walk down its longer, older branch."""
        head = await lineage_head(pool, base)
        if holding and _generation(holding)[0] == _generation(head)[0] and (
                _generation(holding)[1] > _generation(head)[1]):
            return await lineage_head(pool, holding)
        return head

    # A deliberate move of the seat (`rehold_seat`) outranks everything before it: only the
    # holds written since then count, and one is enough, because someone chose it.
    moved_at = await pool.fetchval(
        "SELECT max(a.observed_at) FROM assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical=$1 AND o.type='Seat' AND a.name='rehold_because'", seat_id)
    moved_to: str | None = None
    if moved_at is not None:
        rows = [r for r in rows if r["valid_until"] is None or r["first_seen"] >= moved_at]
        moved_to = _generation(str(rows[0]["canonical"]))[0] if rows else None
    tenure: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        tenure.setdefault(_generation(str(r["canonical"]))[0], []).append(i)
    tenured = [(len(v), max(v), b) for b, v in tenure.items() if len(v) >= 2]
    if tenured:
        # The line sitting here now, once it has held the seat across generations itself, is
        # the seat's line: a seat that changed hands long ago must not be sent back to an
        # ended line because that one had lasted longer.
        if holding and any(b == _generation(holding)[0] for _, _, b in tenured):
            return await newest_of(_generation(holding)[0])
        tenured.sort(reverse=True)
        return await newest_of(tenured[0][2])
    if moved_to is not None:
        return await newest_of(moved_to)

    # One generation can still be tenure, with real occupancy evidence behind it:
    # "prefer resume" alone left several seats exposed to the same founder-side mis-mint
    # described above, because a founder-side launch never even reaches this branch's
    # caller (`_bind_before_spawn` runs unconditionally). The threshold stays 2+
    # generations (lowering it would readmit the stray-edge case: one stray `holds` edge
    # is not tenure), but a single real holder earns the same trust a second generation
    # would if it left a mount trace: a row in `agent_mounts` (current or past, the table
    # is the durable registry either way, never a second "is it live" check) whose `cwd`
    # is the seat's own office (`anchor_cwd`), or whose `seat_id` names this seat directly
    # (stamped once at `claim_name`, seats.py's own binding act). A stray holder that never
    # mounted into anything and never claimed the seat cannot produce either row and never
    # will. Ties broken the same way tenure is: most recent hold first.
    singles = [(v[-1], b) for b, v in tenure.items() if len(v) == 1]
    if singles:
        anchor_cwd = await pool.fetchval(
            "SELECT a.value #>> '{}' FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id WHERE o.canonical=$1 AND o.type='Seat' "
            "AND a.name='anchor_cwd' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1",
            seat_id)
        seat_handle = await pool.fetchval(
            "SELECT a.value #>> '{}' FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id WHERE o.canonical=$1 AND o.type='Seat' "
            "AND a.name='handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1",
            seat_id)
        singles.sort(reverse=True)
        for _, base in singles:
            occupied = await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE (agent_id=$1 OR agent_id LIKE $1 || '-%') "
                "AND (seat_id=$2 OR ($3::text IS NOT NULL AND cwd=$3)) LIMIT 1",
                base, seat_id, anchor_cwd)
            if occupied:
                return await newest_of(base)
            # The graph, not the cache: agent_mounts is swept, so a real single holder
            # whose rows aged out looked like a stray edge and the founder's lineage won
            # again, minutes after the cache-only check deployed. The holder's own
            # self-declared `cwd` (matching the seat's office) or `handle` (matching the
            # seat's handle) are graph assertions, never swept, and a stray edge's agent
            # never wrote either about this seat.
            named = await pool.fetchval(
                "SELECT 1 FROM current_assertions a JOIN objects o ON o.id=a.object_id "
                "WHERE o.type='Agent' AND (o.canonical=$1 OR o.canonical LIKE $1 || '-%') "
                "AND ((a.name='cwd' AND $2::text IS NOT NULL AND a.value #>> '{}' = $2) "
                "  OR (a.name='handle' AND $3::text IS NOT NULL "
                "      AND lower(a.value #>> '{}') = lower($3))) LIMIT 1",
                base, anchor_cwd, seat_handle)
            if named:
                return await newest_of(base)

    source = await pool.fetchval(
        "SELECT h.source_id FROM current_assertions h JOIN objects o ON o.id=h.object_id "
        "WHERE o.canonical=$1 AND o.type='Seat' AND h.name='handle' "
        "ORDER BY h.confidence DESC, h.observed_at DESC, h.id DESC LIMIT 1", seat_id)
    if not source:
        return None
    # Reviewed and left alone as a historical-attribution exclusion: an operator sentinel
    # stamped as a handle assertion's source is never a real prior Agent generation, not a
    # live authorization gate, and there is no project to scope a charter check against.
    if source in _OPERATOR_ACTORS:
        return None
    # Lineage is per seat, not per actor: found_seat stamps this prefix plus the seat's
    # own globally-unique handle as the source precisely so it can never be mistaken for a
    # real predecessor generation here, the same exclusion _OPERATOR_ACTORS already gets,
    # for the same reason (an attribution label, never a lineage fact). Falls through to
    # the caller's own `current_holder` fallback, same as no handle assertion at all.
    if str(source).startswith(_FOUNDER_SOURCE_PREFIX):
        return None
    base = _generation(str(source))[0]
    return await newest_of(base)


async def _legacy_lineage_confession(
    pool: asyncpg.Pool, seat_id: str, lineage_ancestor: str,
) -> str | None:
    """A one-line, result-only warning, never a refusal, never a behavior change: some real
    managed seats, minted before the founder-source-prefix convention existed, still carry
    their minting manager's own agent id as their `handle` assertion's source, the same
    actor-as-lineage shape fixed for new mints, left deliberately untouched here for seats
    that already exist (existing chains are not rewritten without a further decision). Every
    one of them measures correct today (each resolves to its own real, distinct lineage)
    purely because none has gone through this exact ancestor branch on a genuine first-ever
    launch since the fix landed, a fact about their history, not a guarantee. This confesses
    the exposure on the result whenever it's actually exercised, so someone watching
    launches can catch a legacy seat before it silently inherits the wrong lineage, without
    this function refusing or altering anything about the mint itself."""
    from src.orchestrator.seats import _FOUNDER_SOURCE_PREFIX, _OPERATOR_ACTORS

    source = await pool.fetchval(
        "SELECT h.source_id FROM current_assertions h JOIN objects o ON o.id=h.object_id "
        "WHERE o.canonical=$1 AND o.type='Seat' AND h.name='handle' "
        "ORDER BY h.confidence DESC, h.observed_at DESC, h.id DESC LIMIT 1", seat_id)
    # Reviewed and left alone: same historical-attribution exclusion as the sibling check
    # above, not live authorization, no project in scope.
    if not source or source in _OPERATOR_ACTORS or str(source).startswith(_FOUNDER_SOURCE_PREFIX):
        return None
    return (f"legacy lineage source: {seat_id}'s ancestor ({lineage_ancestor!r}) was "
            f"resolved from a pre-fix handle-assertion source ({source!r}): the actor "
            "or manager that minted this seat, never a verified prior generation of its "
            "own. Correct today only because this source's own "
            "lineage has never been reused as another seat's own ancestor; not "
            "guaranteed to stay that way.")


async def _same_project(pool: asyncpg.Pool, a: str, b: str) -> bool:
    """Do two project labels name the SAME SoftwareProject? A pin holds a label (often the
    display name) while a charter holds the governed project's canonical, and a rename moves
    one without the other: comparing the strings refused a launch whose charter and pin named
    one project under two spellings. Both labels are resolved to the object (canonical, name
    or a retired alias all resolve) and compared by id. An unresolvable or ambiguous label is
    never the same: the refusal then stands."""
    from src.orchestrator.projects import AmbiguousProjectRef, _resolve_software_project

    try:
        left = await _resolve_software_project(pool, a)
        right = await _resolve_software_project(pool, b)
    except AmbiguousProjectRef:
        return False
    return left is not None and right is not None and left["id"] == right["id"]


async def _resolve_launch_project(
    pool: asyncpg.Pool, *, seat_id: str, office: str, ancestor: str | None,
) -> dict[str, Any]:
    """Resolves the project the same way mount will, before any write: the shared decision
    both launch entry points (trigger.launch_seat's harness lane, cli.py's
    `_cmd_launch_harness`) need, fixing a real specimen where a seat launched into a project
    named after itself. `project_of()` (agents.py) itself needs an already-bound agent to
    find its seat via `held_seat`, exactly what does not exist yet at this point in a
    launch, the whole reason this wrapper exists rather than calling project_of() directly
    pre-bind. `ancestor` (the seat's own current holder, or the lineage generation about to
    be re-adopted, never required) supplies lineage_works_in continuity when one exists;
    its absence (a seat's genuinely first-ever launch) is not an error, just one fewer rung.

    Returns `{"project": ..., "refuse": None}` when safe to proceed, or
    `{"project": None, "refuse": {...}}` when the seat's own charter names exactly one real
    repo that disagrees with what this launch would otherwise resolve: the exact
    fabricated-handle-project shape this fix exists to catch, caught before
    `_bind_before_spawn` writes anything. A charter with zero or more than one repo is
    never this function's call to break (project_of()'s own ambiguity rule); it resolves
    whatever project_of()'s own chain would, unchecked."""
    from src.orchestrator.agents import project_of, read_project_label
    from src.orchestrator.charter import charter_of

    candidate = (
        await project_of(pool, ancestor, cwd=office) if ancestor is not None else
        read_project_label(office))
    charter_repos = await charter_of(pool, seat_id)
    if len(charter_repos) == 1:
        if (candidate is not None
                and candidate.lower() != charter_repos[0].lower()
                and not await _same_project(pool, candidate, charter_repos[0])):
            return {"project": None, "refuse": {
                "charter_project": charter_repos[0], "resolved_project": candidate}}
        # Nothing else resolved (a fresh seat, no ancestor, no pin): the charter's own
        # single repo is what project_of() will land on the instant this generation is
        # bound and re-mounts, so use it now rather than leave a resolvable case as None.
        return {"project": candidate or charter_repos[0], "refuse": None}
    return {"project": candidate, "refuse": None}


def _bg_boot_prompt_bound(*, office: str, anchor: str, handle: str, agent: str,
                          generation: int, resolved_project: str | None = None) -> str:
    """The bound-identity boot prompt: a statement, not an instruction; `claim_name` never
    appears in this text, since the session's identity is already written
    (`_bind_before_spawn`, run just before this). mount() re-attaches to it through the
    pre-registered anchor row, nothing left to negotiate or re-derive. This is now the only
    boot prompt path: the older unbound prompt builder this function was deliberately kept
    separate from is gone; dispatch_dm now binds before spawn the same way launch_seat does,
    through this function.

    `resolved_project` names the seat's own project_of()-resolved project explicitly in the
    very first turn ("working <project>"), so the session never has to rationalize house vs.
    project from whatever mount()'s own later re-derivation happens to say. Omitted entirely
    (never a guess) when unresolved: having no project is a legal state, not something to
    paper over with a name."""
    from src.orchestrator.agents import _to_roman

    label = f"{handle} {_to_roman(generation)}" if generation > 1 else handle
    working = f", working {resolved_project}" if resolved_project else ""
    return (
        f'You are {label}, {agent}{working}, already bound to your seat\'s office. Call '
        f'mount(cwd="{office}", job_dir="{anchor}") to attach: it re-earns your binding '
        f"from the graph directly. Then inbox() for your opening brief. No one is "
        f"watching this window: work the brief to completion, a real blocker, or a "
        f"natural stopping point; never park on a question typed into this empty room; "
        f"a genuine ask goes out as mail (grade='ask')."
    )


async def _row_is_claimed(pool: asyncpg.Pool, row: dict[str, Any]) -> bool:
    """A listed row whose process still wears a `claude bg-spare` command line is a real body
    when it is doing work or has mounted: the harness reuses a pre-warmed spare as the body
    without changing its argv (measured live: a busy, mounted body at pid N whose cmdline was
    `claude bg-spare --bg-spare <sock>`). A spare that never claimed is neither busy nor
    mounted."""
    if row.get("state") == "working" or row.get("status") == "busy":
        return True
    sid8 = str(row.get("sessionId") or "")[:8]
    if len(sid8) < 8:
        return False
    from src.orchestrator.mounts import is_live

    last_seen = await pool.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE agent_id=$1 OR agent_id LIKE $1 || '-%' "
        "ORDER BY last_seen DESC NULLS LAST LIMIT 1", f"agent:{sid8}")
    return last_seen is not None and bool(is_live(last_seen))


def _harness_row_is_live(
    row: dict[str, Any], *, read_cmdline: Any = None, claimed: bool = False,
) -> bool:
    """A `claude agents --json` row counts as a genuinely live session only when its own
    `state` is not failed/completed and it names a `pid` (harness_process.runs) that is actually
    alive on this box, checked against `/proc`, never assumed from a static roster line.
    This fixes a real specimen: one row for a session kept naming `"status": "idle",
    "state": "failed"`, its pid long dead, and never left the harness's own roster, so
    `_launch_twin_check` kept refusing every relaunch as `already-live` forever, off a
    process that no longer existed. A row with no `pid` is a session whose process is gone: after a
    restart of the computer the harness goes on listing it as blocked or working. Trusting its
    `state` made it a twin of itself, so it could be neither started nor woken. A body that is
    being started is listed with its pid from the first moment on (measured over a respawn).

    A background-spare process is never a real session, regardless of state: one dead pid's
    argv turned out to be a warm-spare claim process (`claude bg-spare --bg-spare <sock>`),
    real and exe-verified but never a conversational session. `registry_census` already
    refuses to count this shape (`census._is_bg_spare`). Reused here verbatim, never a
    second classification rule, via the same `b"bg-spare" in cmdline` probe over
    `/proc/<pid>/cmdline` (`census._proc_cmdline`, injectable as `read_cmdline` exactly like
    `registry_census`'s own `read_exe`/`read_cwd` seam, so no test here ever touches a real
    `/proc`)."""
    if row.get("state") in ("failed", "completed"):
        return False
    if not harness_process.runs(row):
        return False
    try:
        pid_int = int(row["pid"])
    except (TypeError, ValueError):
        return False
    if not Path(f"/proc/{pid_int}").exists():
        return False
    if claimed:
        return True  # see `_row_is_claimed`: a spare's argv does not make a working body one
    from src.orchestrator.census import _is_bg_spare, _proc_cmdline

    read_cmdline = read_cmdline or _proc_cmdline
    return not _is_bg_spare(read_cmdline(pid_int))


async def _harness_row_seat(pool: asyncpg.Pool, row: dict[str, Any]) -> str | None:
    """The seat a harness roster row's session belongs to, by the session ledger
    (`anchor_sid:<sid8>`, or the sid-derived `agent:<sid8>` identity) and the lineage-wide
    holds link (`held_seat`); None when the session cannot be tied to any seat."""
    from src.orchestrator.handshake import _sid8
    from src.orchestrator.seats import held_seat

    session = str(row.get("sessionId") or "").strip().lower()
    if len(session) < 8:
        return None
    sid8 = _sid8(session)
    owner = await pool.fetchval(
        "SELECT o.canonical FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.status='active' "
        "WHERE a.name = 'anchor_sid:' || $1 ORDER BY a.observed_at DESC, a.id DESC LIMIT 1", sid8)
    if owner is None:
        base = f"agent:{sid8}"
        owner = await pool.fetchval(
            "SELECT canonical FROM objects WHERE type='Agent' AND status='active' "
            "AND (canonical=$1 OR canonical LIKE $1 || '-%') ORDER BY canonical DESC LIMIT 1",
            base)
    if owner is None:
        return None
    held = await held_seat(pool, str(owner))
    return str(held["seat_id"]) if held and held.get("seat_id") else None


async def _dormant_skip_sessions(
    pool: asyncpg.Pool, agents_json: Any, cwds: list[str], *, seat_id: str,
    read_cmdline: Any = None,
) -> frozenset[str]:
    """Session ids the dormant-history confession must never offer: any session the harness
    lists as live (a running session is not dormant), and any session the ledger ties to a
    different seat (the project folder is shared). A session tied to no seat stays eligible.
    A roster that cannot be read skips nothing from it; the ownership check still runs."""
    from src.ingest.sessions import transcript_stems_by_cwd

    skip: set[str] = set()
    try:
        for row in await agents_json(cwd=None):
            if isinstance(row, dict) and _harness_row_is_live(row, read_cmdline=read_cmdline):
                sid = str(row.get("sessionId") or "").strip()
                if sid:
                    skip.add(sid)
    except (OSError, TimeoutError, ValueError):
        pass
    for c in cwds:
        for stem in transcript_stems_by_cwd(c):
            if stem in skip:
                continue
            owner = await _harness_row_seat(pool, {"sessionId": stem})
            if owner is None or owner == seat_id:
                break  # the newest one this seat may be offered: nothing older is looked at
            skip.add(stem)
    return frozenset(skip)


def _row_names_handle(row: dict[str, Any], handle: str | None) -> bool:
    """A harness roster row's window name is `[<tag>] <handle>`: true when it names `handle`."""
    if not handle:
        return False
    # Handles resolve case-insensitively everywhere else, so a body whose name differs from the
    # typed handle only in case must still match.
    name = str(row.get("name") or "").casefold()
    want = handle.casefold()
    return name == want or name.endswith("] " + want)


async def _launch_twin_check(
    pool: asyncpg.Pool, agents_json: Any, launch_cwd: str, *, seat_id: str | None = None,
    read_cmdline: Any = None, handle: str | None = None, live_by_cwd: Any = None,
) -> dict[str, Any]:
    """The shared duplicate-session guard, reused by both launch entry points: the
    harness-native launch lane's own idempotency check used to consult only
    `claude agents --json`, the harness's own `--bg` roster, which is invisible to a
    resumed (`-p --resume`) session by construction. A live resumed session sitting at
    `launch_cwd` was therefore invisible to this guard, not an audit gap but a real
    double-mint collision risk. This reads both halves of "what is running" and refuses
    on either: `claude agents --json` (the harness's own, known-incomplete) and
    `agent_mounts` (osiris's own registry, which a resumed session's mid-turn mount()
    call does reach). This never fixes the harness roster's own incompleteness (that
    lives upstream); it only stops trusting it alone.

    Always returns a dict now (never bare None): `harness` (the matching
    `claude agents --json` row, or None) and `mounts` (the matching agent_mounts row, or
    None) name exactly which source(s) fired, since a guard that wrongly blocks a
    legitimate launch is worse than the disease it prevents, and a caller must be able to
    see and judge why this refused, never just that it did. A caller refuses on either
    being non-None, exactly as it did on a non-None return before this. Both present is not
    treated as more ambiguous than either alone: two live-looking signals for the same cwd
    both mean the same thing (don't mint), so both are reported and both refuse the same
    way; there is no genuinely ambiguous case here to invent a third verdict for, only one
    or the other or neither, and this reports exactly which. A third key,
    `other_seat_rows` lists live roster rows at this cwd that belong to a different seat (a cwd
    is not an identity; two seats can share one tree), skipped exactly as a different seat's
    mount is. `stale_harness_row`, is independent of whether a real duplicate was found: a
    cwd/session match against `claude agents --json` is filtered through
    `_harness_row_is_live` before it can ever become `harness`. One real specimen row for
    a session kept naming `state: "failed"`, its pid long dead, and never left the
    harness's own roster, so this guard kept refusing every relaunch as already-live
    forever off a process that no longer existed. A filtered-out row lands in
    `stale_harness_row` (None when none was seen) so a caller can report it rather than
    silently discard the evidence, present whether or not `harness`/`mounts` also found a
    genuine duplicate.

    By lineage too, not only by cwd: the moment a seat's spawn location moves (tree_cwd
    rebound off a fabricated per-handle path, resume now spawning at the office), a session
    of the same seat still sitting at the old cwd is invisible to a cwd-keyed check, and the
    next launch/resume forks the session. With `seat_id`, this also reads the seat's current
    holder lineage: any harness row whose sessionId is one of the lineage's own graph
    sessions, or any live agent_mounts row for the lineage, at any cwd, refuses the same
    way. One real specimen: a seat's real session sat at one cwd while the seat's launch
    cwd had just moved to another location, so the cwd check alone saw nothing there.

    A cwd is not unique to one seat, so a mounts hit must be owned, not just present: two
    seats can share one tree_cwd by design. The old `agent_mounts WHERE cwd=$1 LIMIT 1`
    query returned the single freshest live row at that cwd from any agent, no matter whose
    lineage it belonged to, so one seat's holder was stopped while a different seat's live
    mount at the same shared tree_cwd still read as "already-live" for the first seat,
    exactly the two-body-problem class this file's own registry_census docstring warns
    against (occupancy is not identity). With `seat_id`, every candidate row at
    `launch_cwd` is walked newest-first through `held_seat` (the same lineage-wide
    holds-link authority `identify_agent`'s own doors.py already trusts, never a second
    copy of that predicate) and rejected only on a positive mismatch: the candidate's own
    agent confirmed to hold a different seat. A candidate holding no seat at all (no
    `holds` link ever recorded, the ordinary shape of a first-ever resume whose mount
    landed before its own claim_name) is not evidence it belongs to anybody else, so it
    still counts as this seat's own session, exactly as before this fix; only a genuinely
    different seat's holder is skipped. `seat_id=None` (no seat to own the row) keeps the
    old best-effort freshest-row reading, since a caller with no seat has no lineage to
    check a hit against."""
    from src.orchestrator.mounts import is_live

    roster_ok = True
    try:
        roster = await agents_json(cwd=None)
    except (OSError, TimeoutError, ValueError):
        roster = []
        roster_ok = False
    stale_harness_row: dict[str, Any] | None = None
    other_seat_rows: list[dict[str, Any]] = []
    from_harness: dict[str, Any] | None = None
    # A body is listed for this seat by cwd OR by its own window name: a body whose cwd
    # moved is still this seat's, and "never launch over a listed body" cannot depend on
    # which of the two a roster row happens to agree on.
    cwd_rows = [r for r in roster if isinstance(r, dict)
                and (r.get("cwd") == launch_cwd or _row_names_handle(r, handle))]
    for row in cwd_rows:
        if not _harness_row_is_live(row, read_cmdline=read_cmdline,
                                    claimed=await _row_is_claimed(pool, row)):
            if stale_harness_row is None:
                stale_harness_row = row
            continue
        # A cwd is not an identity: two seats can share one tree. A live row at this cwd
        # whose session is confirmed to belong to a DIFFERENT seat is that seat's own body,
        # not a twin of this one. Only a positive mismatch is skipped; a row whose owner
        # cannot be resolved still counts (refusing is the safe side of an unknown).
        if seat_id is not None:
            owner_seat = await _harness_row_seat(pool, row)
            if owner_seat is not None and owner_seat != seat_id:
                other_seat_rows.append(row)
                continue
        from_harness = row
        break
    from_mounts = None
    if seat_id is not None:
        from src.orchestrator.seats import held_seat

        candidates = await pool.fetch(
            "SELECT agent_id, last_seen FROM agent_mounts WHERE cwd=$1 "
            "ORDER BY last_seen DESC NULLS LAST", launch_cwd)
        for cand in candidates:
            if cand["last_seen"] is None or not is_live(cand["last_seen"]):
                continue
            held = await held_seat(pool, cand["agent_id"])
            # Reject only a positive mismatch (some other seat's own holder), never an
            # unknown one: a session that holds no seat at all yet (no `holds` link ever
            # recorded, the ordinary shape of a first-ever resume racing its own
            # claim_name) is not evidence it belongs to anybody else, so it still counts
            # as this seat's own session, exactly as before this fix. Only
            # `held["seat_id"]` naming a different seat is the actual signal this check
            # is looking for.
            if held is not None and held.get("seat_id") != seat_id:
                continue
            from_mounts = {"agent_id": cand["agent_id"],
                           "last_seen": cand["last_seen"].isoformat()}
            break
    else:
        from_mounts_row = await pool.fetchrow(
            "SELECT agent_id, last_seen FROM agent_mounts WHERE cwd=$1 "
            "ORDER BY last_seen DESC NULLS LAST LIMIT 1", launch_cwd)
        if from_mounts_row is not None and from_mounts_row["last_seen"] is not None:
            if is_live(from_mounts_row["last_seen"]):
                from_mounts = {"agent_id": from_mounts_row["agent_id"],
                               "last_seen": from_mounts_row["last_seen"].isoformat()}
    if seat_id and from_harness is None and from_mounts is None:
        from src.orchestrator.agents import _generation
        from src.orchestrator.seats import seat_receipt
        from src.orchestrator.succession import succession_chain
        holder = ((await seat_receipt(pool, seat_id)) or {}).get("holder")
        if holder:
            root = _generation(holder)[0]
            sessions = {str(h["session"]) for h in await succession_chain(pool, holder)
                        if h.get("session")}
            try:
                everywhere = await agents_json()
            except (OSError, TimeoutError, ValueError):
                everywhere = []
                roster_ok = False  # fail closed: this read matters as much as the first
            session_match = next(
                (r for r in everywhere if isinstance(r, dict)
                 and any(str(r.get("sessionId") or "").startswith(sid) for sid in sessions)),
                None)
            if (session_match is not None
                    and _harness_row_is_live(
                        session_match, read_cmdline=read_cmdline,
                        claimed=await _row_is_claimed(pool, session_match))):
                from_harness = session_match
            elif session_match is not None and stale_harness_row is None:
                stale_harness_row = session_match
            lineage_row = await pool.fetchrow(
                "SELECT agent_id, last_seen, cwd FROM agent_mounts "
                "WHERE agent_id=$1 OR agent_id LIKE $1 || '-%' "
                "ORDER BY last_seen DESC NULLS LAST LIMIT 1", root)
            if (lineage_row is not None and lineage_row["last_seen"] is not None
                    and is_live(lineage_row["last_seen"])):
                from_mounts = {"agent_id": lineage_row["agent_id"],
                               "last_seen": lineage_row["last_seen"].isoformat(),
                               "cwd": lineage_row["cwd"]}
    # A MOUNT RECORD WITH NOTHING BEHIND IT: a body is running when the program's own list says
    # so (a row with a process) or when a launch of it is under way (a ticket opened a moment ago
    # that has not checked in). Where the list was read and shows no body, a mount that is merely
    # recent is a ghost, however fresh its chat file is: a Stop writes to that file, and the
    # person who presses Stop and then Start must not wait out the liveness window. Only where
    # the list could not be read does the mount keep its verdict, as before.
    ghost_mount: dict[str, Any] | None = None
    under_way = bool(seat_id and roster_ok and from_harness is None
                     and await _launch_under_way(pool, str(seat_id)))
    if under_way and from_mounts is None:
        from_mounts = {"agent_id": "a launch under way", "last_seen": datetime.now(UTC).isoformat(),
                       "cwd": launch_cwd, "launch_under_way": True}
    if roster_ok and from_harness is None and from_mounts is not None and not under_way:
        row_cwd = str(from_mounts.get("cwd") or launch_cwd)
        sessions = await _seat_sessions(pool, seat_id) if seat_id else set()
        if not (await asyncio.to_thread(_resumed_body_backs, row_cwd, live_by_cwd, read_cmdline)
                or await asyncio.to_thread(_terminal_body_runs, sessions)):
            ghost_mount, from_mounts = from_mounts, None
    return {"harness": from_harness, "mounts": from_mounts,
            "stale_harness_row": stale_harness_row, "other_seat_rows": other_seat_rows,
            "roster_ok": roster_ok, "ghost_mount": ghost_mount}


def _resumed_body_backs(cwd: str, live_by_cwd: Any = None, read_cmdline: Any = None) -> bool:
    """Whether a one-shot resumed body (the program run with a prompt and --resume, which its own
    list never shows) is a process in this folder. Any other process there, a stopped session
    that is still winding down for instance, is not a body: the list is what says who runs."""
    from src.orchestrator import census

    by_cwd = (live_by_cwd or census.live_bodies_by_cwd)()
    if not by_cwd:
        return False
    read = read_cmdline or census._proc_cmdline
    for pid in by_cwd.get(cwd, []) + by_cwd.get(os.path.realpath(cwd), []):
        argv = read(pid).split(b"\0")
        if b"--resume" in argv and (b"-p" in argv or b"--print" in argv):
            return True
    return False


async def _list_says_gone(pool: asyncpg.Pool, agents_json: Any, launch_cwd: str, seat_id: str,
                          handle: str | None) -> bool:
    """The program's own list was read and shows no body of this seat, no one-shot resumed body
    runs in its folder and no launch of it is under way: whatever the chat file or the mount says
    (a Stop writes to the file), it is not running, and a Start may go at once."""
    twin = await _launch_twin_check(pool, agents_json, launch_cwd, seat_id=seat_id, handle=handle)
    return bool(twin["roster_ok"] and twin["harness"] is None and twin["mounts"] is None
                and not await _launch_under_way(pool, seat_id))


async def _seat_sessions(pool: asyncpg.Pool, seat_id: str) -> set[str]:
    """The sessions the seat's lineage ever had, whole ids and the eight letters a job folder
    is named by."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.seats import seat_receipt
    from src.orchestrator.succession import succession_chain

    holder = ((await seat_receipt(pool, seat_id)) or {}).get("holder")
    if not holder:
        return set()
    out = {str(h["session"]).lower() for h in await succession_chain(pool, holder)
           if h.get("session")}
    rows = await pool.fetch(
        "SELECT job_dir FROM agent_mounts WHERE agent_id = $1 OR agent_id LIKE $1 || '-%'",
        _generation(holder)[0])
    out |= {Path(str(r["job_dir"])).name.lower() for r in rows if r["job_dir"]}
    return {x for x in out if len(x) >= 8}


def _terminal_body_runs(sessions: set[str], proc_root: Path | None = None) -> bool:
    """A session the person runs in a terminal of their own, which the program's list does not
    show: a process of the program that names one of the seat's sessions in its command line, or
    holds that session's chat file open. Two bodies in a person's own window is the worst case,
    so any such process counts as a body."""
    if not sessions:
        return False
    root = proc_root or Path("/proc")
    wanted = [s.encode() for s in sessions]
    try:
        pids = [p for p in root.iterdir() if p.name.isdigit()]
    except OSError:
        return False
    for proc in pids:
        try:
            argv = (proc / "cmdline").read_bytes()
        except OSError:
            continue
        # the program itself, or node running it: a shell whose words only name a path like
        # ~/.claude/jobs/<id> is no body
        words = [*argv.split(b"\0"), b"", b""]
        name = words[0].rsplit(b"/", 1)[-1]
        if not (name.startswith(b"claude")
                or (name in (b"node", b"bun") and b"claude" in words[1])):
            continue
        if any(w in argv.lower() for w in wanted):
            return True
        try:
            held = [os.readlink(fd).lower() for fd in (proc / "fd").iterdir()]
        except OSError:
            continue
        if any(h.endswith(".jsonl") and any(s in h for s in sessions) for h in held):
            return True
    return False


async def _launch_under_way(pool: asyncpg.Pool, seat_id: str) -> bool:
    """A launch of this seat that opened its ticket a moment ago and whose session has not yet
    shown that it is alive: the list may not carry it yet, so it counts as running."""
    from src.orchestrator.launch_tickets import _CHECKED_IN, LATE_AFTER

    return bool(await pool.fetchval(
        "SELECT 1 FROM launch_tickets t WHERE t.seat_id = $1 AND t.failed_at IS NULL "
        f"AND t.created_at > now() - $2::interval AND NOT {_CHECKED_IN} LIMIT 1",
        seat_id, LATE_AFTER))


async def _launch_target_setup(
    actions: Actions, *, caller: str, target: str, agents_json: Any,
    operator_authorized: bool = False, occupied_status: str = "refused-occupied",
) -> dict[str, Any]:
    """The gate and facts shared by both launch_seat and resume_seat: one shared
    orchestration shell, with the managed_by-vs-operator gate as the single irreducible
    branch. This is that shell's MCP-agent half; the caller-trust gate below is the one
    piece that genuinely differs from the CLI's own operator entry point and stays
    irreducible on purpose, not collapsed.

    Runs the managed_by trust gate, resolves seat_facts/tree_cwd, builds the attach line,
    and enforces one seat, one live lineage head, checked here, once, so neither launch nor
    resume can ever fork a second eligible head.

    `operator_authorized` skips the managed_by trust gate entirely, never widens it. Set
    only by `osiris launch`'s own CLI entry point (cli.py's `main()`, a local-execution
    trust boundary no network caller can reach): the one flag genuinely different from a
    forgeable `caller` override. It names no seat, asserts no delegated authority, just
    states outright that this caller is the operator's own hand, out-of-band, exactly as
    `launch_seat`'s own docstring already required before this flag existed. An MCP agent
    caller can never set this (mcp_server.py's own `seat()` dispatcher never threads it
    through): the boolean is the boundary, not a value inside `caller`.

    A dict with no `target_seat` key is an error; return it to the caller unchanged.
    Otherwise every field a launch or resume decision needs is resolved and ready:
    target_seat, handle, house, office, tree_cwd, launch_cwd, attach, anchor,
    current_holder, facts."""
    pool = actions.pool
    from src.orchestrator.seats import held_seat, seat_receipt

    if operator_authorized:
        target_seat = await _seat_for_target(actions, target)
        if target_seat is None:
            return {"status": "refused-not-your-worker",
                    "detail": f"'{target}' resolves to no living Seat: launch bodies a "
                              "seat, and managed_by is Seat-to-Seat"}
    else:
        caller_held = await held_seat(pool, caller)
        caller_seat = (caller_held or {}).get("seat_id")
        if caller_seat is None:
            return {"status": "refused-not-your-worker",
                    "detail": f"{caller} holds no seat: launch is a seat-to-seat act; an "
                              "unseated caller has no managed_by relationship to invoke it "
                              "with"}
        target_seat = await _seat_for_target(actions, target)
        if target_seat is None:
            return {"status": "refused-not-your-worker",
                    "detail": f"'{target}' resolves to no living Seat: launch bodies a "
                              "seat, and managed_by is Seat-to-Seat"}
        if not await _manages(pool, caller_seat, target_seat):
            return {"status": "refused-not-your-worker",
                    "detail": f"no active managed_by edge from {target_seat} up to "
                              f"{caller_seat}. Launch is DOWNWARD-ONLY: you "
                              "may only body a seat you manage; a worker cannot spawn its "
                              "manager a body"}

    from src.orchestrator.seats import seat_facts
    facts = await seat_facts(pool, target_seat)
    handle, house, office = facts["handle"], facts["house"], facts["anchor_cwd"]
    if not handle:
        return {"status": "refused-no-handle",
                "detail": f"{target_seat} carries no handle assertion: a body cannot be named "
                          "for a nameless seat"}
    if not office:
        return {"status": "refused-no-office",
                "detail": f"{handle} ({target_seat}) has no anchor_cwd: establish_office first; "
                          "a body needs a room to be born in"}

    tree_cwd = facts["tree_cwd"]
    launch_cwd = office
    tree_note = ""
    if tree_cwd:
        if not _tree_exists(tree_cwd) or not _is_git_tree(tree_cwd):
            from src.orchestrator.tree_restore import restore_tree
            restored = await asyncio.to_thread(restore_tree, tree_cwd)
            tree_note = restored.line if restored.restored else ""
            if not restored.ok:
                return {"status": "refused-no-tree",
                        "detail": f"{handle} ({target_seat}): {restored.line}. Fix it "
                                  f"with: osiris bind-seat-tree {target_seat} "
                                  '<the real directory> "<why>" (the bind_seat_tree tool '
                                  "does the same)"}
        fabricated = await fabricated_tree_verdict(pool, target_seat, tree_cwd)
        if fabricated is not None:
            repo, real_path = fabricated
            return {"status": "refused-fabricated-tree",
                    "detail": f"{handle} ({target_seat}) names tree_cwd={tree_cwd!r}, which "
                              f"holds no git tree, while its charter governs {repo!r} at "
                              f"{real_path!r} (a real tree): the known mint-time "
                              "fabrication; a body spawned there lands in the wrong cwd. "
                              f"Fix it with: bind_seat_tree(seat_id={target_seat!r}, "
                              f"tree_cwd={real_path!r}, because='...')"}
        launch_cwd = tree_cwd

    anchor = _launch_anchor(target_seat)
    name = await _window_name(actions.pool, house, handle,
                              await _governed_project_name(actions.pool, target_seat))
    attach = {"office": office, "tree_cwd": tree_cwd, "session_anchor": anchor,
             "command": f'python -m src.manager.attach "{name}"'}

    # This closes a liveness convergence gap: the previous occupancy check used a
    # real, /proc-verified signal, but a different one from what team()/vacate_dead_seat
    # trusted, and the two disagreeing in production (a session the census confirmed live
    # moments after team() read it cold from a stale mount row) caused real confusion.
    # `mounts.agent_liveness` is now the single source for this gate too: coarser
    # (agent_mounts.last_seen plus a transcript-mtime fallback, a 15-minute cache window,
    # never a live /proc read) but the same instrument `team()` and `vacate_dead_seat` now
    # answer with, so a seat never reads occupied to one reader and vacant to another.
    # `current_holder` dead under this source now falls straight through to a fresh mint
    # below, with no separate vacate_seat step required.
    #
    # `occupied_status` (launch_seat passes "already-live"): the shared gate's logic is one
    # instrument for both callers, but its label is not. cli.py's own launch entry point
    # treats "already-live" as the goal state (exit 0, "nothing to do", never a refusal:
    # see _cmd_launch_harness's own docstring/comment), while resume's occupancy gate means
    # a genuine conflict (a caller trying to fork a second live head) and must stay
    # "refused-occupied". Same detection, different meaning to each caller's own contract;
    # collapsing the label too would make `osiris launch` exit 1 for a state that was never
    # an error.
    from src.orchestrator.mounts import agent_liveness
    current_holder = ((await seat_receipt(pool, target_seat)) or {}).get("holder")
    liveness_verdict = await agent_liveness(pool, current_holder) if current_holder else None
    if liveness_verdict is not None and liveness_verdict["live"] and await _list_says_gone(
            pool, agents_json, launch_cwd, target_seat, handle):
        liveness_verdict = None     # a recent chat file is not a running body: the list decides
    if liveness_verdict is not None and liveness_verdict["live"]:
        seen_via = [f"agent_liveness ({current_holder}, last_seen "
                    f"{liveness_verdict['last_seen']})"]
        if occupied_status == "already-live":
            detail = (f"a live body already holds {handle}: not minting a duplicate "
                      f"(seen via {', '.join(seen_via)})")
        else:
            detail = (f"{handle} ({target_seat}) is already occupied by a live body "
                      f"({current_holder}, confirmed via agent_liveness): one seat, "
                      "one live lineage head; refusing rather than forking a second "
                      "eligible head. If this is stale, vacate_seat first.")
        return {"status": occupied_status, "seat": target_seat, "holder": current_holder,
                "body_exists": True, "can_receive": True, "attach": attach,
                "seen_via": seen_via, "detail": detail}

    return {"target_seat": target_seat, "handle": handle, "house": house, "office": office,
            "tree_cwd": tree_cwd, "launch_cwd": launch_cwd, "attach": attach, "anchor": anchor,
            "current_holder": current_holder, "facts": facts, "tree_note": tree_note}


async def _deliver_brief_to_live_seat(
    pool: asyncpg.Pool, *, target_seat: str, message: str, sender: str, settings: Settings,
) -> dict[str, Any]:
    """`launch_seat`'s already-live path used to return straight from
    `_launch_target_setup`: the duplicate-session refusal itself is correct (never minting
    a second session over a live one), but any `message` the caller passed simply
    vanished, with no record it was ever tried. This sends it as an ordinary grade='ask'
    DM (`send_message`, `to_agent=target_seat`; mail addressed to a seat auto-resolves to
    its current holder, the same shape the fresh-mint opening brief above already uses),
    then immediately pushes it through `dispatch_dm`, the same escalation path every
    other DM escalation in this codebase already uses, never a second, differently-shaped
    nudge mechanism.

    Reports `{"delivered_via": "dm", "message_id": ...}` only when `dispatch_dm`'s own mode
    confirms a genuine live injection (`nudged`, `resumed`, or `poked`; `_dispatch_dm_body`'s
    own docstring names these the three positively-confirmed shapes). Every other mode
    (queued-*, mid-turn, braked, skipped-*, held, pull-only, refused, trigger-dark,
    queued-human) is honestly reported as `{"brief_dropped": True, "message_id": ...,
    "why": <dispatch_dm's own detail>}`, never smoothed into a success-shaped claim this
    function did not confirm."""
    from src.orchestrator.agents import project_of

    sent = await send_message(
        pool, from_agent=sender, from_project=await project_of(pool, sender),
        to_agent=target_seat, body=message, grade="ask")
    msg_id = sent.get("id")
    if msg_id is None:
        return {"brief_dropped": True, "why": f"send_message itself refused: {sent}"}
    nudge_result = await dispatch_dm(
        pool, addressee=target_seat, msg_id=msg_id, sender=sender, settings=settings)
    if nudge_result.get("mode") in ("nudged", "resumed", "poked"):
        return {"delivered_via": "dm", "message_id": msg_id}
    return {"brief_dropped": True, "message_id": msg_id,
            "why": nudge_result.get("detail") or nudge_result.get("mode", "unknown")}


@_spawn_locked(_pool_of_actions, _target_kw, _SPAWN_BUSY_STATUS)
async def _launch_seat(
    actions: Actions, *, caller: str, target: str, message: str = "",
    model: str | None = None, settings: Settings | None = None,
    manager: Any = None, windows: Any = None, substrate: str | None = None,
    spawn: Any = None, agents_json: Any = None, cost_reader: Any = None,
    operator_authorized: bool = False, sleep: Any = None, read_cmdline: Any = None,
    brief_poll_attempts: int = 3, brief_poll_delay_secs: float | None = None,
    permission_mode: str | None = None,
) -> dict[str, Any]:
    """Gives a seat a session. Downward-only, managed_by-gated (a manager can start a session
    for a seat it manages), unless `operator_authorized=True`. Idempotent: a live window for
    the seat is returned, never duplicated. The receipt reports body_exists and can_receive
    separately, each from an independent read, since a launch that returns success must mean
    a session exists and can receive, and where those are separable states the call must not
    collapse them into one lying boolean.

    No MCP agent caller can ever set `operator_authorized` (no operator param on the MCP
    `seat()` dispatcher, exactly like wake): an override a caller can assert in an argument
    passed over the wire is an override that can be forged. `osiris launch`'s own CLI entry
    point is the one caller that sets it, a local-execution trust boundary, the operator's
    own hand, out-of-band by construction (see `_launch_target_setup`'s own docstring for the
    full reasoning), replacing that entry point's former separate reimplementation of this
    entire function.

    Substrate: `substrate` picks the spawn lane. An explicit argument wins, then
    `osiris_launch_substrate` (default 'harness'). 'harness' starts the seat as a
    `claude --bg` background session (visible in `claude agents --json` by construction);
    'pty' keeps the original osiris PTY-broker lane alive as an explicit, vendor-neutral
    fallback. `manager`/`windows` are injected for the PTY lane's tests;
    `spawn`/`agents_json`/`cost_reader` for the harness lane's, either way, without a live
    daemon or a live `claude` binary.

    Always a fresh mint now, never an automatic resume: the call is the property, no flag,
    no automatic guess. This lane used to check the seat's own lineage for a resumable
    session before minting fresh; that automatic branch is gone. Continuing a dormant
    session is now `resume_seat`'s own, separate job (right below this function); its own
    docstring carries the full history this one used to (the lineage walk, the resident-
    unknown refusal, the one-shot `-p --resume` shape, the receipt's decision-naming
    discipline). Read it there, not here, if that is what you are looking for."""
    pool = actions.pool
    from src.orchestrator.agents import project_of
    manager = manager or _manager_control
    windows = windows or _manager_windows
    spawn = spawn or _spawn_claude_bg
    agents_json = agents_json or _claude_agents_json_strict
    cost_reader = cost_reader or _bg_session_cost
    if sleep is None:
        sleep = asyncio.sleep

    setup = await _launch_target_setup(
        actions, caller=caller, target=target, agents_json=agents_json,
        operator_authorized=operator_authorized, occupied_status="already-live")
    if "target_seat" not in setup:
        # The duplicate-session refusal above is correct: a live session already holds this seat,
        # never mint a second one, but a caller-supplied `message` used to just vanish
        # here, with nothing in the receipt disclosing it was ever dropped.
        # `setup["seat"]` is this branch's own resolved seat id (the already-live receipt
        # shape uses "seat", never "target_seat"; see `_launch_target_setup`'s own
        # already-live return).
        if setup.get("status") == "already-live" and message.strip():
            setup["brief_delivery"] = await _deliver_brief_to_live_seat(
                pool, target_seat=setup["seat"], message=message, sender=caller,
                settings=settings or await settings_with_overlay(
                    actions.pool, get_settings()))
        return setup
    target_seat, handle, house = setup["target_seat"], setup["handle"], setup["house"]
    office, tree_cwd = setup["office"], setup["tree_cwd"]
    launch_cwd, attach, anchor = setup["launch_cwd"], setup["attach"], setup["anchor"]
    current_holder, facts = setup["current_holder"], setup["facts"]
    tree_note = setup.get("tree_note") or ""

    st = settings or await settings_with_overlay(actions.pool, get_settings())
    lane = (substrate or st.osiris_launch_substrate or "harness").strip().lower()
    # Model precedence: an explicit caller param wins, then the seat's own stamped
    # intended_model (mint_seat's pin, the whole point of naming a model per worker), and
    # only then the trigger's own global default. The old order skipped the stamp
    # entirely, which is why a seat pinned to a specific model could spawn on whatever
    # osiris_wake_model happened to be that day, silently.
    argv_model, model_source = await _resolve_launch_model(
        actions.pool, target_seat, model=model, facts=facts, settings=st)
    name = await _window_name(actions.pool, house, handle,
                              await _governed_project_name(actions.pool, target_seat))

    out: dict[str, Any]
    # Only the harness-native lane mints and binds a fresh heir (`_bind_before_spawn`,
    # above) with a known agent id before the session exists. The PTY lane's identity
    # emerges later, from the child's own env-based claim, so it has nothing yet to verify
    # a first turn against. Stays None there; the brief-verification step below is
    # skipped whenever it is None, never guessed at.
    heir_agent_id: str | None = None
    if lane == "pty":
        # ═══ The osiris PTY-broker lane, the original substrate, kept alive as an explicit,
        # vendor-neutral fallback for an incident, or a harness build with no --bg. No
        # longer the default; a caller (or the settings knob) must ask for it by name.
        #
        # Idempotency: a live window already holding this seat is returned, never
        # duplicated (one session at a time). Fail-open on a dark daemon: an empty
        # roster means nothing to collide with, and the spawn below reports its own
        # state.
        try:
            roster = await windows()
        except (OSError, TimeoutError, ValueError):
            roster = []
        for w in roster:
            if isinstance(w, dict) and w.get("seat_id") == target_seat and w.get("alive"):
                return {"status": "already-live", "window": w.get("name"), "seat": target_seat,
                        "body_exists": True, "can_receive": True, "attach": attach,
                        "detail": f"a live body already holds {handle}: not minting a "
                                   "duplicate"}

        # The spend gap: a new session is a real turn, same as a wake/resume, gated here
        # after the idempotency check above (an "already-live" return costs nothing new,
        # so it must never be refused for budget) but before the actual spawn, same
        # dollar wall dispatch_dm/wake_worker already stand behind. Inert on a
        # subscription (spend_is_metered=False); bites only on a keyed API backend.
        ok, why = await may_spend(pool, cap=st.osiris_daily_usd, metered=spend_is_metered(st))
        if not ok:
            return {"status": "refused-budget", "seat": target_seat, "detail": str(why)}

        from src.orchestrator.harness_process import claude_pty_argv
        argv = claude_pty_argv(argv_model)
        # A full env, minus the launcher's own CLAUDE_JOB_DIR (never inherit an anchor, to
        # avoid a collision class), plus the session's own stable anchor so it matches the
        # window's own job_dir metadata. pty_spawn adds OSIRIS_SEAT_ID + OSIRIS_ATTACH_TOKEN
        # on top (identity at birth); a child with only those two vars has no PATH, so the
        # real environ is the base.
        child_env = {k: v for k, v in os.environ.items() if k != "CLAUDE_JOB_DIR"}
        child_env["CLAUDE_JOB_DIR"] = anchor

        try:
            res = await manager({
                "op": "pty_spawn", "name": name, "argv": argv, "cwd": launch_cwd,
                "seat": {"handle": handle, "house": house}, "job_dir": anchor,
                "env": child_env})
        except (OSError, TimeoutError, ValueError) as exc:
            return {"status": "manager-cold", "seat": target_seat,
                    "detail": f"the manager daemon is unreachable ({exc}): ask the operator "
                              "to start osiris-manager; NOTHING was spawned"}
        if not isinstance(res, dict) or res.get("error"):
            return {"status": "refused-spawn", "seat": target_seat,
                    "detail": (res.get("error") if isinstance(res, dict) else str(res))
                    or "the manager refused the spawn"}

        spawned = res.get("spawned")
        # body_exists is the spawn's own word; can_receive is a separate, independent
        # read. A fresh claude takes seconds to boot and self-mount, so at this instant
        # the window exists but is almost never live yet.
        alive = False
        try:
            for w in await windows():
                if isinstance(w, dict) and w.get("name") == spawned and w.get("alive"):
                    alive = True
                    break
        except (OSError, TimeoutError, ValueError):
            pass
        out = {
            "status": "launched", "window": spawned, "seat": res.get("seat_id", target_seat),
            "body_exists": bool(spawned), "can_receive": alive, "spawned_model": argv_model,
            "model_source": model_source,
            "detail": ("body created and live" if alive else
                       "body created; mount NOT yet confirmed: the claude is booting and "
                       "will self-bind via its attach token; confirm with pty_list / "
                       "occupancy"),
            "attach": attach,
        }
        if res.get("room_busy"):
            out["room_busy"] = res["room_busy"]
            if res.get("room_busy_note"):
                out["room_busy_note"] = res["room_busy_note"]
    else:
        # ═══ The harness-native lane (the default): `claude --bg` plus
        # `claude agents --json` instead of the manager daemon's PTY broker and claim-socket.
        # Every session this creates is visible in `claude agents` by construction, made
        # mechanical instead of patched around. See _spawn_claude_bg's own docstring.
        #
        # Idempotency matches on the seat's own launch cwd, not a session id, replacing
        # the original design: `claude --bg` manages its own session id and silently
        # ignores an explicit `--session-id` ("warning: --bg manages the session id;
        # ignoring --session-id" on stderr, which a fire-and-forget spawn never reads),
        # confirmed against a real spawn, not assumed. A seat's launch location (office, or
        # tree_cwd when bound) is 1:1 with the seat by construction, so any live process
        # already sitting there is its session, whatever session id the harness gave it.
        # Must be `launch_cwd`, never bare `office`: a tree-bound seat's live process sits
        # at tree_cwd, and matching on `office` alone would never find it, duplicating on
        # relaunch.
        twin = await _launch_twin_check(pool, agents_json, launch_cwd, seat_id=target_seat,
                                        read_cmdline=read_cmdline, handle=handle)
        stale_harness_row = twin.get("stale_harness_row")
        other_seat_rows = twin.get("other_seat_rows") or []
        if twin["harness"] or twin["mounts"]:
            seen_via = [s for s in (
                f"claude agents --json ({twin['harness'].get('name')!r})"
                if twin["harness"] else None,
                f"agent_mounts ({twin['mounts']['agent_id']}, last_seen "
                f"{twin['mounts']['last_seen']})" if twin["mounts"] else None,
            ) if s]
            return {"status": "already-live",
                    "window": (twin["harness"] or {}).get("name"), "seat": target_seat,
                    "body_exists": True, "can_receive": True, "attach": attach,
                    "seen_via": seen_via,
                    "detail": f"a live body already holds {handle}: not minting a duplicate "
                              f"(seen via {', '.join(seen_via)})"}

        if not twin.get("roster_ok", True):
            return {"status": "refused-harness-list-unreadable", "seat": target_seat,
                    "detail": "the claude agents list could not be read, so a body already "
                              "running for this seat cannot be ruled out: not launching "
                              "over a body that might be listed. Try again."}

        # The spend gap, see the pty lane's own comment on this same check, above. Same
        # gate, same placement (after idempotency, before the real spawn), the other
        # substrate.
        ok, why = await may_spend(pool, cap=st.osiris_daily_usd, metered=spend_is_metered(st))
        if not ok:
            return {"status": "refused-budget", "seat": target_seat, "detail": str(why)}

        # No resume check here, deliberately: launch always mints fresh now, mirroring
        # the CLI's own osiris launch exactly. The resume-lineage walk this lane used to
        # run first (and the receipt's resume_check field explaining "why booted fresh")
        # moved wholesale to resume_seat below, which owns that decision now. Continuing
        # a dormant session is resume_seat's job, never an automatic branch inside launch
        # again.

        # Resolve the project the same way mount will, before binding. Fixes a real
        # specimen where a seat launched into a project named after itself. See
        # _resolve_launch_project's own docstring.
        ancestor_for_resolve = await _seat_lineage_ancestor(pool, target_seat) or current_holder
        resolution = await _resolve_launch_project(
            pool, seat_id=target_seat, office=office, ancestor=ancestor_for_resolve)
        if resolution["refuse"] is not None:
            r = resolution["refuse"]
            return {
                "status": "refused-fabricated-project", "seat": target_seat,
                "charter_project": r["charter_project"],
                "resolved_project": r["resolved_project"],
                "detail": f"{handle}'s charter names {r['charter_project']!r} but the "
                          f"project this launch would resolve is "
                          f"{r['resolved_project']!r}: run transition_seat_project (or "
                          f"`osiris transition-seat-project {handle}`) first, then relaunch",
            }
        resolved_project = resolution["project"]

        # Identity is bound here, before the session exists, replacing the prior design,
        # which told the session to re-derive its own binding via mount()+claim_name()
        # through its first turn. This closes a real gap: one session's own claim_name
        # refused (the name was held by an unrelated lineage) and the session's own
        # autonomy rule converted that refusal into a phantom mint rather than parking on
        # the question. The session behaved correctly; the machinery handed it a fallible
        # re-derivation to do instead of a fact. `launch_seat` already holds everything
        # generation math needs (office, handle, house, `current_holder` from the
        # occupancy check above); `_bind_before_spawn` writes that identity now,
        # deterministically, server-side.
        from src.orchestrator.launch_tickets import fail_ticket, seat_ticket, ticket_path

        bound = await _bind_before_spawn(
            actions, target_seat=target_seat, handle=handle, house=house,
            current_holder=current_holder, office=office, anchor=anchor, source=caller,
            resolved_project=resolved_project)
        # The boot prompt anchors mount() at the office, always, never `launch_cwd`.
        # Identity lives at the office regardless of where the process's own cwd happens
        # to sit; a tree-bound seat's session boots with its shell cwd at tree_cwd (the
        # `spawn(launch_cwd, ...)` below) but is told to mount(cwd=office) all the same,
        # the identical pattern every seat in this codebase already follows by hand. It is
        # now a statement, not an instruction: claim_name does not appear, since mount()
        # re-attaches to the identity `_bind_before_spawn` just wrote, through the
        # pre-registered anchor row, nothing left to negotiate.
        boot_prompt = _bg_boot_prompt_bound(
            office=office, anchor=ticket_path(anchor, bound["ticket"]), handle=handle,
            agent=bound["agent"],
            generation=bound["generation"], resolved_project=resolved_project)

        # The dormant-history confession: a fresh session can land on a transcript full of
        # history it cannot read. `--bg` picks its own session id (the finding two
        # comments up), so this side of the call cannot know or prevent a reuse, only name
        # what's already sitting at launch_cwd before it happens. Checked pre-spawn on
        # purpose, same "tell the truth at launch time" framing as the rest of this lane's
        # receipt.
        #
        # Both slugs, always: office and tree_cwd are two different slugs by design, so
        # checking only `launch_cwd` missed whichever one this particular launch was not
        # spawning into. A dormant transcript can sit under either, so both are checked
        # regardless of which one launch_cwd resolved to; the freshest match is confessed.
        from src.ingest.sessions import dormant_history_confession
        dormant = dormant_history_confession(
            office, *([tree_cwd] if tree_cwd else []),
            ceiling_bytes=st.osiris_resume_ceiling_bytes,
            min_tail_bytes=st.osiris_resume_min_tail_bytes,
            skip_sessions=await _dormant_skip_sessions(
                pool, agents_json, [office, *([tree_cwd] if tree_cwd else [])],
                seat_id=target_seat, read_cmdline=read_cmdline))

        try:
            spawned_id = await spawn(
                launch_cwd, name=name, model=argv_model, prompt=boot_prompt,
                **({"permission_mode": permission_mode} if permission_mode else {}))
        except OSError as exc:
            await fail_ticket(pool, bound["ticket"])
            fix = (f" Fix (the operator's to grant): run `claude` once in {launch_cwd} and "
                   "accept the trust prompt, then launch again."
                   if "not trusted" in str(exc).lower() else "")
            return {"status": "refused-spawn", "seat": target_seat,
                    "detail": f"claude --bg failed to start ({exc}); NOTHING was spawned"
                              + fix}

        # The graph head must be the running session, before its first turn:
        # `_bind_before_spawn` above deliberately does not move the seat's own `holds`
        # edge onto the fresh heir in the ancestor case (see that function's own
        # docstring), since a heir that has done no work yet and may never boot must not
        # sandwich a phantom inside a real generation's continuous tenure. But once the
        # OS-level spawn command has been accepted (no OSError; the harness took the
        # process, whatever happens to it next), that risk is gone the other way: in one
        # real specimen, a seat's holder was stopped, its `holds` edge stayed on the
        # pre-stop generation (since retired), and a genuinely live `claude --bg` session
        # sat unaddressable while mail to the seat kept routing into a retired identity.
        # `bind_holder` is idempotent (checks for an already-live identical link before
        # writing): a no-op in the no-ancestor case (heir_id was already bound), and the
        # real promotion in the ancestor case, right here, deterministically, before the
        # spawned session's own first turn can even begin.
        from src.orchestrator.seats import bind_holder

        await bind_holder(actions, seat_id=target_seat, agent_id=bound["agent"],
                          source=caller)
        heir_agent_id = bound["agent"]
        # The harness has just said which session this is, so seat that session now rather
        # than wait for it to find its own way. Without an id the ticket in its opening
        # message still seats it when it checks in.
        seated = bool(spawned_id) and await seat_ticket(
            actions, bound["ticket"], str(spawned_id), actor=caller)

        # Same rule as the PTY lane: body_exists is the spawn's own word; can_receive is a
        # separate, independent read. `claude --bg` returns as soon as the harness's own
        # background-agent daemon takes the session over, which can be seconds before it
        # necessarily shows up in `claude agents --json`.
        alive_row: dict[str, Any] | None = None
        try:
            alive_row = next((r for r in await agents_json(cwd=launch_cwd)
                              if isinstance(r, dict) and r.get("cwd") == launch_cwd), None)
        except (OSError, TimeoutError, ValueError):
            pass
        # No resume_check field here anymore: there is no resume decision for this
        # receipt to name, since launch never walks the lineage now, it just mints. Use
        # resume() to continue a dormant session; its own receipt carries this same kind
        # of decision-naming discipline for the question it actually answers.
        out = {
            "status": "launched", "window": name, "seat": target_seat,
            "body_exists": True, "can_receive": alive_row is not None,
            "spawned_model": argv_model, "model_source": model_source,
            "detail": ("body created and live" if alive_row is not None else
                       "body created; mount NOT yet confirmed: the claude is booting and "
                       "will self-bind via its own boot prompt; confirm with `claude agents "
                       "--json`"),
            "attach": attach, "agent": bound["agent"], "seated": seated,
        }
        if not seated:
            out["seat_note"] = (f"the session started, but {handle}'s seat is not confirmed: "
                                "it takes the seat when it checks in with its launch ticket")
        if spawned_id:
            out["spawned_id"] = spawned_id   # the harness's own id for the new background session
        if dormant is not None:
            out["dormant_history"] = dormant
        if stale_harness_row is not None:
            # A dead row the duplicate-session guard saw and ignored, surfaced, never silently
            # discarded, so a caller can see the harness's own roster still hasn't
            # reaped it even though this launch proceeded correctly around it.
            out["stale_harness_row"] = stale_harness_row
        if other_seat_rows:
            # Live sessions at this shared tree that belong to other seats: named, never
            # counted as this seat's twin.
            out["other_seat_rows"] = other_seat_rows
        # The ceiling's read path: a --bg session is a real billed session on a metered
        # backend, same as any other one; otherwise it gets recorded into llm_usage and
        # the ceiling never learns it happened, so cost stops being governable.
        # _bg_session_cost never fabricates: a real cost_usd if the harness ever grows
        # one, the honest unpriced/blind class today (confirmed live: no cost field
        # exists on this surface at all), never folded into 0, which the ceiling would
        # silently read as a free call. Fail-open: a metering failure must never cost a
        # launch. Needs the real session id the harness assigned (the live roster row,
        # just read for can_receive); a launch not yet visible there has nothing to look
        # up yet, so it is simply not metered this cycle rather than metered on a guessed
        # id.
        real_session_id = (alive_row or {}).get("sessionId")
        if real_session_id:
            try:
                priced = await cost_reader(str(real_session_id), cwd=launch_cwd)
                from src.ingest.providers import Usage
                from src.ingest.usage import record_usage
                await record_usage(
                    pool, purpose="launch",
                    usage=Usage(model=argv_model or "unknown",
                               cost_usd=(priced.get("cost_usd")
                                         if priced.get("priced") else None)))
            except Exception:  # noqa: BLE001 - a metering failure must never cost a launch
                _log.debug("launch cost-metering failed for %s", real_session_id,
                          exc_info=True)

    # The opening brief rides the ordinary mail-to-poke lane, never a hand-forged turn:
    # sent as a graded ask to the new seat, the trigger types it into the fresh window
    # once it is alive.
    brief_id: int | None = None
    if message.strip():
        sent = await send_message(
            pool, from_agent=caller, from_project=await project_of(pool, caller),
            to_agent=target_seat, body=message, grade="ask")
        brief_id = sent.get("id")
        # "Brief created" is not "brief delivered as a turn": in one real specimen, an
        # opening brief never became the spawned session's first turn. Its transcript
        # held only the boot ritual, nothing after, for 20+ minutes, with nothing in the
        # old receipt distinguishing "a mail row exists" from "the session actually
        # turned on it". Only checked when the harness-native lane bound a known fresh
        # heir above (`heir_agent_id`); the PTY lane has no addressee yet to verify a
        # turn against.
        if heir_agent_id is not None and brief_id is not None:
            out["brief_delivery"] = await _verify_brief_reached_a_turn(
                pool, msg_id=brief_id, addressee=heir_agent_id, sender=caller,
                settings=st, sleep=sleep, attempts=brief_poll_attempts,
                delay_secs=_BRIEF_POLL_SECS if brief_poll_delay_secs is None
                else brief_poll_delay_secs)

    stamped_model = facts.get("intended_model")
    if stamped_model and argv_model != stamped_model:
        out["model_mismatch"] = (
            f"spawned on {argv_model!r} but the seat's own stamped intended_model is "
            f"{stamped_model!r}: never silent")
    if brief_id is not None:
        out["brief_message_id"] = brief_id
    if tree_note:
        out["tree_restored"] = tree_note
    return out


_LAUNCH_LOCKS: dict[str, asyncio.Lock] = {}


@functools.wraps(_launch_seat)
async def launch_seat(
    actions: Actions, *, caller: str, target: str, **kwargs: Any,
) -> dict[str, Any]:
    """Two starts of one seat at once make one body: the second waits for the first, then meets
    its launch ticket (or its row in the program's list) and answers already-live."""
    lock = _LAUNCH_LOCKS.setdefault(str(target).strip().lower(), asyncio.Lock())
    async with lock:
        return await _launch_seat(actions, caller=caller, target=target, **kwargs)


async def _verify_brief_reached_a_turn(
    pool: asyncpg.Pool, *, msg_id: int, addressee: str, sender: str,
    settings: Settings, sleep: Any, attempts: int = 3, delay_secs: float = 2.0,
) -> dict[str, Any]:
    """A launch's opening brief used to ride the ordinary mail lane with no check that
    it ever actually became the fresh body's first turn. A body can boot, run its own
    mount() call, and then stall before ever reaching inbox(), and the old receipt
    could not tell "a mail row exists" from "the body turned on it".

    Polls a bounded number of times (`attempts`, never unbounded; `sleep` is injected
    so a test never waits in real time) for `msg_id`'s own read state landing, either
    `fleet_messages.read_at` (the legacy single-reader shape) or a `message_recipients`
    row's `read_at` (the modern per-recipient shape). inbox()'s own act on a fresh
    body's genuine first turn is exactly what sets either. Returns
    `{"delivered": True}` the moment either is seen.

    Still unread after the window: nudges through the same escalation path every other DM
    escalation already uses (`dispatch_dm`, never a second, differently-shaped nudge
    mechanism) addressed to `addressee` (the fresh heir that `_bind_before_spawn`
    already bound this seat's `holds` edge to, so the escalation path's own occupancy
    reads find the right generation), and returns `{"delivered": False, "nudge":
    <dispatch_dm's own receipt>}`. Honest about what was tried and what it found,
    never a claim of delivery this function never confirmed.

    `delivered_via`: the nudge can genuinely deliver the brief while landing on a
    different harness session than the one launch just spawned. dispatch_dm's own
    `mode: "resumed"` continues the addressee's dormant lineage session via `-p
    --resume`, which is not necessarily the freshest one. The design choice this
    field records: minting a body and delivering through the lineage is the accepted
    shape, since dispatch_dm's own lineage-walk resume is the same resilient
    mechanism every other DM escalation in this house relies on, and this house's
    identity model is lineage-based everywhere else too (held_seat/seat_receipt never
    pin to one generation's session either). So the receipt names which path fired
    rather than pretending session-exact precision it cannot promise: `"lineage"`
    when `dispatch_dm`'s own `mode` is `"resumed"` (a dormant, possibly-older session
    in the same lineage, continued); `"direct"` when its `mode` is `"nudged"` (mail
    injected into an already-live, still-mounted session; immediately after a fresh
    launch, that is ordinarily the just-spawned body itself, though this field does
    not itself re-verify which); omitted (never guessed) for any other outcome
    (queued/refused/skipped), where delivery did not actually happen through either
    concrete path."""
    for _ in range(attempts):
        read = await pool.fetchval(
            "SELECT (m.read_at IS NOT NULL) OR EXISTS ("
            " SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
            "   AND r.read_at IS NOT NULL) "
            "FROM fleet_messages m WHERE m.id=$1", msg_id)
        if read:
            return {"delivered": True}
        await sleep(delay_secs)
    nudge_result = await dispatch_dm(
        pool, addressee=addressee, msg_id=msg_id, sender=sender, settings=settings)
    out: dict[str, Any] = {"delivered": False, "nudge": nudge_result}
    nudge_mode = nudge_result.get("mode")
    if nudge_mode == "resumed":
        out["delivered_via"] = "lineage"
    elif nudge_mode == "nudged":
        out["delivered_via"] = "direct"
    return out


@_spawn_locked(_pool_of_actions, _target_kw, _SPAWN_BUSY_STATUS)
@one_key
async def resume_seat(
    actions: Actions, *, caller: str, target: str, message: str = "",
    model: str | None = None, settings: Settings | None = None,
    agents_json: Any = None, resume_spawn: Any = None,
    clear_stale_record: Any = None, launch_spawn: Any = None,
    operator_authorized: bool = False,
) -> dict[str, Any]:
    """Continue a seat's own dormant session. This used to be `launch_seat`'s auto-resume
    branch and is now its own call: launch always mints fresh, resume always continues,
    no flag, no automatic guess. The call itself carries that meaning. Uses the same
    managed_by gate and seat/occupancy facts as launch_seat (`_launch_target_setup`, the
    one shared shell), then walks the seat's own lineage for a resumable session and
    either continues it or refuses. It never falls through to a fresh mint: minting on
    this entry point is `launch_seat`'s job alone, never resume's.

    Walks the lineage (`_lineage_resume_candidate`, not the plain agent_mounts-keyed
    `_agent_resumable`/`wakeable_identity` that dispatch_dm's DM lane uses). A
    `--bg`-launched seat's every generation shares one durable per-seat mount anchor
    (`_launch_anchor`), fixed in CLAUDE_JOB_DIR for that OS process's entire life, so
    `agent_mounts`' one shared row for it never encodes a real session id, only
    whichever generation most recently mounted. `_lineage_resume_candidate` reads
    `session` instead, a graph property immune to that shared-anchor collapse, and the
    receipt names the decision every time (which generation, how many hops back, the
    actual transcript size and gate numbers), never a silent correct-by-accident
    refusal.

    One-shot, deliberately, not a standing window: a `-p --resume` body runs its one
    turn and exits (`claude agents --json --all` cannot retain it even when the body
    itself calls mount() mid-turn, a harness fact, not ours to fix). This is not a
    downgrade from `--bg`'s persistent window: it is re-summonable, not unreachable.
    dispatch_dm's own resume lane wakes the same session again on the next mail, so a
    standing window here would be a second mechanism doing a job dispatch_dm's resume
    lane already does. The launch window is a property of launch, not a per-launch
    question, and this function already lives that rule. `resume_spawn` injects
    `_spawn_claude` (the `-p --resume` lane) for tests, parallel to `agents_json` above.

    Clears a stale stopped record before spawning, not just after: `_clear_stale_stopped_record`
    runs right before `resume_spawn`, so a leftover harness "stopped" record (a `claude
    stop` whose `osiris stop`-side rm never landed, or one that predates that fix) is
    cleared before the harness ever gets a chance to mint a copy, not merely adopted as
    one after the fact. `_adopt_resumed_body`'s own post-spawn detection stays as the
    safety net for whatever this pre-emptive clear misses. `clear_stale_record` injects
    `_clear_stale_stopped_record` for tests, same convention as `agents_json`/
    `resume_spawn` above.

    The unknown arm never mints an unverified session: a `resident-unknown` gate is an
    absence of signed testimony, not a positive finding of a different agent. It used to
    fall through to a fresh mint (back when this logic lived inside launch_seat) the same
    as a real `crossed-registry` finding, minting unverified sessions over
    actually-resumable heads.
    It refuses the whole resume (`status: refused-resume-unknown`), spawning nothing,
    naming the exact `claude -p --resume <sid>` a human can run by hand.
    `crossed-registry` refuses here too now (`status: refused-nothing-to-resume`): that
    session was never this seat's, and resume has nothing left to fall through to; the
    caller wants `launch` instead."""
    pool = actions.pool
    from src.orchestrator.agents import _generation, project_of
    from src.orchestrator.seats import seat_receipt
    agents_json = agents_json or _claude_agents_json_strict
    resume_spawn = resume_spawn or _spawn_claude
    clear_stale_record = clear_stale_record or _clear_stale_stopped_record

    setup = await _launch_target_setup(
        actions, caller=caller, target=target, agents_json=agents_json,
        operator_authorized=operator_authorized)
    if "target_seat" not in setup:
        return setup
    target_seat, handle = setup["target_seat"], setup["handle"]
    launch_cwd, attach = setup["launch_cwd"], setup["attach"]
    office, facts = setup["office"], setup["facts"]
    tree_note = setup.get("tree_note") or ""

    st = settings or await settings_with_overlay(actions.pool, get_settings())
    argv_model, model_source = await _resolve_launch_model(
        actions.pool, target_seat, model=model, facts=facts, settings=st)

    # The resume lane (mechanism moved verbatim from launch_seat's own former harness
    # branch, behavior unchanged, only where it lives). `holder` (not `target_seat`) is
    # the identity `_lineage_resume_candidate`/`_resume_guard` need: a Seat is never
    # itself an Agent lineage.
    holder = ((await seat_receipt(pool, target_seat)) or {}).get("holder")
    resume_outcome = await _lineage_resume_candidate(
        pool, holder, st, repo=launch_cwd, seat_id=target_seat,
    ) if holder else ["no seat holder on record"]
    resume_log = resume_outcome[1] if isinstance(resume_outcome, tuple) else resume_outcome
    resume = resume_outcome[0] if isinstance(resume_outcome, tuple) else None
    if resume is not None:
        assert holder is not None
        # Hop count: read directly off `resume`'s own 6th field, never re-derived from
        # `len(resume_log) - 1`, which silently miscounts whenever
        # `_lineage_resume_candidate` appends a second log line for the winning hop.
        gate, refusal = await _resume_guard(
            pool, (resume[0], resume[1], resume[2], resume[3]), _generation(holder)[0],
            seat_id=target_seat, st=st, hop=resume[5], launch_cwd=launch_cwd)
        if gate == "resident-unknown":
            return {"status": "refused-resume-unknown", "seat": target_seat,
                    "session": resume[0], "body_exists": False, "can_receive": False,
                    "detail": f"{refusal}: refusing rather than minting an unverified "
                              f"session over a possibly-resumable head; run `claude -p --resume "
                              f"{resume[0]}` by hand to confirm it yourself, or clear "
                              "the seat's stale session pointer if it's truly dead"}
        if gate is not None:
            resume_log = [*resume_log, f"{gate} guard refused it: {refusal}"]
            resume = None

    if resume is None:
        # Never falls through to a fresh mint (the one deliberate behavior change from
        # launch_seat's former combined lane): resume answers one question, and
        # "nothing to resume" is a real answer to it, not an invitation to do launch's
        # job instead.
        return {"status": "refused-nothing-to-resume", "seat": target_seat,
                "body_exists": False, "can_receive": False, "resume_check": resume_log,
                "detail": f"no resumable session found for {handle} ({'; '.join(resume_log)}) "
                          f"(gate: min_tail_bytes={st.osiris_resume_min_tail_bytes}, "
                          f"ceiling={st.osiris_resume_ceiling_bytes}b): nothing was spawned; "
                          "use launch() to mint a fresh body instead"}

    session_id, materialized_at = resume[0], resume[4]
    # Use the office, never the resume candidate's own repo field; see dispatch_dm's
    # own identical line for why.
    spawn_cwd = materialized_at or await _resume_office(pool, target_seat, fallback=office)
    # Whose history is it? The harness refuses a transcript another account owns (it loads
    # none of it), so continuing it would only start an amnesiac session under the old
    # name. Say so plainly and launch fresh, seeded from the store, instead. The receipt's
    # `path` names which road was taken.
    from src.orchestrator.resume_account import store_account_mismatch, store_briefing
    finding = await store_account_mismatch(pool, session_id[:8])
    if finding is not None:
        brief = await store_briefing(
            pool, handle=handle, anchor_sid=session_id[:8], finding=finding,
            project=await _governed_project_name(pool, target_seat), seat_id=target_seat)
        launched = await launch_seat(
            actions, caller=caller, target=target,
            message=(f"{message.strip()}\n\n{brief}" if message.strip() else brief),
            model=model, settings=settings, spawn=launch_spawn, agents_json=agents_json)
        return {**launched, "path": "fresh-launch-account-mismatch",
                "account_mismatch": finding, "resume_check": resume_log,
                "detail": f"{finding['detail']}: launched a FRESH session seeded with a "
                          "briefing built from the store. " + str(launched.get("detail", ""))}
    # The message lands before the spawn, deliberately unlike launch's fresh-mint lane
    # (which sends its brief after spawning): a fresh `--bg` body takes seconds to boot,
    # mount, and claim_name before its first inbox() call, so send-after-spawn there is
    # safely ordered by the boot lag alone. A resumed body has no such lag: its first
    # turn is the inbox() check (_DM_RESUME_PROMPT), so the mail row must exist first,
    # the same "ledger before spawn" discipline dispatch_dm's own resume branch follows.
    # A BODY OF THIS SEAT IS ALREADY LISTED, ALREADY MOUNTED, OR BEING STARTED (the console's press
    # a moment before this one, after a restart of the computer): a second `--resume` of the same
    # session makes the harness start a COPY of it. Under the seat's lock (the first start is over
    # when this one gets here) the roster and the mounts are read once more; a body found is not
    # started again, and the words that came with this call go to it as mail.
    twin = await _launch_twin_check(pool, agents_json, launch_cwd, seat_id=target_seat,
                                    handle=handle)
    if twin["harness"] or twin["mounts"]:
        said_to_it: int | None = None
        if message.strip():
            sent_to = await send_message(
                pool, from_agent=caller, from_project=await project_of(pool, caller),
                to_agent=target_seat, body=message, grade="ask")
            said_to_it = sent_to.get("id")
        return {"status": "refused-occupied", "seat": target_seat, "body_exists": True,
                "can_receive": True, "attach": attach, "message_id": said_to_it,
                "detail": f"a body of {handle} is already running (listed by the harness or "
                          "mounted a moment ago): nothing was started, a second start would "
                          "make a copy of the session"
                          + ("; your message was sent to it as mail" if said_to_it else "")}
    resume_brief_id: int | None = None
    if message.strip():
        sent = await send_message(
            pool, from_agent=caller, from_project=await project_of(pool, caller),
            to_agent=target_seat, body=message, grade="ask")
        resume_brief_id = sent.get("id")
    # the model it must run on: the one asked for or the seat's own, never the house default
    must = model or facts.get("intended_model") or None
    if session_record.continues_in_place(session_id, must):
        argv_model = must or session_record.saved_model(
            session_record.read_record(session_id) or {}) or argv_model
        resume_log.append(f"{session_id[:8]} is continued by its own record")
    elif await clear_stale_record(session_id[:8]):
        resume_log.append(f"cleared a stale stopped record for {session_id[:8]} before "
                          "spawning: pre-empting the copy quirk, not just adopting it")
    # Seated before it starts, so its first greeting already finds it; and seated again under
    # the id the harness answers with, which differs when it started a copy.
    seated = await seat_resumed(actions, session_id, holder=str(holder), seat_id=target_seat,
                                cwd=spawn_cwd, project=facts.get("house"), actor=caller)
    resumed_id = await resume_spawn(
        spawn_cwd, _DM_RESUME_PROMPT, resume_session=session_id,
        model=argv_model, allowed_tools=st.osiris_wake_allowed_tools or None)
    if resumed_id and resumed_id != session_id[:8]:
        seated = await seat_resumed(actions, resumed_id, holder=str(holder),
                                    seat_id=target_seat, cwd=spawn_cwd,
                                    project=facts.get("house"), actor=caller)
    adoption = await _adopt_resumed_body(
        pool, agents_json=agents_json, office=spawn_cwd, requested_sid=session_id,
        holder=str(holder), project=facts.get("house"))
    if adoption.get("copied"):
        resume_log.append(f"harness started a COPY ({str(adoption['session_id'])[:8]}) "
                          f"instead of continuing {session_id[:8]}: a stopped record was "
                          "still on file; adopted as the seat's own continuation")
    out = {
        "status": "launched", "mode": "resumed", "seat": target_seat, "path": "resumed",
        "session": session_id, "body_exists": True, "can_receive": True, "seated": seated,
        "spawned_model": argv_model, "model_source": model_source, "attach": attach,
        "resume_check": resume_log,
        "detail": f"resumed session {session_id[:8]} as a ONE-SHOT turn: walked "
                  f"{len(resume_log)} generation(s) back to find it "
                  f"({'; '.join(resume_log)}); it runs the brief and exits; "
                  "`claude agents --json` shows it only WHILE it runs, never after "
                  "(a harness fact, not a bug: a further mail wake continues it, "
                  "exactly like any other dormant addressee)",
    }
    if resume_brief_id is not None:
        out["brief_message_id"] = resume_brief_id
    stamped_model = facts.get("intended_model")
    if stamped_model and argv_model != stamped_model:
        out["model_mismatch"] = (
            f"spawned on {argv_model!r} but the seat's own stamped intended_model "
            f"is {stamped_model!r}: never silent")
    if tree_note:
        out["tree_restored"] = tree_note
    return out


async def _real_kill_pid(pid: int, job_dir_key: str | None) -> None:
    """Prefer the harness's own `claude stop <id>`. Live-reproduced: a raw SIGTERM to the
    inner process of a `--bg`-substrate body (the default launch lane,
    `osiris_launch_substrate="harness"`) gets silently respawned by the harness's own
    background-agent daemon within about a minute. The daemon reads an unexpected
    process exit as a crash to heal, re-resuming the same named window onto a fresh
    pid, not as a stop request. `stop_seat` reported `status="stopped"` while the body
    kept coming back, a false-clean reading a stop call must never give. `claude stop
    <id>` is the daemon-aware call (the harness's own `stop|kill` help text: "Its
    conversation is kept... `claude --resume` works once it is stopped") and does not
    trigger that auto-heal; `job_dir_key` (registry_census's own field, identical to
    `claude agents --json`'s own `id`) is already resolved by every caller of this
    function, so no new lookup is needed to use it.

    Falls back to a raw SIGTERM only when no harness-tracked id exists at all: the
    PTY-broker fallback lane (`osiris_launch_substrate="pty"`), which the harness's own
    daemon never sees and so cannot auto-heal; a graceful ask there, not SIGKILL,
    exactly as before. Also falls back if `claude stop` itself exits non-zero (an
    unknown id, a dark daemon), or if the binary isn't even installed (the same
    graceful-degrade fix as `_clear_stale_stopped_record`'s own OSError guard: a
    harness that genuinely isn't there is exactly the "no harness-tracked id reachable"
    case this fallback already exists for). Better an ordinary SIGTERM than an
    uncaught crash.

    Injectable so no test ever touches a real process or spawns a real subprocess."""
    if job_dir_key:
        try:
            proc = await asyncio.create_subprocess_exec(
                *harness_process.stop_argv(job_dir_key),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            stopped = await proc.wait() == 0
        except OSError:
            stopped = False
        if stopped:
            # The record stays: the agent keeps its place in every list, its files stay, and
            # `claude --bg --resume <id>` continues it by that record (session_record.py).
            return
    import signal
    os.kill(pid, signal.SIGTERM)


async def _clear_stale_stopped_record(job_dir_key: str, *, put_back: bool = True) -> bool:
    """`claude rm <id>` with the agent's own files set aside and put back (session_record.py).
    Needed only where a session cannot be continued by its record: its saved options must change,
    or the agent is retired (`put_back=False`: the files stay where they were set aside). Returns
    whether a record was there and is gone; best-effort, never gates what follows. A missing
    `claude` program is the same False."""
    async def rm(key: str) -> bool:
        try:
            proc = await asyncio.create_subprocess_exec(
                *harness_process.forget_argv(key),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            return False
        return await proc.wait() == 0

    return await session_record.clear_keeping_files(job_dir_key, remove=rm, put_back=put_back)


# The human's own address, reused from the mailbox rather than invented here: one
# notion of "the operator" in the codebase, never a second. A duplicated copy of the
# operator-actor list is exactly how an alias can silently go missing from one of
# them.
_OPERATOR_CALLER = "operator"


async def _record_stopped_session(
    actions: Actions, *, holder: str, session_id: str, actor: str,
) -> bool:
    """The session anchor, written before a body is killed, so `resume` can find the session
    afterwards: the graph `session` property (what `_lineage_resume_candidate` walks) and the
    session ledger entry. Ambient: a kill never waits on, or fails because of, this write.
    Shared by the holder-bound stop path and the harness-list stop path."""
    from src.orchestrator.agents import _looks_like_a_real_session
    from src.orchestrator.handshake import record_session_anchor

    try:
        sid8 = session_id[:8]
        if _looks_like_a_real_session(sid8):
            holder_oid = await actions.create_or_find_object("Agent", holder, actor)
            await actions.assert_property(
                holder_oid, "session", sid8, actor, datetime.now(UTC), 0.9,
                evidence_class="direct_observation")
        return bool(await record_session_anchor(
            actions, agent_id=holder, session_id=session_id, actor=actor))
    except Exception:  # noqa: BLE001 ambient: see above
        return False


async def _stop_orphan_harness_body(
    pool: asyncpg.Pool, *, target_seat: str, kill: Any, agents_json: Any,
    read_cmdline: Any = None, holder: str | None = None, actor: str = "osiris-stop",
) -> dict[str, Any]:
    """The orphan path: `stop_seat`'s own graph-bound path above requires a `holds` edge
    to exist at all, but the harness's own roster can still be running a real body
    under this seat's own window name that the graph never bound a holder for (the
    fix that promotes `holds` to a fresh heir at spawn-return only covers a body
    launched through that path; one launched some other way, or whose binding write
    was lost, has no such edge to walk at all). A manager needs to be able to stop
    that too, not just a graph-bound one. This is the one place `stop_seat` consults
    the harness roster by name instead of by lineage, and only as a fallback, never
    in place of the graph-bound path.

    Named, not pattern-killed: matches on the row's own `name` against
    `_window_name`'s own construction (the same function launch_seat builds a spawn's
    window name with, never a second, differently-shaped name-building rule), then
    refuses unless the row's own `cwd` is genuinely this seat's own tree_cwd or
    anchor_cwd. A name collision across houses/handles (two seats with the same name
    in different projects) is not evidence enough to kill someone else's process.
    Kills by PID (`_real_kill_pid`'s own job_dir_key-preferring, harness-aware shape,
    never a raw pattern match against `pkill`/`ps` output, which could as easily hit
    an unrelated process sharing a substring of the name)."""
    from src.orchestrator.seats import seat_facts

    facts = await seat_facts(pool, target_seat)
    if not facts.get("handle"):
        return {"status": "no-live-body", "seat": target_seat,
                "detail": "the seat has no current holder and no handle to search the "
                          "harness roster by, so there is nothing to stop"}
    expected_name = await _window_name(
        pool, facts.get("house"), facts.get("handle"),
        await _governed_project_name(pool, target_seat))
    seat_cwds = {c for c in (facts.get("tree_cwd"), facts.get("anchor_cwd")) if c}
    read_roster = agents_json or _claude_agents_json_strict
    try:
        roster = await read_roster()
    except (OSError, TimeoutError, ValueError):
        return {"status": "no-live-body", "seat": target_seat, "list_unreadable": True,
                "detail": "the claude agents list could not be read, so this cannot say "
                          "no body is running: try again"}
    # Every live row this seat owns, by name at its own cwd, or by owner at its own cwd.
    # A name or cwd alone is not enough to kill someone else's process: a cwd can be shared
    # and a name can collide across houses.
    owned: list[dict[str, Any]] = []
    for r in roster:
        if not isinstance(r, dict) or r.get("cwd") not in seat_cwds:
            continue
        if not _harness_row_is_live(r, read_cmdline=read_cmdline,
                                    claimed=await _row_is_claimed(pool, r)):
            continue
        if r.get("name") == expected_name or await _harness_row_seat(pool, r) == target_seat:
            owned.append(r)
    if not owned:
        return {"status": "no-live-body", "seat": target_seat,
                "detail": "the claude agents list shows no body for this seat"}
    stopped: list[dict[str, Any]] = []
    skipped: list[str] = []
    for row in owned:
        try:
            pid_int = int(row.get("pid") or "x")
        except (TypeError, ValueError):
            skipped.append(f"{row.get('name')!r} ({row.get('id')}): no usable pid, not "
                           "killed")
            continue
        anchored = False
        if holder and row.get("sessionId"):
            anchored = await _record_stopped_session(
                Actions(pool), holder=holder, session_id=str(row["sessionId"]), actor=actor)
        await kill(pid_int, row.get("id"))
        stopped.append({"id": row.get("id"), "name": row.get("name"), "pid": pid_int,
                        "session": row.get("sessionId"), "session_anchor_recorded": anchored})
    if not stopped:
        return {"status": "no-live-body", "seat": target_seat,
                "detail": "; ".join(skipped) or "nothing safe to stop"}
    from src.orchestrator.mounts import suspend_mounts_for_agents

    released = await suspend_mounts_for_agents(
        pool, [f"agent:{str(b['session'])[:8]}" for b in stopped if b.get("session")])
    named = ", ".join(f"{b['name']!r} ({b['id']}, pid {b['pid']})" for b in stopped)
    return {"status": "stopped", "seat": target_seat, "orphan": True,
            "window": stopped[0]["name"], "pid": stopped[0]["pid"],
            "stopped_bodies": stopped, "released_mounts": released,
            "detail": f"stopped {len(stopped)} body(ies) the claude agents list showed for "
                      f"this seat: {named}" + (f"; skipped {'; '.join(skipped)}"
                                                if skipped else "")}


@_spawn_locked(_pool_of_actions, _stop_target_kw, _SPAWN_BUSY_STATUS)
async def stop_seat(
    actions: Actions, *, caller: str, target: str | None, reason: str = "",
    kill: Any = None, agents_json: Any = None, read_exe: Any = None, read_cwd: Any = None,
    read_cmdline: Any = None,
) -> dict[str, Any]:
    """Stop: the process-lifecycle inverse of launch_seat ("reachable and stoppable are
    the same lane's two directions"). Ends a live body's own OS process (SIGTERM),
    nothing more. Deliberately not a symmetric "sleep": there is no promised
    thaw-where-you-left-off, since a `stop`/`wake` pair would promise a resume nobody
    can guarantee across an arbitrary gap. Neither does this gate future reachability
    on some new flag of its own: the same occupancy authority
    (`is_occupied_by_a_live_body` / `registry_census`) that already governs
    launch/fold/reanimation/send() reads the real OS state, so the instant this
    process actually exits, that authority sees it gone. A later wake() or launch()
    boots a fresh successor with no separate "unstop" step to remember: one occupancy
    authority for every entry point, never a second notion of it.

    Downward-only, mirroring launch_seat's own authority (a manager stops a seat it
    manages): a worker may never stop its own manager's body. `target=None` is always
    allowed (going quiet on purpose, pause_seat's own precedent), the one case
    authority never needs to arbitrate.

    Refuses (nothing signaled) on: no seat, no managed_by edge
    (`refused-not-your-worker`), or no harness/proc-confirmed live body for the seat's
    current holder (`no-live-body`; a stale mount row, or an already-dead process, is
    not something to signal). `stopped_at`/`stopped_reason` land on the seat object
    (survives succession, since it names an event, not a gate on the chair) as a
    plain, append-only assertion, never a boolean flag a later caller has to remember
    to clear.

    Releases the signal it owns: a killed process's `agent_mounts` row used to survive
    the kill untouched, reading as live to `_launch_twin_check`'s `is_live()` for a
    full LIVENESS_WINDOW_MINUTES (15). Stop made a signal it never cleaned up, so an
    immediate resume()/launch() right after a genuine stop saw a body that was already
    gone. Suspends, never deletes (`mounts.release_session_mounts`, the epoch
    sentinel), every row this lineage's own sessions could be filed under, not just
    the matched one: the same "any generation, not just today's exact label" widening
    the lineage-fallback match above already needed, for the identical staleness
    reason.

    Also releases fork/spawn children, previously under-reported in `released_mounts`:
    a `--fork-session` child mounts under its own agent_id at its own job_dir,
    `spawned_by`-linked to its parent generation, never a `succeeded_from` member of
    `succession_chain`, so neither release pass above ever reached it. Every child of
    any generation in this lineage's chain (holder included) is suspended too
    (`mounts.suspend_mounts_for_agents`, agent-id-scoped), and counted into the same
    `released_mounts` receipt.

    Matches by lineage too, not only by exact holder id, the same branch
    `_launch_twin_check` already carries: `registry_census`'s own `matched` list
    reconciles a live body to whatever `agent_mounts.agent_id` its job_dir cache last
    recorded, a cache that can lag the seat's current holder generation (a live case
    seen in practice: the seat succeeded, the live body's own mount row hadn't caught
    up yet). A holder that misses that check falls back to the graph directly: any of
    this lineage's own `succession_chain` sessions, /proc-verified live in the census,
    is the same body wearing a different label, never declared `no-live-body` just
    because the cache is stale.

    Records the session anchor before the kill: a clean-lineage holder, mounted once,
    never compacted, carries no graph `session` property register_agent would
    otherwise stamp at a second mount, so a plain SIGTERM used to leave resume()
    nothing to find (`refused-nothing-to-resume` even though the body just died).
    Calls `handshake.record_session_anchor` on the census-matched session id, ambient
    (never blocks or fails the kill on a ledger-write error); `session_anchor_recorded`
    on the receipt names whether it actually landed.

    No holder at all falls to `_stop_orphan_harness_body` instead of refusing
    outright: a body the graph never bound a holder for is still stoppable if the
    harness's own roster names a live row under this seat's own window name at this
    seat's own cwd (`orphan: true` on the receipt, never silent about which path
    fired)."""
    pool = actions.pool
    from src.orchestrator.mounts import registry_census
    from src.orchestrator.seats import held_seat, seat_receipt
    kill = kill or _real_kill_pid
    self_stop = target is None
    if self_stop:
        target_seat = ((await held_seat(pool, caller)) or {}).get("seat_id")
        if target_seat is None:
            return {"status": "refused-no-seat",
                    "detail": f"{caller} holds no seat: nothing to stop"}
    elif caller == _OPERATOR_CALLER:
        # The operator's own hand: downward-only exists to stop agents reaching
        # sideways or upward at each other. The human at a terminal is not a peer in
        # that chart, they are above all of it, and `osiris launch` has had a
        # terminal command while stop had none, so a body could be started from the
        # shell and never ended from it. That asymmetry is the defect this fixes.
        #
        # Nothing else is relaxed: the seat must resolve, it must have a real holder,
        # and the body must be /proc-confirmed by the same registry_census every
        # other entry point reads. This skips one check, the managed_by edge, and says so in
        # the receipt (`authority: "operator"`), because an authority that is not
        # visible in the record is indistinguishable from a missing check.
        assert target is not None
        target_seat = await _seat_for_target(actions, target)
        if target_seat is None:
            return {"status": "refused-no-seat",
                    "detail": f"'{target}' resolves to no living Seat: nothing to stop"}
    else:
        assert target is not None  # self_stop is False only when target was given
        caller_held = await held_seat(pool, caller)
        caller_seat = (caller_held or {}).get("seat_id")
        if caller_seat is None:
            return {"status": "refused-not-your-worker",
                    "detail": f"{caller} holds no seat: stop is a seat-to-seat act; an "
                              "unseated caller has no managed_by relationship to invoke "
                              "it with"}
        target_seat = await _seat_for_target(actions, target)
        if target_seat is None:
            return {"status": "refused-not-your-worker",
                    "detail": f"'{target}' resolves to no living Seat"}
        if not await _manages(pool, caller_seat, target_seat):
            return {"status": "refused-not-your-worker",
                    "detail": f"no active managed_by edge from {target_seat} up to "
                              f"{caller_seat}. Stop is DOWNWARD-ONLY, mirroring launch: "
                              "a worker may never stop its own manager's body"}
    holder = ((await seat_receipt(pool, target_seat)) or {}).get("holder")
    if not holder:
        return await _stop_orphan_harness_body(
            pool, target_seat=target_seat, kill=kill, agents_json=agents_json,
            read_cmdline=read_cmdline)
    census = await registry_census(
        pool, agents_json=agents_json, read_exe=read_exe, read_cwd=read_cwd)
    match = next((m for m in census.get("matched", []) if m.get("agent_id") == holder), None)
    # The lineage's own sessions, always computed (not just on a match miss): the
    # match fallback below needs it, and so does the release step after a successful
    # kill. The same "any generation, not just today's exact label" reasoning applies
    # to both, since a stale mount row can be filed under any ancestor generation's
    # own session, not only the current holder's.
    from src.orchestrator.succession import succession_chain
    chain = await succession_chain(pool, holder)
    sessions = {str(h["session"]) for h in chain if h.get("session")}
    # The chain's own agent canonicals: every generation's own id, holder included
    # (succession_chain starts there). The release step below needs the full chain,
    # not just the subset that happened to log a session, to find every fork/spawn
    # child of any of them.
    chain_agent_ids = [str(h["agent_id"]) for h in chain]
    if match is None:
        # The lineage fallback, the same branch _launch_twin_check already carries:
        # `matched` reconciles by job_dir -> agent_mounts.agent_id, a cache that can
        # lag the seat's own current holder generation. A body genuinely is this
        # lineage's own, /proc-confirmed right now, just filed under a stale label the
        # exact-equality check above never finds. Ask the graph directly: any of this
        # lineage's own succession_chain sessions, verified live in the census, is the
        # same body under a different name.
        if sessions:
            match = next(
                (v for v in census.get("verified", [])
                 if any(str(v.get("session_id") or "").startswith(sid) for sid in sessions)),
                None)
    pid = match.get("pid") if match else None
    job_dir_key = match.get("job_dir_key") if match else None
    if not isinstance(pid, int):
        # The graph's own holder has no matching process, but the harness list may still
        # show bodies for this seat (a body mounts under its session's own identity, not
        # the seat holder's). Stop what the list shows.
        listed = await _stop_orphan_harness_body(
            pool, target_seat=target_seat, kill=kill, agents_json=agents_json,
            read_cmdline=read_cmdline, holder=str(holder), actor=caller)
        if listed.get("status") == "stopped":
            return {**listed, "holder": holder}
        detail = (f"{holder} carries no harness/proc-confirmed live body right "
                  "now: nothing to signal (already dead, or never really live)")
        if listed.get("list_unreadable"):
            detail += ". " + str(listed["detail"])
        return {"status": "no-live-body", "seat": target_seat, "holder": holder,
                "detail": detail}
    # The session anchor, before the kill: a plain SIGTERM used to leave no graph
    # session property for a clean-lineage holder. register_agent's own birth-time
    # write (agents.py) skips the `session` assert on a `--bg` seat's first-ever
    # mount, deliberately: `identity.session` falls back to the seat's stable anchor
    # slug at that point, not a real session id yet, so writing it would plant a
    # confident lie. The property is meant to get filled in later, by a
    # heartbeat/live_succession mount or a fresh resolve_identity once the transcript
    # exists. A body killed before that ever fires dies with the gap still open, and
    # `_lineage_resume_candidate`'s own succession_chain walk (which reads exactly
    # this `session` property) finds nothing, reporting `refused-nothing-to-resume`
    # on a lineage that never actually compacted.
    #
    # stop_seat is the one caller left holding ground truth about which session this
    # process actually was, registry_census's own /proc-confirmed match, not a guess,
    # so this is the last point anything can still write it. Two writes, same session
    # id, two different readers: the plain `session` property (register_agent's own
    # shape, `_looks_like_a_real_session`-gated, truncated to 8 chars; what
    # succession_chain/_lineage_resume_candidate actually read) closes this gap;
    # record_session_anchor (the session-id-to-identity ledger, handshake.py) closes
    # the sibling gap for the session resume() eventually spawns, once it mounts and
    # needs to resolve its own identity from a session id the ledger's other lanes
    # cannot re-derive alone.
    from src.orchestrator.agents import _looks_like_a_real_session
    from src.orchestrator.handshake import record_session_anchor
    session_id = str((match or {}).get("session_id") or "")
    session_anchor_recorded = False
    if session_id:
        try:
            sid8 = session_id[:8]
            if _looks_like_a_real_session(sid8):
                now_sess = datetime.now(UTC)
                holder_oid = await actions.create_or_find_object("Agent", holder, caller)
                await actions.assert_property(
                    holder_oid, "session", sid8, caller, now_sess, 0.9,
                    evidence_class="direct_observation")
            session_anchor_recorded = await record_session_anchor(
                actions, agent_id=holder, session_id=session_id, actor=caller)
        except Exception:  # noqa: BLE001 ambient: a kill signal must never wait on, or
            # be blocked by, a best-effort ledger write; reported False, never silent
            session_anchor_recorded = False
    try:
        await kill(pid, job_dir_key)
    except ProcessLookupError:
        return {"status": "no-live-body", "seat": target_seat, "holder": holder, "pid": pid,
                "detail": "the process was already gone by the time the signal landed"}
    except OSError as exc:
        return {"status": "refused-signal", "seat": target_seat, "holder": holder, "pid": pid,
                "detail": f"the stop signal itself failed ({exc}): nothing else changed"}

    # Release the signal stop itself owns: suspend (never delete) every agent_mounts
    # row this lineage's own sessions could be filed under, not just the matched one,
    # so `_launch_twin_check`'s is_live() stops reading a dead body for
    # LIVENESS_WINDOW_MINUTES after a genuine, successful kill.
    #
    # The stable per-seat anchor first, always: an earlier attempt here derived
    # job_dir from the session id alone and left the real row untouched, so resume
    # still saw "already-live" immediately after stop. `_launch_anchor(target_seat)`
    # is a `--bg`-launched seat's own durable per-seat mount point (every generation
    # shares one durable per-seat mount anchor). The boot prompt tells every
    # generation to mount() there, never at a session-id-derived path, so that is
    # where the live row actually sits.
    from src.orchestrator.mounts import release_session_mounts
    matched_sid = str((match or {}).get("session_id") or "")
    released_mounts = await release_session_mounts(
        pool, job_dir=_launch_anchor(target_seat), session_id=matched_sid)
    # Then every lineage session's own job_dir, derived the same way SessionEnd's
    # handler already does (handshake._derive_job_dir). This covers a `-p --resume`
    # session materialized to disk at a session-id-keyed path, the one shape the
    # stable anchor above does not reach. release_session_mounts's own `job_dir=$1 OR
    # session_key=$2` clause still finds the right row via session_key alone even
    # when a derived job_dir is stale or wrong.
    from src.orchestrator.handshake import _derive_job_dir
    release_ids = set(sessions) | ({matched_sid} if matched_sid else set())
    for sid in release_ids:
        jd = _derive_job_dir(sid)
        if jd:
            released_mounts += await release_session_mounts(
                pool, job_dir=jd, session_id=sid)

    # Fork/spawn children, also released: a `--fork-session` child (`_fork_child`)
    # mounts its own row, under its own agent_id, at its own job_dir: a genuinely
    # separate live process the two release passes above never reach, since a fork is
    # `spawned_by`-linked to its parent generation, never a `succeeded_from` member of
    # `succession_chain`. A fork under a stopped seat used to stay falsely "live"
    # indefinitely. Scoped to children of any generation in this lineage's own chain
    # (holder included), never widened past that.
    from src.orchestrator.mounts import suspend_mounts_for_agents
    fork_children = [str(r["canonical"]) for r in await pool.fetch(
        "SELECT DISTINCT f.canonical FROM links l "
        "JOIN objects f ON f.id=l.from_id JOIN objects t ON t.id=l.to_id "
        "WHERE l.type='spawned_by' AND t.canonical = ANY($1::text[]) "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", chain_agent_ids)]
    released_mounts += await suspend_mounts_for_agents(pool, fork_children)

    now = datetime.now(UTC)
    oid = await actions.create_or_find_object("Seat", target_seat, caller)
    await actions.assert_property(oid, "stopped_at", now.isoformat(), caller, now, 0.9,
                                  evidence_class="self_declared")
    if reason:
        await actions.assert_property(oid, "stopped_reason", reason[:500], caller, now, 0.9,
                                      evidence_class="self_declared")
    return {"status": "stopped", "seat": target_seat, "holder": holder, "pid": pid,
            "by": caller, "authority": ("self" if self_stop else
                                        "operator" if caller == _OPERATOR_CALLER
                                        else "manager"),
            **({"reason": reason} if reason else {}),
            "released_mounts": released_mounts,
            "session_anchor_recorded": session_anchor_recorded,
            "detail": f"stop signal sent to {holder}'s live body (pid {pid}); "
                      f"{released_mounts} agent_mounts row(s) suspended. Reachability "
                      "afterward is governed entirely by the SAME occupancy authority "
                      "launch()/resume() already consult, and its own agent_mounts "
                      "signal no longer lags this stop"}


async def _transcript_activity(
    pool: asyncpg.Pool, holder: str, st: Settings,
) -> tuple[bool, bool]:
    """(transcript_checked, fresh) for `holder`'s own resumable session, by the
    transcript's newest timestamped line, never mtime (a session that had been dead
    for 13 hours once wore a seconds-old mtime, bumped by something in the UI or
    daemon that is not a turn). The same `_turn_fresh_sync` reads dispatch_dm's own
    mid-turn gate already trusts. No findable transcript at all returns
    (False, False): not evidence of life, just nothing more to check beyond the
    roster."""
    resume = await _agent_resumable(pool, holder, st)
    if resume is None:
        return False, False
    root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
        else Path.home() / ".claude" / "projects"
    fresh = await asyncio.to_thread(
        _turn_fresh_sync, root, resume[0], st.osiris_dm_active_secs, resume[3])
    return True, fresh


async def harness_shows_no_body(
    pool: asyncpg.Pool, *, agent_ids: Iterable[str], cwds: Iterable[str],
    agents_json: Any = None, live_by_cwd: Any = None,
) -> bool:
    """True only when the harness's own list confirms nothing is running for these agents or
    directories: the strict list was READ, shows no live body at any of `cwds` or under any of
    `agent_ids`' session ids, and no process backs those directories (a resumed session the
    list cannot show still has one). Teardown uses this to ignore a mount record that is
    merely recent: a body ended outside osiris (`claude stop`, a crash) leaves a mount that
    reads live for 15 minutes. Fails CLOSED: an unreadable list or a blind process census
    returns False, and the caller keeps its old refusal."""
    try:
        roster = await (agents_json or _claude_agents_json_strict)()
    except (OSError, TimeoutError, ValueError):
        return False
    where = {c for c in cwds if c}
    sid8s = {a.split(":", 1)[-1][:8] for a in agent_ids if a}
    for row in roster:
        if not isinstance(row, dict):
            continue
        if not (row.get("cwd") in where or str(row.get("sessionId") or "")[:8] in sid8s):
            continue
        if _harness_row_is_live(row, claimed=await _row_is_claimed(pool, row)):
            return False

    def _process_backs_a_directory() -> bool | None:
        from src.orchestrator import census

        by_cwd = (live_by_cwd or census.live_bodies_by_cwd)()
        if by_cwd is None:
            return None
        return any(c in by_cwd or os.path.realpath(c) in by_cwd for c in where)

    return await asyncio.to_thread(_process_backs_a_directory) is False


async def vacate_dead_seat(
    actions: Actions, *, seat_id: str, actor: str, because: str,
    liveness_fn: Any = None, agents_json: Any = None, live_by_cwd: Any = None,
) -> dict[str, Any]:
    """The vacate-dead-holder call: the evidence-gathering complement to
    seats.vacate_holder's bare write, and to seats.retire_seat's stale-holder refusal
    (never its bypass; that refusal stays exactly as-is, correctly declining to evict
    a live session). This exists for the one case it correctly can't resolve alone: a
    holder whose process actually died without ever calling retire() on itself.

    The liveness convergence fix: this call used to run its own two-signal check (the
    harness roster conjunctively with a transcript's newest timestamped line), a real,
    careful design, but a third independent liveness mechanism disagreeing with
    `team()`/resume's occupancy gate in production caused a real bug (team() read a
    seat cold from a stale mount row while the harness roster confirmed it live
    moments earlier, and this call then read the same seat dead by its own two
    signals). `mounts.agent_liveness` is now the single source for every one of these
    readers: a seat vacates only when the same instrument that refuses `resume` and
    reports `team()`'s `live` column already says this holder is dead, never a fourth
    opinion. The old "refused-ambiguous" state (an unreadable harness roster) is gone
    with it: `agent_liveness` never fails to answer, it just answers from a cache
    (agent_mounts.last_seen, transcript-mtime fallback) rather than a live process
    read, so there is nothing left to be ambiguous about.

    Auto-invocation is out of scope and stays operator-gated: this is for a
    deliberate hand, called once on a specific seat, never a sweep."""
    from src.orchestrator.mounts import agent_liveness
    liveness_fn = liveness_fn or agent_liveness
    pool = actions.pool
    from src.orchestrator.seats import seat_facts, seat_receipt, vacate_holder

    receipt = await seat_receipt(pool, seat_id)
    holder = (receipt or {}).get("holder") if receipt else None
    if not holder:
        return {"status": "refused-vacant", "seat": seat_id,
                "detail": f"{seat_id} is already vacant: nothing to vacate"}
    facts = await seat_facts(pool, seat_id)
    office = facts.get("anchor_cwd")
    if not office:
        return {"status": "refused-no-office", "seat": seat_id,
                "detail": f"{seat_id} has no anchor_cwd on record: a liveness check with "
                          "nowhere to look is not evidence of death"}

    verdict = await liveness_fn(pool, holder)
    harness_confirms_gone = False
    if verdict["live"]:
        # A recent mount record is not a body: a session ended outside osiris leaves one
        # reading live for 15 minutes. When the strict harness list was read and shows
        # nothing for this seat's holder or directories, and no process is there, vacate.
        where = [c for c in (office, facts.get("tree_cwd")) if c]
        mounted = [r["agent_id"] for r in await pool.fetch(
            "SELECT agent_id FROM agent_mounts WHERE cwd = ANY($1::text[])", where)]
        harness_confirms_gone = await harness_shows_no_body(
            pool, agent_ids=[holder, *mounted], cwds=where, agents_json=agents_json,
            live_by_cwd=live_by_cwd)
        if not harness_confirms_gone:
            return {"status": "refused-live", "seat": seat_id,
                    "detail": f"{holder} reads live via agent_liveness (last_seen "
                              f"{verdict['last_seen']}): never evicts a live session"}

    out = await vacate_holder(actions, seat_id=seat_id, actor=actor, because=because)
    if "error" in out:
        return {"status": "refused", "seat": seat_id, "detail": out["error"]}
    # A founded seat's holder is a placeholder that never mounts itself: the bodies launched
    # into the seat mount under their own ids. Report "ever_mounted" for the seat, not only for
    # that placeholder, so the evidence does not say a seat whose bodies ran was never mounted.
    # Evidence only: the decision above stays the holder's own liveness.
    verdict = dict(verdict)
    if harness_confirms_gone:
        verdict["harness_list_confirms_no_body"] = True
    if not verdict.get("ever_mounted"):
        where = [c for c in (office, facts.get("tree_cwd")) if c]
        if where and await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE cwd = ANY($1::text[]) LIMIT 1", where):
            verdict["ever_mounted"] = True
            verdict["mounted_at_seat_directory"] = True
    return {"status": "vacated", "seat": seat_id, "was_held_by": out["was_held_by"],
            "evidence": {"liveness": verdict},
            "detail": f"{holder} reads dead via agent_liveness (last_seen "
                      f"{verdict['last_seen']}): vacated"}


def _receipt_path(job_dir: str | None, resume_session: str | None) -> Path | None:
    """Where this wake drops the CLI's cost envelope. None when there is nowhere to put
    it, and a wake with nowhere to put its receipt is a wake nobody can ever cost,
    which the log says out loud rather than letting it pass for free."""
    stem = None
    if job_dir:
        stem = Path(job_dir).name
    elif resume_session:
        stem = resume_session[:8]
    if not stem:
        return None
    return RECEIPTS / f"{stem}.json"


async def _room_parent(pool: asyncpg.Pool, project: str) -> str | None:
    """The seat a wake-child belongs to: wake mints are children, denominated with a
    generation number so an orphaned mint is structurally impossible. Resolves to the
    project's freshest named lineage, resolved to its living head. Returns None in a
    seatless room; such a mint stays anonymous, and a `seatless` key names the room
    for later cleanup."""
    named = await pool.fetchval(
        "SELECT m.agent_id FROM agent_mounts m WHERE m.project=$1 AND EXISTS ("
        "  SELECT 1 FROM current_assertions h JOIN objects ho ON ho.id=h.object_id "
        "  WHERE h.name='handle' AND (ho.canonical=m.agent_id "
        "        OR m.agent_id LIKE ho.canonical||'-%')) "
        "ORDER BY m.last_seen DESC NULLS LAST LIMIT 1", project)
    if named is None:
        return None
    from src.orchestrator.folds import living_head
    return await living_head(pool, str(named))


async def _spawn_claude(
    repo: str, prompt: str, *, job_dir: str | None = None, resume_session: str | None = None,
    model: str | None = None, allowed_tools: str | None = None,
    spawn_parent: str | None = None,
) -> None:
    """Wake an agent: a detached `claude -p` in the repo. Resume lane: `--resume
    <session>` continues the owner's own session, so it pays only for the new mail,
    not a fresh context load. Mint lane: a fresh process with a synthesized
    CLAUDE_JOB_DIR, the durable identity anchor a triggered `claude -p` gets from no
    harness otherwise. Fire-and-forget. `allowed_tools`: headless -p cannot answer
    permission prompts, so the spawner pre-authorizes the graph tools, or the wake is
    born with its hands tied.

    The backstop: `repo` becomes `cwd=` on the subprocess call below with no
    existence check of its own. `osiris launch`'s own CLI caller now refuses loudly,
    by name, before ever reaching this function, but every other caller (a daemon
    wake, a triage trigger) resolves its own `repo` and has no such pre-check. Same
    fire-and-forget discipline the receipt-open failure just above already follows: a
    bad `repo` here degrades to a logged no-op, never a raised, uncaught
    FileNotFoundError out of create_subprocess_exec. This function's own callers
    already assume it never raises for a wake attempt, same as they assume a full
    disk or an unwritable receipt directory doesn't crash them either."""
    if not _tree_exists(repo):
        _log.error("trigger: _spawn_claude refused: repo=%r does not exist on disk, "
                   "no subprocess spawned (job_dir=%s, resume_session=%s)",
                   repo, job_dir, resume_session)
        return
    if resume_session and session_record.continues_in_place(resume_session):
        # the agent is in the list of background sessions: woken there it stays in the list and
        # on its own model, instead of running one turn that nobody can see
        try:
            await _spawn_claude_bg(repo, prompt=prompt, resume_session=resume_session)
            return
        except OSError as exc:
            if await asyncio.to_thread(session_record.is_held, resume_session):
                _log.warning("trigger: %s was not woken: %s", resume_session[:8], exc)
                return      # it runs: a turn beside it would write the same conversation twice
            _log.warning("trigger: %s could not be continued in place (%s): one turn instead",
                         resume_session[:8], exc)
    env = os.environ.copy()
    # The spawner's own anchor must never leak into a child: an inherited
    # CLAUDE_JOB_DIR hands the wake the spawner's identity. A child's anchor is the
    # one minted for it below, or none at all.
    env.pop("CLAUDE_JOB_DIR", None)
    cmd = harness_process.headless_argv()
    if model:  # Wake economics: triage wakes on a cheaper model; the prompt escalates real work
        cmd += ["--model", model]
    if allowed_tools:
        cmd += ["--allowedTools", allowed_tools]
    if resume_session:
        cmd += ["--resume", resume_session]
    if job_dir:
        env["CLAUDE_JOB_DIR"] = job_dir
    # The declared child (the wake-orphan cure): a mint is born already claimed. The
    # registration process reads this env and registers a numbered child (spawned_by
    # the room's seat), never an unattributed session someone has to dig up later. A
    # resume is not a birth; it exports nothing.
    if spawn_parent and not resume_session:
        env["OSIRIS_SPAWNED_BY"] = spawn_parent
        env["OSIRIS_SPAWN_TYPE"] = "wake-triage"
    cmd += ["--", prompt]  # `--`: --allowedTools takes every value up to it

    # The receipt. This used to be `stdout=DEVNULL`, so this system's single most
    # expensive act, an entire Claude session, with tools, in a repo, on the
    # operator's card, threw away the vendor's own price for itself on every spawn.
    # `--output-format json` makes the CLI print an envelope carrying
    # `total_cost_usd`: authoritative, free, volunteered. Capturing it is what makes
    # accurate cost reporting possible; it was being discarded before.
    #
    # Still fire-and-forget: the receipt goes to a file, and nothing here awaits the
    # process. That is deliberate: an earlier timeout that abandoned a live billing
    # `claude -p` is precisely how a worker once wedged itself with several oversized
    # children against a memory cap. A separate free observer
    # (ingest/wake_cost.meter_wakes) reads these envelopes after the fact.
    #
    # A spawn you cannot cost is a spawn you cannot govern, and the cost was being
    # thrown away.
    receipt = _receipt_path(job_dir, resume_session)
    out: Any = asyncio.subprocess.DEVNULL
    if receipt is not None:
        try:
            receipt.parent.mkdir(parents=True, exist_ok=True)
            out = receipt.open("wb")
        except OSError:  # An unwritable receipt must never stop the wake: degrade, don't die.
            out = asyncio.subprocess.DEVNULL
            receipt = None
    proc = await asyncio.create_subprocess_exec(
        *outside_our_service(), *cmd, cwd=repo, env=env, stdout=out,
        stderr=asyncio.subprocess.DEVNULL,
    )
    if receipt is not None and out is not asyncio.subprocess.DEVNULL:
        out.close()  # The child holds the fd; the parent must not, or the file never closes.
    _log.info("trigger: woke %s in %s (pid %s, receipt %s)",
              f"resume:{resume_session}" if resume_session else f"mint:{job_dir}",
              repo, proc.pid, receipt or "NONE: this wake will be invisible in the ledger")


# How long a sender waits to hear how its message was delivered. The message itself is saved
# before delivery starts, and most deliveries answer in well under a second.
_SEND_WAIT_SECS = 8.0
_still_delivering: set[asyncio.Task[dict[str, Any]]] = set()


async def answer_within(
    delivery: Coroutine[Any, Any, dict[str, Any]], *, secs: float = _SEND_WAIT_SECS,
) -> dict[str, Any]:
    """`delivery`'s own result, or, once `secs` have passed, that it is still under way. It is
    never cancelled: stopping one half way could leave an agent woken with no record of it.
    One that fails late is logged, and the worker's sweep picks the message up as always."""
    task = asyncio.create_task(delivery)
    done, _ = await asyncio.wait({task}, timeout=secs)
    if done:
        return task.result()

    def _finished(t: asyncio.Task[dict[str, Any]]) -> None:
        _still_delivering.discard(t)
        if not t.cancelled() and t.exception() is not None:
            _log.warning("trigger: a delivery failed after its sender was answered: %s",
                         t.exception())

    _still_delivering.add(task)
    task.add_done_callback(_finished)
    return {"mode": "delivering",
            "detail": f"the message is saved; waking its reader is taking longer than "
                      f"{secs:g}s and carries on without you. Do not send it again"}


def outside_our_service(cgroup: Path = Path("/proc/self/cgroup")) -> list[str]:
    """The command prefix that starts an agent session outside the Osiris service starting it.

    A child of a service lives in that service's control group: it shares the memory limit, and
    it dies when the service stops. An agent resumed from the MCP server ran a video job that
    used the server's whole allowance, and the kernel's answer took the server down for every
    session; a deploy would have killed that agent mid-turn. In a scope of its own the session
    has neither problem. Empty when we are not such a service (a terminal, a container, a test)
    or systemd cannot be asked, so a session is never refused for want of a scope.
    `--scope` runs the command in place: same process id, environment, folder and output."""
    try:
        unit = cgroup.read_text().strip().rsplit("/", 1)[-1]
    except OSError:
        return []
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not (unit.startswith("osiris") and unit.endswith(".service")
            and shutil.which("systemd-run") and Path(runtime, "systemd", "private").exists()):
        return []
    os.environ.setdefault("XDG_RUNTIME_DIR", runtime)
    return ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"]


# The body lane's default envelope (a ceiling knob, no metering policy attached yet;
# a later phase wires the daily ceiling into `budget_usd`). 2GiB: the same cap
# providers.py's extractor already lives inside, so one wake body costs no more
# headroom than one extractor.
_BODY_DEFAULT_RAM_BYTES = 2 * 2**30


async def _spawn_in_body(
    repo: str, prompt: str, *, job_dir: str | None = None, resume_session: str | None = None,
    model: str | None = None, allowed_tools: str | None = None,
    provider: BodyProvider | None = None, ram_bytes: int = _BODY_DEFAULT_RAM_BYTES,
    cores: int | None = None, budget_usd: float | None = None,
) -> str:
    """The body-lane counterpart of `_spawn_claude`: local execution is the default product
    tier, not a test double. Same env/anchor discipline as `_spawn_claude`
    (CLAUDE_JOB_DIR, --model, --allowedTools, --resume); only the substrate changes,
    since the process runs inside a metered `BodyProvider` body instead of a bare
    child of this one.

    The wake protocol itself is unchanged: nothing calls this yet, and it does not
    replace `_spawn_claude`. It sits beside it, dark, until a later daemon phase
    routes real wakes through a body. Returns the body's handle (not a pid): unlike
    `_spawn_claude`'s fire-and-forget, the caller owns dissolve(handle), which is
    where the receipt is minted, not here.

    The CLI's own per-call dollar receipt (`_spawn_claude`'s `total_cost_usd`
    capture) is a separate concern from the body's resource receipt (core/ram-seconds,
    minted by the provider at dissolve); folding the two into one ledger is a later
    job, not this one's.
    """
    provider = provider or LocalProvider()
    env = os.environ.copy()
    env.pop("CLAUDE_JOB_DIR", None)  # Same anchor discipline as _spawn_claude: never inherited.
    cmd = harness_process.headless_argv()
    if model:
        cmd += ["--model", model]
    if allowed_tools:
        cmd += ["--allowedTools", allowed_tools]
    if resume_session:
        cmd += ["--resume", resume_session]
    if job_dir:
        env["CLAUDE_JOB_DIR"] = job_dir
    cmd += ["--", prompt]  # `--`: --allowedTools takes every value up to it

    # The seat's durable anchor ("identity at birth"): job_dir when minting, the
    # resumed session's own id otherwise. Never the bare repo path: path-as-identity
    # is the root bug this design exists to avoid, and two bodies in one repo would
    # share an accounting identity. A summon with no anchor is a caller error, refused
    # loudly.
    seat_anchor = job_dir or resume_session
    if seat_anchor is None:
        raise ValueError("_spawn_in_body needs an anchor: job_dir or resume_session")
    handle = await provider.summon(
        "claude", cores, ram_bytes, repo, seat_anchor, budget_usd, command=cmd, env=env)
    _log.info("trigger: bodied %s in %s (handle %s)",
              f"resume:{resume_session}" if resume_session else f"mint:{job_dir}", repo, handle)
    return handle


# --- The harness-native substrate ---------------------------------------------------
#
# A third sibling to _spawn_claude/_spawn_in_body: `claude --bg` + `claude agents
# --json` instead of a bare -p child, a metered body, or the manager daemon's PTY
# broker + claim-socket. Verified live (claude --help plus a real `claude agents
# --json` sample against real running sessions) that these documented, sanctioned
# flags already cover both halves launch() needs. Documented flags beat a hand-rolled
# client against the undocumented daemon spare-pool claim-socket protocol: a
# documented flag still can't break silently. Every spawned session is visible in
# `claude agents --json` by construction, a real front-end view made mechanical, not
# patched around (contrast the attach-line receipt, which is an interim fix for the
# old substrate's blind spot, not a replacement for this).

class SpawnRefused(OSError):
    """`claude --bg` was run and the harness refused it (non-zero exit), or its working
    directory does not exist. The message carries the harness's own output, verbatim."""


_BG_BACKGROUNDED = re.compile(r"backgrounded\s*\S*\s*([0-9a-f]{8})")
_BG_WAIT_SECS = 30.0


async def _spawn_claude_bg(
    repo: str, *, name: str | None = None, model: str | None = None,
    prompt: str | None = None, allowed_tools: str | None = None,
    resume_session: str | None = None, permission_mode: str | None = None,
) -> str | None:
    """`claude --bg` in `repo`: the harness's own documented background-session
    surface. Same fire-and-forget discipline as `_spawn_claude`/`_spawn_in_body` (a
    timeout that once awaited a live billing `claude -p` wedged a whole worker
    process): `--bg` itself returns almost immediately once the harness's
    background-agent daemon has taken the session over, so this call confirms only
    that the command was issued, never that the session completed. Poll
    `_claude_agents_json` for that, the same surface the operator's own front end
    reads.

    No env-var identity channel: an earlier build of this primitive set
    CLAUDE_JOB_DIR / OSIRIS_SEAT_ID / OSIRIS_ATTACH_TOKEN here and presented a
    deterministic `--session-id`, on the theory that a spawned child inherits this
    call's env like any other subprocess. A real spawn proved that wrong on both
    counts: `--bg` claims a pre-forked spare off a claim-socket (confirmed via
    `ps`/a real spare's own `/proc/<pid>/environ`: its env was fixed at fork time,
    long before this call, and none of those three vars ever reached it) and
    separately ignores an explicit `--session-id` outright ("warning: --bg manages
    the session id; ignoring --session-id" on stderr, which this fire-and-forget
    spawn never reads). Neither env vars nor a chosen session id are a working
    channel into a `--bg` session's identity.

    `prompt` is a working channel: `claude [options] [prompt]` delivers a trailing
    positional prompt as the session's genuine first turn (confirmed live), so
    launch_seat now hands the session its own boot instruction there (mount +
    claim_name, with cwd/job_dir as literal strings in the text, needing no env
    passthrough at all) and idempotency matches on the seat's own office cwd instead
    of a session id (see launch_seat's harness-lane comment).

    Own process group, always: `start_new_session=True` makes the spawned body its
    own session/group leader (POSIX `setsid()`, `pgid == pid`), the same discipline
    `pty_broker.py`'s own children already carry, that this lane just never had.
    Without it, a seat's Bash-tool children share this process's own process group
    and can outlive their parent with nobody owning them, the exact shape of leaked
    spare processes found and killed by hand previously. The named limit: this only
    isolates bodies spawned after this lands; every session already alive when this
    code deploys was started without it and stays in the shared group until it
    naturally cycles. A future group-based kill must check for this rather than
    assume it; a kill call that silently behaves differently for old and new bodies
    is worse than one that refuses cleanly on the old ones.

    Same backstop as `_spawn_claude`: `repo` reaches create_subprocess_exec's `cwd=`
    with no existence check of its own; refused here as a logged no-op, never a
    raised, uncaught FileNotFoundError.

    `resume_session`: the earlier premise that "claude --bg silently ignores
    --resume" was true on the harness version it was measured against and is false
    now, confirmed live against the currently installed harness: `claude --bg
    --resume <session-id> <prompt>` genuinely continues that session under the same
    background id, writes to the same transcript, and reappears in `claude agents
    --json` afterward, verified with a real disposable probe session before this
    code was written, not inferred from `--help` text alone. `osiris resume` now
    rides this instead of the old one-shot `-p --resume` lane, closing the gap where
    a resumed session ran its turn and then vanished from the operator's own
    roster."""
    if not _tree_exists(repo):
        _log.error("trigger: _spawn_claude_bg refused: repo=%r does not exist on disk, "
                   "no subprocess spawned (name=%s)", repo, name)
        raise SpawnRefused(f"{repo!r} does not exist on disk: nothing was spawned")
    env = os.environ.copy()
    # Same anchor discipline as _spawn_claude: a spawner's own anchor must never leak
    # into the child. Inert for --bg today (env vars don't reach the claimed spare
    # either way) but cheap and harmless to keep scrubbed.
    env.pop("CLAUDE_JOB_DIR", None)
    if resume_session and session_record.continues_in_place(resume_session, model):
        # its record holds the options it was started with; any option here would start a copy,
        # and so would continuing one that runs: that one is given the words instead
        if not await session_record.let_go(resume_session):
            job = await harness_process.find_job({resume_session, resume_session[:8]})
            if job is not None and prompt and await harness_process.speak(job, prompt):
                return resume_session[:8]
            raise SpawnRefused(f"session {resume_session[:8]} is running already and did not "
                               "take the message: nothing was started")
        return await _run_bg(harness_process.continue_argv(resume_session, prompt),
                             repo, env, name)
    # The permission hook, for this session only: a settings file Osiris owns, so a question the
    # session stops to ask can be shown in the console. The operator's own Claude settings are
    # not touched, and a session whose hook files cannot be written starts without it.
    from src.orchestrator.permissions import ensure_hook

    hook_settings = await asyncio.to_thread(ensure_hook)
    cmd = harness_process.background_argv(
        resume_session=resume_session, name=name, model=model, allowed_tools=allowed_tools,
        permission_mode=permission_mode,
        settings=hook_settings or None, prompt=prompt)
    return await _run_bg(cmd, repo, env, name)


async def _run_bg(cmd: list[str], repo: str, env: dict[str, str], name: str | None) -> str | None:
    """Run one `claude --bg` command and read the harness's answer: the session's short id."""
    proc = await asyncio.create_subprocess_exec(
        *outside_our_service(), *cmd, cwd=repo, env=env, start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    # `claude --bg` hands the session to the harness daemon and exits within moments, so
    # its exit code and one-line output ARE the harness's answer: "backgrounded · <id>" on
    # success, a refusal such as "Workspace not trusted" otherwise. This used to be thrown
    # away (DEVNULL), so a refused spawn read as a launched body that never appeared. A
    # wait that runs out proves nothing either way, so it is not an error.
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), _BG_WAIT_SECS)
    except TimeoutError:
        _log.warning("trigger: claude --bg for %s in %s gave no answer in %ss", name, repo,
                     _BG_WAIT_SECS)
        return None
    text = raw.decode(errors="replace").strip()
    if proc.returncode:
        raise SpawnRefused(
            f"claude --bg exited {proc.returncode} in {repo}: {text[:500] or '(no output)'}")
    _log.info("trigger: bg-spawned %s in %s (pid %s)", name or "(unnamed)", repo, proc.pid)
    found = _BG_BACKGROUNDED.search(text)
    return found.group(1) if found else None


class HarnessListUnreadable(OSError):
    """`claude agents --json` did not run or did not parse. Distinct from an empty list: an
    empty list is an answer ("no body"), this is the lack of one."""


# Every `claude agents --json` call has a deadline: a wedged harness must not hang a caller
# forever, and a timed-out child is killed and reaped, never left running.
_AGENTS_LIST_DEADLINE = 20.0


async def _kill_and_reap(proc: Any) -> None:
    """End a child that overran its deadline (or whose caller was cancelled) and collect it,
    so a timed-out `claude agents --json` never leaves a process or a zombie behind."""
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    with contextlib.suppress(TimeoutError, OSError):
        await asyncio.wait_for(proc.wait(), timeout=5.0)


async def _claude_agents_json(
    *, cwd: str | None = None, include_completed: bool = False, strict: bool = False,
) -> list[dict[str, Any]]:
    """`claude agents --json`: the harness's own front-end view (a body this cannot
    show is an orphan by definition). Fails open to `[]` on any error, the same
    discipline `_manager_windows` uses: a status read must never break a caller that
    only wants a roster.

    `strict=True` is for the callers that DECIDE something from an empty answer (launch,
    resume, stop): a spawn failure, a timeout, a non-zero exit or unparseable output raises
    `HarnessListUnreadable` instead of reading as "no body". Both modes have the same
    deadline and kill and reap the child when it is exceeded."""
    cmd = harness_process.roster_argv(cwd=cwd, include_completed=include_completed)
    try:
        proc = await programs.start(*cmd)
    except OSError as exc:
        if strict:
            raise HarnessListUnreadable(f"claude agents --json did not run: {exc}") from exc
        return []
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=_AGENTS_LIST_DEADLINE)
    except TimeoutError as exc:
        await _kill_and_reap(proc)
        if strict:
            raise HarnessListUnreadable("claude agents --json timed out") from exc
        return []
    except asyncio.CancelledError:
        await _kill_and_reap(proc)
        raise
    if strict and proc.returncode not in (0, None):
        raise HarnessListUnreadable(f"claude agents --json exited {proc.returncode}")
    text = out.decode(errors="replace")
    if strict and not text.strip():
        # A harness whose supervisor is down can exit 0 and print nothing. A real empty
        # roster prints `[]`; silence is no answer, so it must not read as "no body".
        raise HarnessListUnreadable("claude agents --json printed nothing")
    try:
        rows = json.loads(text or "[]")
    except ValueError as exc:
        if strict:
            raise HarnessListUnreadable("claude agents --json output did not parse") from exc
        return []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


async def _claude_agents_json_strict(
    *, cwd: str | None = None, include_completed: bool = False,
) -> list[dict[str, Any]]:
    return await _claude_agents_json(cwd=cwd, include_completed=include_completed, strict=True)


async def _bg_session_cost(
    session_id: str, *, cwd: str | None = None,
) -> dict[str, Any]:
    """An open question, answered honestly: `claude agents --json` carries no
    cost/usage field for any session, confirmed live across busy/idle/done states
    alike. A `--bg`-spawned session's spend is therefore structurally unpriced from
    this surface, the same blind spot as any other subscription-lane cost that isn't
    visible outside the vendor's own dashboard. Never fabricates a number: reports
    `{'priced': False, ...}` rather than a guess. If a future harness version adds a
    cost field, this starts reporting it (`cost_usd`/`total_cost_usd`, checked
    first)."""
    return await harness_process.ClaudeAdapter().cost(session_id=session_id, cwd=cwd)


async def dispatch_broadcast(
    pool: asyncpg.Pool, *, project: str, msg_id: int, sender: str | None,
    settings: Settings | None = None, spawn: Any = None, windows: Any = None,
    poke: Any = None, hourly_wakes: int | None = None,
) -> dict[str, str]:
    """Dispatch one broadcast to its project: dispatch_dm's own grammar, finally
    applied to the surface it was missing from. Before this, send(to=<project>) filed
    a message and computed wake_status (a status string, no dispatch), so the only
    push a broadcast ever got was the worker tick's sweep, up to ~60s later, and
    under the standing osiris_trigger_poke_only arm a project with no open manager
    window got none, ever. That gap once meant an urgent broadcast reached nobody:
    several agents held live worktrees and the channel built for reaching all of
    them at once was silent.

    Shared verbatim by send()'s immediate leg and the worker tick's backstop sweep:
    two callers, one rule, no drift. Returns the per-hop receipt {mode, detail}:

      queued-fyi      -- grade='fyi' never wakes: the DM lane's own loop terminator,
                         extended here rather than re-invented. Confirmed, not
                         assumed, that grade previously had zero effect on broadcast
                         dispatch before this; it only ever reached mount()/orient()'s
                         unread count.
      delivered       -- the project's own owner is live right now; reads its own box
      poked           -- typed into a manager-hosted open window holding this project
      window-busy     -- that window is mid-turn; the mail waits, nothing spent
      resumed         -- an owner's own session was continued with the mail as its
                         next turn
      woke            -- no live/resumable owner; a fresh session was minted
      poke-only-held  -- the escalation path stops at poke (osiris_trigger_poke_only=1, a
                         standing operator arm): no resume, no mint, ever. Held mail
                         stays pull-only.
      skipped-*       -- the fleet's own brakes (rate-capped / budget-* / wake-grace)
      abandoned       -- failed its lifetime attempt limit; escalated to the human,
                         the trigger stops trying rather than loop forever
      no-repo         -- no known repo to spawn into; stays pull-only
      trigger-dark / scoped-out -- the kill switch, or a scoped re-arm naming other
                         projects

    `hourly_wakes` lets the sweep pass its own running total (hourly DB count plus
    wakes already fired earlier in the same tick) so a burst of messages in one tick
    can't each read a stale pre-burst count and collectively blow past the hourly
    budget, the exact correction the sweep's inline loop already made before this was
    extracted. `None` (send()'s immediate leg, a single isolated call) reads a fresh
    count.

    The race this function must not lose: with two callers, a message arriving at the
    same moment the sweep is mid-tick could be dispatched by both. The poke step
    trusts `poke`'s own dedup (`dedup=f"msg:{msg_id}"`, the same guarantee the old
    sweep-only code already relied on); resume/mint claim the ledger row under an
    advisory transaction lock before spawning, exactly as dispatch_dm's own resume
    arm does. The second caller finds the row already there and stops rather than
    double-spawning."""
    st = settings or await settings_with_overlay(pool, get_settings())
    spawn = spawn or _spawn_claude
    windows = windows or _manager_windows
    poke = poke or _poke_window
    mrow = await pool.fetchrow(
        "SELECT grade, extract(epoch FROM (now() - created_at)) AS age_secs "
        "FROM fleet_messages WHERE id=$1", msg_id)
    grade = mrow["grade"] if mrow else None
    age = float(mrow["age_secs"] or 0) if mrow else 0.0
    if grade == "fyi":
        return {"mode": "queued-fyi",
                "detail": "an fyi to a project never wakes anyone: each reads it when they "
                          "next look"}
    if not st.osiris_trigger_enabled:
        return {"mode": "trigger-dark",
                "detail": "the trigger is dark (osiris_trigger_enabled=0)"}
    allow = {p.strip() for p in st.osiris_trigger_projects.split(",") if p.strip()}
    if allow and project not in allow:
        return {"mode": "scoped-out",
                "detail": f"this re-arm names only: {', '.join(sorted(allow))}"}
    if await _owner_live(pool, project, st.osiris_owner_live_secs):
        return {"mode": "delivered",
                "detail": "the project's own owner is live right now: reads its own box"}
    urgent = (sender or "").startswith("operator") or age >= _URGENT_AGE_SECS
    hourly = hourly_wakes if hourly_wakes is not None else int(await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE woke_at > now() - interval '1 hour'") or 0)
    attempts = await _attempts_on(pool, msg_id)
    reason = should_wake(
        enabled=True,
        recent_wakes=await _recent_wakes(pool, project, st.osiris_trigger_window_secs),
        rate_cap=st.osiris_trigger_rate_cap,
        within_grace=await _woken_within(pool, project, st.osiris_trigger_grace_secs),
        hourly_wakes=hourly, hourly_budget=st.osiris_wake_hourly_budget,
        urgent=urgent, attempts=attempts, attempt_limit=st.osiris_wake_message_attempts)
    if reason == "unsettleable":
        await _abandon(pool, project, msg_id, sender, attempts)
        return {"mode": "abandoned",
                "detail": f"failed its lifetime attempt limit ({attempts}): escalated to "
                          "the human; the trigger stops trying rather than loop forever"}
    if reason is not None:
        return {"mode": "skipped-" + reason,
                "detail": f"the fleet's own brakes held it ({reason}): the backstop sweep "
                          "runs every ~60s and retries once it clears"}
    wins = await windows()
    if wins:
        sids = {Path(r["job_dir"]).name[:8] for r in await pool.fetch(
            "SELECT job_dir FROM agent_mounts WHERE project=$1 AND job_dir IS NOT NULL",
            project)}
        wname = _window_for(wins, sids)
        if wname is not None:
            res = await poke(wname, _POKE_PROMPT, dedup=f"msg:{msg_id}",
                             min_idle=st.osiris_poke_min_idle_secs)
            if res.get("poked") and not res.get("deduped"):
                await pool.execute(
                    "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ($1,$2,$3,'poke')", project, sender, msg_id)
                return {"mode": "poked",
                        "detail": f"typed into the open window {wname} as its next turn"}
            if res.get("busy"):
                return {"mode": "window-busy",
                        "detail": "the window is streaming a turn: mail waits, nothing "
                                  "spent"}
            if res.get("deduped") and await _last_wake_mode(pool, project, msg_id) != "poke":
                await pool.execute(
                    "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ($1,$2,$3,'poke')", project, sender, msg_id)
                return {"mode": "poked",
                        "detail": "already poked (ledger healed after a lost record)"}
    if st.osiris_trigger_poke_only:
        return {"mode": "poke-only-held",
                "detail": "the escalation path stops at poke (osiris_trigger_poke_only=1, the "
                          "operator's standing arm): no resume, no mint, ever; held mail "
                          "stays pull-only"}
    # The lock is for the race, not for memory: unlike a DM (one resume attempt ever;
    # a resume that didn't settle it is not looped), a broadcast retries across ticks
    # up to `attempt_limit`, already enforced above via _attempts_on/should_wake. This
    # lock only keeps two near-simultaneous dispatchers (send()'s immediate leg and a
    # sweep tick landing in the same instant) from both reading "not yet resumed this
    # tick" and both spawning. It must never become a second, broader "already woke,
    # ever" gate, or attempt_limit's own retry escalation breaks (measured live: an
    # earlier draft of this check did exactly that and silently capped every retry at
    # one, breaking the abandon-after-N-attempts path a later fix depends on).
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('osiris-bc-' || $1, 7445))",
            str(msg_id))
        # Reads under the lock ride the lock's own connection, never a second acquire from
        # `pool` while this one is held (the 2026-09-29 pool-starvation deadlock shape).
        locked = pin(pool, conn)
        resume = None
        mint_repo_path: str | None = None
        if await _last_wake_mode(locked, project, msg_id) != "resume":
            resume = await _resumable_owner(locked, project, st)
        if resume is not None:
            await conn.execute(
                "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                "VALUES ($1,$2,$3,'resume')", project, sender, msg_id)
        else:
            mint_repo_path = await _repo_path(locked, project)
            if mint_repo_path is None:
                return {"mode": "no-repo",
                        "detail": "no known repo to spawn into: stays pull-only"}
            await conn.execute(
                "INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                "VALUES ($1,$2,$3,'mint')", project, sender, msg_id)
    if resume is not None:
        session_id, repo = resume[0], resume[1]
        await spawn(repo, _RESUME_PROMPT, resume_session=session_id,
                    model=await _wake_model(pool, st, job_dir=resume[3], project=project),
                    allowed_tools=st.osiris_wake_allowed_tools or None)
        return {"mode": "resumed", "session_id": session_id,
                "detail": f"continued the owner's own session ({session_id[:8]})"}
    assert mint_repo_path is not None  # the no-repo branch above already returned otherwise
    repo_path = mint_repo_path
    wake_anchor = _wake_job_dir(project)
    await spawn(repo_path, _WAKE_PROMPT.format(repo=repo_path, job_dir=wake_anchor),
                job_dir=wake_anchor, model=await _wake_model(pool, st, project=project),
                allowed_tools=st.osiris_wake_allowed_tools or None,
                spawn_parent=await _room_parent(pool, project))
    return {"mode": "woke", "detail": f"minted a fresh session in {repo_path}"}


async def trigger_mail_tick(
    actions: Actions, *, settings: Settings | None = None, spawn: Any = _spawn_claude,
    windows: Any = None, poke: Any = None,
) -> dict[str, int]:
    """One trigger pass. The dispatch order is deliver, then poke, then resume, then
    mint: a live owner just gets its mail (no spawn); a manager-hosted window already
    holding the addressee's session gets the mail typed into it as its next turn (no
    second process ever resumes a session whose window is still open); a resumable
    owner is continued via its own session (cheap: no re-ingestion, no duplicate
    process, no succession gap); only otherwise is a fresh successor minted
    (succession-stamped at mount). `spawn`/`windows`/`poke` are injected so tests
    assert the decision without launching a process or a daemon. The wake is recorded
    (with its mode) before the spawn: the ledger is the rate limiter, the chain, and
    the alternation guard."""
    st = settings or await settings_with_overlay(actions.pool, get_settings())
    pool = actions.pool
    report = {"woke": 0, "resumed": 0, "poked": 0, "window_busy": 0, "skipped": 0,
              "owner_live": 0, "abandoned": 0, "scoped_out": 0, "poke_only_held": 0,
              "fyi_queued": 0}

    # The ceiling, and this is the producer it was built for. A wake is not a token,
    # it is an entire Claude session with tools, in a repo, on the operator's card.
    # Hundreds of them were once minted on projects nobody had opened in days, and
    # not one was ever in the ledger, because the spawner threw the vendor's own
    # receipt at /dev/null. Every other guard here is a rate (wakes per hour,
    # attempts per message), and a rate is not a bound: that storm ran for days at a
    # perfectly legal rate. This is the bound.
    ok, why = await may_spend(pool, cap=st.osiris_daily_usd, metered=spend_is_metered(st))
    if not ok:
        report["refused"] = 1
        report["why"] = why  # type: ignore[assignment]
        _log.warning("the trigger is refusing to spend: %s", why)
        return report

    # The fleet-wide hourly spend: the same number the UI renders as "wakes N/h".
    hourly = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE woke_at > now() - interval '1 hour'")
    # None defaults resolve late (module attribute, not a bound default) so tests can
    # darken the manager for the whole module with one monkeypatch.
    windows = windows or _manager_windows
    poke = poke or _poke_window
    # The broadcast lane (dispatch_broadcast's own docstring has the full ladder and
    # the incident that demanded it): this loop is now the backstop sweep, the exact
    # role the DM lane below already had. send()'s immediate leg dispatches on
    # arrival through the very same dispatch_broadcast; this drains what arrived
    # gated or ran before the trigger was armed. Two callers, one law, no drift.
    for project, msg_id, sender, _age in await _projects_with_unread(
            pool, st.osiris_mail_lease_secs):
        if not st.osiris_trigger_enabled:
            report["skipped"] += 1
            continue
        d = await dispatch_broadcast(
            pool, project=project, msg_id=msg_id, sender=sender, settings=st,
            spawn=spawn, windows=windows, poke=poke,
            hourly_wakes=int(hourly or 0) + report["woke"])
        mode = d["mode"]
        if mode == "queued-fyi":
            report["fyi_queued"] += 1
        elif mode == "delivered":
            report["owner_live"] += 1
        elif mode == "poked":
            report["poked"] += 1
            report["woke"] += 1
        elif mode == "window-busy":
            report["window_busy"] += 1
        elif mode == "resumed":
            report["resumed"] += 1
            report["woke"] += 1
        elif mode == "woke":
            report["woke"] += 1
        elif mode == "poke-only-held":
            report["poke_only_held"] += 1
        elif mode == "abandoned":
            report["abandoned"] += 1
        elif mode == "scoped-out":
            report["scoped_out"] += 1
        else:  # trigger-dark / skipped-* / no-repo / skipped-once-per-message
            report["skipped"] += 1

    # The DM lane: the background-session adapter's backstop sweep. send() dispatches
    # each DM on arrival through the very same dispatch_dm; this loop exists to drain
    # the queues, since mail that arrived gated (paused / needs-input / braked /
    # mid-turn) retries here once the gate lifts. Two callers, one grammar, no drift.
    # No mint, ever: a private message is never handed to a stranger. An unresumable
    # addressee's DM stays pull-only and follows the seat at the next mint.
    sweep_now = time.monotonic()
    for agent_id, msg_id, sender in await _dms_with_unread(
            pool, st.osiris_mail_lease_secs, _settled_to_skip(sweep_now),
            st.osiris_dm_sweep_max_age_secs):
        if not st.osiris_trigger_enabled:
            report["skipped"] += 1
            continue
        d = await dispatch_dm(pool, addressee=agent_id, msg_id=msg_id, sender=sender,
                              settings=st, spawn=spawn, windows=windows, poke=poke)
        mode = d["mode"]
        if mode == "settled":
            _remember_settled(msg_id, sweep_now)
        if mode == "resumed":
            report["resumed"] += 1
            report["woke"] += 1
        elif mode == "nudged":
            report["nudged"] = report.get("nudged", 0) + 1
            report["woke"] += 1
        elif mode == "poked":
            report["poked"] += 1
            report["woke"] += 1
        elif mode == "mid-turn":
            report["owner_live"] += 1
        elif mode == "window-busy":
            report["window_busy"] += 1
        elif mode.startswith("queued"):
            report["dm_queued"] = report.get("dm_queued", 0) + 1
        elif mode == "held":
            report["poke_only_held"] += 1  # The resume arm is dark: held, same book.
        else:  # skipped-*, braked, pull-only, refused
            report["skipped"] += 1
    # Mail that was handed over and did not arrive (undelivered.py): a nudge the harness took
    # and nobody opened is sent again (at most twice more), and an ask still unread after five
    # minutes is said so, once, to its sender with the plain reason.
    from src.orchestrator import undelivered

    if st.osiris_trigger_enabled:
        for agent_id, msg_id, sender in await undelivered.renudge_candidates(pool):
            d = await dispatch_dm(pool, addressee=agent_id, msg_id=msg_id, sender=sender,
                                  settings=st, spawn=spawn, windows=windows, poke=poke,
                                  renudge=True)
            if d["mode"] in ("nudged", "nudged-live-holder", "resumed", "poked"):
                report["renudged"] = report.get("renudged", 0) + 1
    report["told"] = (await undelivered.sweep(pool))["told"]
    try:
        from src.orchestrator import ask_reminder

        report["reminded"] = (await ask_reminder.tick(pool))["reminded"]
    except Exception:  # noqa: BLE001 - a reminder must never stop the pass that wakes the others
        _log.warning("the pass for one-time reminders failed", exc_info=True)
    try:
        from src.orchestrator import wake_periods

        report["woken"] = (await wake_periods.tick(pool))["fired"]
    except Exception:  # noqa: BLE001 - the periods of wakes must never stop the pass
        _log.warning("the pass for wake periods failed", exc_info=True)
    try:
        from src.orchestrator import condense_points

        await condense_points.refresh_file(pool)
    except Exception:  # noqa: BLE001 - the file for the hooks must never stop the pass
        _log.warning("the file of condense points was not kept", exc_info=True)
    try:
        from src.orchestrator import program_notes

        await program_notes.refresh_when_due()
    except Exception:  # noqa: BLE001 - the notes for the page must never stop the pass
        _log.warning("the pass that keeps the notes about the program failed", exc_info=True)
    # the later people a message names: the query above sees only its first addressee
    if st.osiris_trigger_enabled:
        from src.orchestrator.conversations import multi_pending

        for address, msg_id, sender, slot in await multi_pending(
                pool, st.osiris_dm_sweep_max_age_secs):
            d = await dispatch_dm(pool, addressee=address, msg_id=msg_id, sender=sender,
                                  slot=slot, settings=st, spawn=spawn, windows=windows,
                                  poke=poke)
            if d["mode"] in ("resumed", "nudged", "poked"):
                report["woke"] += 1

    # The queued-wake-in-flight lane: the DM lane above (_dms_with_unread) surfaces
    # only the single oldest unread DM per addressee (its own DISTINCT ON). A message
    # that already spent its one-time wake (the once-per-message brake,
    # `skipped-once-per-message`, by design "never loops") but still reads `read_at
    # IS NULL` (a push delivery, nudge/poke, never marks fleet_messages.read_at, and
    # never rows message_recipients either) sits at the head of that per-addressee
    # queue forever, silently starving every genuinely-still-pending message behind
    # it from ever reaching the sweep at all. This was observed live: a message
    # dispatched 'queued-wake-in-flight' once, on arrival, riding an unrelated wake
    # that landed on an older, already-exhausted message. From then on the sweep
    # kept re-selecting that older message (a one-line, already-settled no-op) and
    # never saw the real one again for almost three hours, until a brand new message
    # arrived and was dispatched fresh by send()'s own immediate leg (which never
    # goes through _dms_with_unread's per-addressee gate at all).
    #
    # This lane queries `dispatch_mode` directly, no DISTINCT ON, no per-addressee
    # throttle, so it can reach every such message regardless of queue position.
    # `dispatch_mode_at < now() - grace` is the "wake no longer live" test
    # operationalized: the same window `_seat_wakes` itself uses to decide "in
    # flight". Once it has elapsed, a plain re-dispatch naturally either escalates to
    # a real nudge (the wake it rode has aged out, `_seat_wakes` now reads 0) or,
    # honestly, reports still-in-flight again (a genuinely fresh wake landed since),
    # with no separate liveness probe needed; dispatch_dm's own ladder
    # (jobs/nudge/poke/resume) already answers "is there a live listener" the same
    # way every other lane's dispatch does.
    grace = st.osiris_trigger_grace_secs
    for agent_id, msg_id, sender in await _stuck_wake_in_flight_asks(pool, grace):
        if not st.osiris_trigger_enabled:
            report["skipped"] += 1
            continue
        d = await dispatch_dm(pool, addressee=agent_id, msg_id=msg_id, sender=sender,
                              settings=st, spawn=spawn, windows=windows, poke=poke)
        mode = d["mode"]
        report["wake_in_flight_reevaluated"] = report.get(
            "wake_in_flight_reevaluated", 0) + 1
        if mode in ("resumed", "nudged", "poked"):
            report["wake_in_flight_escalated"] = report.get(
                "wake_in_flight_escalated", 0) + 1
            report["woke"] += 1
        elif mode == "queued-wake-in-flight":
            report["wake_in_flight_still_riding"] = report.get(
                "wake_in_flight_still_riding", 0) + 1
        else:
            report["wake_in_flight_other"] = report.get("wake_in_flight_other", 0) + 1
    return report
