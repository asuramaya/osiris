"""The data behind the fleet and the mail overview: `fleet_data`, `mail_overview` and
`mail_threads`, read by the `fleet` and `mail` compositions (src/orchestrator/compositions.py).
The server-drawn pages that used to render them (/desk, /mail, /fleet, /overhead) are gone:
nothing in the console, the hooks, the scripts or the services called them."""
from __future__ import annotations

import re
from typing import Any

import asyncpg

from src.orchestrator.agents import seat_label

# ── /desk ────────────────────────────────────────────────────────────────────────────────

# The bands are no longer the desk's top-level shape (they still are in read_desk, and still
# are for agents reading via inbox, since an agent wants "what must the human decide"). The
# human's page groups by project instead: decision+hands become a project's `asks`, fyi
# becomes the letters bin. Same record, two lenses.


# ── /mail ────────────────────────────────────────────────────────────────────────────────

async def mail_overview(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Every mailbox with traffic, busiest-latest first. Unsettled = no intended recipient
    has settled it (the same notion the wake dispatch uses).

    Lanes wear their seat's name, not a raw address: a '@agent:<hash>' lane is an address,
    and a long-lived seat leaves one per generation. Each agent lane resolves through the
    living head and wears the seat's label; a superseded lane with nothing unsettled is
    history and folds into one counted line (`historical` on the synthetic row). A
    superseded lane still holding unsettled mail stays visible and says so, since that is a
    sweep waiting to happen, never something to hide. Rooms (project boxes) render exactly
    as before."""
    from src.orchestrator.agents import seat_label
    from src.orchestrator.folds import living_heads

    rows = await pool.fetch(
        "SELECT COALESCE(m.to_project, '@' || m.to_agent) AS box, count(*) AS msgs, "
        " count(*) FILTER (WHERE m.read_at IS NULL AND NOT EXISTS "
        "   (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "    AND r.read_at IS NOT NULL)) AS unsettled, "
        " max(m.created_at) AS last_at "
        "FROM fleet_messages m GROUP BY 1 ORDER BY max(m.created_at) DESC LIMIT 60")
    groups: dict[str, dict[str, Any]] = {}

    def group(name: str) -> dict[str, Any]:
        g = groups.get(name)
        if g is None:
            g = groups[name] = {"project": name, "room": None, "souls": [],
                                "last_at": None}
        return g

    souls: dict[str, dict[str, Any]] = {}
    # Every lane's soul is resolved in ONE bulk pass (`living_heads` is the same answer as the
    # per-lane walk, from five reads): the walk cost about 60 queries a lane, 2 s for the page.
    holders: dict[str, str | None] = {}
    for r in rows:
        box = str(r["box"])
        if box.startswith("@seat:"):
            holders[box] = await pool.fetchval(
                "SELECT hf.canonical FROM links l "
                "JOIN objects hf ON hf.id=l.from_id JOIN objects ht ON ht.id=l.to_id "
                "WHERE l.type='holds' AND ht.canonical=$1 "
                "AND (l.valid_until IS NULL OR l.valid_until > now()) "
                "ORDER BY l.first_seen DESC NULLS LAST LIMIT 1", box[1:])
    wanted = [str(h) for h in holders.values() if h] + [
        str(r["box"])[1:] for r in rows if str(r["box"]).startswith("@agent:")]
    heads = await living_heads(pool, list(dict.fromkeys(wanted)))
    for r in rows:
        d = dict(r)
        box = str(d["box"])
        head: str | None = None
        if box.startswith("@seat:"):
            holder = holders.get(box)
            head = heads.get(str(holder)) if holder else None
        elif box.startswith("@agent:"):
            head = heads.get(box[1:])
        if head is None:
            if box.startswith("@"):
                group("unhoused")["souls"].append(d)   # an address nobody claims
            else:
                group(box)["room"] = d                 # a project's group chat
            continue
        # One soul, one row, under its project: every lane of a soul (each generation's
        # address, each seat it holds) merges into a single line under the living head,
        # nested under the soul's project, since agent mailboxes belong to projects
        s = souls.get(head)
        if s is None:
            srow = await pool.fetchrow(
                "SELECT max(a.value #>> '{}') FILTER (WHERE a.name='handle') AS handle, "
                "       max(a.value #>> '{}') FILTER (WHERE a.name='seat_generation') AS g, "
                "       max(a.value #>> '{}') FILTER (WHERE a.name='project') AS project "
                "FROM current_assertions a JOIN objects o ON o.id=a.object_id "
                "WHERE o.canonical=$1", head)
            handle = srow["handle"] if srow else None
            gen = (int(srow["g"]) if srow and srow["g"] and str(srow["g"]).isdigit()
                   else None)
            s = souls[head] = {
                "box": "@" + head, "msgs": 0, "unsettled": 0, "last_at": None,
                "soul": seat_label(head, handle, gen) if handle else None,
            }
            group(str(srow["project"]) if srow and srow["project"] else "unhoused")[
                "souls"].append(s)
        s["msgs"] += int(d["msgs"] or 0)
        s["unsettled"] += int(d["unsettled"] or 0)
        s["last_at"] = max((t for t in (s["last_at"], d["last_at"]) if t is not None),
                           default=None)
    for g in groups.values():
        stamps = [x["last_at"] for x in ([g["room"]] if g["room"] else []) + g["souls"]
                  if x and x["last_at"] is not None]
        g["last_at"] = max(stamps, default=None)
        g["souls"].sort(key=lambda s: (s["last_at"] is not None, s["last_at"]),
                        reverse=True)
    return sorted(groups.values(),
                  key=lambda g: (g["last_at"] is not None, g["last_at"]), reverse=True)


async def mail_threads(pool: asyncpg.Pool, box: str) -> list[dict[str, Any]]:
    """One mailbox's conversations, newest thread first, messages oldest-first within.
    A '@agent:...' box is the DM lane; a bare name is a project's group chat (both
    directions, the conversation, not just the inbound half)."""
    if box.startswith("@agent:"):
        # The soul's whole conversation: every generation's address plus every seat the
        # lineage ever held. The overview folds lanes by soul, so its one row must open
        # onto everything that row counted.
        from src.orchestrator.agents import _generation
        cond = ("((m.to_agent = $1 OR m.to_agent LIKE $1 || '-%') "
                " OR (m.from_agent = $1 OR m.from_agent LIKE $1 || '-%') "
                " OR m.to_agent IN (SELECT ht.canonical FROM links l "
                "     JOIN objects hf ON hf.id=l.from_id "
                "     JOIN objects ht ON ht.id=l.to_id "
                "     WHERE l.type='holds' AND ht.type='Seat' "
                "     AND (hf.canonical=$1 OR hf.canonical LIKE $1 || '-%')))")
        arg = _generation(box[1:])[0]
    elif box.startswith("@"):
        cond, arg = "(m.to_agent=$1 OR m.from_agent=$1)", box[1:]
    else:
        cond, arg = "(m.to_project=$1 OR m.from_project=$1)", box
    rows = await pool.fetch(
        f"SELECT m.id, m.from_agent, m.from_project, m.to_project, m.to_agent, m.body, "
        f" m.created_at, COALESCE(m.thread_id, m.id) AS thread, "
        f" (m.read_at IS NOT NULL OR EXISTS (SELECT 1 FROM message_recipients r "
        f"   WHERE r.message_id=m.id AND r.read_at IS NOT NULL)) AS settled "
        f"FROM fleet_messages m WHERE {cond} "
        f"ORDER BY m.created_at DESC LIMIT 300", arg)
    threads: dict[int, dict[str, Any]] = {}
    for r in rows:
        t = threads.setdefault(int(r["thread"]), {"thread": int(r["thread"]), "msgs": []})
        t["msgs"].append(dict(r))
    for t in threads.values():
        t["msgs"].sort(key=lambda m: m["created_at"])
        t["last_at"] = t["msgs"][-1]["created_at"]
        t["unsettled"] = sum(1 for m in t["msgs"] if not m["settled"])
        t["between"] = sorted({m["from_project"] or m["from_agent"] for m in t["msgs"]})
    return sorted(threads.values(), key=lambda t: t["last_at"], reverse=True)


# ── /fleet ───────────────────────────────────────────────────────────────────────────────

def _row_rank(m: dict[str, Any]) -> tuple[int, float]:
    """Which of one agent's mount rows testifies for the card (the fold below): a row an
    agent's own MCP connection touched (sid:) outranks an untouched background row, which
    outranks a mere window (view-of:/resume-of:, a tab's alias of a session that lives
    elsewhere). Ties go to the fresher row. The alias is never the witness: it carries
    the model/cwd stamped at its own birth, stale the moment the real session swaps."""
    key = m.get("session_key") or ""
    if key.startswith("sid:"):
        k = 0
    elif key.startswith(("view-of:", "resume-of:")):
        k = 2
    else:
        k = 1
    return (k, float(m["age_secs"] or 1e9))


async def fleet_data(pool: asyncpg.Pool, *, wake_budget: int = 0) -> dict[str, Any]:
    rows = [dict(r) for r in await pool.fetch(
        "SELECT m.agent_id, m.project, m.model, m.cwd, m.last_seen, m.session_key, "
        " m.job_dir, extract(epoch FROM (now() - m.last_seen)) AS age_secs, "
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "   JOIN objects o ON o.id=a.object_id "
        "   WHERE o.canonical=m.agent_id AND a.name='handle' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS handle, "
        " (SELECT a.value #>> '{}' FROM current_assertions a "
        "   JOIN objects o ON o.id=a.object_id "
        "   WHERE o.canonical=m.agent_id AND a.name='seat_generation' "
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS seat_gen, "
        # seated: the visitor-gate discriminator, read not enforced. A row whose agent id is
        # just the session id echoed back, with no active object behind it, is a visiting
        # session (a background-pty host, a spare, a passing connection) and must never
        # count as fleet.
        " (substring(m.agent_id from 7 for 8) IS DISTINCT FROM "
        "    substring(split_part(coalesce(m.session_key,''), ':', 2) from 1 for 8) "
        "  OR EXISTS (SELECT 1 FROM objects o WHERE o.canonical=m.agent_id "
        "       AND o.status='active')) AS seated "
        "FROM agent_mounts m ORDER BY m.last_seen DESC LIMIT 240")]
    for m in rows:
        gen = int(m["seat_gen"]) if m.get("seat_gen") else None
        m["seat"] = seat_label(m["agent_id"], m["handle"], gen)
        m["live"] = (m["age_secs"] or 1e9) < 900
    # One soul, one line. An agent legitimately holds many mount rows (its durable anchor, a
    # tab viewing it, a resume sibling) and rendering every row drew the same seat twice.
    # Group by agent: the realest row testifies for the card, the soul is as alive as its
    # freshest body, and ×N confesses the extra bodies.
    # The soul is the lineage, not the generation: separate generations of the same seat
    # are not separate seats. The freshest generation is the face and every superseded one
    # folds under it as a past life, never beside it. The name is the soul when one exists
    # (a restart can re-mint the id base mid-lineage, so a later generation may ride a new
    # base while earlier ones kept the old, but the seat's generations tick with the
    # handle, and later generations of the same name still count by name, not by hash);
    # the hex base groups only the anonymous.
    def _soul_key(m: dict[str, Any]) -> str:
        if m.get("handle"):
            return "seat:" + str(m["handle"]).lower()
        mt = re.match(r"^agent:[0-9a-f]{8}", m.get("agent_id") or "")
        return mt.group(0) if mt else (m.get("agent_id") or "?")

    souls: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for m in rows:
        souls.setdefault(_soul_key(m), {}).setdefault(m["agent_id"], []).append(m)
    mounts = []
    for gens in souls.values():
        def _grp_age(gid: str, _g: dict[str, list[dict[str, Any]]] = gens) -> float:
            return min(float(g["age_secs"] or 1e9) for g in _g[gid])
        head_id = min(gens, key=_grp_age)
        head = sorted(gens[head_id], key=_row_rank)
        best = dict(head[0])
        allrows = [g for grp in gens.values() for g in grp]
        best["live"] = any(g["live"] for g in allrows)
        best["seated"] = any(g.get("seated") for g in allrows)
        best["age_secs"] = min(float(g["age_secs"] or 1e9) for g in allrows)
        best["sessions"] = len(allrows)
        # the head's own mount rows, realest first, each carrying what the renderer explains
        best["doors"] = [{"session_key": g.get("session_key"), "job_dir": g.get("job_dir"),
                          "age_secs": g["age_secs"], "live": g["live"]} for g in head]
        # superseded generations, freshest first: past lives of the same seat
        best["ancestors"] = sorted(
            ({"seat": grp[0].get("seat") or gid, "age_secs": _grp_age(gid),
              "doors": len(grp)}
             for gid, grp in gens.items() if gid != head_id),
            key=lambda a: a["age_secs"])
        # a named lineage keeps its face even when the head row itself carries no label
        if not best.get("seat"):
            for a in best["ancestors"]:
                if str(a["seat"]).startswith("agent:"):
                    continue
                best["seat"] = a["seat"]
                break
        mounts.append(best)
    mounts.sort(key=lambda m: float(m["age_secs"] or 1e9))
    mounts = mounts[:60]
    wakes = [dict(r) for r in await pool.fetch(
        "SELECT to_project, from_agent, "
        "CASE WHEN message_id < 0 THEN (-message_id) / 64 ELSE message_id END AS message_id, "
        "mode, woke_at FROM agent_wakes "
        "ORDER BY woke_at DESC LIMIT 30")]
    hourly = await pool.fetchval(
        "SELECT count(*) FROM agent_wakes WHERE woke_at > now() - interval '1 hour'")
    return {"mounts": mounts, "wakes": wakes,
            "wakes_hour": int(hourly or 0), "wake_budget": wake_budget}


# ── /overhead ────────────────────────────────────────────────────────────────────────────
