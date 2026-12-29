"""Wake periods: an agent woken again and again, set in the console or by the agent itself.

One store, in Postgres: who (a seat), how often, what to do at the wake, when next, paused or not,
and who set it. It lives over restarts and compactions and is nowhere in the program's own session
schedule, which ends with the session. The pulse wakes through the door mail wakes by today: an
ordinary message from the system, graded ask.

A time is used once: `next_at` moves in the same statement that claims it. After a gap (the
computer was off) the wake comes ONCE and the next time is the next one in the future; missed
wakes are not made up. A wake is held, not dropped, while the agent is in a turn, while it is
condensing, while it is paused or retired or worked with at its window; the row stays due and the
next pass looks again. An agent that is not running is not started, unless the row says so."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

_log = logging.getLogger(__name__)

MIN_SECS = 900
MAX_SECS = 7 * 86400
HOLD_SECS = 600                      # how long the Condense click holds the wakes of its agent
SENDER = "cron:wake-period"
DEFAULT_BRIEF = "Look at your mail and your open threads and go on with what is yours."
BRIEF_LIMIT = 2000
OPERATOR = "operator"
_COLUMNS = ("id, seat_id, period_secs, brief, next_at, paused_at, paused_by, hold_until, "
            "start_if_stopped, last_fired_at, set_by, set_at")


def _plain(row: asyncpg.Record) -> dict[str, Any]:
    out = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in dict(row).items()}
    return out


async def _seat(pool: asyncpg.Pool, seat: str) -> dict[str, str] | None:
    """The seat by its id or its name: {id, name}, or None where there is no such seat."""
    row = await pool.fetchrow(
        "SELECT s.canonical AS id, (SELECT a.value #>> '{}' FROM current_assertions a "
        " WHERE a.object_id = s.id AND a.name = 'handle' ORDER BY a.confidence DESC, "
        " a.observed_at DESC, a.id DESC LIMIT 1) AS name "
        "FROM objects s WHERE s.type = 'Seat' AND s.status = 'active' AND (s.canonical = $1 OR "
        " lower((SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = s.id "
        " AND a.name = 'handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        " LIMIT 1)) = lower($1)) LIMIT 1", seat.strip())
    return {"id": str(row["id"]), "name": str(row["name"] or row["id"])} if row else None


def _refuse(why: str) -> dict[str, Any]:
    return {"ok": False, "detail": why}


async def live(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Every wake period that has not been stopped, with the seat's name, for the page."""
    rows = await pool.fetch(f"SELECT {_COLUMNS} FROM wake_periods WHERE ended_at IS NULL "
                            "ORDER BY next_at")
    out = []
    for r in rows:
        seat = await _seat(pool, str(r["seat_id"]))
        out.append({**_plain(r), "name": seat["name"] if seat else str(r["seat_id"])})
    return out


async def set_period(
    pool: asyncpg.Pool, *, seat: str, every_secs: int, brief: str | None, by: str,
    start_if_stopped: bool | None = None, now: datetime | None = None,
) -> dict[str, Any]:
    """Make or change the period of one seat. The first wake is one period from now. An agent
    sets only its own (the caller checks that); a pause by the operator is not undone here."""
    now = now or datetime.now(UTC)
    found = await _seat(pool, seat)
    if found is None:
        return _refuse("There is no such agent.")
    if not MIN_SECS <= int(every_secs) <= MAX_SECS:
        return _refuse("A period is between 15 minutes and 7 days.")
    words = " ".join((brief or "").split()) or DEFAULT_BRIEF
    if len(words) > BRIEF_LIMIT:
        return _refuse(f"What to do is over {BRIEF_LIMIT} characters.")
    when = now + timedelta(seconds=int(every_secs))
    row = await pool.fetchrow(
        f"UPDATE wake_periods SET period_secs = $2, brief = $3, next_at = $4, set_by = $5, "
        f"set_at = $6, start_if_stopped = COALESCE($7, start_if_stopped) "
        f"WHERE seat_id = $1 AND ended_at IS NULL RETURNING {_COLUMNS}",
        found["id"], int(every_secs), words, when, by, now, start_if_stopped)
    if row is None:
        row = await pool.fetchrow(
            f"INSERT INTO wake_periods (seat_id, period_secs, brief, next_at, set_by, set_at, "
            f"start_if_stopped) VALUES ($1, $2, $3, $4, $5, $6, COALESCE($7, false)) "
            f"RETURNING {_COLUMNS}", found["id"], int(every_secs), words, when, by, now,
            start_if_stopped)
    assert row is not None
    return {"ok": True, "period": {**_plain(row), "name": found["name"]}}


async def _one(pool: asyncpg.Pool, period: int) -> asyncpg.Record | None:
    return await pool.fetchrow(f"SELECT {_COLUMNS} FROM wake_periods "
                               "WHERE id = $1 AND ended_at IS NULL", period)


def _agent_cannot_undo(row: asyncpg.Record, by: str) -> bool:
    """The operator's pause is the operator's to lift."""
    return by != OPERATOR and row["paused_at"] is not None and row["paused_by"] == OPERATOR


async def pause(pool: asyncpg.Pool, period: int, by: str,
                now: datetime | None = None) -> dict[str, Any]:
    row = await _one(pool, period)
    if row is None:
        return _refuse("That wake period is not there any more.")
    await pool.execute("UPDATE wake_periods SET paused_at = COALESCE(paused_at, $2), "
                       "paused_by = COALESCE(paused_by, $3) WHERE id = $1",
                       period, now or datetime.now(UTC), by)
    return {"ok": True}


async def resume(pool: asyncpg.Pool, period: int, by: str,
                 now: datetime | None = None) -> dict[str, Any]:
    """Go on: the next wake is one period from now (the time that passed while paused is not
    made up)."""
    row = await _one(pool, period)
    if row is None:
        return _refuse("That wake period is not there any more.")
    if _agent_cannot_undo(row, by):
        return _refuse("The operator paused these wakes, so only the operator can lift it.")
    now = now or datetime.now(UTC)
    await pool.execute(
        "UPDATE wake_periods SET paused_at = NULL, paused_by = NULL, "
        "next_at = $2::timestamptz + make_interval(secs => period_secs) WHERE id = $1", period, now)
    return {"ok": True}


async def stop(pool: asyncpg.Pool, period: int, by: str,
               now: datetime | None = None) -> dict[str, Any]:
    row = await _one(pool, period)
    if row is None:
        return _refuse("That wake period is not there any more.")
    if _agent_cannot_undo(row, by):
        return _refuse("The operator paused these wakes, so only the operator can end them.")
    await pool.execute("UPDATE wake_periods SET ended_at = $2, ended_by = $3 WHERE id = $1",
                       period, now or datetime.now(UTC), by)
    return {"ok": True}


async def hold(pool: asyncpg.Pool, seat_id: str, secs: int = HOLD_SECS,
               now: datetime | None = None) -> None:
    """No wake of this seat for a while (it is condensing)."""
    until = (now or datetime.now(UTC)) + timedelta(seconds=secs)
    await pool.execute("UPDATE wake_periods SET hold_until = $2 "
                       "WHERE seat_id = $1 AND ended_at IS NULL", seat_id, until)


def _words(row: asyncpg.Record, name: str) -> str:
    every = _every(int(row["period_secs"]))
    who = "the operator" if row["set_by"] == OPERATOR else "the agent itself"
    return f"{row['brief']}\n\nScheduled wake, {every}, set by {who}."


def _every(secs: int) -> str:
    if secs % 3600 == 0:
        h = secs // 3600
        return "every hour" if h == 1 else f"every {h} hours"
    if secs % 60 == 0:
        return f"every {secs // 60} minutes"
    return f"every {secs} seconds"


def _next_after(due: datetime, period: int, now: datetime) -> datetime:
    """The first time of this period after `now`: a gap is not made up."""
    if due > now:
        return due
    steps = int((now - due).total_seconds() // period) + 1
    return due + timedelta(seconds=steps * period)


async def _running_state(pool: asyncpg.Pool, base: str,
                         roster: list[dict[str, Any]]) -> tuple[bool, bool]:
    """(running, in a turn) for the newest session of this agent's lineage, by the program's own
    list."""
    from pathlib import Path

    from src.orchestrator import agent_acts

    job = await pool.fetchval(
        "SELECT job_dir FROM agent_mounts WHERE (agent_id = $1 OR agent_id LIKE $1 || '-%') "
        "AND job_dir IS NOT NULL ORDER BY last_seen DESC NULLS LAST LIMIT 1", base)
    short = Path(str(job)).name if job else ""
    row = next((r for r in roster if short and r.get("id") == short), None)
    if row is None or not agent_acts._alive(row):
        return False, False
    return True, agent_acts._busy(row)


async def tick(pool: asyncpg.Pool, now: datetime | None = None,
               roster: list[dict[str, Any]] | None = None) -> dict[str, int]:
    """One pass: wake every seat whose time has come and nothing holds back. {fired, held,
    skipped}."""
    from src.orchestrator.ask_reminder import _held_back, _lineage_base
    from src.orchestrator.mailbox import send_message

    now = now or datetime.now(UTC)
    due = await pool.fetch(
        f"SELECT {_COLUMNS} FROM wake_periods WHERE ended_at IS NULL AND paused_at IS NULL "
        "AND next_at <= $1 ORDER BY next_at", now)
    report = {"fired": 0, "held": 0, "skipped": 0}
    if not due:
        return report
    if roster is None:
        from src.orchestrator.harness_process import roster_open
        roster = await roster_open()
    for row in due:
        seat = str(row["seat_id"])
        base = await _lineage_base(pool, seat)
        if (row["hold_until"] and row["hold_until"] > now) or await _held_back(pool, seat, base):
            report["held"] += 1
            continue
        running, busy = await _running_state(pool, base, roster)
        if busy:
            report["held"] += 1
            continue
        old = row["next_at"]
        new = _next_after(old, int(row["period_secs"]), now)
        claimed = await pool.fetchval(
            "UPDATE wake_periods SET next_at = $3, last_fired_at = $4 WHERE id = $1 "
            "AND next_at = $2 AND ended_at IS NULL AND paused_at IS NULL RETURNING id",
            row["id"], old, new, now)
        if claimed is None:
            continue                         # another pass took this time
        if not running and not row["start_if_stopped"]:
            report["skipped"] += 1           # this time passes: a stopped agent is not started
            continue
        try:
            out = await send_message(pool, from_agent=SENDER, from_project=None, to_agent=seat,
                                     body=_words(row, seat), grade="ask")
        except Exception:  # noqa: BLE001 - the time is given back and tried on the next pass
            _log.warning("the wake of %s could not be sent", seat, exc_info=True)
            await pool.execute("UPDATE wake_periods SET next_at = $3 WHERE id = $1 "
                               "AND next_at = $2", row["id"], new, old)
            continue
        await pool.execute("UPDATE wake_periods SET last_message_id = $2 WHERE id = $1",
                           row["id"], out.get("id"))
        report["fired"] += 1
    return report


async def wake_now(pool: asyncpg.Pool, period: int, by: str,
                   now: datetime | None = None) -> dict[str, Any]:
    """Wake now, from the box: the same claim and mail as a time that came, then the next one is
    a period from now. Not held by a turn: the person asked."""
    from src.orchestrator.mailbox import send_message

    now = now or datetime.now(UTC)
    row = await _one(pool, period)
    if row is None:
        return _refuse("That wake period is not there any more.")
    claimed = await pool.fetchval(
        "UPDATE wake_periods SET next_at = $3::timestamptz + make_interval(secs => period_secs), "
        "last_fired_at = $3 WHERE id = $1 AND next_at = $2 AND ended_at IS NULL RETURNING id",
        period, row["next_at"], now)
    if claimed is None:
        return _refuse("It changed while you looked. Look again.")
    out = await send_message(pool, from_agent=SENDER, from_project=None,
                             to_agent=str(row["seat_id"]), body=_words(row, ""), grade="ask")
    await pool.execute("UPDATE wake_periods SET last_message_id = $2 WHERE id = $1",
                       period, out.get("id"))
    return {"ok": True, "message": out.get("id")}


def parse_every(text: str) -> int | None:
    """'1h', '30m', '2 hours', '90 minutes', '45' (minutes) as seconds, or None."""
    import re

    units = "h|hr|hrs|hour|hours|m|min|mins|minute|minutes"
    found = re.fullmatch(rf"\s*(\d+(?:\.\d+)?)\s*({units})?\s*", (text or "").lower())
    if found is None:
        return None
    n, unit = float(found.group(1)), found.group(2) or "m"
    return int(n * (3600 if unit.startswith("h") else 60))


async def seat_of_agent(pool: asyncpg.Pool, agent_id: str) -> str | None:
    """The seat this agent's lineage holds, or None."""
    from src.orchestrator.agents import _generation

    line = _generation(agent_id)[0]
    held = await pool.fetch(
        "SELECT t.canonical AS seat, f.canonical AS holder FROM links l "
        "JOIN objects f ON f.id = l.from_id JOIN objects t ON t.id = l.to_id "
        "WHERE l.type = 'holds' AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND t.type = 'Seat' AND t.status = 'active'")
    for r in held:
        if _generation(str(r["holder"]))[0] == line:
            return str(r["seat"])
    return None


async def for_agent(pool: asyncpg.Pool, agent_id: str, action: str, every: str | None = None,
                    brief: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """What an agent may do about its OWN wake period (the tool and the CLI both come here):
    show, set, pause, resume, stop. Never another agent's."""
    seat = await seat_of_agent(pool, agent_id)
    if seat is None:
        return _refuse("You hold no seat, so there is nothing to wake.")
    mine = await pool.fetchrow(f"SELECT {_COLUMNS} FROM wake_periods WHERE seat_id = $1 "
                               "AND ended_at IS NULL", seat)
    if action == "show":
        return {"ok": True, "period": _plain(mine) if mine else None}
    if action == "set":
        secs = parse_every(every or "")
        if secs is None:
            return _refuse("Say how often, for example every='1h' or every='30m'.")
        return await set_period(pool, seat=seat, every_secs=secs, brief=brief, by=agent_id,
                                now=now)
    if mine is None:
        return _refuse("You have no wake period.")
    acts = {"pause": pause, "resume": resume, "stop": stop}
    if action not in acts:
        return _refuse("Use show, set, pause, resume or stop.")
    return await acts[action](pool, int(mine["id"]), agent_id, now)
