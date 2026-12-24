"""Start an agent from Home: which seats have nobody running, and starting one.

Starting goes through the same launch path as `osiris launch` (one seat lock, one live session per
seat, the same refusals), as the operator's own hand: a click on this machine. Nothing here starts a
session of its own accord."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import asyncpg

TEXT_LIMIT = 20_000

_SAYS = {
    "already-live": "That agent is already running, so nothing new was started.",
    "manager-cold": "The part of Osiris that starts agents is not running, so nothing was started.",
    "refused-occupied": "Somebody is already running that seat, so nothing new was started.",
    "refused-no-handle": "That seat has no name yet, so it cannot be started.",
    "refused-no-office": "That seat has no folder to work in yet, so it cannot be started.",
    "refused-budget": "The spending limit for today is reached, so nothing was started.",
    "refused-ambiguous": "More than one seat has that name, so nothing was started.",
}


async def startable(pool: asyncpg.Pool, now: datetime | None = None) -> list[dict[str, Any]]:
    """Every seat with nobody running it: {id, name, project, last_worked}, most recent first."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mounts import is_live

    now = now or datetime.now(UTC)
    seats = await pool.fetch(
        "SELECT s.canonical AS seat, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=s.id "
        "   AND a.name='handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "   LIMIT 1) AS handle, "
        " (SELECT f.canonical FROM links l JOIN objects f ON f.id=l.from_id "
        "   WHERE l.to_id=s.id AND l.type='holds' AND f.type='Agent' "
        "   AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "   ORDER BY l.first_seen DESC LIMIT 1) AS holder, "
        " (SELECT p.canonical FROM links g JOIN objects p ON p.id=g.to_id "
        "   WHERE g.from_id=s.id AND g.type='governs' AND p.type='SoftwareProject' "
        "   AND (g.valid_until IS NULL OR g.valid_until > now()) LIMIT 1) AS project "
        "FROM objects s WHERE s.type='Seat' AND s.status='active'")
    seen: dict[str, datetime] = {}
    for r in await pool.fetch(
            "SELECT agent_id, max(last_seen) AS at FROM agent_mounts GROUP BY agent_id"):
        base = _generation(r["agent_id"])[0] if r["agent_id"] else None
        if base and r["at"] and (base not in seen or r["at"] > seen[base]):
            seen[base] = r["at"]
    out = []
    for r in seats:
        if not r["handle"]:
            continue
        at = seen.get(_generation(r["holder"])[0]) if r["holder"] else None
        if is_live(at, now=now):
            continue
        project = str(r["project"] or "").removeprefix("repo:").removeprefix("project:")
        out.append({"id": r["seat"], "name": str(r["handle"]).capitalize(),
                    "project": project or None,
                    "last_worked": at.isoformat() if at else None})
    return sorted(out, key=lambda s: (s["last_worked"] is None, _neg(s["last_worked"]), s["name"]))


def _neg(iso: str | None) -> float:
    return -datetime.fromisoformat(iso).timestamp() if iso else 0.0


async def _resume_bg(repo: str, prompt: str, **kw: Any) -> str | None:
    """Continue a session as a standing background one, as `osiris launch` does for a seat with
    something to resume (trigger's own resume lane calls its spawner with the prompt positional)."""
    from src.orchestrator.trigger import _spawn_claude_bg

    return await _spawn_claude_bg(repo, prompt=prompt, **kw)


def _refusal(said: str) -> str:
    """Claude Code's own no, in plain words where it is a known one."""
    if "Workspace not trusted" in said:
        where = re.search(r"exited \d+ in ([^:]+):", said)
        return (f"Claude Code does not trust {where[1] if where else 'its folder'} yet. Open a "
                "terminal there, run claude once and accept its question. Then start it again.")
    return said


async def start(
    pool: asyncpg.Pool, seat: str, text: str | None = None, *, launch: Any = None,
    resume: Any = None,
) -> dict[str, Any]:
    """Start the seat `seat` (its id or its name), as `osiris launch` does: continue its earlier
    session when there is one that can be continued, start a new one otherwise, and say which.
    `text` reaches the session as its next message either way. A seat already running is never
    started a second time. Says plainly what happened: {ok, detail, status, how}, where `how` is
    "resumed" or "new" when something was started."""
    from src.actions.core import Actions
    from src.orchestrator.trigger import SpawnRefused

    text = (text or "").strip()
    if len(text) > TEXT_LIMIT:
        return {"ok": False, "status": "refused-text", "detail": "That message is too long."}
    target = await _handle_of(pool, seat)
    if target is None:
        return {"ok": False, "status": "refused-no-seat", "detail": "There is no such agent."}
    if launch is None or resume is None:
        from src.orchestrator.trigger import launch_seat, resume_seat
        launch, resume = launch or launch_seat, resume or resume_seat
    acts = Actions(pool)
    try:
        back = await resume(acts, caller="operator", target=target, message=text,
                            operator_authorized=True, resume_spawn=_resume_bg)
    except SpawnRefused as exc:  # Claude Code said no, so nothing was started
        return {"ok": False, "status": "refused-spawn", "detail": _refusal(str(exc))}
    if back.get("status") == "launched":
        said = ("Continued its earlier session." if not text else
                "Continued its earlier session, and your message is its next one.")
        return {"ok": True, "status": "launched", "how": "resumed", "detail": said}
    # nothing to continue, or it cannot be verified as its own, or somebody is running it: the
    # launch path decides (it starts a new session, or tells a running one)
    out = await launch(acts, caller="operator", target=target, message=text,
                       operator_authorized=True)
    status = str(out.get("status") or "")
    if status == "launched":
        sent = out.get("brief_delivery")
        said = "Started a new session; there was nothing earlier to continue."
        if text:
            said += (" Its first message could not be delivered."
                     if isinstance(sent, dict) and sent.get("delivered") is False
                     else " Its first message is on its way.")
        return {"ok": True, "status": status, "how": "new", "detail": said}
    detail = _SAYS.get(status) or _refusal(str(out.get("detail") or out.get("error") or
                                                "It could not be started."))
    if status == "already-live" and text:
        sent = out.get("brief_delivery")
        detail = ("That agent is already running; your message was sent to it."
                  if isinstance(sent, dict) and sent.get("delivered") is not False
                  else "That agent is already running, and your message could not be delivered.")
    return {"ok": False, "status": status or "refused", "detail": detail}


async def _handle_of(pool: asyncpg.Pool, seat: str) -> str | None:
    """The name `launch` takes: a seat given by id is turned into its handle."""
    row = await pool.fetchrow(
        "SELECT (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=s.id "
        " AND a.name='handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        " LIMIT 1) AS handle FROM objects s WHERE s.type='Seat' AND s.status='active' "
        "AND (s.canonical=$1 OR lower((SELECT a.value #>> '{}' FROM current_assertions a "
        " WHERE a.object_id=s.id AND a.name='handle' ORDER BY a.confidence DESC, "
        " a.observed_at DESC, a.id DESC LIMIT 1))=lower($1)) LIMIT 1", seat.strip())
    return str(row["handle"]) if row and row["handle"] else None
