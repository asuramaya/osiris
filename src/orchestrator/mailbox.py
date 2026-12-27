"""The fleet mailbox: group broadcast and direct messages over the shared memory graph.

The fleet co-writes shared memory; this is the directed channel. Two shapes:
  * a broadcast to a project (to_agent NULL): the group chat. Every agent working that
    project sees it and settles it independently (per-recipient read state), so two
    agents working the same project each see the conversation;
  * a DM to a specific agent (to_agent set): only that agent sees it.

Pull, never push (there is no push channel): a recipient reads its inbox when it next
mounts/orients.
Messages are ephemeral coordination, not durable memory, so they live in their own table:
for durable knowledge, agents use record_decision/open_thread. `fleet_messages` stays the
system of record either way: `send_message` also writes a best-effort Message
object plus sent_by/addressed_to/broadcast_to/replies_to edges so mail is
search()/orient()-traversable, but that graph write can fail independently of the
relational one (the result reports `graphed: False` when it does). The
event-sourced graph is a traversability lens onto mail here, never mail's own source of truth.

Delivery is at-least-once per recipient: reading leases a message for that
reader (a row in message_recipients) rather than consuming it; an ack settles it. Settling
happens three ways: replying (send(reply_to=id): replying proves perception), an explicit
inbox(ack=[ids]), or
never (it redelivers after the lease, flagged `redelivered`). Each reader's lease/settle is its
own; the message itself is never consumed, so a broadcast survives being read by one agent.

`operator` is a reserved reader: the human's desk (no repo, never woken), just another agent_id
in message_recipients. reply_to/thread_id are the request-reply lane: a reply to a DM routes back
to the sender as a DM; a reply to a broadcast routes to the thread's project.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

import asyncpg

_log = logging.getLogger("osiris.mailbox")

# The human's desk. Not a repo (the trigger never wakes it); read via inbox(project='operator').
OPERATOR_ADDR = "operator"

# THE LIVE-HOLDER EXTENSION: observed in practice as a message redelivered while the
# analysis it minted was still computing. A lease held by a reader whose mount is live
# stretches to the hold-grace hour: the holder is demonstrably present, at-least-once
# needs no duplicate yet. A holder gone stale (died, idled out) redelivers at the plain
# lease exactly as before. The Stop gate counts through `deliverable_bands`, the same
# predicate, so the hook and the inbox can never disagree about this window.
_HOLD_GRACE_SECS = 3600

# Deliverable to a given reader: addressed to it (a DM to_agent=me, or a broadcast to
# my project that I did not write), not settled by me, and not under my live lease
# (live = my mount is active; see the live-holder extension above). `r` is my
# message_recipients row (LEFT JOINed).
# `m.read_at IS NULL` honors the legacy per-message settle: messages settled under the
# old single-reader model (before per-recipient tracking was added) carry
# fleet_messages.read_at and are globally suppressed so history doesn't resurface; new
# messages never set it (per-recipient state only).
# THE SELF-ECHO: a project broadcast once fanned out to its own author, so every
# send() came back as unread mail, a blocking stop hook fired on it, and the author
# paid a full read to discover its own message. Worse than noise: the author's
# reflexive self-ack marked the broadcast settled, which silenced the wake for the
# real recipient. An agent's outbox is not its mail: the author is excluded from its
# own broadcast's fan-out (the DM path always had this predicate).
# A SEAT ADDRESS IS READ BY ITS CURRENT HOLDER: mail stored with to_agent='seat:<id>'
# is deliverable to whichever agent actively holds that seat at read time. The address
# never dies with an agent, so a succession's records-transfer update is simply
# unnecessary for it (the heir holds the seat, therefore the heir matches; nothing to
# re-address). Agent-id DMs keep the exact-id match and the records transfer, unchanged.
_READER_HOLDS_ADDR = (
    "(m.to_agent LIKE 'seat:%' AND EXISTS (SELECT 1 FROM links hl "
    "  JOIN objects hf ON hf.id=hl.from_id JOIN objects ht ON ht.id=hl.to_id "
    "  WHERE hf.canonical = $agent AND ht.canonical = m.to_agent AND hl.type='holds' "
    "  AND (hl.valid_until IS NULL OR hl.valid_until > now())))"
)

# THE ROLLUP: mail addressed to a retired agent should roll up to that agent's
# current lineage head. A reader drains its whole lineage's lanes: an exact-id DM
# parked on any generation of the reader's own base is deliverable to whoever wears
# the name at read time. Records transfers and sweeps still converge the lanes; the
# read no longer waits for them (observed once: the statusline counted a DM on an
# older generation while the freshly minted new generation read an empty inbox: one
# agent, two answers).
#
# THE SETTLE-STATE ROLLUP ("a fork mints a fresh inbox"): delivery already rolls up
# the whole lineage (above); settle-state used to check only the exact reader's own
# message_recipients row (`r.read_at`, `r` LEFT JOINed on `r.agent_id = $agent`). The
# succession machinery already copies message_recipients rows forward on every true
# succession: this only closes the gap for an identity that reaches a shared lineage
# base-prefix without going through that copy (a true fork, or a fresh session landing
# on an existing handle): the NOT EXISTS below asks "has any generation of my own
# lineage already settled this", the same base-prefix pattern delivery already trusts
# to decide whose mail this is: restoring symmetry (delivery already has a proactive
# copy and a live-query fallback; settle-state had only the first). This is a
# consciously accepted trust boundary, not a new one: a coincidental base-prefix match
# with no real succession behind it would inherit settled-state it never earned,
# exactly as it already inherits delivery it never earned via the clause above: same
# risk, already live, now made consistent rather than introduced. Scoped to
# lineage-matched mail only: the broadcast/project-wide clause (to_project=$project)
# is untouched, so a genuinely new seat in an old project still sees every broadcast
# nobody in its own lineage has settled: standing debt stays standing for a reader who
# never inherited any history to begin with. `r` (the exact-agent LEFT JOIN) still
# governs the delivered_at/lease/grace bookkeeping below unchanged: only the
# read/settled determination rolls up; per-reader delivery tracking stays per-reader
# on purpose.
_DELIVERABLE_TO_READER = (
    "((m.to_agent = $agent) "
    " OR (m.to_agent = $lineage OR m.to_agent LIKE $lineage || '-%') "
    " OR " + _READER_HOLDS_ADDR + " "
    # a message that names several people is one row; only the people it names are owed it
    " OR (m.multi AND EXISTS (SELECT 1 FROM message_addressees ad WHERE ad.message_id = m.id "
    "   AND (ad.agent_id = $agent OR ad.agent_id = $lineage OR ad.agent_id LIKE $lineage || '-%' "
    "        OR " + _READER_HOLDS_ADDR.replace("m.to_agent", "ad.agent_id") + "))) "
    " OR (m.to_project = $project AND m.to_agent IS NULL AND m.from_agent <> $agent)) "
    "AND m.read_at IS NULL "
    # The reader's OWN receipt (r, the LEFT JOIN every caller makes on this agent) already says
    # whether this reader settled the message. The NOT EXISTS below includes that same row, so
    # `r.read_at IS NULL` never changes the answer; it lets the join discard what this reader
    # has read BEFORE the lineage probe, which otherwise scanned every other reader's receipt
    # for each broadcast (a broadcast carries about 50). Live, for a reader who is caught up:
    # 2,549 probes down to 6, 176 ms down to 36 ms, and the same rows for 415 reader and
    # project pairs checked.
    "AND r.read_at IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM message_recipients r3 WHERE r3.message_id = m.id "
    "  AND (r3.agent_id = $agent OR r3.agent_id = $lineage "
    "       OR r3.agent_id LIKE $lineage || '-%') "
    "  AND r3.read_at IS NOT NULL) "
    "AND (r.delivered_at IS NULL "
    "     OR r.delivered_at < now() - make_interval(secs => $grace) "
    "     OR (r.delivered_at < now() - make_interval(secs => $lease) "
    "         AND NOT EXISTS (SELECT 1 FROM agent_mounts lm WHERE lm.agent_id = $agent "
    "             AND lm.last_seen > now() - make_interval(secs => $lease))))"
)

# The same rule without its last clause, the lease. The lease keeps mail that was handed out
# a short while ago from being handed out again by the unattended counters; an agent that
# asks for its mailbox itself must see again what it fetched and has not settled, whole,
# because a notice or a call whose text never reached its conversation leaves the mail
# looking read to the server and empty to the reader.
_LEASE_TAIL = (
    "AND (r.delivered_at IS NULL "
    "     OR r.delivered_at < now() - make_interval(secs => $grace) "
    "     OR (r.delivered_at < now() - make_interval(secs => $lease) "
    "         AND NOT EXISTS (SELECT 1 FROM agent_mounts lm WHERE lm.agent_id = $agent "
    "             AND lm.last_seen > now() - make_interval(secs => $lease))))"
)
assert _DELIVERABLE_TO_READER.endswith(_LEASE_TAIL)
# ($lease and $grace stay named so the one parameter list serves both forms)
_DELIVERABLE_UNSETTLED = (_DELIVERABLE_TO_READER[:-len(_LEASE_TAIL)]
                          + "AND $lease::int >= 0 AND $grace::int >= 0")


async def _addressed_to_me(pool: asyncpg.Pool, to_agent: str | None, me: str) -> bool:
    """Was a DM address mine: my exact id, or a seat I actively hold? The Python-side
    counterpart of the SQL predicate above, for reply routing and the
    reply-settles-the-referenced rule."""
    if to_agent is None:
        return False
    if to_agent == me:
        return True
    if to_agent.startswith("seat:"):
        from src.orchestrator.seats import holds
        return await holds(pool, me, to_agent)
    # the rollup's counterpart: an address anywhere in my lineage is mine
    from src.orchestrator.agents import _generation
    base = _generation(me)[0]
    return to_agent == base or to_agent.startswith(base + "-")


def _generation_base(agent_id: str) -> str:
    from src.orchestrator.agents import _generation

    return str(_generation(agent_id)[0])


def _norm(project: str) -> str:
    """A project address, with the optional `repo:` canonical prefix stripped."""
    return project.removeprefix("repo:").strip()


def _is_automated(from_agent: str) -> bool:
    """A scheduled job or a system process, never an agent or a person."""
    return from_agent.startswith(("cron:", "system:"))


def _rolling_key(body: str) -> str:
    """What makes two notices from one job the same notice: the words before the first colon
    (`retention`, `OBLIGATION HYGIENE NUDGE`, `MCP LIVENESS`), or the first 40 characters when
    there is no early colon."""
    head, sep, _ = body[:61].partition(":")
    return head if sep and head.strip() else body[:40]


# THE SEND-CALL ADDRESSING GUARD'S OWN VOCABULARY: a leading vocative (e.g.
# 'name: spin down...', 'name, spin down...') or an @handle anywhere in the body: the
# two shapes a human types when they mean a specific seat, not the room at large. This
# is intentionally narrow (a leading word immediately followed by one of these four
# punctuation marks, or an explicit @-sigil) rather than any capitalized word: ordinary
# prose ("The build is done") never matches either shape, and a candidate that doesn't
# also resolve through binding_of_handle's own authoritative check (see send_message)
# is left untouched either way: this never infers meaning from the body, only ever a
# name worth checking, the same distinction the `threads=` no-prose-inference rule
# draws for ownership (send_message's own docstring).
_LEADING_VOCATIVE_RE = re.compile(r"^\s*([A-Za-z][\w-]*)\s*[—:,-]")
_AT_HANDLE_RE = re.compile(r"@([A-Za-z][\w-]*)")


def _addressee_in_body(body: str) -> str | None:
    """The bare name/handle a leading vocative or an @handle names, or None when the body
    carries neither shape."""
    m = _LEADING_VOCATIVE_RE.match(body)
    if m:
        return m.group(1)
    m = _AT_HANDLE_RE.search(body)
    if m:
        return m.group(1)
    return None


async def _dm_ineligibility(pool: asyncpg.Pool, agent_id: str) -> str | None:
    """Why may this id not receive a DM, or None if it may. The resolver-eligibility
    rule: a retired or false-mint agent is never a DM target: mail parked on a
    phantom lane is a loss that looks like a successful delivery. 'unknown' = no active Agent
    object (ineligible for the resolver lanes, but a direct DM to an id the graph
    merely hasn't met yet stays deliverable: registration can lag a living agent)."""
    row = await pool.fetchrow(
        "SELECT "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='retired' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "   LIMIT 1) AS retired, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='false_mint' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "   LIMIT 1) AS false_mint "
        "FROM objects o WHERE o.canonical=$1 AND o.type='Agent' AND o.status='active'",
        agent_id)
    if row is None:
        return "unknown"
    if str(row["retired"]).lower() == "true":
        return "retired"
    if str(row["false_mint"]).lower() == "true":
        return "false_mint"
    return None


async def _dm_eligible(pool: asyncpg.Pool, agent_id: str) -> bool:
    """The boolean face of _dm_ineligibility, for the resolver lanes (reply routing):
    there, an id the graph doesn't know is ineligible: a resolver must never park mail
    on a lane it cannot vouch for."""
    return await _dm_ineligibility(pool, agent_id) is None


# The sender of the one notice a deploy posts about restarting osiris-mcp.
DEPLOY_NOTICE_SENDER = "deploy:disconnect-warning"


async def moot_older_deploy_notices(pool: asyncpg.Pool, *, newer_id: int) -> int:
    """A deploy notice is only news until the next deploy. Settles every still-unread (or
    leased and unsettled) deploy notice older than `newer_id`, marked read and moot with the
    reason; nothing is deleted. Returns how many it settled."""
    res = await pool.execute(
        "UPDATE fleet_messages SET read_at=now(), moot_at=now(), moot_by=$1, moot_note=$2 "
        "WHERE from_agent=$1 AND id < $3 AND read_at IS NULL AND moot_at IS NULL",
        DEPLOY_NOTICE_SENDER, f"replaced by a newer deploy notice (#{newer_id})", newer_id)
    return int(res.split()[-1])


async def settle_history_at_join(
    pool: asyncpg.Pool, project: str | None, agent_id: str
) -> int:
    """A joiner inherits the project's collective settle-state (a fix for a case where a
    freshly mounted session counted broadcasts a sibling session had already settled).
    Joining a group chat does not make the room's handled history your unread: any
    broadcast some other reader already settled is stamped read for the newcomer at
    join. Broadcasts nobody settled stay deliverable: mail-at-birth still greets a
    fresh session and the wake pipeline still finds its cause. Live members are
    untouched: their per-reader unread keeps working message by message. Returns rows
    stamped."""
    if not project:
        return 0
    res = await pool.execute(
        "INSERT INTO message_recipients (message_id, agent_id, delivered_at, read_at) "
        "SELECT m.id, $2, now(), now() FROM fleet_messages m "
        "WHERE m.to_project = $1 AND m.to_agent IS NULL "
        "AND (m.read_at IS NOT NULL OR EXISTS (SELECT 1 FROM message_recipients r2 "
        "  WHERE r2.message_id = m.id AND r2.read_at IS NOT NULL)) "
        "ON CONFLICT (message_id, agent_id) DO NOTHING", _norm(project), agent_id)
    try:
        return int(res.split()[-1])
    except (ValueError, IndexError):
        return 0


async def _send_core(
    pool: asyncpg.Pool, *, from_agent: str, from_project: str | None,
    to_project: str | None = None, to_agent: str | None = None, body: str,
    reply_to: int | None = None, dedup_window_secs: int = 600,
    desk_kind: str | None = None, grade: str | None = None,
    require_seat: bool = False, threads: list[str] | None = None,
    headline: str | None = None,
) -> dict[str, Any]:
    """Post a broadcast (to_project) or a DM (to_agent). An explicit `to_project` must
    name a project someone has actually mounted under (`agent_mounts.project`) or the
    reserved `OPERATOR_ADDR`; refuses otherwise, naming the string tried, with a
    courtesy hint if it happens to match a live seat/agent name ("did you mean
    to_agent=?"), never auto-substituting the parameter. Without this, any string
    reached `to_project` unchecked, including a seat handle typed into `to=` by
    mistake, and filed mail into a "project" no inbox() call would ever scope to,
    silently, reported as sent.

    With `reply_to` and no explicit address, it routes by channel: a reply to a DM
    goes back to that sender as a DM; a reply to your own outgoing DM continues that
    same DM with its original recipient; a reply to a broadcast routes to the
    referenced message's project (replying to your own broadcast routes onward to its
    recipient, the desk supersession lane), joining the thread and settling the
    referenced message for the replier (replying proves perception). An identical
    (sender, recipient, body) within the dedup window returns the existing id. Raises
    ValueError on an unknown reply_to or an unroutable message. `desk_kind` is the
    sender's own triage of an operator brief ('decision' | 'hands' | 'fyi'): which
    band of the desk it belongs to. `grade` is the sender's own triage of what this
    message wants from its reader: 'ask' (needs a reply or an act) | 'fyi' (a notice;
    an ack settles it). None is honest ignorance: ungraded mail renders exactly as
    before, never guessed into a band.

    THE ECHO: a build order once resolved silently to an id, unverified. A DM
    addressed by raw agent id skips the live-seat resolution entirely. So every DM's
    result now carries `seat` (the addressee's claimed handle, e.g. "Agent XI", or
    None for an anonymous agent) and `lineage_head` (where the addressed id's own
    succession chain currently ends): a dispatcher reading the result can see whether
    the id it named is still who it thinks it is, without this function ever silently
    redirecting the address (an explicit id remains an act of intent, same as
    resolve_seat's rule about not redirecting addresses). `require_seat=True` refuses
    to send at all when the resolved target carries no claimed handle: no message row
    is written; the ValueError names what was tried and what it resolved to.

    REPLY ROUTING FOLLOWS THE LINEAGE: an implicit reply_to address (no explicit
    to_agent=/to=) resolves to the referenced message's sender's/recipient's current
    lineage head, not the raw id stamped on that older message: measured live, about
    5% of reply DMs across a month-long sample had already been superseded by the
    time the reply was sent. `redirected_from` names the pre-redirect id when this
    fires, never silent. This does not apply to explicit to_agent=<raw id>
    addressing, which keeps the rule above unchanged: naming a specific generation's
    id by hand remains an act of intent reply_to's implicit routing never has.

    THE ADDRESSING REFUSAL: a DM addressed by name whose unique Seat exists but whose
    only active holder is marked retired/false_mint used to fall through
    resolve_seat's own un-seated-lineage fallback and land on a different Agent
    object's stale `handle` assertion: a dead generation, addressed with the same
    confidence as a real resolution (both `dm_to` and `lineage_head` agreed, wrongly,
    since both came from the same broken walk: no result-side check catches this).
    `seat_holder_ineligible` (seats.py) is checked before resolve_seat runs and
    refuses outright when it fires: no message row is written, same as
    `require_seat`'s refusal above.

    OWNERSHIP STAMPED AT DISPATCH, NOT REMEMBERED: `threads` names existing Thread
    objects (uuid / `thread:<12hex>` / short-id prefix) this DM assigns to its
    addressee: a transfer, re-pointing each Thread's `owner` assertion to the resolved
    `to_agent`, using the exact mechanism `reclassify_thread` already exposes for the
    human-triaged case. No prose inference, ever (a prior measurement of that channel
    found it unreliable: several hundred decision-prose thread mentions, a meaningful
    fraction edge cases, a three-way ambiguity no query can separate): only a ref
    named here, explicitly, by the sender, is ever touched; nothing is scraped from
    `body`. Each ref must resolve to exactly one Thread or this call refuses outright
    (RefAmbiguous propagates as a ValueError): named-enough-to-identify and
    named-enough-to-auto-stamp are different bars (a short-id prefix has matched more
    than one Thread object in practice). Requires a resolved single addressee
    (`to_agent` or a name that resolves to one): ownership transfer has nowhere to
    land on a broadcast. New work with no prior thread needs nothing here:
    open_thread(assignee=...) already covers dispatch-time minting on the recipient's
    own end.

    THE SEND-CALL ADDRESSING GUARD: a broadcast (`to_project` set, `to_agent` absent)
    whose body opens with a leading vocative (e.g. 'name: ...', 'name, ...') or names
    an @handle is checked against `binding_of_handle`'s own authoritative Seat
    resolution (never the wider assertion fallback: a coincidence must never trigger
    this), purely to catch a mismatch seen in practice: addressing a real seat's name
    in the body while broadcasting to a room that seat's current holder never mounted
    under. When it resolves to a holder in a different room, this refuses outright,
    naming the correct address (`to_agent=<name>`): never silently delivers to the
    wrong room. When it resolves and agrees, the result's `addressee_resolved` field
    still names what was found, so a caller sees the match rather than having to
    infer it. A candidate that doesn't resolve through this authoritative binding at
    all is left untouched: this is not a second instance of the `threads=`
    no-prose-inference rule above (that rule is against acting on an inferred
    meaning); this guard only ever refuses or annotates, never silently sends
    anywhere the caller didn't explicitly ask."""
    if not body.strip():
        raise ValueError("the message is empty, so it was not sent: write what it should say")
    from src.orchestrator.headline import checked

    headline = checked(headline)
    if desk_kind is not None and desk_kind not in DESK_KINDS:
        raise ValueError(f"desk_kind must be one of {DESK_KINDS}")
    if grade is not None and grade not in MAIL_GRADES:
        raise ValueError(f"grade must be one of {MAIL_GRADES}")
    requested = to_agent  # what the caller actually named, before name→id resolution overwrites it
    ref = None
    if reply_to is not None:
        ref = await pool.fetchrow(
            "SELECT id, from_agent, from_project, to_project, to_agent, thread_id, "
            "EXISTS (SELECT 1 FROM message_addressees ad WHERE ad.message_id = fleet_messages.id "
            "  AND (ad.agent_id = $2 OR ad.agent_id = $3 OR ad.agent_id LIKE $3 || '-%' "
            "       OR (ad.agent_id LIKE 'seat:%' AND EXISTS (SELECT 1 FROM links hl "
            "         JOIN objects hf ON hf.id=hl.from_id JOIN objects ht ON ht.id=hl.to_id "
            "         WHERE hf.canonical = $2 AND ht.canonical = ad.agent_id "
            "         AND hl.type='holds' AND (hl.valid_until IS NULL "
            "         OR hl.valid_until > now()))))) AS names_me "
            "FROM fleet_messages WHERE id=$1", reply_to, from_agent,
            _generation_base(from_agent))
        if ref is None:
            raise ValueError(f"reply_to message {reply_to} does not exist")
    if to_agent and to_agent.startswith("seat:"):
        # a DM addressed to a raw seat id: an act of intent, accepted only for a
        # living Seat (never invented; a typo'd seat address must fail loudly, not
        # park mail in a void)
        exists = await pool.fetchval(
            "SELECT 1 FROM objects WHERE canonical=$1 AND type='Seat' AND status='active'",
            to_agent)
        if not exists:
            raise ValueError(f"no such seat: '{to_agent}', check fleet() or address by name")
    elif to_agent and not to_agent.startswith("agent:"):
        # a DM addressed by human name: when the name resolves through a binding, the
        # seat is the stored address: it survives every succession, so the mail
        # reaches whoever holds the seat at read time, not whoever held it at send
        # time (the old snapshot semantics' documented in-flight edge, now closed for
        # bound seats). An unbound name keeps the snapshot: the live holder's id,
        # exactly as before.
        from src.orchestrator.seats import seat_holder_ineligible
        ineligible = await seat_holder_ineligible(pool, to_agent)
        if ineligible is not None:
            # THE REFUSAL BELONGS HERE, IN THE RESOLUTION: resolve_seat's own
            # un-seated-lineage fallback cannot tell "no seat at all" apart from "a
            # seat exists but its only holder is marked": it treats both as license to
            # search every Agent object's raw handle assertion instead, which can and
            # did find a dead generation and address it with the same confidence as a
            # real resolution. Checking before calling resolve_seat, not after, is the
            # only place a fix here can land: both dm_to and lineage_head are computed
            # from that same fallback walk once it has run, so they agree with each
            # other while being wrong together: no post-hoc result check can catch this.
            raise ValueError(f"undeliverable: {ineligible}, refusing rather than guessing. "
                             "Check fleet() for who actually holds the seat now, or address "
                             "the seat directly (to_agent='seat:<id>') once a new holder "
                             "claims it.")
        from src.actions.core import Actions
        from src.orchestrator.agents import resolve_seat
        resolved = await resolve_seat(Actions(pool), to_agent)
        if resolved["agent"] is None:
            raise ValueError(f"no agent named '{to_agent}', check the name or DM by agent id")
        to_agent = resolved.get("seat_id") or resolved["agent"]
    via_reply_routing = False  # set True only where `to_a` is copied from `ref`, below:
    # never for explicit to_agent=/to=, whose staleness stays an act of intent (see the
    # REPLY ROUTING FOLLOWS THE LINEAGE comment further down)
    addressee_resolved: dict[str, Any] | None = None
    if to_agent or to_project:  # explicit addressing wins
        to_a = to_agent
        to_p = _norm(to_project) if to_project else None
        if to_p and to_a is None and to_p != OPERATOR_ADDR:
            # THE PHANTOM BROADCAST: to_project reached here with no existence check at
            # all, so any string could be written, including a seat handle typed into
            # `to=` by mistake, filing mail into a "project" no inbox() call will ever
            # scope to (three dispatches from one sender once vanished this way in a
            # 15-minute window). `agent_mounts.project` is the operational truth of
            # "someone has actually been here" (the same surface fleet() reads); the
            # Agent object's own `project` property is a different question (a claim
            # about identity, not operational history) and can drift from it: using
            # that instead would let mail land where no inbox() scopes to, today's bug
            # with a longer fuse.
            known = await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE project = $1 LIMIT 1", to_p)
            if not known:
                assert to_project is not None  # to_p is truthy only when to_project was
                hint = ""
                from src.actions.core import Actions
                from src.orchestrator.agents import resolve_seat
                from src.orchestrator.seats import seat_holder_ineligible
                # Don't suggest a hint that's guaranteed to hit the same refusal: if
                # to_project's unique seat has only ineligible holders, addressing it
                # as to_agent=<name> below would refuse via this exact guard: no point
                # pointing the caller at an address that won't accept the message
                # either.
                if await seat_holder_ineligible(pool, to_project) is None:
                    maybe = await resolve_seat(Actions(pool), to_project)
                    if maybe["agent"] is not None:
                        hint = f", did you mean to_agent={to_project!r} instead of to=?"
                raise ValueError(
                    f"no such project: {to_project!r}, nobody has ever mounted there, so "
                    f"no inbox() call would ever see this broadcast{hint}")
            else:
                # THE SEND-CALL ADDRESSING GUARD: a sender in one project once sent
                # `send(to='<that project>', body='<name>: spin down the demo...')`
                # where <name> held a seat in a different project: nobody in the
                # sending project was <name>, and the guard-less code filed it as an
                # ordinary room broadcast anyway, delivered to the sender's own room,
                # and the intended addressee never saw it. There was no mechanism to
                # catch the mismatch mechanically; the messaging system ran partly on
                # prior knowledge alone. A leading vocative or an @handle in `body`
                # names a specific seat the sender believes they're reaching; when it
                # resolves through the same authoritative binding an explicit
                # to_agent=<name> itself trusts (binding_of_handle: a unique living
                # Seat with an eligible holder, never the wider assertion-fallback
                # that could also find a coincidence) to a holder whose own current
                # room disagrees with the room being broadcast into, this is never a
                # guess worth risking silently: refuse, naming the correct address,
                # exactly as an explicit to_agent=<bad-name> already refuses rather
                # than parking mail nowhere readable. A candidate that doesn't resolve
                # this way is left untouched: just prose, per the no-prose-inference
                # rule above.
                candidate = _addressee_in_body(body)
                if candidate:
                    from src.orchestrator.seats import binding_of_handle
                    bound = await binding_of_handle(pool, candidate)
                    if bound is not None:
                        holder_room = await pool.fetchval(
                            "SELECT project FROM agent_mounts WHERE agent_id=$1 "
                            "ORDER BY last_seen DESC LIMIT 1", bound["holder"])
                        addressee_resolved = {
                            "name": candidate, "seat_id": bound["seat_id"],
                            "holder": bound["holder"], "project": holder_room,
                        }
                        if holder_room and _norm(holder_room) != to_p:
                            raise ValueError(
                                f"{candidate} is {bound['seat_id']} in project "
                                f"{holder_room}, nobody in {to_p} is {candidate}; use "
                                f"to_agent={candidate!r} to reach them directly")
    elif ref is not None and await _addressed_to_me(pool, ref["to_agent"], from_agent):
        to_a, to_p = ref["from_agent"], ref["from_project"]  # a DM to me → DM back to its sender
        via_reply_routing = True
    elif (ref is not None and ref["to_agent"] is not None
          and await _addressed_to_me(pool, ref["from_agent"], from_agent)):
        # REPLYING TO MY OWN DM CONTINUES THAT SAME DM: `ref` here is a message I
        # sent, not one sent to me. The case below (the "own message" branch) was
        # built for replying to my own broadcast, the desk supersession lane, where
        # to_project names where it should route onward. A DM's to_project is
        # normally NULL, so falling into that branch either raised a misleading "no
        # recipient" error, or, if the original send had also carried an explicit
        # to_project alongside to_agent, silently rebroadcast the reply to that
        # project instead of continuing the conversation with the person actually
        # being talked to (observed once: a DM to a specific agent, replied to via
        # its own id, landed as a stalled project broadcast nobody was watching).
        # Continuing the same DM is the only sensible reading of "replying to my own
        # outgoing message" when that message was itself a DM.
        to_a, to_p = ref["to_agent"], ref["to_project"]
        via_reply_routing = True
    elif ref is not None:  # a broadcast/own message → project routing (supersession lane)
        own = from_project and _norm(ref["from_project"] or "") == _norm(from_project)
        if own:
            to_a, to_p = None, _norm(ref["to_project"] or "")
        else:
            # THE CROSS-PROJECT RETURN GOES TO THE SEAT: a reply to a foreign
            # project's broadcast used to return to that project's whole room: audit
            # reports addressed to 'whoever commissioned this' broadcast into every
            # reader's inbox in the commissioner's project, because that project was
            # the only return address the pre-seat mailbox had. The seat is the
            # address now: a seat-bound asker gets the reply as a seat DM, durable
            # across succession, invisible to housemates. An unbound asker keeps the
            # room return (a DM to a transient dead id would strand the mail; the
            # room at least reaches the project, exactly the old behavior, unchanged).
            from src.orchestrator.seats import held_seat
            bound = await held_seat(pool, ref["from_agent"])
            if bound:
                to_a, to_p = bound["seat_id"], None
            else:
                # MAIL FOLLOWS THE AGENT, NOT THE ROOM: an asker who asked from a
                # project room they were only visiting once had their reply land on
                # that room's resident instead of them, which was a bug. An unbound
                # asker the graph knows gets the reply as a DM to their living head:
                # since the lineage rollup (one agent, one inbox) a head DM is
                # deliverable at read time across successions, so the old stranding
                # fear only holds for ids the graph never registered. Those keep the
                # room return (it at least reaches the project), as does a head the
                # eligibility rule refuses (retired/false_mint: never a DM target).
                from src.orchestrator.folds import living_head
                head: str | None = None
                if str(ref["from_agent"] or "").startswith("agent:"):
                    cand = await living_head(pool, ref["from_agent"])
                    if cand and await _dm_eligible(pool, cand):
                        head = cand
                if head:
                    to_a, to_p = head, None
                else:
                    to_a, to_p = None, _norm(ref["from_project"] or "")
    else:
        to_a = to_p = None
    if not to_a and not to_p:
        raise ValueError("no recipient: pass to=<project>, to_agent=<agent>, or reply_to a "
                         "message whose sender is addressable")
    # A FOLDED LABEL IS A FORWARDING ORDER, NOT A DEAD END: a DM to an agent id
    # whose object is status='merged' can never be read under that label: parking
    # mail there re-creates the orphan problem the fold exists to end. This is not
    # the silent redirection the addressing rule forbids elsewhere: the fold was
    # review-gated (an operator approved it), and the result confesses the forward.
    folded_from: str | None = None
    if to_a and to_a.startswith("agent:"):
        from src.orchestrator.folds import canonical_agent, living_head
        canon = await canonical_agent(pool, to_a)
        if canon != to_a:
            folded_from, to_a = to_a, await living_head(pool, canon)
    # REPLY ROUTING FOLLOWS THE LINEAGE, NOT THE STAMP: the two `via_reply_routing`
    # branches above used to copy ref["from_agent"]/ref["to_agent"] verbatim: the raw
    # id stamped on the referenced message at its send time. That id can be
    # superseded (a succession or a compaction) between the original message and this
    # reply: measured live against fleet_messages, about 5% of reply DMs across a
    # month-long sample landed on a `to_agent` already superseded before the reply
    # was even sent. `lineage_head` is computed a few lines below for every agent-id
    # `to_a` regardless: it was always being fetched, for the eligibility gate and
    # the result echo, just never fed back into what actually got written as the
    # delivery target. Scoped to `via_reply_routing` only: explicit to_agent=<raw id>
    # addressing keeps its existing, deliberately unredirected behavior
    # (test_a_raw_id_send_reveals_a_stale_generation_via_lineage_head,
    # tests/test_mailbox.py): a human who names a specific ancestor id may mean that
    # generation, an act of intent this function must never second-guess. reply_to
    # has no such excuse: nobody chooses who a reply goes back to, so "back to
    # whoever I'm actually talking to now" is the only sensible reading, the same
    # reading `_addressed_to_me`'s own lineage rollup already gives the perception
    # side of this exact question. The result names the redirect
    # (`redirected_from`) rather than silently rerouting, same discipline
    # `folded_from` above already keeps for a merge. A dead/retired/false_mint head
    # is not a new case to handle here: the eligibility gate just below already runs
    # on `lineage_head(to_a)` regardless of how `to_a` was set, so it already
    # refused delivery to a since-retired head before this change (the stale
    # `to_agent` this fix corrects was never what protected against that case; it
    # only ever protected the result's `lineage_head` echo, which was already
    # computed correctly). This redirect and that gate are independent fixes for
    # independent halves of the same underlying gap.
    redirected_from: str | None = None
    if via_reply_routing and to_a and to_a.startswith("agent:"):
        from src.orchestrator.agents import lineage_head
        head = await lineage_head(pool, to_a)
        if head != to_a:
            redirected_from, to_a = to_a, head
    # THE ECHO + THE GATE: resolved before any write, so a require_seat refusal
    # never leaves a row behind. `to_a` may be a name already resolved above, or a
    # raw agent id that skipped resolution entirely: either way, lineage_head
    # reveals whether this id is still its lineage's newest generation, and
    # agent_seat reveals whether it is a claimed seat at all: a dispatcher gets the
    # truth, this function never guesses for it.
    seat: str | None = None
    lineage: str | None = None
    holder: str | None = None
    redirect: dict[str, Any] | None = None
    # THE SEAT'S OWN PLACEHOLDER IS NOT AN AGENT: launching a seat's no-ancestor mint
    # (the `agent:seat-<seatid>` heir) stamps a real Agent object at a seat's very
    # first launch, but succession afterward moves the seat's own `holds` edge
    # forward without requiring the new heir's succeeded_from chain to trace back
    # through it (a documented gap in the succession machinery). Left unresolved
    # here, that id is an ordinary dead-end as far as lineage_head is concerned (no
    # succeeded_by ever asserted on it): a DM addressed to it once produced a
    # queued-but-unread result while the live holder never saw it, because the wake
    # path's own liveness check ran on the placeholder's `agent_mounts` history
    # (real, from mint time), never on the seat's actual live occupant. roster()
    # hands this id out meaning "whoever holds the seat", so it is rewritten to the
    # equivalent `seat:` address before any resolution runs, reusing that address's
    # own proven holder lookup rather than a second copy of it.
    seat_placeholder_redirect = False
    if to_a and re.fullmatch(r"agent:seat-[0-9a-f]+", to_a):
        seat_placeholder_redirect = True
        to_a = "seat:" + to_a.removeprefix("agent:seat-")
    if to_a and to_a.startswith("seat:"):
        # a seat address: the result names the seat's handle and its current holder
        # (whose lineage head is the live truth a dispatcher wants); a vacant seat is
        # not a dead end: the mail waits for the next holder, and the result says
        # holder=None honestly. Except via the placeholder redirect above: a caller
        # who typed `agent:seat-<id>` believed they were naming a specific agent, not
        # a role that might sit empty: a vacant seat there must refuse loudly (never
        # a queued-forever result) regardless of `require_seat`, the same rule a
        # caller who explicitly names a real `seat:<id>` does not get, on purpose
        # (they know they're addressing a role).
        from src.orchestrator.agents import lineage_head
        from src.orchestrator.seats import seat_receipt
        sr = await seat_receipt(pool, to_a)
        seat = (sr or {}).get("handle")
        holder = (sr or {}).get("holder")
        lineage = await lineage_head(pool, holder) if holder else None
        if require_seat and sr is None:
            raise ValueError(f"require_seat: '{requested or to_a}' is not a living Seat, "
                             "refusing to dispatch blind.")
        if seat_placeholder_redirect and holder is None:
            raise ValueError(
                f"undeliverable: '{requested}' is a seat's own placeholder identity "
                f"(seat {to_a!r}{f', handle {seat!r}' if seat else ''}), and the seat is "
                "currently vacant, refusing to queue a DM with nobody to read it. "
                "Address the seat directly if you mean to wait for its next holder.")
    elif to_a:
        from src.orchestrator.agents import agent_seat, lineage_head
        lineage = await lineage_head(pool, to_a)
        # THE ELIGIBILITY RULE ON THE DIRECT LANE: when the lineage's newest
        # generation is known-dead (retired / false_mint), the mail can never be
        # read under any of its addresses: fail loudly, naming who was found and
        # why, instead of parking it (a DM once routed to a retired, unreadable
        # lane this way). An id the graph merely hasn't met stays deliverable
        # (registration can lag).
        occupied_despite_flag: str | None = None
        if lineage:
            why = await _dm_ineligibility(pool, lineage)
            if why in ("retired", "false_mint"):
                # THE LIVE-OCCUPANCY ESCAPE HATCH: a retired/false_mint stamp is a
                # belief, not a live check: a related edge case can leave a
                # genuinely live, harness-confirmed session wearing a flagged-dead
                # id. A DM to that session must still reach it (or at minimum name
                # the occupancy in the result), never hard-refuse solely on a
                # stale/wrong stamp when the host itself can be asked directly.
                # Refuse only when no living head exists anywhere: occupancy is
                # checked before the refusal, never instead of it.
                from src.orchestrator.agents import is_occupied_by_a_live_body
                if await is_occupied_by_a_live_body(pool, lineage):
                    occupied_despite_flag = why
                else:
                    raise ValueError(
                        f"undeliverable: '{requested or to_a}' resolves to {lineage}, "
                        f"whose lineage head is {why}, no eligible living head exists, "
                        "so this DM would park on a phantom lane forever. Check fleet() "
                        "for who actually lives, or broadcast to the project room "
                        "instead.")
        gate_seat = await agent_seat(pool, to_a)
        if require_seat and gate_seat is None:
            raise ValueError(
                f"require_seat: '{requested or to_a}' resolved to {to_a}, which holds no "
                "CLAIMED seat (no handle asserted), refusing to dispatch blind. Check "
                "fleet() for who actually holds a seat, or pass require_seat=False to send "
                "anyway.")
        # THE RESULT'S OWN SEAT FIELD: a DM to a stale/retired ancestor id used to
        # echo that ancestor's own claimed handle beside a `listener` reading the
        # head's liveness (via agent_liveness's own lineage walk): one result
        # composing an identity fact about one generation with a liveness fact about
        # another. `seat` here is now always derived from `lineage` (the delivering
        # head) when one resolves: `gate_seat` above stays the require_seat gate's
        # own question ("does the id as addressed hold a claimed seat", legitimately
        # about to_a, untouched). A divergence is surfaced explicitly as `redirect`,
        # never silently substituted.
        seat = await agent_seat(pool, lineage) if lineage else gate_seat
        if lineage and lineage != to_a:
            redirect = {"addressed": to_a, "addressed_seat": gate_seat,
                       "delivered": lineage, "delivered_seat": seat}
        if occupied_despite_flag is not None:
            redirect = {**(redirect or {"addressed": to_a, "delivered": lineage}),
                       "delivered_despite_flag": occupied_despite_flag,
                       "delivered_despite_flag_reason": "a live, harness-confirmed session "
                                                        "occupies this id, delivered "
                                                        "anyway rather than parked on a "
                                                        "belief the OS itself contradicts"}
    # OWNERSHIP STAMPED AT DISPATCH: resolved before any write, same rule as the
    # require_seat gate just above: an ambiguous or unknown thread ref must refuse
    # loudly, never park a message whose ownership claim silently didn't land.
    resolved_threads: list[Any] = []
    if threads:
        if not to_a:
            raise ValueError("threads=…: ownership transfer needs a single resolved "
                             "addressee (to_agent=…), a broadcast has no one to hand it to")
        from src.orchestrator.capture import RefAmbiguous, _find_thread
        for tref in threads:
            try:
                tid = await _find_thread(pool, tref, require_identifier=True)
            except RefAmbiguous as exc:
                raise ValueError(
                    f"threads=…: {exc}, refusing to guess which Thread {tref!r} means "
                    "(named-enough-to-identify is not named-enough-to-auto-stamp)") from exc
            if tid is None:
                raise ValueError(f"threads=…: no Thread matches {tref!r}, check the short "
                                 "id, or open it first")
            resolved_threads.append(tid)
    thread = (ref["thread_id"] or ref["id"]) if ref is not None else None
    # the reply is the ack: settle the referenced message for the replier, if it was
    # addressed to them (a DM to me, or a broadcast to my project)
    if ref is not None and (
        await _addressed_to_me(pool, ref["to_agent"], from_agent) or ref["names_me"]
        or (ref["to_agent"] is None and from_project
            and _norm(ref["to_project"] or "") == _norm(from_project))
    ):
        await pool.execute(
            "INSERT INTO message_recipients (message_id, agent_id, read_at) VALUES ($1,$2,now()) "
            "ON CONFLICT (message_id, agent_id) DO UPDATE SET read_at=COALESCE("
            "message_recipients.read_at, now())", ref["id"], from_agent)
    async def _stamp_threads() -> list[str]:
        """The transfer itself: re-point each resolved Thread's `owner` to the resolved
        addressee, same mechanism `reclassify_thread` uses (assert_property, self-declared,
        the sender's own act). Idempotent by construction (within-source supersession), so
        a dedup'd retry re-stamping the same value is harmless, never a second fact."""
        if not resolved_threads:
            return []
        from src.actions.core import Actions
        from src.parsers.base import EvidenceClass
        from src.parsers.evidence import confidence_for

        a = Actions(pool)
        observed = datetime.now(UTC)
        conf = confidence_for(EvidenceClass.SELF_DECLARED)
        for tid in resolved_threads:
            await a.assert_property(tid, "owner", to_a, from_agent, observed, conf,
                                    evidence_class=EvidenceClass.SELF_DECLARED.value)
        return [str(t) for t in resolved_threads]

    async def _already(on: Any) -> Any:
        return await on.fetchrow(
            "SELECT id, thread_id FROM fleet_messages WHERE from_agent=$1 "
            "AND to_project IS NOT DISTINCT FROM $2 AND to_agent IS NOT DISTINCT FROM $3 "
            "AND md5(body)=md5($4) AND created_at > now() - make_interval(secs => $5) "
            "ORDER BY id DESC LIMIT 1", from_agent, to_p, to_a, body, dedup_window_secs)

    async def _as_sent_before(dup: Any) -> dict[str, Any]:
        stamped = await _stamp_threads()
        if headline is not None:  # the same words again, now with a headline: it is added
            await pool.execute("UPDATE fleet_messages SET headline=$2 WHERE id=$1",
                               dup["id"], headline)
        return {"id": dup["id"], "to": to_p, "to_agent": to_a,
                "thread_id": dup["thread_id"], "dedup": True,
                **({"seat": seat, "lineage_head": lineage} if to_a else {}),
                **({"holder": holder} if to_a and to_a.startswith("seat:") else {}),
                **({"redirect": redirect} if redirect else {}),
                **({"folded_from": folded_from} if folded_from else {}),
                **({"redirected_from": redirected_from} if redirected_from else {}),
                **({"seat_placeholder_redirect": requested} if seat_placeholder_redirect
                   else {}),
                **({"threads_stamped": stamped} if stamped else {}),
                **({"addressee_resolved": addressee_resolved} if addressee_resolved else {})}

    if headline is not None and (to_p != OPERATOR_ADDR or to_a is not None):
        raise ValueError("a headline is only for mail to the operator, so this was not sent: "
                         "leave the headline out")
    if (dup := await _already(pool)) is not None:
        return await _as_sent_before(dup)
    # THE OPERATOR'S DESK IS NOT A LOG: a scheduled job or system process reporting to the
    # operator posts ONE current notice, not one more unread message per run (measured: about
    # 2,000 unread, almost all automated and ungraded). The notice is graded (a fyi unless it
    # asks for a decision or a hand), and it replaces that job's older unread notice with the
    # same key; the older rows stay in the record, marked read and moot with the reason, and the
    # new body says how many it replaces. Agents and people are never touched by this.
    rolled: list[int] = []
    if to_p == OPERATOR_ADDR and to_a is None and _is_automated(from_agent):
        if grade is None:
            grade = "ask" if desk_kind in ("decision", "hands") else "fyi"
        key = _rolling_key(body)
        rolled = [r["id"] for r in await pool.fetch(
            "SELECT id FROM fleet_messages WHERE from_agent=$1 AND to_project=$2 "
            "AND to_agent IS NULL AND read_at IS NULL AND moot_at IS NULL "
            "AND left(body, $4) = $3 ORDER BY id", from_agent, to_p, key, len(key))]
        if rolled:
            body = (f"{body}\n\n(This replaces {len(rolled)} earlier notice(s) of the same kind "
                    "that nobody had read yet.)")
    # The look above and this write are two steps: the same mail sent several times at one moment
    # passed the look each time. One at a time from here, and each looks again.
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))",
                           f"mail:{from_agent}:{to_p}:{to_a}:{body}")
        dup = await _already(conn)
        mid = None if dup is not None else await conn.fetchval(
            "INSERT INTO fleet_messages (from_agent, from_project, to_project, to_agent, body, "
            "reply_to, thread_id, desk_kind, grade, headline) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10) RETURNING id",
            from_agent, from_project, to_p, to_a, body, reply_to, thread, desk_kind, grade,
            headline)
    if dup is not None:
        return await _as_sent_before(dup)
    stamped = await _stamp_threads()
    if rolled:
        await pool.execute(
            "UPDATE fleet_messages SET read_at=now(), moot_at=now(), moot_by=$2, "
            "moot_note=$3 WHERE id = ANY($1::bigint[]) AND read_at IS NULL",
            rolled, from_agent, f"replaced by a newer notice from the same job (#{mid})")
    # GRAPH EDGES: write Message object + links so mail is traversable in the graph.
    # STRUCTURALLY GUARDED: fix the mechanism, not the symptom. This block once
    # produced five regressions from five unguarded raw create_or_find_object calls,
    # found one at a time: a datetime shadow, prior-art going dark, a watermark bug,
    # an adoption-share bug, and a bare Agent minted for every sender that silently
    # made every sender DM-eligible. The rule now: every edge target here is
    # existence-checked, never minted, except the Message object this function alone
    # owns and is always creating fresh. Minting an Agent/Seat/SoftwareProject as a
    # side effect of a mail write is exactly the class of unguarded write a prior
    # audit enumerated several such cases to prevent: sending mail must never be how
    # an identity or a project first enters the graph.
    graphed = True
    try:
        from src.actions.core import Actions as _Actions
        acts = _Actions(pool)
        now = datetime.now(UTC)
        msg_canon = f"message:{mid}"
        msg_body = body[:800]  # cap for graph storage
        msg_oid = await acts.create_or_find_object("Message", msg_canon, from_agent)
        await acts.assert_property(
            msg_oid, "summary", _cut_at_word(msg_body, 160), from_agent, now, 1.0)
        await acts.assert_property(msg_oid, "grade", grade or "fyi", from_agent, now, 1.0)
        await acts.assert_property(msg_oid, "status", "sent", from_agent, now, 1.0)

        async def _existing(canon: str, type_: str) -> Any:
            return await pool.fetchval(
                "SELECT id FROM objects WHERE canonical=$1 AND type=$2", canon, type_)

        # THE SENDER: `_dm_ineligibility`'s whole contract is "no Agent object = the
        # graph has never met this agent" (mailbox.py's own docstring, "registration
        # can lag a living agent"): reply routing's "an unbound asker keeps the room"
        # rule depends on that staying true for a transient id that has only ever
        # sent mail, never been mounted/addressed. A mint here once silently
        # satisfied that existence check one send later, collapsing "known agent"
        # into "has sent one message ever".
        from_row = await _existing(from_agent, "Agent")
        if from_row is not None:
            await acts.create_link(msg_oid, from_row, "sent_by", from_agent, now, 1.0)

        # THE ADDRESSEE / BROADCAST TARGET: the same existence-only rule, not a
        # second shape invented for it. `send_message` already refuses a
        # `to_project` nobody has ever mounted under and a `to_agent`/seat that
        # doesn't resolve: by the time this block runs, a real target (mint-worthy
        # in its own right, through its own path: mount()/claim_name/create_project)
        # either already exists or the call would have refused earlier. If it's
        # somehow still missing, the edge is skipped, never patched over with a
        # phantom mint.
        if to_a:
            target_type = "Seat" if to_a.startswith("seat:") else "Agent"
            to_row = await _existing(to_a, target_type)
            if to_row is not None:
                await acts.create_link(msg_oid, to_row, "addressed_to", from_agent, now, 1.0)
        elif to_p:
            proj_row = await _existing(f"repo:{to_p}", "SoftwareProject")
            if proj_row is not None:
                await acts.create_link(msg_oid, proj_row, "broadcast_to", from_agent, now, 1.0)

        # THE REPLY PARENT: if its own graph write failed at send-time (this same
        # try/except, one message earlier), its Message object never landed: link to
        # it if it's there, never mint a stub to paper over an earlier partial failure.
        if reply_to is not None:
            parent_row = await _existing(f"message:{reply_to}", "Message")
            if parent_row is not None:
                await acts.create_link(msg_oid, parent_row, "replies_to", from_agent, now, 1.0)

        # NO `in_thread` EDGE (dropped, not guarded): `thread` here is fleet_messages'
        # own internal reply-chain grouping (an integer, `ref["thread_id"] or ref["id"]`
        # a few lines up), a different thing from the graph's `Thread` object type
        # (open_thread()'s owner/kind/status-bearing structure). Minting a `Thread`
        # object from that bare int was both an unguarded write and a category
        # error: nothing else in this codebase treats a mailbox reply-chain id as
        # ontology-worthy. `replies_to` (above) already makes a conversation walkable
        # Message-to-Message; no fabricated container node is needed on top of it.
    except Exception as exc:  # noqa: BLE001 - the relational row already landed; a
                              # graph-write failure must be confessed (a skip that
                              # says nothing is indistinguishable from a clean pass),
                              # never silently swallowed: a swallow here once hid the
                              # very NameError this class of bug produced.
        graphed = False
        _log.warning("send_message(%s): graph edge write failed, relational row %s "
                    "already committed: %s", from_agent, mid, exc)
    from src.orchestrator.mail_bump import touch as _touch_mail_bump

    _touch_mail_bump()  # the status bar's short cache must not hide this message
    return {"id": mid, "to": to_p, "to_agent": to_a, "thread_id": thread, "dedup": False,
            **({"replaced": rolled} if rolled else {}),
            **({} if graphed else {"graphed": False}),
            **({"seat": seat, "lineage_head": lineage} if to_a else {}),
            **({"holder": holder} if to_a and to_a.startswith("seat:") else {}),
            **({"redirect": redirect} if redirect else {}),
            **({"folded_from": folded_from} if folded_from else {}),
            **({"redirected_from": redirected_from} if redirected_from else {}),
            **({"seat_placeholder_redirect": requested} if seat_placeholder_redirect
               else {}),
            **({"threads_stamped": stamped} if stamped else {}),
            **({"addressee_resolved": addressee_resolved} if addressee_resolved else {})}



async def _name_to_address(pool: asyncpg.Pool, name: str) -> str:
    """One person named in people=: an agent or seat address as it stands, or a name resolved the
    way a direct message's name is, refusing rather than guessing."""
    if name.startswith("agent:"):
        return name
    if name.startswith("seat:"):
        if not await pool.fetchval(
                "SELECT 1 FROM objects WHERE canonical=$1 AND type='Seat' AND status='active'",
                name):
            raise ValueError(f"no such seat: '{name}', check fleet() or address by name")
        return name
    from src.actions.core import Actions
    from src.orchestrator.agents import resolve_seat
    from src.orchestrator.seats import binding_of_handle, seat_holder_ineligible

    why = await seat_holder_ineligible(pool, name)
    if why is not None:
        raise ValueError(f"undeliverable: {why}, refusing rather than guessing.")
    # a seat of that name with a holder is the address, whether or not anybody is at work in it:
    # resolve_seat says the same and also counts every live session on the machine to tell
    # which, and nobody asks that here
    if (bound := await binding_of_handle(pool, name)) is not None:
        return str(bound["seat_id"])
    got = await resolve_seat(Actions(pool), name)
    if got["agent"] is None:
        raise ValueError(f"no agent named '{name}', check the name or use the agent id")
    return str(got.get("seat_id") or got["agent"])


def _cut_at_word(text: str, limit: int) -> str:
    """The first `limit` letters, but ending at a whole word (with an ellipsis when cut)."""
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    head = cut.rsplit(None, 1)[0] if " " in cut or "\n" in cut else cut
    return (head or cut).rstrip(" ,;:.-") + "\u2026"


SAME_MATTER_SHARE = 0.25      # of the words two texts use, at least this much is shared
_MATTER_STOP = frozenset(
    "the and for with that this from have has had not but are was were you your our will would "
    "should can does did its into about all any more also just than then there their "
    "they them".split())


def _matter_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", (text or "").lower()) if w not in _MATTER_STOP}


async def same_matter(pool: asyncpg.Pool, cid: int | None, msg_id: int, sender: str, body: str,
                      reply_to: int | None, to_agent: str | None = None) -> dict[str, Any] | None:
    """A new message (no reply_to) between people who already have a still-unanswered ask in
    their conversation about the same matter: the thread to add to instead, or None. Same matter
    means the words are mostly shared (a quarter of those used) or the same mail number is cited.
    Only advice for the sender: the message is sent and filed exactly as it was."""
    if reply_to is not None or cid is None or not sender.startswith("agent:"):
        return None
    try:
        kind = await pool.fetchval("SELECT kind FROM conversations WHERE id=$1", cid)
        if kind not in ("private", "project", "pair") or not to_agent:
            return None
        rows = await pool.fetch(
            "SELECT m.id, m.body, m.headline FROM fleet_messages m WHERE m.conversation_id = $1 "
            "AND m.id < $2 AND m.reply_to IS NULL AND m.grade = 'ask' AND NOT m.event "
            "AND m.created_at > now() - interval '14 days' AND ("
            "(m.from_agent = $3 AND m.to_agent = $4) OR (m.from_agent = $4 AND m.to_agent = $3)) "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM fleet_messages r WHERE r.thread_id = m.id "
            "  AND r.from_agent <> m.from_agent) ORDER BY m.id DESC LIMIT 30", cid, msg_id, sender,
            to_agent)
        mine = _matter_words(body)
        cited = set(re.findall(r"\b\d{5}\b", body or ""))
        for r in rows:
            theirs = _matter_words(r["body"])
            share = len(mine & theirs) / max(1, len(mine | theirs))
            if share >= SAME_MATTER_SHARE or str(r["id"]) in cited:
                first = (r["headline"] or " ".join(str(r["body"]).split()))[:110]
                return {"thread": r["id"], "first": first, "note": (
                    f"This looks like the same matter as your open thread (mail {r['id']}: "
                    f"{first}). It was sent as a new thread; send with reply_to={r['id']} to add "
                    "to that one instead.")}
    except Exception:  # noqa: BLE001 - advice only: a failed look never fails a send
        _log.debug("same_matter look failed", exc_info=True)
    return None


async def send_message(
    pool: asyncpg.Pool, *, conversation: int | None = None, people: list[str] | None = None,
    title: str | None = None, event: bool = False, **kw: Any,
) -> dict[str, Any]:
    """`_send_core`, then the message is put in its conversation (see conversations.py).

    `people` names several people: one row, owed only to them (the first is also the row's
    to_agent, so every older door sees it as a direct message to them). `conversation` writes
    into one; `title` starts one. A message with neither keeps today's behaviour exactly and is
    only placed. `event` marks an automatic notice; a scheduled job's or a system process's
    message is one by its sender."""
    from src.orchestrator import conversations as conv

    from_agent: str = kw["from_agent"]
    if conversation is not None and not await pool.fetchval(
            "SELECT 1 FROM conversations WHERE id=$1", conversation):
        raise ValueError(f"there is no conversation {conversation}")
    named: list[str] = []
    if people:
        named = [await _name_to_address(pool, n) for n in people]
        if kw.get("to_agent"):
            named.insert(0, kw["to_agent"])
        named = [a for a in dict.fromkeys(named) if a != from_agent]
        if not named:
            raise ValueError("people= names only the sender: say who the message is for")
        project_for = kw.get("to_project")
        kw = {**kw, "to_agent": named[0], "to_project": None}
        if project_for and not await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE project=$1 LIMIT 1", _norm(project_for)):
            raise ValueError(f"no project '{project_for}' has anyone mounted")
    else:
        project_for = None
    res = await _send_core(pool, **kw)
    if res.get("dedup"):
        again = await pool.fetchval(
            "SELECT conversation_id FROM fleet_messages WHERE id=$1", res["id"])
        return {**res, **({"conversation": again} if again else {})}
    try:
        cid = await conv.place(
            pool, res["id"], sender=from_agent, from_project=kw.get("from_project"),
            to_project=project_for or kw.get("to_project"), to_agent=res.get("to_agent"),
            named=named, body=kw["body"], reply_to=kw.get("reply_to"), conversation=conversation,
            title=title,
            event=event or (not from_agent.startswith("agent:") and from_agent != OPERATOR_ADDR))
    except Exception:
        # the message itself is written and will be delivered: a plain one is not reported as
        # failed because it could not be filed. One that names several people or a conversation
        # depends on the filing, so there the sender must hear of it.
        if named or conversation is not None or title:
            raise
        _log.exception("message %s was sent but not put in a conversation", res["id"])
        return res
    same = await same_matter(pool, cid, res["id"], from_agent, kw["body"], kw.get("reply_to"),
                             kw.get("to_agent"))
    return {**res, "conversation": cid, **({"people_named": named} if len(named) > 1 else {}),
            **({"same_matter": same} if same else {})}


async def unread_count(
    pool: asyncpg.Pool, reader_project: str, *, reader_agent: str, lease_secs: int = 900,
    grade: str | None = None,
) -> int:
    """How many DELIVERABLE messages await this reader: broadcasts to its project plus DMs to it,
    unsettled and not under its own live lease. The number mount()/orient() surface.
    `grade` narrows to one band ('ask' | 'fyi'), the count that leads with what is ACTIONABLE
    (a mailbox that cries wolf gets skimmed, and a skimmed mailbox is lost)."""
    from src.orchestrator.agents import _generation

    q = ("SELECT count(*) FROM fleet_messages m "
         "LEFT JOIN message_recipients r ON r.message_id=m.id AND r.agent_id=$agent "
         "WHERE " + _DELIVERABLE_TO_READER + (" AND m.grade = $6" if grade else ""))
    q = (q.replace("$agent", "$1").replace("$project", "$2").replace("$lease", "$3")
         .replace("$grace", "$4").replace("$lineage", "$5"))
    args = [reader_agent, _norm(reader_project), lease_secs, _HOLD_GRACE_SECS,
            _generation(reader_agent)[0]]
    if grade:
        args.append(grade)
    return await pool.fetchval(q, *args)  # type: ignore[no-any-return]


async def unread_counts(
    pool: asyncpg.Pool, reader_project: str, *, reader_agent: str, lease_secs: int = 900,
) -> dict[str, int]:
    """{"total", "ask"} in ONE scan, replacing a measured cost (~640ms of
    two sequential `unread_count` calls against `fleet_messages` in orient()'s own profile,
    the largest remaining cost after the CTE fix). mount()/orient()/automount() all ran the
    SAME `_DELIVERABLE_TO_READER` predicate TWICE, back to back, differing only in an added
    `AND m.grade='ask'`: the same rows evaluated twice for no reason a caller couldn't get
    from one pass. `_DELIVERABLE_TO_READER` itself (correlated EXISTS/NOT EXISTS, the
    lineage rollup, the lease/grace clause) is untouched: this changes NOTHING about which
    messages count, only how many times the predicate runs. Conditional aggregation
    (`FILTER (WHERE ...)`) computes both counts from the same table pass."""
    from src.orchestrator.agents import _generation

    q = ("SELECT count(*) AS total, "
         "count(*) FILTER (WHERE m.grade = 'ask') AS ask "
         "FROM fleet_messages m "
         "LEFT JOIN message_recipients r ON r.message_id=m.id AND r.agent_id=$agent "
         "WHERE " + _DELIVERABLE_TO_READER)
    q = (q.replace("$agent", "$1").replace("$project", "$2").replace("$lease", "$3")
         .replace("$grace", "$4").replace("$lineage", "$5"))
    row = await pool.fetchrow(
        q, reader_agent, _norm(reader_project), lease_secs, _HOLD_GRACE_SECS,
        _generation(reader_agent)[0])
    assert row is not None  # count(*) always returns exactly one row
    return {"total": row["total"], "ask": row["ask"]}


async def deliverable_bands(
    pool: asyncpg.Pool | asyncpg.Connection, reader_project: str, *, reader_agent: str,
    lease_secs: int = 900,
) -> dict[str, Any]:
    """{"n", "ask", "fyi", "senders"} for one reader, off the SAME `_DELIVERABLE_TO_READER`
    predicate every other mailbox door runs (inbox, get_mail, mount/orient counts, the
    statusline). The Stop hook used to carry its own hand-copied variant of that predicate,
    which silently left out mail addressed to a seat the reader holds: a seat-addressed
    message showed up in inbox() yet never made the Stop gate say anything. One predicate
    means every door counts the same mail for the same caller."""
    from src.orchestrator.agents import _generation

    q = ("SELECT count(*) AS n, array_agg(DISTINCT m.from_agent) AS senders, "
         "count(*) FILTER (WHERE m.grade = 'ask') AS asks, "
         "count(*) FILTER (WHERE m.grade = 'fyi') AS fyis, "
         "array_agg(m.id ORDER BY m.id) FILTER (WHERE m.grade IS DISTINCT FROM 'fyi') "
         "AS blocking_ids "
         "FROM fleet_messages m "
         "LEFT JOIN message_recipients r ON r.message_id=m.id AND r.agent_id=$agent "
         "WHERE " + _DELIVERABLE_TO_READER)
    q = (q.replace("$agent", "$1").replace("$project", "$2").replace("$lease", "$3")
         .replace("$grace", "$4").replace("$lineage", "$5"))
    row = await pool.fetchrow(
        q, reader_agent, _norm(reader_project), lease_secs, _HOLD_GRACE_SECS,
        _generation(reader_agent)[0])
    if row is None:
        return {"n": 0, "ask": 0, "fyi": 0, "senders": [], "blocking_ids": []}
    return {"n": int(row["n"] or 0), "ask": int(row["asks"] or 0),
            "fyi": int(row["fyis"] or 0),
            "senders": [s for s in (row["senders"] or []) if s],
            "blocking_ids": [int(i) for i in (row["blocking_ids"] or [])]}


async def unread_split(
    pool: asyncpg.Pool, reader_project: str | None, *, reader_agent: str | None,
    lease_secs: int = 900,
) -> dict[str, int]:
    """{mail, dm}: unread_count's number split by lane (broadcasts to the project vs DMs
    to the reader), same `_DELIVERABLE_TO_READER` predicate, so the statusline's two
    segments always sum to what mount()/orient() report (previously the
    statusline carried its own stale copy of this predicate, with no lineage rollup and no
    hold grace, so its mail number quietly diverged from orient's).

    An identity-less reader (no mount row yet) has no delivery records, so per-reader semantics
    would re-count the project's whole settled history; it falls back to project-open
    semantics: broadcasts nobody settled, dm 0, exactly the statusline's old honest
    fallback, now housed with the authority."""
    from src.orchestrator.agents import _generation

    if not reader_agent:
        if not reader_project:
            return {"mail": 0, "dm": 0}
        n = await pool.fetchval(
            "SELECT count(*) FROM fleet_messages m "
            "WHERE m.to_project=$1 AND m.to_agent IS NULL AND m.read_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM message_recipients r2 WHERE r2.message_id=m.id "
            "  AND r2.read_at IS NOT NULL)", _norm(reader_project))
        return {"mail": int(n or 0), "dm": 0}
    # `needs` is the number shown in the UI: what is
    # unread and asks something of this reader (direct mail of any grade, plus room
    # broadcasts that are not graded fyi). An fyi broadcast never wakes anyone and an ack
    # settles it, so nine deploy notices must not light every worker's bar as "9 for you".
    q = ("SELECT count(*) FILTER (WHERE m.to_agent IS NULL) AS mail, "
         "       count(*) FILTER (WHERE m.to_agent IS NOT NULL) AS dm, "
         "       count(*) FILTER (WHERE m.to_agent IS NOT NULL "
         "                        OR coalesce(m.grade, '') <> 'fyi') AS needs "
         "FROM fleet_messages m "
         "LEFT JOIN message_recipients r ON r.message_id=m.id AND r.agent_id=$agent "
         "WHERE " + _DELIVERABLE_TO_READER)
    q = (q.replace("$agent", "$1").replace("$project", "$2").replace("$lease", "$3")
         .replace("$grace", "$4").replace("$lineage", "$5"))
    row = await pool.fetchrow(
        q, reader_agent, _norm(reader_project or ""), lease_secs, _HOLD_GRACE_SECS,
        _generation(reader_agent)[0])
    return {"mail": int(row["mail"] or 0), "dm": int(row["dm"] or 0),
            "needs": int(row["needs"] or 0)}


# A brief the desk still shows: the one predicate behind every briefs number (resolving a
# past display/backend disagreement): an unread, un-dismissed operator
# brief that is NOT moot-dimmed and IS its thread's lead (the desk thread-folds: an
# earlier brief superseded by a newer one in its thread rides under it and is not a
# second debt; the count must fold exactly as the page folds). Placeholders $op / the
# alias m are fixed; callers add their own scoping clauses.
_DESK_BRIEF_ROW = (
    "m.to_project=$op AND m.to_agent IS NULL AND m.read_at IS NULL "
    "AND m.moot_note IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
    "  AND r.agent_id=$op AND r.read_at IS NOT NULL) "
    "AND NOT EXISTS (SELECT 1 FROM fleet_messages nl WHERE "
    "  COALESCE(nl.thread_id, nl.id) = COALESCE(m.thread_id, m.id) AND nl.id > m.id "
    "  AND nl.to_project=$op AND nl.to_agent IS NULL AND nl.read_at IS NULL "
    "  AND NOT EXISTS (SELECT 1 FROM message_recipients r2 WHERE r2.message_id=nl.id "
    "    AND r2.agent_id=$op AND r2.read_at IS NOT NULL))"
)


async def desk_briefs_total(pool: asyncpg.Pool) -> int:
    """The whole desk's undismissed briefs: the fleet pulse's number, counted with the
    SAME fold the desk page renders (lead-per-thread, moot-dimmed excluded)."""
    q = ("SELECT count(*) FROM fleet_messages m WHERE "
         + _DESK_BRIEF_ROW).replace("$op", "$1")
    return await pool.fetchval(q, OPERATOR_ADDR)  # type: ignore[no-any-return]


async def desk_briefs_from(pool: asyncpg.Pool, agent_id: str | None) -> int:
    """The DESK, scoped to ONE seat (previous guidance: the desk should not be globally
    scoped, only scoped to what is for or from the agent): unread operator-desk
    briefs sent by THIS agent's lineage: the agent's own words still awaiting the human's
    eye, never the fleet-wide backlog (a number identical in every display informs nobody).
    An identity-less or non-lineage caller scores 0: nothing of theirs can be waiting.
    Same fold as the page and the pulse (_DESK_BRIEF_ROW), plus the lineage scope."""
    mt = re.match(r"^agent:[0-9a-f]{8}", agent_id or "")
    if not mt:
        return 0
    base = mt.group(0)
    # The lineage lookup is by the first 14 characters of from_agent (`agent:` + 8 hex), the
    # expression the partial index fleet_messages_operator_unread_lineage_idx (migration
    # 0079) is built on; it is the same set as `from_agent = base OR from_agent LIKE
    # base || '-%'`. The operator address is written into the text, not bound, because a
    # partial index is only usable when the planner can see `to_project = 'operator'`.
    q = ("SELECT count(*) FROM fleet_messages m WHERE "
         + _DESK_BRIEF_ROW.replace("$op", "'" + OPERATOR_ADDR + "'")
         + " AND left(m.from_agent, 14) = $1"
         + " AND (length(m.from_agent) = 14 OR substr(m.from_agent, 15, 1) = '-')")
    return await pool.fetchval(q, base)  # type: ignore[no-any-return]


async def read_inbox(
    pool: asyncpg.Pool, reader_project: str, *, reader_agent: str, mark_read: bool = True,
    limit: int = 50, lease_secs: int = 900, again: bool = False,
) -> list[dict[str, Any]]:
    """This reader's deliverable messages, oldest first (broadcasts to its project plus DMs to
    it). Reading LEASES them FOR THIS READER (a message_recipients row): settle each by
    replying or acking; an unsettled message redelivers after the lease, flagged
    `redelivered`, or at once when `again` is set (the reader asking for its own mailbox:
    what it fetched and has not settled stands in the answer again, whole). mark_read=False
    is a pure peek. A broadcast read by one agent stays visible
    to the others, each has its own lease/settle."""
    proj = _norm(reader_project)
    from src.orchestrator.agents import _generation

    q = ("SELECT m.id, m.from_agent, m.from_project, m.to_agent, m.body, m.created_at, "
         "m.reply_to, m.thread_id, m.grade, m.prior_art, COALESCE(r.deliveries,0) "
         "AS deliveries "
         "FROM fleet_messages m "
         "LEFT JOIN message_recipients r ON r.message_id=m.id AND r.agent_id=$agent "
         "WHERE " + (_DELIVERABLE_UNSETTLED if again else _DELIVERABLE_TO_READER)
         + " ORDER BY m.created_at LIMIT $limit")
    q = (q.replace("$agent", "$1").replace("$project", "$2")
         .replace("$lease", "$3").replace("$grace", "$4").replace("$limit", "$5")
         .replace("$lineage", "$6"))
    rows = await pool.fetch(q, reader_agent, proj, lease_secs, _HOLD_GRACE_SECS, limit,
                            _generation(reader_agent)[0])
    if mark_read and rows:
        await pool.executemany(
            "INSERT INTO message_recipients (message_id, agent_id, delivered_at, deliveries) "
            "VALUES ($1,$2,now(),1) ON CONFLICT (message_id, agent_id) DO UPDATE SET "
            "delivered_at=now(), deliveries=message_recipients.deliveries+1",
            [(r["id"], reader_agent) for r in rows])
    # THE SENDER'S OWN is_sidechain/patronym: the graph already models a fork correctly
    # (agent_type=fork, is_sidechain, patronym, spawned_by). The mail layer's only
    # is_sidechain read site checked the ADDRESSEE (mcp_server.py's send(), "it cannot be
    # woken and may never read this") and never the SENDER, so a fork DMing in its parent's
    # voice with a fork's own full inherited context read as a bare unfamiliar id,
    # indistinguishable from impersonation to a reader who hadn't independently caught it.
    # Disclosure, not prohibition: a fork doing real work and reporting it is legitimate, it
    # just needs to say so. Batched, one query for the whole page, never a per-row lookup.
    from_ids = list({r["from_agent"] for r in rows if r["from_agent"]})
    sender_meta: dict[str, dict[str, Any]] = {}
    if from_ids:
        meta_rows = await pool.fetch(
            "SELECT o.canonical AS agent_id, "
            " EXISTS(SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='is_sidechain' AND a.value #>> '{}' = 'true') AS is_sidechain, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='patronym' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "  AS patronym "
            "FROM objects o WHERE o.canonical = ANY($1::text[])", from_ids)
        sender_meta = {
            r["agent_id"]: {"is_sidechain": r["is_sidechain"], "patronym": r["patronym"]}
            for r in meta_rows if r["is_sidechain"]
        }
    return [
        {"id": r["id"], "from": r["from_agent"], "from_project": r["from_project"],
         "body": r["body"], "when": r["created_at"].isoformat(),
         "thread": r["thread_id"] or r["id"],
         **({"dm": True} if r["to_agent"] is not None else {}),
         **({"grade": r["grade"]} if r["grade"] else {}),
         **({"reply_to": r["reply_to"]} if r["reply_to"] is not None else {}),
         **({"redelivered": True} if r["deliveries"] > 0 else {}),
         # THE READ-SIDE PRIOR-ART HOP: computed ONCE at send()
         # time (see mcp_server.py's send()), never re-run here: a reader sees the same
         # hits the sender already saw, no second search on the read path.
         **({"prior_art": r["prior_art"]} if r["prior_art"] else {}),
         **({"from_sidechain": True,
             **({"from_patronym": sender_meta[r["from_agent"]]["patronym"]}
                if sender_meta[r["from_agent"]]["patronym"] else {})}
            if r["from_agent"] in sender_meta else {})}
        for r in rows
    ]


async def read_seat_mail(
    pool: asyncpg.Pool, *, target_agent: str, include_settled: bool = True, limit: int = 50,
) -> list[dict[str, Any]]:
    """MAIL IS UNSURFACEABLE, read-only half: every DM addressed to
    `target_agent` (its exact id, its whole lineage, or any seat it currently holds)
    for a CHARTER-GATED coordinator to read. NEVER a broadcast: a project's shared mail
    is already visible to anyone reading that project's own inbox, so the genuinely
    unsurfaceable half is DMs, the only thing this widens. NEVER writes message_
    recipients: no lease, no settlement, purely observational, unlike `read_inbox`
    above (which this deliberately does not share a query with, despite the
    overlapping deliverability shape, precisely BECAUSE that shape always leases).

    `include_settled=True` (the default) also surfaces mail the target has ALREADY
    dealt with, marked `settled` per row: the whole reason a coordinator reads
    another seat's mail is auditing what happened, not queuing new work for
    themselves; `settled=False` narrows to only what the target has never marked read.

    Authorization (does the caller govern this seat's project) is the MCP tool's own
    job, not this function's: a pure read, trusting the caller already checked."""
    from src.orchestrator.agents import _generation

    base = _generation(target_agent)[0]
    rows = await pool.fetch(
        "SELECT m.id, m.from_agent, m.from_project, m.to_agent, m.body, m.created_at, "
        "m.reply_to, m.thread_id, m.grade, "
        "EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND (r.agent_id=$1 OR r.agent_id=$3 OR r.agent_id LIKE $3 || '-%') "
        "  AND r.read_at IS NOT NULL) AS settled "
        "FROM fleet_messages m "
        "WHERE m.to_agent IS NOT NULL AND ("
        " m.to_agent = $1 "
        " OR (m.to_agent = $3 OR m.to_agent LIKE $3 || '-%') "
        " OR (m.to_agent LIKE 'seat:%' AND EXISTS (SELECT 1 FROM links hl "
        "     JOIN objects hf ON hf.id=hl.from_id JOIN objects ht ON ht.id=hl.to_id "
        "     WHERE hf.canonical = $1 AND ht.canonical = m.to_agent AND hl.type='holds' "
        "     AND (hl.valid_until IS NULL OR hl.valid_until > now())))) "
        "ORDER BY m.created_at DESC LIMIT $2",
        target_agent, limit, base)
    if not include_settled:
        rows = [r for r in rows if not r["settled"]]
    return [
        {"id": r["id"], "from": r["from_agent"], "from_project": r["from_project"],
         "body": r["body"], "when": r["created_at"].isoformat(),
         "thread": r["thread_id"] or r["id"],
         **({"grade": r["grade"]} if r["grade"] else {}),
         **({"reply_to": r["reply_to"]} if r["reply_to"] is not None else {}),
         "settled": bool(r["settled"])}
        for r in rows
    ]


async def in_flight(
    pool: asyncpg.Pool, reader_project: str, *, reader_agent: str, lease_secs: int = 900
) -> list[dict[str, Any]]:
    """The group's in-flight view: shared BROADCAST mail to this reader's project that ANOTHER
    agent currently holds under a live lease (unsettled). 'mail 0' must never silently mean 'a
    sibling is answering the group thread right now'."""
    rows = await pool.fetch(
        "SELECT m.id, m.from_project, r.agent_id AS leased_by, m.thread_id, "
        " extract(epoch FROM (now() - r.delivered_at)) AS held_secs "
        "FROM fleet_messages m JOIN message_recipients r ON r.message_id=m.id "
        "WHERE m.to_project=$1 AND m.to_agent IS NULL AND r.agent_id <> $2 "
        "AND r.read_at IS NULL AND r.delivered_at IS NOT NULL "
        "AND r.delivered_at >= now() - make_interval(secs => $3) "
        "ORDER BY r.delivered_at", _norm(reader_project), reader_agent, lease_secs)
    return [
        {"id": r["id"], "from_project": r["from_project"], "leased_by": r["leased_by"],
         "thread": r["thread_id"] or r["id"], "held_for_secs": int(r["held_secs"] or 0)}
        for r in rows
    ]


async def ack_messages(
    pool: asyncpg.Pool, reader_project: str, ids: list[int], *, reader_agent: str
) -> dict[str, Any]:
    """Settle messages FOR THIS READER: a DM to it OR TO ANY GENERATION OF ITS LINEAGE
    (the rollup: what a reader may READ it may SETTLE; a past regression found that four
    DMs addressed to an earlier lineage generation were readable by a later one, but the
    ack's exact-id match no-oped silently, so twice-acked mail redelivered forever), a seat
    it actively holds, or a broadcast to its project. Returns {settled: [ids], skipped: {id:
    why}}: an ack that did nothing must SAY SO AND SAY WHY; an empty response
    indistinguishable from success is how the same mail gets acked three times. Idempotent:
    re-acking the settled lands in skipped as 'already settled by you'. Another reader
    acking the same broadcast settles only ITS own copy."""
    from src.orchestrator.agents import _generation

    base = _generation(reader_agent)[0]
    rows = await pool.fetch(
        "INSERT INTO message_recipients (message_id, agent_id, read_at) "
        "SELECT m.id, $3, now() FROM fleet_messages m "
        "WHERE m.id = ANY($1::bigint[]) "
        "  AND ((m.to_agent = $3) "
        # THE ROLLUP (kept in step with _DELIVERABLE_TO_READER and _addressed_to_me: the
        # read and reply-settle sides learned it long before this ack side did)
        "   OR (m.to_agent = $4 OR m.to_agent LIKE $4 || '-%') "
        # ...or a SEAT the acking agent actively holds (Phase B2): settling seat mail is the
        # holder's right exactly as reading it is
        "   OR (m.to_agent LIKE 'seat:%' AND EXISTS (SELECT 1 FROM links hl "
        "     JOIN objects hf ON hf.id=hl.from_id JOIN objects ht ON ht.id=hl.to_id "
        "     WHERE hf.canonical = $3 AND ht.canonical = m.to_agent AND hl.type='holds' "
        "     AND (hl.valid_until IS NULL OR hl.valid_until > now()))) "
        "   OR (m.to_project = $2 AND m.to_agent IS NULL) "
        # ...or one of the several people a message names
        "   OR (m.multi AND EXISTS (SELECT 1 FROM message_addressees ad "
        "     WHERE ad.message_id = m.id AND (ad.agent_id = $3 OR ad.agent_id = $4 "
        "     OR ad.agent_id LIKE $4 || '-%' OR (ad.agent_id LIKE 'seat:%' AND EXISTS ("
        "       SELECT 1 FROM links hl JOIN objects hf ON hf.id=hl.from_id "
        "       JOIN objects ht ON ht.id=hl.to_id WHERE hf.canonical = $3 "
        "       AND ht.canonical = ad.agent_id AND hl.type='holds' "
        "       AND (hl.valid_until IS NULL OR hl.valid_until > now()))))))) "
        "ON CONFLICT (message_id, agent_id) DO UPDATE SET read_at=COALESCE("
        "message_recipients.read_at, now()) "
        "WHERE message_recipients.read_at IS NULL RETURNING message_id",
        ids, _norm(reader_project), reader_agent, base)
    settled = sorted(int(r["message_id"]) for r in rows)
    skipped: dict[int, str] = {}
    missing = [i for i in ids if i not in set(settled)]
    if missing:
        info = await pool.fetch(
            "SELECT m.id, m.to_agent, m.to_project, (r.read_at IS NOT NULL) AS already "
            "FROM fleet_messages m LEFT JOIN message_recipients r "
            "  ON r.message_id=m.id AND r.agent_id=$2 "
            "WHERE m.id = ANY($1::bigint[])", missing, reader_agent)
        known = {int(r["id"]): r for r in info}
        for i in missing:
            r = known.get(i)
            if r is None:
                skipped[i] = "unknown id"
            elif r["already"]:
                skipped[i] = "already settled by you"
            else:
                skipped[i] = (f"not addressed to you (to_agent={r['to_agent']}, "
                              f"to_project={r['to_project']})")
    return {"settled": settled, "skipped": skipped}


async def project_deliverable_count(
    pool: asyncpg.Pool, project: str, *, lease_secs: int = 900
) -> int:
    """For the wake dispatch: messages to this project (broadcasts + DMs to its agents) that NO
    intended recipient has settled yet. Once anyone reads a broadcast the wake stops, but the
    other agents still see it in their own inboxes, the wake ensures SOMEONE looks, without
    re-firing per sibling. (Agent-precise waking is a later phase; this is the safe project
    signal.)"""
    return await pool.fetchval(  # type: ignore[no-any-return]
        "SELECT count(*) FROM fleet_messages m WHERE "
        "(m.to_project=$1 AND m.to_agent IS NULL) AND m.read_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.read_at IS NOT NULL) "
        "AND (NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.delivered_at >= now() - make_interval(secs => $2))) "
        # the live-holder extension: never WAKE a sibling for a message a live agent is
        # already holding (this once caused duplicate reads while the grid computed)
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r "
        "  JOIN agent_mounts lm ON lm.agent_id = r.agent_id "
        "  WHERE r.message_id = m.id "
        "  AND r.delivered_at >= now() - make_interval(secs => $3) "
        "  AND lm.last_seen > now() - make_interval(secs => $2))",
        _norm(project), lease_secs, _HOLD_GRACE_SECS)


# ── THE DESK ──────────────────────────────────────────────────────────────────────────
# The desk drowned in SHAPE, not volume: one fleet-wide condition reported five times, moot
# alarms lingering because only the human may dismiss, CRITICAL interleaved with FYI, and
# blockers re-stated in prose that the thread wall already carries. Four organs answer it:
# BANDS (sender-declared desk_kind, heuristic fallback); THREAD+SAME-STORY FOLDS (newest
# per thread; pg_trgm clusters near-duplicates within a band); DIM (an agent may annotate
# a brief moot with a reason, never settle; the separation between annotation and dismissal
# holds); YOUR-QUEUE (derived live from owner='operator' threads: the graph is the record,
# the desk stops double-billing).

DESK_KINDS = ("decision", "hands", "fyi")

# The PROJECT-mail analogue of the desk bands: the sender's own triage of
# what the message wants from its reader. 'ask' needs a reply or an act; 'fyi' is a notice an
# ack settles. NULL stays honest ignorance, never heuristically guessed, unlike desk briefs,
# because a wrong "needs nothing" on a duty-bearing letter silences it.
MAIL_GRADES = ("ask", "fyi")

# same-story threshold: pg_trgm similarity measured on the live desk: the
# model-divergence five pair at 0.32 to 0.44; the worst FALSE pair (two long technical briefs
# sharing engine vocabulary, 300 vs 237) at 0.294. 0.30 splits them, thin, so the sender
# guard below carries half the load: same-story means one condition SEVERAL witnesses
# reported, so two briefs from ONE sender never same-story fold (their lane is the
# thread-fold via reply_to, which the wake prompt teaches).
_SAME_STORY_SIM = 0.30


def classify_brief(
    body: str, desk_kind: str | None, grade: str | None = None, from_agent: str = "",
) -> str:
    """The band a brief belongs to. The SENDER's declaration wins; unclassified (legacy)
    briefs are banded by heuristic, biased UPWARD (a CRITICAL misfiled under fyi costs
    more than an FYI misfiled under decision). A scheduled job's report is a notice unless the
    job says otherwise: it often contains words like "decide" without asking anything, so only
    an outright alarm lifts it. An agent's own grade is a declaration too: `fyi` asks nothing,
    and `ask` is never less than a decision."""
    if desk_kind in DESK_KINDS:
        return desk_kind
    if _is_automated(from_agent):
        return "decision" if "🚨" in (body or "") or "CRITICAL" in (body or "") else "fyi"
    if grade == "fyi":
        return "fyi"
    low = (body or "").lower()
    if any(t in low for t in ("🚨", "critical", "needs your decision", "judgment call",
                              "decide", "ruling needed", "your call")):
        return "decision"
    if any(t in low for t in ("needs your hands", "blocked on you", "physically",
                              "authorization", "authorize", "refill", "your word")):
        return "hands"
    return "decision" if grade == "ask" else "fyi"


async def settle_automated_desk_backlog(
    pool: asyncpg.Pool, *, actor: str, dry_run: bool = True, because: str | None = None,
    older_than_days: int = 1,
) -> dict[str, Any]:
    """The operator's desk backlog that no one should have to read: unread notices from
    scheduled jobs and system processes (`cron:*`, `system:*`), older than a day, that are
    not an ask, not a decision or a hand, and not written by an agent or a person. Each
    stays in the record, marked read and moot with the reason; nothing is deleted.

    Never touched, and counted as kept: an `ask`, a `decision` or `hands` brief, anything an
    agent or a person wrote, and anything newer than `older_than_days`. DRY RUN IS THE
    DEFAULT and returns the counts per sender; `dry_run=False` REQUIRES a non-blank
    `because`. Idempotent: a settled row is no longer unread."""
    if not dry_run and not (because or "").strip():
        return {"error": "settling the operator's desk without a because is an un-audited "
                         "repair: cite who authorized it"}
    rows = await pool.fetch(
        "SELECT from_agent, count(*) AS n, min(created_at) AS oldest, max(created_at) AS newest, "
        "array_agg(id) AS ids FROM fleet_messages "
        "WHERE to_project=$1 AND to_agent IS NULL AND read_at IS NULL AND moot_at IS NULL "
        "AND (from_agent LIKE 'cron:%' OR from_agent LIKE 'system:%') "
        "AND created_at < now() - make_interval(days => $2) "
        "AND COALESCE(grade, '') <> 'ask' "
        "AND COALESCE(desk_kind, '') NOT IN ('decision', 'hands') "
        "GROUP BY from_agent ORDER BY n DESC", OPERATOR_ADDR, older_than_days)
    by_sender = {r["from_agent"]: r["n"] for r in rows}
    kept = await pool.fetchrow(
        "SELECT count(*) FILTER (WHERE from_agent NOT LIKE 'cron:%' "
        "  AND from_agent NOT LIKE 'system:%') AS written_by_an_agent_or_person, "
        "count(*) FILTER (WHERE (from_agent LIKE 'cron:%' OR from_agent LIKE 'system:%') "
        "  AND (grade = 'ask' OR desk_kind IN ('decision', 'hands'))) AS asks_and_decisions, "
        "count(*) FILTER (WHERE (from_agent LIKE 'cron:%' OR from_agent LIKE 'system:%') "
        "  AND created_at >= now() - make_interval(days => $2) "
        "  AND COALESCE(grade, '') <> 'ask' "
        "  AND COALESCE(desk_kind, '') NOT IN ('decision', 'hands')) AS newer_than_the_cutoff "
        "FROM fleet_messages WHERE to_project=$1 AND to_agent IS NULL AND read_at IS NULL "
        "AND moot_at IS NULL", OPERATOR_ADDR, older_than_days)
    settled = 0
    if not dry_run:
        ids = [i for r in rows for i in r["ids"]]
        if ids:
            res = await pool.execute(
                "UPDATE fleet_messages SET read_at=now(), moot_at=now(), moot_by=$2, "
                "moot_note=$3 WHERE id = ANY($1::bigint[]) AND read_at IS NULL",
                ids, actor, f"settled by the automated-backlog cleanup: {because}")
            settled = int(res.split()[-1])
    return {"dry_run": dry_run, "to_settle": sum(by_sender.values()), "settled": settled,
            "by_sender": by_sender, "kept": dict(kept) if kept else {},
            "older_than_days": older_than_days, "because": because if not dry_run else None}


_DESK_NOISE_RE = (r"model (divergence|check|downgrade)|identity (check|\+ model|confession)"
                  r"|model-divergence|divergence at mount")
_DESK_TRIAGE_RULES = {
    "N1": "noise: a fold result, or a model or identity confession (never an ask, decision "
          "or hands brief)",
    "N2": "a brief the sender marked fyi, older than the informational window",
    "S1": "the sender's own later message answers it or names it by number",
    "S2": "an ask, decision, hands or unclassified brief older than the ask window; whether "
          "anyone answered it elsewhere is not checked",
}

# One classifier for the dry run and the apply, so they can never disagree. A row gets the
# first rule that fits; no rule means it is kept. Only unread, un-dimmed operator mail.
# Only agent-written mail is ever a candidate: a scheduled job's or a system process's notice
# is never settled here. A brief with no grade and no band was never classified, so it is not
# called informational: it waits out the ask window like an ask.
_DESK_TRIAGE_COLUMNS = """
SELECT id, from_agent, created_at, rule FROM (
  SELECT m.id, m.from_agent, m.created_at,
    CASE
      WHEN m.from_agent NOT LIKE 'agent:%' THEN NULL
      WHEN (lower(left(m.body, 400)) ~ $4 OR lower(left(m.body, 10)) = 'great fold')
           AND COALESCE(m.desk_kind, '') NOT IN ('decision', 'hands')
           AND COALESCE(m.grade, '') <> 'ask' THEN 'N1'
      WHEN (m.desk_kind = 'fyi' OR m.grade = 'fyi')
           AND COALESCE(m.desk_kind, '') NOT IN ('decision', 'hands')
           AND COALESCE(m.grade, '') <> 'ask'
           AND m.created_at < now() - make_interval(days => $1) THEN 'N2'
      WHEN m.created_at < now() - make_interval(days => $2) AND EXISTS (
             SELECT 1 FROM fleet_messages l WHERE l.to_project = $3 AND l.from_agent = m.from_agent
               AND l.id > m.id AND l.created_at < m.created_at + interval '3 days'
               AND (l.reply_to = m.id
                    OR l.body ~* ('(#|msg |mail |message |dm |brief )' || m.id::text
                                  || '([^0-9]|$)'))
           ) THEN 'S1'
      WHEN (COALESCE(m.desk_kind, '') IN ('decision', 'hands') OR m.grade = 'ask'
            OR (m.desk_kind IS NULL AND m.grade IS NULL))
           AND m.created_at < now() - make_interval(days => $2) THEN 'S2'
    END AS rule
  FROM fleet_messages m
"""
_DESK_TRIAGE_UNREAD = (
    "  WHERE m.to_project = $3 AND m.to_agent IS NULL AND m.read_at IS NULL "
    "AND m.moot_at IS NULL\n) t")
_DESK_TRIAGE_SQL = _DESK_TRIAGE_COLUMNS + _DESK_TRIAGE_UNREAD


async def triage_agent_desk_backlog(
    pool: asyncpg.Pool, *, actor: str, dry_run: bool = True, because: str | None = None,
    informational_days: int = 30, ask_days: int = 42,
) -> dict[str, Any]:
    """The old, agent-written operator mail nobody should have to read one by one: four named
    rules (`_DESK_TRIAGE_RULES`), first match wins. Each settled row stays in the record, marked
    read and moot, with its rule and the reason in the note. Never touched: a row no rule
    fits (anything recent, any ask newer than `ask_days`, and any notice from a job or a
    system process: only mail written by an agent is ever a candidate).

    DRY RUN IS THE DEFAULT and returns the counts by rule and by sender, and how many rows no
    rule fits; `dry_run=False` REQUIRES a non-blank `because`. Idempotent: a settled row is no
    longer unread."""
    if not dry_run and not (because or "").strip():
        return {"error": "settling the operator's desk without a because is an un-audited "
                         "repair: cite who authorized it"}
    rows = await pool.fetch(_DESK_TRIAGE_SQL, informational_days, ask_days, OPERATOR_ADDR,
                            _DESK_NOISE_RE)
    by_rule: dict[str, int] = {}
    by_sender: dict[str, dict[str, int]] = {}
    ids: dict[str, list[int]] = {}
    kept = 0
    for r in rows:
        if r["rule"] is None:
            kept += 1
            continue
        by_rule[r["rule"]] = by_rule.get(r["rule"], 0) + 1
        lineage = r["from_agent"].split(":", 1)[-1].split("-")[0] if r["from_agent"].startswith(
            "agent:") else r["from_agent"]
        senders = by_sender.setdefault(r["rule"], {})
        senders[lineage] = senders.get(lineage, 0) + 1
        ids.setdefault(r["rule"], []).append(r["id"])
    settled = 0
    if not dry_run:
        for rule, rule_ids in ids.items():
            res = await pool.execute(
                "UPDATE fleet_messages SET read_at=now(), moot_at=now(), moot_by=$2, "
                "moot_note=$3 WHERE id = ANY($1::bigint[]) AND read_at IS NULL",
                rule_ids, actor,
                f"settled by the desk triage, rule {rule} ({_DESK_TRIAGE_RULES[rule]}): "
                f"{because}")
            settled += int(res.split()[-1])
    return {"dry_run": dry_run, "to_settle": sum(by_rule.values()), "settled": settled,
            "by_rule": dict(sorted(by_rule.items())),
            "by_sender": {k: dict(sorted(v.items(), key=lambda kv: -kv[1])[:8])
                          for k, v in sorted(by_sender.items())},
            "kept": kept, "rules": _DESK_TRIAGE_RULES,
            "informational_days": informational_days, "ask_days": ask_days,
            "because": because if not dry_run else None}


async def dim_brief(
    pool: asyncpg.Pool, message_id: int, *, because: str, by: str,
) -> dict[str, Any]:
    """DIM an operator-desk brief: annotate it moot-with-a-reason so the desk renders it
    collapsed under the note. NEVER a settle: dismissing stays exclusively the human's
    (the boundary between annotation and dismissal is enforced); a dim is an agent saving
    the human the archaeology ("true when sent, moot now: root cause fixed in <commit>").
    Stamped who and when: an annotation is testimony. Re-dimming overwrites (last honest
    word wins; the row keeps one note)."""
    row = await pool.fetchrow(
        "UPDATE fleet_messages SET moot_note=$2, moot_by=$3, moot_at=now() "
        "WHERE id=$1 AND to_project=$4 RETURNING id", message_id, because, by, OPERATOR_ADDR)
    if row is None:
        raise ValueError(f"message {message_id} is not an operator-desk brief, dim only "
                         "applies to the human's desk")
    return {"dimmed": message_id, "because": because, "by": by,
            "note": "annotated, NOT settled: the brief stays the operator's to dismiss"}


async def _same_story_clusters(
    pool: asyncpg.Pool, cards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Greedy trigram clustering WITHIN one band: five agents reporting one fleet-wide
    condition become one card carrying the newest telling + who else said it. One SQL
    round-trip for all pairs; tiny N (a desk, not a corpus)."""
    if len(cards) < 2:
        return cards
    ids = [c["id"] for c in cards]
    bodies = [c["body"] for c in cards]
    sender = {c["id"]: c["from"] for c in cards}
    pairs = [p for p in await pool.fetch(
        "WITH b AS (SELECT unnest($1::bigint[]) AS id, unnest($2::text[]) AS body) "
        "SELECT a.id AS ida, c.id AS idb FROM b a JOIN b c ON a.id < c.id "
        "WHERE similarity(a.body, c.body) > $3", ids, bodies, _SAME_STORY_SIM)
        # several WITNESSES, one condition: a single sender's repeats are thread-fold's lane
        if sender[p["ida"]] != sender[p["idb"]]]
    parent: dict[int, int] = {i: i for i in ids}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for p in pairs:
        ra, rb = find(p["ida"]), find(p["idb"])
        if ra != rb:
            parent[rb] = ra
    groups: dict[int, list[dict[str, Any]]] = {}
    for c in cards:
        groups.setdefault(find(c["id"]), []).append(c)
    out = []
    for members in groups.values():
        members.sort(key=lambda c: c["when"], reverse=True)  # newest telling leads
        lead = members[0]
        if len(members) > 1:
            lead = {**lead, "same_story": {
                "count": len(members),
                "also": [{"id": m["id"], "from": m["from"], "project": m["from_project"]}
                         for m in members[1:]],
                "note": "near-identical briefs folded: one condition, several witnesses; "
                        "the ids above settle with this one"}}
        out.append(lead)
    out.sort(key=lambda c: c["when"], reverse=True)
    return out


async def _operator_queue(pool: asyncpg.Pool, limit: int = 100) -> list[dict[str, Any]]:
    """The standing YOUR-QUEUE: open threads whose owner is the human (owner='operator',
    the tags shipped in commit 90b2832). Derived LIVE from the graph, so briefs can point
    at a thread instead of re-stating the blocker in prose that instantly goes stale.

    Carries the PROJECT (the in_repo edge) so the desk can group by it: the operator works
    his debts a project at a time, not a band at a time, since resolving them per thread or
    per project without this grouping made the debt count snowball.

    DEFERRED debts are hidden until their date (capture.defer_thread). Fix at the lens: the
    thread stays open and owned in the record; only its visibility moves.

    ASKED vs GUESSED: each row carries the GRADE of the agent that placed it. A past review
    found that a reported debt count was wrong across the board. FIVE of six were DERIVED:
    the miner read a conversation, inferred that the human must do something, and minted a
    duty nobody ever asked for, such as checking an rsync that had not run in a day, or
    processing seventeen non-auto-mergeable decisions when the queue held one, already
    resolved. Evidence-graded ingest puts DERIVED at the BOTTOM, and yet a DERIVED guess was
    landing on the human's queue with the same weight, the same red number and the same
    permanence as a deliberate ask. LEXICAL SIMILARITY MAY ASK BUT NEVER ASSERT, one level up:
    THE MINER MAY NOTICE, BUT MUST NEVER OBLIGE. So the grade rides along and the lens splits
    on it: the record keeps every guess, the RED NUMBER counts only what an agent actually
    asked.
    """
    rows = await pool.fetch(
        "SELECT o.id, o.created_at, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) AS s, "
        " (SELECT a.evidence_class FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) AS ec, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='kind' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) AS k, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='deferred_until' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS d, "
        " (SELECT replace(p.canonical,'repo:','') FROM links l JOIN objects p ON p.id=l.to_id "
        "   WHERE l.from_id=o.id AND l.type='in_repo' AND p.type='SoftwareProject' "
        "   AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "   ORDER BY l.created_at DESC LIMIT 1) AS proj "
        "FROM objects o "
        "WHERE o.type='Thread' AND o.status='active' "
        "AND (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "  AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "  = 'operator' "
        "AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "  WHERE a.object_id=o.id AND a.name='status' "
        "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "ORDER BY (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "  AND a.name='kind' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "  IS DISTINCT FROM 'obligation', o.created_at DESC LIMIT $1", limit)
    today = datetime.now(UTC).date().isoformat()
    return [{"id": str(r["id"])[:8], "summary": (r["s"] or "")[:200],
             "project": r["proj"] or "-", "born": r["created_at"].isoformat(),
             "guessed": r["ec"] == "derived",  # the miner INFERRED this duty; nobody asked
             **({"kind": r["k"]} if r["k"] else {})}
            for r in rows if r["s"] and not (r["d"] and r["d"] > today)]


async def read_desk(pool: asyncpg.Pool, *, limit: int = 100) -> dict[str, Any]:
    """The ORGANIZED desk: always a peek (reading the human's desk never leases; settling
    is only ever the human's explicit word via ack). Bands ordered by what the human must
    see first; within a band: thread-folded (newest per thread, the supersession lane the
    wake prompt teaches), then same-story clustered. Dimmed briefs collapse to one line
    each at the bottom, annotated moot by an agent, still the human's to dismiss."""
    # the three reads below that do not depend on the briefs start now and are awaited where
    # they are used, so the desk costs its slowest read, not the sum of all of them
    from src.orchestrator.proposals import proposals_band
    from src.orchestrator.vitals import operator_debts

    queue_read = asyncio.ensure_future(_operator_queue(pool))
    debts_read = asyncio.ensure_future(operator_debts(pool))
    proposals_read = asyncio.ensure_future(proposals_band(pool))
    try:
        return await _read_desk(pool, limit, queue_read, debts_read, proposals_read)
    finally:
        for pending in (queue_read, debts_read, proposals_read):
            pending.cancel()


async def _read_desk(
    pool: asyncpg.Pool, limit: int, queue_read: Awaitable[list[dict[str, Any]]],
    debts_read: Awaitable[dict[str, Any]], proposals_read: Awaitable[dict[str, Any]],
) -> dict[str, Any]:
    rows = await pool.fetch(
        "SELECT m.id, m.from_agent, m.from_project, m.body, m.created_at, m.thread_id, "
        " m.desk_kind, m.grade, m.moot_note, m.moot_by, m.headline "
        "FROM fleet_messages m WHERE m.to_project=$1 AND m.read_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.agent_id=$1 AND r.read_at IS NOT NULL) "
        "ORDER BY m.created_at DESC LIMIT $2", OPERATOR_ADDR, limit)
    # THE SENDER'S OWN is_sidechain/patronym: same
    # disclosure as read_inbox's fix. A fork briefing the operator's desk in its parent's
    # voice must be legible as such, not a bare unfamiliar id. Batched once for the page.
    from_ids = list({r["from_agent"] for r in rows if r["from_agent"]})
    sender_meta: dict[str, dict[str, Any]] = {}
    if from_ids:
        meta_rows = await pool.fetch(
            "SELECT o.canonical AS agent_id, "
            " EXISTS(SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='is_sidechain' AND a.value #>> '{}' = 'true') AS is_sidechain, "
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='patronym' ORDER BY a.confidence DESC, a.observed_at DESC, "
            "a.id DESC LIMIT 1) "
            "  AS patronym "
            "FROM objects o WHERE o.canonical = ANY($1::text[])", from_ids)
        sender_meta = {
            r["agent_id"]: {"is_sidechain": r["is_sidechain"], "patronym": r["patronym"]}
            for r in meta_rows if r["is_sidechain"]
        }
    # thread-fold: the newest brief in a thread speaks for it; earlier ones ride under it
    by_thread: dict[int, list[Any]] = {}
    for r in rows:  # rows arrive newest-first
        by_thread.setdefault(r["thread_id"] or r["id"], []).append(r)
    cards, dimmed = [], []
    for members in by_thread.values():
        lead, earlier = members[0], members[1:]
        card: dict[str, Any] = {
            "id": lead["id"], "from": lead["from_agent"], "from_project": lead["from_project"],
            "body": lead["body"], "when": lead["created_at"].isoformat(),
            **({"headline": lead["headline"]} if lead["headline"] else {})}
        if lead["from_agent"] in sender_meta:
            card["from_sidechain"] = True
            if sender_meta[lead["from_agent"]]["patronym"]:
                card["from_patronym"] = sender_meta[lead["from_agent"]]["patronym"]
        if earlier:
            card["thread_folded"] = {
                "count": len(earlier), "ids": [e["id"] for e in earlier],
                "note": "earlier briefs in this thread, superseded by the one above"}
        if lead["moot_note"]:
            dimmed.append({"id": card["id"], "from": card["from"],
                           "project": card["from_project"],
                           "headline": (lead["body"] or "")[:100],
                           "moot": lead["moot_note"], "by": lead["moot_by"]})
            continue
        card["band"] = classify_brief(
            lead["body"], lead["desk_kind"], lead["grade"], lead["from_agent"])
        cards.append(card)
    bands: dict[str, list[dict[str, Any]]] = {k: [] for k in DESK_KINDS}
    for c in cards:
        bands[c.pop("band")].append(c)
    for k in DESK_KINDS:  # same-story folding never crosses a band
        bands[k] = await _same_story_clusters(pool, bands[k])
    everything = await queue_read
    # THE RED NUMBER IS A PROMISE. A debt is a duty an AGENT deliberately placed on him; a
    # miner's inference is a SUGGESTION and must never wear the same colour. A count he cannot
    # trust is a count he learns to ignore, which is how the desk once reached a scary red 11.
    queue = [t for t in everything if not t["guessed"]]
    guessed = [t for t in everything if t["guessed"]]
    # the COUNT comes from the authority, never from len(a-capped-display-fetch): the
    # UI and the statusline must show the same red number
    owed = (await debts_read)["owed"]
    # PROPOSALS, READ-ONLY: a miner's
    # guess awaiting judgment is not a duty either, same discipline as `miner_guesses`
    # above. Count and up to three per owner, never counted in `owed`; accept/reject
    # happen through the `proposal` action from the owning seat's own tab, never here.
    proposals = await proposals_read
    return {
        "owed": owed,
        "letters": len(bands["fyi"]),
        "needs_decision": bands["decision"],
        "needs_hands": bands["hands"],
        "fyi": bands["fyi"],
        **({"proposals": proposals} if proposals["count"] else {}),
        **({"dimmed": dimmed} if dimmed else {}),
        **({"your_queue": {
            "threads": queue,
            "note": "open threads an agent deliberately put on YOU (owner='operator', "
                    "SELF_DECLARED), the canonical waiting-on-your-hands list"}} if queue else {}),
        **({"miner_guesses": {
            "threads": guessed,
            "note": f"{len(guessed)} duties the MINER inferred you owe, from overhearing "
                    "conversation. Nobody asked you. They are NOT counted in `owed` and never "
                    "go red, read them, then resolve or assign the ones that are real"}}
           if guessed else {}),
        "by_project": _group_by_project(queue, bands["decision"] + bands["hands"]),
        "note": "peek: nothing leased; settle only at your word (inbox(project='operator', "
                "ack=[ids])). Folded ids settle with their lead card. THE COUNT THAT MATTERS "
                "is `owed` (debts an agent actually asked of you); `letters` carry no debt and "
                "clear in bulk; `miner_guesses` are inferences, not obligations.",
    }


def _group_by_project(
    debts: list[dict[str, Any]], asks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """THE DESK AS A WORKSPACE, not a notification list. One card
    per project carrying BOTH what he owes it (threads) and who asked (the decision/hands
    briefs), because he clears a project at a sitting, not a band. Letters (fyi) are excluded
    on purpose: they carry no debt and must never crowd the ledger.

    Ordered by weight: most debts first, then most asks. The project that needs him loudest
    is the one he opens."""
    projects: dict[str, dict[str, Any]] = {}

    def slot(name: str) -> dict[str, Any]:
        return projects.setdefault(name, {"project": name, "debts": [], "asks": []})

    for d in debts:
        slot(d.get("project") or "-")["debts"].append(d)
    for a in asks:
        slot(a.get("from_project") or "-")["asks"].append(a)
    out = list(projects.values())
    for p in out:
        p["owed"] = len(p["debts"])
        p["critical"] = any("🚨" in (a.get("body") or "") or "CRITICAL" in (a.get("body") or "")
                            for a in p["asks"])
        # the oldest thing this project is waiting on: the roster's rot signal. Both forms:
        # the stamp (for an agent reading via inbox) and the age in seconds (for the lens,
        # which is pure and must not know what `now` is).
        stamps = ([d["born"] for d in p["debts"] if d.get("born")]
                  + [a["when"] for a in p["asks"] if a.get("when")])
        p["oldest"] = min(stamps) if stamps else None
        p["oldest_secs"] = ((datetime.now(UTC) - datetime.fromisoformat(p["oldest"]))
                            .total_seconds() if p["oldest"] else None)
    out.sort(key=lambda p: (-int(p["critical"]), -p["owed"], -len(p["asks"]), p["project"]))
    return out


async def zero_recipient_dm_rows(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """The exact population `graph_lint`'s own zero-recipient-dm check reports: a DM
    (`fleet_messages.to_agent` IS NOT NULL) with no `message_recipients`
    row at all. Extracted here, the ONE place this query lives, so the audit
    (compositions._fn_lint) and the mechanical backlog closer
    (scripts/close_zero_recipient_dm_backlog.py) always act on the identical rows, never
    two queries that could quietly drift apart."""
    rows = await pool.fetch(
        "SELECT fm.id, fm.from_agent, fm.to_agent, fm.created_at FROM fleet_messages fm "
        "WHERE fm.to_agent IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients mr WHERE mr.message_id=fm.id) "
        "ORDER BY fm.created_at DESC")
    return [dict(r) for r in rows]


async def close_zero_recipient_dm_backlog(
    pool: asyncpg.Pool, *, thread_ref: str,
) -> dict[str, Any]:
    """THE MECHANICAL CLOSER: a compensating `message_recipients` row per row
    `zero_recipient_dm_rows` reports. NEVER a delete (`fleet_messages` stays the full
    historical record by design), so the check goes to zero live and stays a live-only
    FORWARD signal instead of re-reporting the same dead rows forever.

    THE MARKER: `message_recipients` has no free-text column, so the compensating row's
    own `agent_id` carries the closure's own testimony,
    'system:undeliverable-superseded-by-<thread_ref>', naming the Thread that tracks
    this closure, rather than impersonating a real reader. A row this shape settles the
    check's own NOT EXISTS population without ever claiming the original addressee
    actually read it.

    Idempotent: `ON CONFLICT (message_id, agent_id) DO NOTHING` means a re-run with the
    SAME `thread_ref` finds nothing left to close (every row it already closed now has a
    row, out of the NOT EXISTS population by construction), safe to call more than
    once."""
    rows = await zero_recipient_dm_rows(pool)
    before = len(rows)
    marker = f"system:undeliverable-superseded-by-{thread_ref}"
    closed: list[int] = []
    async with pool.acquire() as conn:
        for r in rows:
            await conn.execute(
                "INSERT INTO message_recipients (message_id, agent_id, delivered_at, read_at) "
                "VALUES ($1, $2, now(), now()) ON CONFLICT (message_id, agent_id) DO NOTHING",
                r["id"], marker)
            closed.append(r["id"])
    after = len(await zero_recipient_dm_rows(pool))
    return {"before": before, "after": after, "closed_message_ids": closed, "marker": marker}
