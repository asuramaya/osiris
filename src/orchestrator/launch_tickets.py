"""Seating a launched or resumed session.

A launch decides who the session will be before the session exists, and Claude Code picks the
session's id itself. A ticket ties the two together, from whichever side is first:

- `claude --bg` answers with the new session's id, and the launcher seats that id (`seat_ticket`);
- the session checks in with the ticket carried in its opening message (`redeem`).

A ticket seats one session. Until then the cleanup of unused generations leaves the launch alone
(`launch_hold`), and Home shows a launch that never checked in (`never_checked_in`)."""
from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.orchestrator import harness_process

# Past this, a launch that never checked in has failed: a cold start takes seconds.
LAUNCH_WAIT = timedelta(minutes=30)
# How long before Home mentions it, and for how long it stays there.
LATE_AFTER = timedelta(minutes=3)
SHOWN_FOR = timedelta(hours=24)

_TICKET_PATH = re.compile(r"^(?P<anchor>.+)-launch-(?P<ticket>[0-9a-f]{8})/?$")

# The session's own row proves it acted, or it presented its ticket: either is a check-in.
_CHECKED_IN = (
    "(t.checked_in_at IS NOT NULL OR EXISTS (SELECT 1 FROM agent_mounts m "
    " WHERE m.job_dir LIKE '%/jobs/' || t.session AND m.earned_pulse_at IS NOT NULL))")


def job_dir_of(session: str) -> str:
    return str(harness_process.job_folder(session[:8].lower()))


async def open_ticket(
    pool: asyncpg.Pool, *, seat_id: str, agent_id: str, office: str, project: str | None,
) -> str:
    ticket = secrets.token_hex(4)
    await pool.execute(
        "INSERT INTO launch_tickets (ticket, seat_id, agent_id, office, project) "
        "VALUES ($1,$2,$3,$4,$5)", ticket, seat_id, agent_id, office, project)
    return ticket


def ticket_path(anchor: str, ticket: str) -> str:
    """The job_dir a launched session is told to mount with."""
    return f"{anchor}-launch-{ticket}"


def split_path(job_dir: str | None) -> tuple[str, str] | None:
    """(seat anchor, ticket) when `job_dir` carries a ticket."""
    found = _TICKET_PATH.match(job_dir or "")
    return (found["anchor"], found["ticket"]) if found else None


async def fail_ticket(pool: asyncpg.Pool, ticket: str) -> None:
    """The session never started: its unused generation may be cleaned up at once."""
    await pool.execute(
        "UPDATE launch_tickets SET failed_at=now() WHERE ticket=$1 AND checked_in_at IS NULL",
        ticket)


async def seat_session(
    actions: Actions, *, session: str, agent_id: str, seat_id: str | None, office: str,
    project: str | None, actor: str,
) -> bool:
    """Write down that `session` is `agent_id`, under the folder that session really has, in the
    session ledger, and on the seat. False, changing nothing, when the seat has since gone to
    another line. A session already further along the same line keeps its place."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.handshake import record_session_anchor
    from src.orchestrator.mounts import find_mount, save_mount
    from src.orchestrator.seats import bind_holder, seat_occupancy

    base = _generation(agent_id)[0]
    job_dir = job_dir_of(session)
    row = await find_mount(actions.pool, job_dir=job_dir)
    if row is not None and _generation(row.agent_id)[0] == base:
        agent_id = row.agent_id if (
            _generation(row.agent_id)[1] > _generation(agent_id)[1]) else agent_id
    if seat_id:
        holder = (await seat_occupancy(actions.pool, seat_id))["holder"]
        if holder and _generation(str(holder))[0] != base:
            return False
        if holder is None or _generation(str(holder))[1] < _generation(agent_id)[1]:
            await bind_holder(actions, seat_id=seat_id, agent_id=agent_id, source=actor)
    if row is None or row.agent_id != agent_id:
        await save_mount(actions.pool, job_dir=job_dir, agent_id=agent_id, project=project,
                         cwd=office, model=None, session_key=None, alive=False)
    await record_session_anchor(
        actions, agent_id=agent_id, session_id=session[:8], actor=actor)
    return True


async def seat_ticket(actions: Actions, ticket: str, session: str, *, actor: str) -> bool:
    """Seat `session` as the generation this ticket was opened for. False when the ticket has
    failed, was used by another session, or its generation or seat has since gone elsewhere."""
    session = session[:8].lower()
    row = await actions.pool.fetchrow(
        "UPDATE launch_tickets SET session=$2 WHERE ticket=$1 AND failed_at IS NULL "
        "AND (session IS NULL OR session=$2) "
        "AND (checked_in_at IS NOT NULL OR created_at > now() - $3::interval) "
        "RETURNING seat_id, agent_id, office, project, checked_in_at",
        ticket, session, SHOWN_FOR)
    if row is None:
        return False
    if row["checked_in_at"] is not None:
        return True  # seated long ago; whatever it has become since is not the ticket's to undo
    retired = await actions.pool.fetchval(
        "SELECT value #>> '{}' FROM current_assertions ca JOIN objects o ON o.id=ca.object_id "
        "WHERE o.canonical=$1 AND o.type='Agent' AND ca.name='false_mint' "
        "ORDER BY ca.confidence DESC, ca.observed_at DESC, ca.id DESC LIMIT 1", row["agent_id"])
    if retired == "true":
        return False
    return await seat_session(
        actions, session=session, agent_id=row["agent_id"], seat_id=row["seat_id"],
        office=row["office"], project=row["project"], actor=actor)


async def redeem(
    actions: Actions, *, job_dir: str, own_anchor: str | None, actor: str,
) -> tuple[str, bool]:
    """A session mounting with its launch ticket: (the folder to mount on, was it seated).
    Seated or not, a ticket is never an address, so the session's own folder is used whenever
    it is known: from the harness, or from the launcher. Otherwise the seat's anchor stands in,
    as it did before tickets."""
    parts = split_path(job_dir)
    if parts is None:
        return job_dir, False
    anchor, ticket = parts
    if own_anchor is None:
        row = await actions.pool.fetchrow(
            "UPDATE launch_tickets SET checked_in_at=COALESCE(checked_in_at, now()) "
            "WHERE ticket=$1 AND failed_at IS NULL RETURNING session", ticket)
        if row is not None and row["session"]:
            return job_dir_of(row["session"]), True
        return anchor, row is not None
    seated = await seat_ticket(actions, ticket, Path(own_anchor).name, actor=actor)
    if seated:
        await actions.pool.execute(
            "UPDATE launch_tickets SET checked_in_at=COALESCE(checked_in_at, now()) "
            "WHERE ticket=$1", ticket)
    return own_anchor, seated


async def launch_hold(pool: asyncpg.Pool, agent_id: str, now: datetime) -> str | None:
    """What the cleanup of unused generations should do with one a launch reserved: 'keep' it
    (still starting, or checked in), let it 'go' (the launch failed), or None (not a launch)."""
    row = await pool.fetchrow(
        f"SELECT t.created_at, t.failed_at, {_CHECKED_IN} AS checked_in "
        "FROM launch_tickets t WHERE t.agent_id=$1 ORDER BY t.created_at DESC LIMIT 1", agent_id)
    if row is None:
        return None
    if row["checked_in"]:
        return "keep"
    if row["failed_at"] is not None or now - row["created_at"] > LAUNCH_WAIT:
        return "go"
    return "keep"


async def never_checked_in(pool: asyncpg.Pool, now: datetime) -> list[dict[str, Any]]:
    """Seats whose latest launch started a session that has not checked in."""
    from src.orchestrator.seats import seat_facts

    rows = await pool.fetch(
        f"SELECT * FROM (SELECT DISTINCT ON (t.seat_id) t.*, {_CHECKED_IN} AS checked_in "
        "FROM launch_tickets t WHERE t.created_at > $1 "
        "ORDER BY t.seat_id, t.created_at DESC) latest "
        "WHERE NOT checked_in AND failed_at IS NULL AND created_at < $2",
        now - SHOWN_FOR, now - LATE_AFTER)
    return [{"name": str((await seat_facts(pool, r["seat_id"])).get("handle") or r["seat_id"]),
             "session": r["session"], "project": r["project"],
             "at": r["created_at"].astimezone(UTC)} for r in rows]
