"""Who answers to whom among the running agents: a leader has other agents answering to it, a
worker answers to one, an agent on its own has neither. Read from the seats' managed_by links,
and handed back by session (job) id so the agent list can mark each row and stand workers under
their leader. Read only."""
from __future__ import annotations

from typing import Any

import asyncpg


async def read_roles(pool: asyncpg.Pool) -> dict[str, dict[str, Any]]:
    """{job id: {"role": "leader" | "worker" | None, "leader": job id | None}} for every session
    whose agent holds a seat. A worker's `leader` is set only when that leader has a session too."""
    from src.orchestrator.agents import _generation

    links = await pool.fetch(
        "SELECT w.canonical AS worker, m.canonical AS manager FROM links l "
        "JOIN objects w ON w.id = l.from_id JOIN objects m ON m.id = l.to_id "
        "WHERE l.type = 'managed_by' AND w.type = 'Seat' AND m.type = 'Seat' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())")
    holders = {r["seat"]: _generation(r["agent"])[0] for r in await pool.fetch(
        "SELECT s.canonical AS seat, a.canonical AS agent FROM links l "
        "JOIN objects a ON a.id = l.from_id JOIN objects s ON s.id = l.to_id "
        "WHERE l.type = 'holds' AND s.type = 'Seat' AND a.type = 'Agent' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) ORDER BY l.first_seen")}
    jobs: dict[str, str] = {}
    for r in await pool.fetch(
            "SELECT job_dir, agent_id FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/%' "
            "ORDER BY last_seen"):
        if r["agent_id"]:
            jobs[_generation(r["agent_id"])[0]] = str(r["job_dir"]).rsplit("/", 1)[-1]
    out: dict[str, dict[str, Any]] = {}
    for link in links:
        worker, manager = jobs.get(holders.get(link["worker"], "")), jobs.get(
            holders.get(link["manager"], ""))
        if worker:
            out.setdefault(worker, {"role": "worker", "leader": None})
            out[worker].update(role="worker", leader=manager)
        if manager:
            out[manager] = {"role": "leader", "leader": None} if manager not in out \
                else out[manager]
    return out
