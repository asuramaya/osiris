"""Start an agent from Home: which seats have nobody running, and starting one.

Starting goes through the same launch path as `osiris launch` (one seat lock, one live session per
seat, the same refusals), as the operator's own hand: a click on this machine. Nothing here starts a
session of its own accord."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from src.ingest.soul_crypto import one_key

_log = logging.getLogger(__name__)

TEXT_LIMIT = 20_000

_FOLDER = ("The folder that agent works in is not a project folder as it should be, so nothing "
           "was started. Check the folder in a terminal, then start it again.")
_SAYS = {
    "already-live": "That agent is already running, so nothing new was started.",
    "manager-cold": ("The part of Osiris that starts agents is not running, so nothing was "
                     "started. Start it again (its service is called osiris-manager), then "
                     "press Start once more."),
    "refused-occupied": ("Another session already runs this agent, so nothing new was started. "
                         "Look for it in the list."),
    "refused-no-handle": "That agent has no name yet, so it cannot be started. Name it first.",
    "refused-no-office": ("That agent has no folder to work in yet, so it cannot be started. "
                          "Give it one first."),
    "refused-budget": ("The spending limit for today is reached, so nothing was started. Try "
                       "again when the limit starts over."),
    "refused-ambiguous": ("More than one agent has that name, so nothing was started. Start it "
                          "from its own row in the list."),
    "refused-spawn-in-progress": "It is already being started. Try again in a minute.",
    "refused-no-tree": _FOLDER,
    "refused-fabricated-tree": _FOLDER,
    "refused-fabricated-project": ("The project that agent belongs to and the project of its "
                                   "folder do not match, so nothing was started. Ask in a "
                                   "terminal: osiris transition-seat-project, then start it "
                                   "again."),
    "refused-harness-list-unreadable": ("Claude Code's list of running agents could not be "
                                        "read, so Osiris cannot tell whether this one already "
                                        "runs. Nothing was started. Try again in a moment."),
}
NOT_STARTED = ("It could not be started, and nothing was started. Try again in a moment; if it "
               "does not help, start it in a terminal with osiris launch.")


async def startable(pool: asyncpg.Pool, now: datetime | None = None) -> list[dict[str, Any]]:
    """Every seat with nobody running it: {id, name, project, last_worked, says}, most recent
    first. `says` is the one sentence on it, as home.says gives it for a session."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.home import says_off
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
    away = []
    for r in seats:
        at = seen.get(_generation(r["holder"])[0]) if r["holder"] else None
        if r["handle"] and not is_live(at, now=now):
            away.append((r, at))
    left = await _left_off(pool, [r["holder"] for r, _ in away if r["holder"]])
    out = []
    for r, at in away:
        wrote, over, headline = left.get(r["holder"], (None, None, None))
        at = max((t for t in (at, wrote) if t), default=None)
        project = str(r["project"] or "").removeprefix("repo:").removeprefix("project:")
        out.append({"id": r["seat"], "name": str(r["handle"]).capitalize(),
                    "project": project or None,
                    "last_worked": at.isoformat() if at else None,
                    "says": says_off(headline, over, at, now)})
    return sorted(out, key=lambda s: (s["last_worked"] is None, _neg(s["last_worked"]), s["name"]))


async def _left_off(
    pool: asyncpg.Pool, holders: list[str],
) -> dict[str, tuple[datetime | None, datetime | None, str | None]]:
    """For each agent that holds a seat: when it last wrote anything, and when and with which
    headline its newest hand-over was written, by itself or by the three generations before it (a
    new generation that did nothing yet has none). Mounts are cleared after a while; what an agent
    wrote is not."""
    from src.orchestrator.agents import _generation, _to_roman

    of: dict[str, str] = {}
    for holder in holders:
        root, n = _generation(holder)
        of[holder] = holder
        for k in range(max(1, n - 3), n):
            of[root if k == 1 else f"{root}-{_to_roman(k)}"] = holder
    wrote: dict[str, datetime] = {}
    for r in await pool.fetch(
            "SELECT source_id, max(created_at) AS at FROM assertions "
            "WHERE source_id = ANY($1::text[]) GROUP BY source_id", list(of)):
        holder = of[r["source_id"]]
        wrote[holder] = max(wrote.get(holder, r["at"]), r["at"])
    over: dict[str, tuple[datetime, str | None]] = {}
    for r in await pool.fetch(
            "SELECT h.source_id, h.created_at AS at, (SELECT t.value #>> '{}' "
            "  FROM current_assertions t WHERE t.object_id = h.object_id AND t.name = 'headline' "
            "  ORDER BY t.confidence DESC, t.observed_at DESC, t.id DESC LIMIT 1) AS headline "
            "FROM current_assertions h WHERE h.source_id = ANY($1::text[]) "
            "  AND h.name = 'is_handoff' AND h.value #>> '{}' = 'true' "
            "ORDER BY h.created_at", list(of)):
        over[of[r["source_id"]]] = (r["at"], r["headline"])       # the newest stands
    return {h: (wrote.get(h), *over.get(h, (None, None))) for h in holders}


def _neg(iso: str | None) -> float:
    return -datetime.fromisoformat(iso).timestamp() if iso else 0.0


async def _resume_bg(repo: str, prompt: str, **kw: Any) -> str | None:
    """Continue a session as a standing background one, as `osiris launch` does for a seat with
    something to resume (trigger's own resume lane calls its spawner with the prompt positional)."""
    from src.orchestrator.trigger import _spawn_claude_bg

    return await _spawn_claude_bg(repo, prompt=prompt, **kw)


async def _refused(
    pool: asyncpg.Pool, target: str, status: str, said: str,
) -> dict[str, Any]:
    """Claude Code's own no, in plain words where it is a known one. A folder it does not trust
    yet comes back as `trust`, for the page to ask the operator about, when it is the seat's own."""
    from src.orchestrator import workspace_trust

    first = (said.strip().splitlines() or [""])[0][:160]
    out: dict[str, Any] = {"ok": False, "status": status, "detail": (
        "Claude Code did not start it, so nothing was started. "
        + (f"It said: {first} " if first else "") + "Try again; if it repeats, start it in a "
        "terminal.")}
    if "Workspace not trusted" not in said:
        return out
    where = re.search(r"exited \d+ in ([^:]+):", said)
    folder = where[1] if where else None
    out["detail"] = (f"Claude Code does not trust {folder or 'its folder'} yet. Open a terminal "
                     "there, run claude once and accept its question. Then start it again.")
    seat = await _seat_id(pool, target)
    if folder and seat and folder in await workspace_trust.seat_dirs(pool, seat):
        out["detail"] = f"Claude Code does not trust {folder} yet."
        out["trust"] = {"folder": folder, "brings": await asyncio.to_thread(
            workspace_trust.what_it_brings, folder)}
    return out


async def trust(
    pool: asyncpg.Pool, seat: str, folder: str, *, home: Path | None = None,
) -> dict[str, Any]:
    """The operator trusts one folder of this seat, from the console: {ok, detail}. Any other
    folder is refused, so this cannot be used to trust something the page did not show."""
    from src.orchestrator import workspace_trust

    ident = await _seat_id(pool, seat)
    if ident is None:
        return {"ok": False, "detail": "There is no such agent."}
    if folder not in await workspace_trust.seat_dirs(pool, ident):
        return {"ok": False, "detail": "That folder does not belong to this agent."}
    try:
        await asyncio.to_thread(workspace_trust.grant, folder, home)
        ok, detail = True, f"{folder} is trusted now."
    except (OSError, ValueError) as exc:
        ok, detail = False, str(exc) or "It could not be saved."
    try:
        await pool.execute(
            "INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3)",
            "operator_trust_folder", "operator",
            {"seat": ident, "folder": folder, "ok": ok, "detail": detail[:300]})
    except Exception:  # noqa: BLE001 - a log hiccup must not hide what was done
        _log.warning("could not record the trust given to %s", folder, exc_info=True)
    return {"ok": ok, "detail": detail}


@one_key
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
        return await _refused(pool, target, "refused-spawn", str(exc))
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
    detail = _SAYS.get(status) or NOT_STARTED
    if "Workspace not trusted" in str(out.get("detail")):
        return await _refused(pool, target, status, str(out["detail"]))
    if status == "already-live" and text:
        sent = out.get("brief_delivery")
        detail = ("That agent is already running; your message was sent to it."
                  if isinstance(sent, dict) and sent.get("delivered") is not False
                  else "That agent is already running, and your message could not be delivered.")
    return {"ok": False, "status": status or "refused", "detail": detail}


async def _seat_id(pool: asyncpg.Pool, seat: str) -> str | None:
    """The seat's own id, from its id or its name."""
    return await _seat_field(pool, seat, "id")


async def _handle_of(pool: asyncpg.Pool, seat: str) -> str | None:
    """The name `launch` takes: a seat given by id is turned into its handle."""
    return await _seat_field(pool, seat, "handle")


async def _seat_field(pool: asyncpg.Pool, seat: str, field: str) -> str | None:
    row = await pool.fetchrow(
        "SELECT (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=s.id "
        " AND a.name='handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        " LIMIT 1) AS handle, s.canonical AS id "
        "FROM objects s WHERE s.type='Seat' AND s.status='active' "
        "AND (s.canonical=$1 OR lower((SELECT a.value #>> '{}' FROM current_assertions a "
        " WHERE a.object_id=s.id AND a.name='handle' ORDER BY a.confidence DESC, "
        " a.observed_at DESC, a.id DESC LIMIT 1))=lower($1)) LIMIT 1", seat.strip())
    return str(row[field]) if row and row["handle"] else None
