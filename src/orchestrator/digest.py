"""The operator's window into the autonomous fleet.

Authority flows down the fleet; results, accountability, and danger flow back up to the
operator. This is that return path made visible: a stateless rolling-window digest that
surfaces, with no new writes:

  * ROSTER + HEALTH: the agents seen in the window, their model/project, and whether each
    identity resolved cleanly (an onboarding that fell back to a best-effort id shows here).
    The window applies here exactly as it does to every other stream: a digest of the last day
    that also shipped every agent who ever lived was not a window, it was the firehose wearing
    one. The counts in `summary` remain over the whole fleet: nothing is undercounted, only
    under-shown, and `roster_scope` says so.
  * ACTIVITY: what the fleet decided or opened in your name since the window opened
    (agent-authored Decisions/Threads only; the miner's derived backfill is excluded, since
    this stream is deliberate work only).
  * DANGER MAP: which agents were model-swapped, i.e. silently demoted by the harness, where
    the harness got nervous.
  * LAUNDERING: credence_props run live over objects several agents co-asserted: a relay that
    carried a fact above its origin grade (the citogenesis the credence floor exists to catch).
  * DISPUTES: the same live pass, its other half: an ancestor whose value materially differs
    from its subtree's origin is disagreeing, not relaying. The value-blind clamp would bury it
    as false laundering; this view shows the disagreement instead of flattening it.
  * CONVERSATIONS: the lateral mail threads, reconstructed straight from fleet_messages: who
    talked to whom, how much, how recently, and whether it settled. This is the
    compliance-free half of the upward lane: an agent that shirks its report-up duty is still
    visible, because this reads the underlying data, not the self-reports.
  * OPERATOR INBOX: mail addressed to the operator's desk (send(to='operator')): the count and
    the freshest briefs, so the human sees what the fleet initiated upward.
  * COST: what inference calls spent in the window (llm_usage): a `spend` head plus a
    `costs` stream (per purpose/model/day). Rendered honestly: only the session-miner's
    extract path is metered today, so a `coverage` note names exactly what is (and isn't)
    counted.
  * BODIES: the meter's other dimension: core-seconds/RAM-gib-seconds off `body_usage`,
    grouped by provider/exit_cause, beside `costs` in the same report shape, the
    hypervisor/cgroup record sitting next to the vendor's dollar. Visibility only; the
    ceiling's dollar gate is untouched.
  * PROPOSALS: made/accepted/rejected/expired-in-effect per (miner, owner) pair, off the
    Proposal objects proposals.py already mints. Counts only; dollar cost is deliberately not
    re-estimated here, since it is already the `costs` stream above, off `ceiling()`'s own
    measured vendor figure, and llm_usage carries no owner dimension to split it by pair, so
    this stream doesn't fabricate one.

Read-side by default; the window is either an explicit rolling `since` or the stored operator
watermark ("what's new since I last looked"). Reading never advances the watermark; advancing
is a deliberate `mark_seen` act (a peek must not change state). This is where credence_props
finally meets a live surface.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.actions.core import Actions
from src.config.settings import get_settings
from src.ontology.labels import summary_sql
from src.orchestrator.credence import credence_props
from src.orchestrator.mailbox import OPERATOR_ADDR, unread_count
from src.orchestrator.monitor import miner_health, set_cursor

# The operator's digest watermark lives in the generic cursor store (watermarks table,
# migration 0006); its (key, cursor, updated_at) shape fits exactly: `cursor` holds the
# last-seen instant as ISO text, `updated_at` gives the watermark's own age. One row, keyed
# here. No new migration.
OPERATOR_WATERMARK_KEY = "operator:digest"
_DEFAULT_WINDOW = timedelta(hours=24)  # the fallback when no watermark has ever been set


# One pass per fact (grade-then-recency winner per (object, name), via DISTINCT ON) instead of
# nine correlated subqueries per Agent: the same rows, tuple for tuple, at 26,000 agents.
_ROSTER_SQL = (
    "WITH cur AS ( "
    "  SELECT DISTINCT ON (a.object_id, a.name) a.object_id, a.name, a.value #>> '{}' AS v "
    "  FROM current_assertions a JOIN objects o ON o.id=a.object_id AND o.type='Agent' "
    "  WHERE a.name = ANY(ARRAY['project','source_model','identity_resolved','model_swapped', "
    "                           'handle','seat_generation','last_active']) "
    "  ORDER BY a.object_id, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC), "
    "props AS ( "
    "  SELECT object_id, "
    "    max(v) FILTER (WHERE name='project') AS project, "
    "    max(v) FILTER (WHERE name='source_model') AS model, "
    "    max(v) FILTER (WHERE name='identity_resolved') AS resolved, "
    "    max(v) FILTER (WHERE name='model_swapped') AS swapped, "
    "    max(v) FILTER (WHERE name='handle') AS handle, "
    "    max(v) FILTER (WHERE name='seat_generation') AS seat_gen, "
    "    max(v) FILTER (WHERE name='last_active') AS last_active "
    "  FROM cur GROUP BY object_id), "
    # The live model from the heartbeat (freshest mount by last_seen): a mid-session swap
    # lands here via the statusline before it is ever re-stamped on the Agent object.
    "mt AS ( "
    "  SELECT DISTINCT ON (m.agent_id) m.agent_id, m.model AS live_model, "
    "         max(m.last_seen) OVER (PARTITION BY m.agent_id) AS seen "
    "  FROM agent_mounts m ORDER BY m.agent_id, m.last_seen DESC) "
    "SELECT o.canonical AS agent, props.project, props.model, props.resolved, props.swapped, "
    "       mt.live_model, props.handle, props.seat_gen, props.last_active, mt.seen "
    "FROM objects o LEFT JOIN props ON props.object_id=o.id "
    "LEFT JOIN mt ON mt.agent_id=o.canonical "
    "WHERE o.type='Agent' ORDER BY props.project NULLS FIRST, o.canonical"
)


async def _roster(actions: Actions) -> list[dict[str, Any]]:
    """Every Agent with its model/project and the two health signals: identity_resolved (did
    the onboarding get a clean id?) and model_swapped (was it silently demoted?)."""
    # Each scalar subquery takes the grade-then-recency winner (ORDER BY ... LIMIT 1). A bare
    # subquery assumes <=1 row per (agent, property) and would 500 the whole digest the moment
    # any Agent property lands from two sources.
    rows = await actions.pool.fetch(_ROSTER_SQL)
    from src.orchestrator.agents import seat_label
    out = []
    for r in rows:
        # A divergence between the last stamped model and the live heartbeat model is a swap
        # the graph hasn't recorded yet. The danger map must show it now, not at re-mount, or
        # a mount-once agent silently runs the wrong model behind a stale-green roster.
        live_swap = (r["live_model"] and r["model"] and r["live_model"] != r["model"])
        out.append(
            {"agent": r["agent"],
             "seat": seat_label(r["agent"], r["handle"],
                                int(r["seat_gen"]) if r["seat_gen"] else None),
             "project": r["project"], "model": r["model"],
             "resolved": r["resolved"] != "false",  # None/‘true’ → treated resolved
             "swapped": r["swapped"],
             "live_model": r["live_model"] if live_swap else None,
             "live_swap": (f"{r['model']} → {r['live_model']} (unstamped)"
                           if live_swap else None),
             "last_seen": _last_seen(r)})
    return out


def _shipworthy(row: dict[str, Any], since: datetime) -> bool:
    """Does the digest have anything to say about this agent?

    Seen inside the window -> yes, that's the digest's whole job. Carrying a health flag (an
    identity that never resolved, a live swap the heartbeat caught unstamped) -> yes, regardless
    of the window: danger that is current does not expire because the window moved.

    What this deliberately does NOT do is treat a never-seen agent as newsworthy just for being
    unknowable. 208 of the fleet's 1026 have no liveness stamp of any kind. They are counted in
    the summary (`unseen`, `swapped_unseen`) and reachable through fleet(full=True), because
    absence of evidence is not evidence of absence, and a thing the graph cannot speak to must
    still be counted, never quietly deleted. But a count is where they belong: it is a census to
    build, not a stream to skim.
    """
    if row["live_swap"] or not row["resolved"]:
        return True
    if row["last_seen"] is None:
        return False  # unknowable: counted in the summary, never shown as if it were news
    return bool(row["last_seen"] >= since)


def _last_seen(row: Any) -> datetime | None:
    """The freshest sign of life: the miner's transcript stamp or the durable mount registry.

    (Both are stamped only when the agent speaks to Osiris, so this measures chattiness and not
    aliveness. It is honest enough to window a digest by; it is not honest enough to declare a
    mind dead, and nothing here does.)
    """
    stamps = [s for s in (row["seen"],) if s is not None]
    if row["last_active"]:
        try:
            stamps.append(datetime.fromisoformat(row["last_active"]))
        except ValueError:
            pass
    return max(stamps) if stamps else None


async def _activity(actions: Actions, since: datetime, limit: int = 50) -> list[dict[str, Any]]:
    """What the fleet deliberately did in your name since the window opened: agent-authored,
    self_declared Decisions/Threads. Two exclusions keep this the deliberate-work stream:
      * the miner's derived backfill is now sourced to the originating agent too (origin
        attribution), so `agent:%` alone no longer separates it; the grade does instead: only
        `self_declared` summaries count (a mined echo is `derived`);
      * one object co-asserted by several sources carries one summary row per source (the
        multi-source set), so a co-assertion would list the same activity twice; DISTINCT ON
        the object keeps the highest-grade (then most-recent) row, one line per decision.
    """
    rows = await actions.pool.fetch(
        "SELECT type, agent, summary, at FROM ("
        "  SELECT DISTINCT ON (o.id) o.type AS type, a.source_id AS agent, "
        f"         {summary_sql()} AS summary, a.observed_at AS at "
        "  FROM objects o JOIN current_assertions a ON a.object_id=o.id AND a.name='summary' "
        "  WHERE o.type IN ('Decision','Thread') AND a.source_id LIKE 'agent:%' "
        "    AND a.evidence_class = 'self_declared' AND a.observed_at >= $1 "
        "  ORDER BY o.id, a.confidence DESC, a.observed_at DESC, a.id DESC"
        ") sub ORDER BY at DESC LIMIT $2", since, limit)
    return [
        {"type": r["type"], "agent": r["agent"],
         "summary": (r["summary"] or "")[:200], "at": r["at"].isoformat()}
        for r in rows
    ]


async def _credence_streams(
    actions: Actions, since: datetime, timings: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One credence_props pass over objects more than one agent co-asserted in the window,
    split into its two upward streams: laundering (a relay carrying a fact above its origin
    grade) and disputes (an ancestor whose value genuinely differs from its subtree's origin).
    Both empty while co-assertion is nascent; this is the wire that makes credence bite as the
    fleet grows."""
    # Candidates = objects an agent touched in the window whose (object,name) also carries
    # another agent source all-time. The archetypal laundering re-reports an older origin
    # (origin before the window, relay inside it); requiring both sources inside the window
    # would miss exactly that.
    t0 = time.perf_counter()
    oids = [
        r["object_id"] for r in await actions.pool.fetch(
            "SELECT DISTINCT ca.object_id FROM current_assertions ca "
            "WHERE ca.source_id LIKE 'agent:%' AND ca.observed_at >= $1 "
            "  AND EXISTS (SELECT 1 FROM current_assertions c2 "
            "    WHERE c2.object_id = ca.object_id AND c2.name = ca.name "
            "      AND c2.source_id LIKE 'agent:%' AND c2.source_id <> ca.source_id)", since)
    ]
    if timings is not None:
        # the candidate query and the resolution are timed apart: a slow credence stream
        # names which of the two it is (and how many objects it resolved)
        timings["credence_oids"] = round((time.perf_counter() - t0) * 1000)
        timings["credence_oid_count"] = len(oids)
    if not oids:
        return [], []
    t1 = time.perf_counter()
    result = await credence_props(actions, oids, contested_only=True, timings=timings)
    if timings is not None:
        timings["credence_props"] = round((time.perf_counter() - t1) * 1000)
    laundering = [
        {"object_id": str(w.object_id), "name": w.name, "value": w.value,
         "laundering_sources": list(w.laundering)}
        for w in result.winners if w.laundering
    ]
    disputes = [
        {"object_id": str(d.object_id), "name": d.name,
         "positions": [{"source": s, "value": v, "grade": g} for s, v, g in d.positions]}
        for d in result.disputes
    ]
    return laundering, disputes


async def _conversations(
    actions: Actions, since: datetime, limit: int = 20
) -> list[dict[str, Any]]:
    """Lateral mail threads active in the window, newest first: thread key, participants,
    volume, last line, and how much is still unsettled. Reconstructed from fleet_messages
    directly: visibility that requires no agent cooperation."""
    # 'settled' is now per-recipient: a message is settled once any recipient has read it.
    rows = await actions.pool.fetch(
        "SELECT COALESCE(thread_id, id) AS thread, count(*) AS msgs, "
        "  array_agg(DISTINCT from_project) FILTER (WHERE from_project IS NOT NULL) AS senders, "
        "  array_agg(DISTINCT to_project) FILTER (WHERE to_project IS NOT NULL) AS recipients, "
        "  max(created_at) AS last_at, "
        "  count(*) FILTER (WHERE to_agent IS NOT NULL) AS dms, "
        "  count(*) FILTER (WHERE NOT settled) AS unsettled "
        "FROM (SELECT fm.*, (fm.read_at IS NOT NULL OR EXISTS(SELECT 1 FROM message_recipients r "
        "        WHERE r.message_id=fm.id AND r.read_at IS NOT NULL)) AS settled "
        "      FROM fleet_messages fm) fm "
        "GROUP BY 1 HAVING max(created_at) >= $1 "
        "ORDER BY max(created_at) DESC LIMIT $2", since, limit)
    if not rows:
        return []
    last = {
        r["thread"]: (r["from_agent"], r["body"]) for r in await actions.pool.fetch(
            "SELECT DISTINCT ON (COALESCE(thread_id, id)) COALESCE(thread_id, id) AS thread, "
            "from_agent, body FROM fleet_messages WHERE COALESCE(thread_id, id) = ANY($1) "
            "ORDER BY COALESCE(thread_id, id), created_at DESC",
            [r["thread"] for r in rows])
    }
    return [
        {"thread": r["thread"],
         "between": sorted(set(r["senders"] or []) | set(r["recipients"] or [])),
         "msgs": r["msgs"], "dms": r["dms"], "unsettled": r["unsettled"],
         "last_at": r["last_at"].isoformat(),
         "last": {"from": last[r["thread"]][0], "body": last[r["thread"]][1][:200]}
         if r["thread"] in last else None}
        for r in rows
    ]


async def _operator_inbox(actions: Actions, *, lease_secs: int) -> dict[str, Any]:
    """The operator's desk, folded: what the fleet initiated upward, one head per thread.

    The supersession tension, resolved as presentation: an agent that updates its prior brief
    (send(reply_to=<its own brief>), the threading duty) stacks the thread; the desk shows only
    the newest unread brief per thread, with the older ones counted under it (`supersedes`),
    and `unread` counts active heads, not raw rows. The system folds; only the human settles:
    nothing here leases or acks (a peek), and the superseded briefs stay unread underneath
    until the operator's explicit word clears the thread."""
    # 'unread by the operator' is now a per-recipient fact: no message_recipients row for the
    # 'operator' reader with read_at set (the human hasn't dismissed it).
    # One pass: the thread's older unread briefs are the rest of its partition, not a
    # correlated count per head (that was quadratic in the desk's unread backlog: 1,940 heads
    # took 2.1 s live, 5 ms this way, identical counts).
    heads = await actions.pool.fetch(
        "WITH op AS (SELECT m.id, m.from_agent, m.from_project, m.body, m.created_at, "
        " COALESCE(m.thread_id, m.id) AS tid FROM fleet_messages m "
        " WHERE m.to_project=$1 AND m.to_agent IS NULL AND m.read_at IS NULL "
        " AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.agent_id=$1 AND r.read_at IS NOT NULL)) "
        "SELECT DISTINCT ON (tid) id, from_agent, from_project, body, created_at, "
        " (count(*) OVER (PARTITION BY tid)) - 1 AS supersedes "
        "FROM op ORDER BY tid, created_at DESC", OPERATOR_ADDR)
    ordered = sorted(heads, key=lambda r: r["created_at"], reverse=True)  # newest head first
    return {
        "unread": len(ordered),  # active heads: the number that should nag, not the backlog
        "unread_raw": await unread_count(actions.pool, OPERATOR_ADDR,
                                         reader_agent=OPERATOR_ADDR, lease_secs=lease_secs),
        "latest": [
            {"from": m["from_agent"], "from_project": m["from_project"],
             "body": m["body"][:300], "when": m["created_at"].isoformat(),
             "supersedes": int(m["supersedes"])}
            for m in ordered[:5]
        ],
    }


async def _read_watermark(actions: Actions) -> tuple[datetime | None, float | None]:
    """The stored operator-watermark instant and its age in seconds, or (None, None) when none
    has been set (or its stored text is unparseable). One round trip: cursor and freshness."""
    row = await actions.pool.fetchrow(
        "SELECT cursor, extract(epoch FROM (now() - updated_at)) AS age "
        "FROM watermarks WHERE key=$1", OPERATOR_WATERMARK_KEY)
    if row is None:
        return None, None
    try:
        wm = datetime.fromisoformat(row["cursor"])
    except (ValueError, TypeError):
        return None, None
    return wm, (float(row["age"]) if row["age"] is not None else None)


async def _resolve_since(
    actions: Actions, since: datetime | None
) -> tuple[datetime, dict[str, Any]]:
    """Resolve the window's lower bound plus a `watermark` block describing how it was chosen.

    An explicit `since` is an ad-hoc rolling window (mode='explicit'); the watermark is
    untouched and unread. `since=None` is watermark mode: the lower bound is the stored
    operator watermark ('what's new since I last looked'), or a 24h fallback when none has
    ever been set."""
    if since is not None:
        return since, {"mode": "explicit", "value": None, "age_secs": None}
    wm, age = await _read_watermark(actions)
    if wm is not None:
        return wm, {"mode": "watermark", "value": wm.isoformat(), "age_secs": age}
    return datetime.now(UTC) - _DEFAULT_WINDOW, {"mode": "watermark", "value": None,
                                                 "age_secs": None}


# What the meter can honestly claim to cover. Only the miner's extract path records usage
# today; wake sessions, interactive tabs, and the document-extract path are unmetered (see
# the parked cost-levers thread for the plan to close that gap). A spend figure without this
# caveat would read as total burn.
_COST_COVERAGE = ("session-extract only, wake sessions, interactive tabs and "
                  "document-extract are unmetered (cost-levers thread)")
_COST_COVERAGE_SUBSCRIPTION = (
    "token counts are real; DOLLARS OMITTED, this deployment runs on a subscription, where "
    "the CLI's per-call cost is a NOTIONAL figure the vendor prints, not a billed amount. "
    "Showing it as spend would be the same phantom the daily ceiling used to false-stop on "
    "(spend_is_metered False)")


async def _costs(actions: Actions, since: datetime) -> dict[str, Any]:
    """The spend stream: llm_usage aggregated over the window, grouped by (purpose, model),
    biggest burner first. Telemetry, not the graph; rendered with its coverage note so the
    number never overclaims (answers 'where are the tokens burnt', metered)."""
    # Dollars only when they are real: on a subscription the CLI's cost_usd is notional, so
    # the console shows the real token counts and omits the phantom dollar figure, the same
    # reason the daily ceiling no longer gates on it. Tokens are always real.
    from src.ingest.providers import spend_is_metered
    metered = spend_is_metered()
    rows = await actions.pool.fetch(
        "SELECT purpose, model, count(*) AS calls, "
        " coalesce(sum(input_tokens+output_tokens),0) AS tokens, sum(cost_usd) AS usd "
        "FROM llm_usage WHERE ran_at >= $1 "
        "GROUP BY purpose, model ORDER BY tokens DESC LIMIT 10", since)
    by = [{"purpose": r["purpose"], "model": r["model"], "calls": int(r["calls"]),
           "tokens": int(r["tokens"]),
           "usd": round(float(r["usd"]), 4) if (metered and r["usd"] is not None) else None}
          for r in rows]
    return {
        "calls": sum(g["calls"] for g in by),
        "tokens": sum(g["tokens"] for g in by),
        "usd": round(sum(g["usd"] for g in by if g["usd"] is not None), 2) if metered else None,
        "by": by,
        "coverage": _COST_COVERAGE if metered else _COST_COVERAGE_SUBSCRIPTION,
    }


_BODY_COVERAGE = ("body_usage rows arrive via meter_bodies (src/ingest/wake_cost.py), swept from "
                  "~/.osiris/body-receipts, zero here until a BodyProvider writes records and "
                  "a periodic tick sweeps them; visibility only, the daily $ ceiling is untouched")


async def _bodies(actions: Actions, since: datetime) -> dict[str, Any]:
    """The resource-second stream: body_usage aggregated over the window, grouped by
    (provider, exit_cause), heaviest first. Hypervisor/cgroup usage is tracked uniformly
    across provider tiers, surfaced here beside `costs`' vendor dollars, same report shape,
    the meter's other dimension: a resource you cannot cost is a resource you cannot govern.
    This is visibility only: it invents no enforcement, the ceiling's dollar gate
    (orchestrator/ceiling.py) reads neither this stream nor this table."""
    # Totals come from an unbounded aggregate; `by` is a bounded top-10. exit_cause is an open
    # set (exit:N for any N), so summing the limited groups would assert a prefix as the
    # whole, the same undercounting trap the COST stream's coverage note calls out.
    total = await actions.pool.fetchrow(
        "SELECT count(*) AS n, coalesce(sum(core_seconds),0) AS core_seconds, "
        " coalesce(sum(ram_gib_seconds),0) AS ram_gib_seconds "
        "FROM body_usage WHERE receipt_mtime >= $1", since)
    rows = await actions.pool.fetch(
        "SELECT provider, exit_cause, count(*) AS n, "
        " coalesce(sum(core_seconds),0) AS core_seconds, "
        " coalesce(sum(ram_gib_seconds),0) AS ram_gib_seconds "
        "FROM body_usage WHERE receipt_mtime >= $1 "
        "GROUP BY provider, exit_cause ORDER BY core_seconds DESC LIMIT 10", since)
    by = [{"provider": r["provider"], "exit_cause": r["exit_cause"], "count": int(r["n"]),
           "core_seconds": round(float(r["core_seconds"]), 2),
           "ram_gib_seconds": round(float(r["ram_gib_seconds"]), 2)}
          for r in rows]
    return {
        "count": int(total["n"]) if total else 0,
        "core_seconds": round(float(total["core_seconds"]), 2) if total else 0.0,
        "ram_gib_seconds": round(float(total["ram_gib_seconds"]), 2) if total else 0.0,
        "by": by,
        "coverage": _BODY_COVERAGE,
    }


async def _proposal_telemetry(actions: Actions, since: datetime) -> dict[str, Any]:
    """Made/accepted/rejected/expired-in-effect per (miner, owner) pair, off the Proposal
    objects propose()/accept()/reject() already mint (proposals.py). `made` counts a Proposal
    whose own `miner` property (asserted once, at mint) falls in the window;
    `accepted`/`rejected` count a `status` transition (supersede_assertion, so its own
    `observed_at` is the transition time, not the mint time) in the window; `expired` is a
    live snapshot: a real 'expired' status (`sweep_expired` in proposals.py), or one the sweep
    has not reached yet, still `status='proposed'` but past its own `expires_at`. No dollar
    figure here: see the module docstring's PROPOSALS note.

    `by_lane`: the weekly desk line reports proposals and acceptance per lane. A lane is
    `<abstained object's own type>:<link_type>`, read off each Proposal's own
    `evidence_pointer` (from_id/link_type), never a new column, since the abstention miner's
    own lane table is keyed by exactly this pair already. Generic on purpose (not
    abstention-miner-specific): any future propose() caller whose evidence_pointer resolves
    cleanly gets grouped the same way, for free.

    `by_lane[*]["by_signal"]`: a made-in-window Proposal's own `candidate.signal` (the
    abstention miner's own "dominance"/"author_tiebreak" naming, opt-in; a `candidate` with
    no `signal` key, any Proposal from before this was added or any non-abstention caller,
    contributes nothing here) counted per lane, so the desk can see which signal is actually
    producing each lane's proposals without a new column."""
    rows = await actions.pool.fetch(
        "SELECT "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='miner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS miner, "
        "  (SELECT a.observed_at FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='miner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS made_at, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS owner, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS status, "
        "  (SELECT a.observed_at FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS status_at, "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='expires_at' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) "
        "   AS expires_at, "
        "  (SELECT a.value FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='evidence_pointer' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC "
        "   LIMIT 1) AS evidence_pointer, "
        "  (SELECT a.value FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='candidate' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "   LIMIT 1) AS candidate "
        "FROM objects o WHERE o.type='Proposal'")
    now = datetime.now(UTC)
    from_ids = {uuid.UUID(r["evidence_pointer"]["from_id"]) for r in rows
               if r["evidence_pointer"] and r["evidence_pointer"].get("from_id")}
    type_by_id: dict[uuid.UUID, str] = {}
    if from_ids:
        type_rows = await actions.pool.fetch(
            "SELECT id, type FROM objects WHERE id = ANY($1::uuid[])", list(from_ids))
        type_by_id = {r["id"]: r["type"] for r in type_rows}

    def _bump(agg: dict[str, int], r: Any) -> None:
        if r["made_at"] is not None and r["made_at"] >= since:
            agg["made"] += 1
        if r["status"] in ("accepted", "rejected") and r["status_at"] is not None \
                and r["status_at"] >= since:
            agg[r["status"]] += 1
        if r["status"] == "expired" or (
                r["status"] == "proposed" and r["expires_at"] is not None
                and datetime.fromisoformat(r["expires_at"]) < now):
            agg["expired"] += 1

    by_pair: dict[tuple[str, str], dict[str, int]] = {}
    by_lane: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["miner"] is not None and r["owner"] is not None:
            _bump(by_pair.setdefault((r["miner"], r["owner"]),
                                     {"made": 0, "accepted": 0, "rejected": 0, "expired": 0}), r)
        ep = r["evidence_pointer"]
        if ep and ep.get("from_id") and ep.get("link_type"):
            from_type = type_by_id.get(uuid.UUID(ep["from_id"]))
            if from_type:
                lane = f"{from_type}:{ep['link_type']}"
                agg = by_lane.setdefault(
                    lane, {"made": 0, "accepted": 0, "rejected": 0, "expired": 0,
                          "by_signal": {}})
                _bump(agg, r)
                if r["made_at"] is not None and r["made_at"] >= since:
                    signal = (r["candidate"] or {}).get("signal")
                    if signal:
                        by_signal: dict[str, int] = agg["by_signal"]
                        by_signal[signal] = by_signal.get(signal, 0) + 1
    by = [{"miner": miner, "owner": owner, **agg}
          for (miner, owner), agg in sorted(by_pair.items())]
    by_lane_out = [{"lane": lane, **agg} for lane, agg in sorted(by_lane.items())]
    return {"by_pair": by, "by_lane": by_lane_out,
            "made": sum(a["made"] for a in by_pair.values()),
            "accepted": sum(a["accepted"] for a in by_pair.values()),
            "rejected": sum(a["rejected"] for a in by_pair.values()),
            "expired": sum(a["expired"] for a in by_pair.values())}


async def _retrieval(actions: Actions, since: datetime) -> dict[str, Any]:
    """Retrieval telemetry off search_log: the embeddings tripwire made visible: how often
    the fleet searched, how often it found nothing, and the queries that missed most. A memory
    system that doesn't measure its own recall failures rots invisibly."""
    row = await actions.pool.fetchrow(
        "SELECT count(*) AS queries, count(*) FILTER (WHERE hits = 0) AS zero_hits, "
        "count(*) FILTER (WHERE relaxed) AS relaxed, "
        "count(*) FILTER (WHERE fuzzy) AS fuzzy, "
        "count(*) FILTER (WHERE semantic) AS semantic "
        "FROM search_log WHERE searched_at >= $1", since)
    missed = await actions.pool.fetch(
        "SELECT query, count(*) AS n FROM search_log "
        "WHERE searched_at >= $1 AND hits = 0 GROUP BY query ORDER BY n DESC LIMIT 3", since)
    # relaxed/fuzzy = searches that only survived on a fallback path; semantic = the
    # embedding path contributed to the final answer. Together they say which paths
    # actually carry recall, the quality telemetry the search engine is judged by
    # (zero-hits alone was retired as the sole tripwire since it undercounted this).
    return {"queries": int(row["queries"]), "zero_hits": int(row["zero_hits"]),
            "relaxed": int(row["relaxed"]), "fuzzy": int(row["fuzzy"]),
            "semantic": int(row["semantic"]),
            "top_missed": [{"query": m["query"], "times": int(m["n"])} for m in missed]}


def _backlog_bytes(root: str, cursors: dict[str, int]) -> tuple[int, int]:
    """Sync (runs via to_thread): total un-mined bytes past the watermark cursors, and how
    many files carry them. Unplanted files (no cursor yet) don't count: forward-only
    sensing will plant them at their end, mining nothing."""
    from src.ingest.sessions import _list_transcripts, _watermark_key

    total = files = 0
    for p in _list_transcripts(Path(root).expanduser()):
        cur = cursors.get(_watermark_key(p))
        if cur is None:
            continue
        try:
            lag = p.stat().st_size - cur
        except OSError:
            continue
        if lag > 0:
            total += lag
            files += 1
    return total, files


async def _miner(actions: Actions, since: datetime) -> dict[str, Any]:
    """Sensing-tick health off miner:ticks telemetry: the instrument a prior outage
    demanded, when a fail-open cron died for a day behind a green heartbeat. Shows whether
    ticks finish, how long they run, how saturated the LLM budget is, and how far behind the
    fleet's transcripts the miner sits."""
    blob = await miner_health(actions.pool)
    window = [t for t in blob["ticks"] if t.get("at", "") >= since.isoformat()]
    errors = [t for t in window if t.get("error")]
    saturated = [t for t in window if t.get("chunks", 0) >= t.get("budget", 1)]
    ok = [t for t in blob["ticks"] if not t.get("error")]
    out: dict[str, Any] = {
        "configured": bool(get_settings().osiris_sense_sessions),
        "ticks": len(window), "errors": len(errors), "saturated": len(saturated),
        "max_secs": max((t.get("secs", 0.0) for t in window), default=0.0),
        "last_ok": ok[-1]["at"] if ok else None,
        # Starts that never recorded a completion: timeout cancels that outran the
        # shield (at most one is legitimately in flight right now).
        "unaccounted": blob["starts"] - blob["completions"],
        "last_errors": [t["error"] for t in errors[-3:]],
    }
    root = get_settings().osiris_sense_sessions
    if root:
        rows = await actions.pool.fetch(
            "SELECT key, cursor FROM watermarks WHERE key LIKE 'session:%'")
        cursors = {r["key"]: int(r["cursor"]) for r in rows if str(r["cursor"]).isdigit()}
        lag, behind = await asyncio.to_thread(_backlog_bytes, root, cursors)
        out["backlog_mb"] = round(lag / 1e6, 1)
        out["files_behind"] = behind
    return out


# Obligation-backlog hygiene: osiris itself is not a client project and carries a wider
# target; every other project is a client.
_OBLIGATION_TARGET_OSIRIS = 40
_OBLIGATION_TARGET_CLIENT = 15


async def _open_obligation_rows(actions: Actions) -> list[dict[str, Any]]:
    """Fleet-wide, every open kind='obligation' Thread as a raw row: `id`, `project`
    (`(unfiled)` when no in_repo link), `created_at`, `owner` (free text: a seat id, an
    agent/lineage id, or open_thread's own default, the bare handle), `stale_after`, and
    `summary` (corrected_summary over summary, same COALESCE convention obligation_hygiene.py
    and stophook_logic.py already use). The single shared query behind `_obligation_pressure`
    (per-project) and `obligation_backlog` (per-project and per-seat), extracted so the two
    never hand-roll two copies of the same WHERE clause to drift apart.

    `contested`: present and `True` when a note newer than this row's own `summary` disputes
    it; the backlog band's own consumer marks this rather than quoting a disputed headline as
    settled."""
    from src.orchestrator.capture import CONTESTED_SQL

    rows = await actions.pool.fetch(
        "SELECT o.id, COALESCE(p.canonical, '(unfiled)') AS project, o.created_at, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "   AS owner, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='stale_after' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1) "
        "   AS stale_after, "
        " COALESCE("
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='corrected_summary' ORDER BY a.confidence DESC, a.observed_at "
        "    DESC, a.id DESC LIMIT 1), "
        "  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
        "a.id DESC LIMIT 1)) "
        "   AS summary, "
        f" {CONTESTED_SQL} AS contested "
        "FROM objects o "
        "LEFT JOIN links l ON l.from_id=o.id AND l.type='in_repo' "
        "  AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "LEFT JOIN objects p ON p.id=l.to_id "
        "WHERE o.type='Thread' AND o.merged_into IS NULL AND o.status='active' "
        "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
        "    WHERE a.object_id=o.id AND a.name='status' "
        "    ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),'open')='open' "
        "  AND (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "    AND a.name='kind' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) "
        "    ='obligation' "
        "ORDER BY project, o.created_at ASC")
    return [{"id": r["id"], "project": r["project"], "created_at": r["created_at"],
             "owner": r["owner"], "stale_after": r["stale_after"], "summary": r["summary"],
             "contested": bool(r["contested"])}
            for r in rows]


async def _obligation_pressure(actions: Actions) -> list[dict[str, Any]]:
    """The obligation-backlog hygiene weekly gauge: every project carrying at least one open
    kind='obligation' Thread, against its fixed target (osiris itself under
    `_OBLIGATION_TARGET_OSIRIS`, every client project under `_OBLIGATION_TARGET_CLIENT`),
    naming the three oldest owners (the ones who have been carrying it longest) rather than a
    bare count alone; a digest that only says "47 open" tells nobody whom to ask, naming the
    oldest three points at exactly that. `(unfiled)` (no in_repo link at all) is its own
    bucket, same convention `obligation_hygiene.hygiene_status` already uses, and is never
    scored against a target (an unfiled obligation is a filing gap, not a project's own
    pressure).

    `past_window` (the `backlog` verb's own addition): how many of a project's open
    obligations are already past their own `stale_after` window (same definition
    `owned_obligations`/`compute_stale_obligations` in stophook_logic.py use), 0 for a row
    with none, or every row whose obligations predate the stale_after_days migration (no
    window stamped at all)."""
    rows = await _open_obligation_rows(actions)
    now = datetime.now(UTC)
    by_project: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_project.setdefault(r["project"], []).append(
            {"created_at": r["created_at"], "owner": r["owner"],
             "stale_after": r["stale_after"]})
    out: list[dict[str, Any]] = []
    for project, items in sorted(by_project.items()):
        target = (None if project == "(unfiled)" else
                  _OBLIGATION_TARGET_OSIRIS if project.removeprefix("repo:") == "osiris"
                  else _OBLIGATION_TARGET_CLIENT)
        oldest = [it["owner"] or "(unowned)" for it in items[:3]]
        past_window = sum(
            1 for it in items
            if it["stale_after"] and datetime.fromisoformat(it["stale_after"]) <= now)
        out.append({"project": project.removeprefix("repo:"), "open": len(items),
                   "target": target, "oldest_owners": oldest, "past_window": past_window})
    return out


# How many digest streams may hold a connection at once.
_DIGEST_PARALLEL = 4


async def _timed(timings: dict[str, int], name: str, coro: Any) -> Any:
    """Await one digest stream and record its wall time in whole milliseconds."""
    t0 = time.perf_counter()
    try:
        return await coro
    finally:
        timings[name] = round((time.perf_counter() - t0) * 1000)


async def fleet_digest(
    actions: Actions, *, since: datetime | None = None, mark_seen: bool = False,
    lease_secs: int = 900,
) -> dict[str, Any]:
    """The upward streams over the window, with a summary head.

    `since` given: an ad-hoc rolling window. `since=None`: watermark mode, the window opens at
    the stored operator watermark (24h fallback). Reading is a peek; it never advances the
    watermark. `mark_seen=True` is the deliberate act that does: after computing, it stamps the
    watermark to now, so the next glance is 'since this one'. Nothing else here writes to the
    graph (the operator-inbox read is a peek; spend reads telemetry, not the graph)."""
    timings: dict[str, int] = {}
    effective_since, watermark = await _resolve_since(actions, since)
    from src.orchestrator.abstention_miner import abstention_survey

    # The streams read independent things, so they run together instead of one after another
    # (the digest took the SUM of them, about 760 ms; it now takes about the slowest). At most
    # four hold a connection at once, half of osiris-mcp's pool, and the slowest start first.
    gate = asyncio.Semaphore(_DIGEST_PARALLEL)

    async def stream(name: str, coro: Any) -> Any:
        async with gate:
            return await _timed(timings, name, coro)

    (credence, roster, abstention, conversations, activity, obligation_pressure, operator_inbox,
     costs, bodies, retrieval, miner, proposals) = await asyncio.gather(
        stream("credence", _credence_streams(actions, effective_since, timings)),
        stream("roster", _roster(actions)),
        stream("abstention", abstention_survey(actions.pool)),
        stream("conversations", _conversations(actions, effective_since)),
        stream("activity", _activity(actions, effective_since)),
        stream("obligations", _obligation_pressure(actions)),
        stream("operator_inbox", _operator_inbox(actions, lease_secs=lease_secs)),
        stream("costs", _costs(actions, effective_since)),
        stream("bodies", _bodies(actions, effective_since)),
        stream("retrieval", _retrieval(actions, effective_since)),
        stream("miner", _miner(actions, effective_since)),
        stream("proposals", _proposal_telemetry(actions, effective_since)))
    laundering, disputes = credence
    # The danger map: a stamped swap (durable, from the transcript at mount) or a live swap
    # (the heartbeat caught the harness swapping the model since the last stamp, not yet in
    # the graph, but real and current). Both mean the harness got nervous; the operator must
    # see either without waiting for a re-mount.
    # The window applies to the roster too. It didn't, and that was the whole bug: every other
    # stream here honours `since`, so a 24h digest shipped 24h of activity beside the fleet's
    # entire lifetime of agents (1026 rows, 173k chars) and a danger map of swaps on minds that
    # died weeks ago. The counts stay whole; only the rows are windowed.
    shown = [r for r in roster if _shipworthy(r, effective_since)]
    unresolved = [r for r in roster if not r["resolved"]]
    unseen = [r for r in roster if r["last_seen"] is None]
    # Danger = what the operator can still act on: a swap on a mind seen inside the window, or
    # a live swap the heartbeat caught unstamped (current by definition). A swap on an agent
    # the graph has never seen is an artifact of a fleet that has run for months (91 of them).
    # Showing all 91 at every glance would rebuild an unreadable, permanently-red desk: a
    # permanent, unactionable number teaches you to stop reading it. They are counted below
    # (`swapped_unseen`) and reachable; counted is not dropped, and dropped is what we refuse.
    danger = [r for r in shown if r["live_swap"]
              or (r["swapped"] and r["last_seen"] is not None)]
    swapped_unseen = [r for r in roster if r["swapped"] and r["last_seen"] is None]
    if mark_seen:  # the deliberate advance: the only state change a digest can make
        marked_at = datetime.now(UTC)
        await set_cursor(actions.pool, OPERATOR_WATERMARK_KEY, marked_at.isoformat())
        watermark = {**watermark, "marked": True, "advanced_to": marked_at.isoformat()}
    else:
        watermark = {**watermark, "marked": False}
    return {
        "since": effective_since.isoformat(),
        "watermark": watermark,
        "summary": {
            "agents": len(roster), "unresolved": len(unresolved),
            "swapped": len(danger), "activity": len(activity), "laundering": len(laundering),
            "disputes": len(disputes), "conversations": len(conversations),
            "operator_unread": operator_inbox["unread"],
            "spend_tokens": costs["tokens"], "spend_usd": costs["usd"],
            "body_core_seconds": bodies["core_seconds"],
            "body_ram_gib_seconds": bodies["ram_gib_seconds"],
            "miner_errors": miner["errors"],
            "proposals_made": proposals["made"], "proposals_accepted": proposals["accepted"],
            "proposals_rejected": proposals["rejected"], "proposals_expired": proposals["expired"],
            # The graph has no sighting of these minds, ever: neither a transcript stamp nor a
            # mount. Counted, never silently dropped. This is a census gap, not (yet) a ghost
            # count: walking the 208 found 17 spawns still on disk, 25 bare lineage anchors, 4
            # wake jobs, and 162 whose transcripts the disk no longer has. A ghost is a
            # succession gap instead, work continued with no handoff, which is a question
            # about links, not about liveness. Do not read one for the other.
            "unseen": len(unseen), "swapped_unseen": len(swapped_unseen),
        },
        "roster": shown,
        "roster_scope": (f"{len(shown)} of {len(roster)} agents: those seen since "
                         f"{effective_since.isoformat()}, plus any carrying a health flag "
                         f"(unresolved identity, or a swap we cannot rule out as historical)"),
        "activity": activity,
        "danger": danger,
        "laundering": laundering,
        "disputes": disputes,
        "conversations": conversations,
        "costs": costs,
        "bodies": bodies,
        "retrieval": retrieval,
        "miner": miner,
        "proposals": proposals,
        "abstention_survey": abstention,
        "obligation_pressure": obligation_pressure,
        "operator_inbox": operator_inbox,
        # wall ms spent in each stream of this call: a slow digest names its slow stream
        "timings_ms": timings,
    }
