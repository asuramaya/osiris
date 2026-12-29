"""One reminder for a question that has waited two hours.

When an agent has had a question (an ask) for two hours without answering, it gets exactly ONE
reminder, and never another for that message. The reminder is an ordinary message (from the
system, graded ask), so it reaches the agent the way every message does.

The two hours are hours the services were running: each pass adds the time since the last pass
(at most two minutes) to every open question, so the hours a computer was off do not count.
`reminded_at` is on the message itself, so a restart of the services forgets nothing. Several
questions that wait for the same agent make one reminder. None goes when the agent has answered,
has written to the asker since (said it is on it), when the question was withdrawn or replaced
(its `moot_at`), when the agent is paused, retired, worked with at its window, or at work at this
moment: that pass is skipped and the next one looks again, nothing is marked."""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import asyncpg

_log = logging.getLogger(__name__)

WAIT_SECS = 2 * 3600
MAX_STEP_SECS = 120                  # one pass counts at most this much: a gap is the computer off
AT_WORK_SECS = 120                   # a mount seen this recently is at work at this moment
FRESH_DAYS = 7                       # an older question is no longer chased
SENDER = "cron:reminder"
_CLOCK = "ask_reminder_tick"

_OPEN = (
    "WHERE m.grade = 'ask' AND m.to_agent IS NOT NULL "
    "AND m.from_agent NOT LIKE 'cron:%' AND m.from_agent NOT LIKE 'system:%' "
    "AND m.from_agent <> m.to_agent AND m.read_at IS NULL AND m.moot_at IS NULL "
    "AND m.reminded_at IS NULL AND m.dispatch_mode IS DISTINCT FROM 'settled' "
    "AND m.created_at > $1::timestamptz - make_interval(days => $2) "
    "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id = m.id "
    "  AND (r.read_at IS NOT NULL)) ")


async def _advance_clock(pool: asyncpg.Pool, now: datetime) -> int:
    """The seconds the services have run since the last pass (0 at the first)."""
    last = await pool.fetchval("SELECT cursor FROM watermarks WHERE key = $1", _CLOCK)
    await pool.execute(
        "INSERT INTO watermarks (key, cursor, updated_at) VALUES ($1, $2, now()) "
        "ON CONFLICT (key) DO UPDATE SET cursor = EXCLUDED.cursor, updated_at = now()",
        _CLOCK, now.isoformat())
    if not last:
        return 0
    try:
        gap = (now - datetime.fromisoformat(str(last))).total_seconds()
    except ValueError:
        return 0
    return int(max(0.0, min(gap, MAX_STEP_SECS)))


async def _lineage_base(pool: asyncpg.Pool, to_agent: str) -> str:
    """The agent id whose lineage answers for `to_agent` (a seat is answered by its holder)."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.seats import seat_receipt

    who = to_agent
    if to_agent.startswith("seat:"):
        who = str(((await seat_receipt(pool, to_agent)) or {}).get("holder") or to_agent)
    return _generation(who)[0]


async def _has_answered(pool: asyncpg.Pool, row: asyncpg.Record, base: str) -> bool:
    """Did the addressee's lineage write to the asker after the question (an answer, or a word
    that it is on it)?"""
    return bool(await pool.fetchval(
        "SELECT 1 FROM fleet_messages a WHERE a.created_at > $1 AND a.to_agent = $2 "
        "AND (a.from_agent = $3 OR a.from_agent LIKE $3 || '-%') LIMIT 1",
        row["created_at"], row["from_agent"], base))


async def _at_work(pool: asyncpg.Pool, base: str, now: datetime) -> bool:
    return bool(await pool.fetchval(
        "SELECT 1 FROM agent_mounts "
        "WHERE (agent_id = $1 OR agent_id LIKE $1 || '-%') "
        "AND last_seen > $2::timestamptz - make_interval(secs => $3) LIMIT 1",
        base, now, AT_WORK_SECS))


async def _held_back(pool: asyncpg.Pool, to_agent: str, base: str) -> bool:
    """Paused, retired, or worked with at its window: not reminded."""
    from src.orchestrator.trigger import _is_human_attended, _paused, _retired

    faces = [c for c in {to_agent, base} if c]
    if await _paused(pool, faces) or await _retired(pool, base):
        return True
    return to_agent.startswith("seat:") and await _is_human_attended(pool, to_agent)


def _first_line(body: str) -> str:
    line = next((x.strip() for x in str(body).splitlines() if x.strip()), "")
    return line if len(line) <= 140 else line[:137].rstrip() + "..."


def _words(rows: list[asyncpg.Record]) -> str:
    many = len(rows) > 1
    head = (f"{len(rows)} questions have waited for you for more than two hours. This is the one "
            "reminder for them; none is sent again." if many else
            "A question has waited for you for more than two hours. This is the one reminder "
            "for it; none is sent again.")
    lines = [f"- from {r['from_agent']} at {r['created_at'].astimezone(UTC):%H:%M} UTC: "
             f"{_first_line(r['body'])}" for r in rows]
    return (head + "\n" + "\n".join(lines) + "\nAnswer it, or write to the asker that you are on "
            "it; either ends the wait.")


async def tick(pool: asyncpg.Pool, *, now: datetime | None = None) -> dict[str, int]:
    """One pass: count the awake time, then send the reminders that are due."""
    from src.orchestrator.mailbox import send_message

    now = now or datetime.now(UTC)
    dt = await _advance_clock(pool, now)
    if dt:
        await pool.execute(
            "UPDATE fleet_messages m SET awake_waited_secs = m.awake_waited_secs + $3 "
            + _OPEN.rstrip(), now, FRESH_DAYS, dt)
    due = await pool.fetch(
        "SELECT m.id, m.from_agent, m.to_agent, m.body, m.created_at FROM fleet_messages m "
        + _OPEN + "AND m.awake_waited_secs >= $3 ORDER BY m.to_agent, m.created_at",
        now, FRESH_DAYS, WAIT_SECS)
    by_agent: dict[str, list[asyncpg.Record]] = {}
    for r in due:
        by_agent.setdefault(r["to_agent"], []).append(r)
    sent = held = 0
    for to_agent, rows in by_agent.items():
        base = await _lineage_base(pool, to_agent)
        if await _held_back(pool, to_agent, base) or await _at_work(pool, base, now):
            held += 1
            continue
        waiting = [r for r in rows if not await _has_answered(pool, r, base)]
        if not waiting:
            continue
        try:
            out: dict[str, Any] = await send_message(
                pool, from_agent=SENDER, from_project=None, to_agent=to_agent,
                body=_words(waiting), grade="ask")
        except Exception:  # noqa: BLE001 - a failed reminder is tried again on the next pass
            _log.warning("the reminder to %s could not be sent", to_agent, exc_info=True)
            continue
        await pool.execute(
            "UPDATE fleet_messages SET reminded_at = $2 WHERE id = ANY($1::bigint[])",
            [r["id"] for r in waiting], now)
        sent += 1
        _log.info("reminded %s of %d waiting question(s) (message %s)", to_agent, len(waiting),
                  out.get("id"))
    return {"reminded": sent, "held_back": held, "counted_secs": dt}
