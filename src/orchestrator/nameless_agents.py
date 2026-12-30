"""The agents that are in no project: put where they certainly belong, or taken out of the lists.

Every session whose hook reported its context, every helper and every old generation has an Agent
object, and some name no project. `plan` says for each one what is certain and writes nothing:

- `place`: exactly one active project is named by whom it belongs to: the session a helper ran in,
  the line of a generation, the folder of a session's chat. A session is placed only when it did
  something; a trial that said one word is no work of the project it was started in.
- `pass`: it did nothing at all: it wrote about nothing but itself, sent and got no mail, held no
  seat, owns no thread, made nothing. It gets the status `retired`, which every list leaves out.
- `keep`: anything else, with the reason, for a person to look at.

`carry_out` does it under a label, after it has linked the helpers to the agents whose sessions they
ran in, and `undo` takes all of it back. A passer-by whose session comes back is active again by
itself (Actions.come_back)."""
from __future__ import annotations

import contextlib
import itertools
import json
import re
import textwrap
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import PASSERS_BY, Actions
from src.ingest.harness.claude_jsonl import decode_claude_project_name
from src.orchestrator.agents import _generation
from src.orchestrator.automatic import is_program
from src.orchestrator.capture import derive_or_abstain
from src.orchestrator.filing import projects_of
from src.orchestrator.lineage import link_helpers_to_their_agents

ACTOR = PASSERS_BY
QUIET_FOR = 86400.0         # seconds: whoever was here since yesterday is left alone

# Anything an agent did that is not a word about itself. $1: canonicals, $2: their object ids.
_DID = """
SELECT DISTINCT who FROM (
  SELECT a.source_id AS who FROM assertions a JOIN objects s ON s.canonical = a.source_id
    AND s.type = 'Agent' WHERE a.source_id = ANY($1::text[]) AND a.object_id <> s.id
  UNION ALL SELECT e.actor FROM object_events e JOIN objects s ON s.canonical = e.actor
    AND s.type = 'Agent' WHERE e.actor = ANY($1::text[]) AND e.object_id <> s.id
  UNION ALL SELECT m.from_agent FROM fleet_messages m WHERE m.from_agent = ANY($1::text[])
  UNION ALL SELECT m.to_agent FROM fleet_messages m WHERE m.to_agent = ANY($1::text[])
  UNION ALL SELECT d.agent_id FROM message_addressees d WHERE d.agent_id = ANY($1::text[])
  UNION ALL SELECT l.source_id FROM links l JOIN objects s ON s.canonical = l.source_id
    AND s.type = 'Agent' WHERE l.source_id = ANY($1::text[])
      AND l.from_id <> s.id AND l.to_id <> s.id
  UNION ALL SELECT o.canonical FROM links l JOIN objects o ON o.id = l.from_id
    WHERE l.from_id = ANY($2::uuid[]) AND l.type IN ('holds','works_in','governs')
  UNION ALL SELECT o.canonical FROM links l JOIN objects o ON o.id = l.to_id
    JOIN objects f ON f.id = l.from_id WHERE l.to_id = ANY($2::uuid[]) AND f.type <> 'Agent'
  UNION ALL SELECT a.value #>> '{}' FROM current_assertions a
    WHERE a.name = 'owner' AND a.value #>> '{}' = ANY($1::text[])) t"""


def chat_folders(root: Path) -> dict[str, list[Path]]:
    """The chat files under Claude Code's folder, by the first eight letters of their session."""
    out: dict[str, list[Path]] = defaultdict(list)
    for f in root.glob("*/*.jsonl"):
        out[f.name[:8]].append(f)
    return out


def first_asked(files: list[Path], most: int = 80) -> str:
    """The first thing a person asked in a chat, for whoever looks through the plan."""
    for f in files:
        with contextlib.suppress(OSError, ValueError), f.open(errors="replace") as lines:
            for line in itertools.islice(lines, 300):
                if '"type":"user"' not in line:
                    continue
                said = (json.loads(line).get("message") or {}).get("content")
                if isinstance(said, list):
                    said = next((x.get("text") for x in said if isinstance(x, dict)
                                 and x.get("type") == "text"), None)
                if isinstance(said, str) and said and not said.startswith(("<", "Caveat")):
                    return textwrap.shorten(said, most, placeholder="\u2026")
    return ""


async def plan(
    pool: asyncpg.Pool, root: Path | None = None, now: float | None = None,
    keep: set[str] | None = None,
) -> list[dict[str, Any]]:
    """One row for each agent in no project: what it is, what to do, where to, and why."""
    chats = chat_folders(root or Path.home() / ".claude" / "projects")
    now = time.time() if now is None else now
    all_ = await pool.fetch(
        "SELECT id, canonical, status, created_at FROM objects WHERE type = 'Agent' "
        "AND merged_into IS NULL AND status NOT IN ('archived','merged','retired')")
    filed = await projects_of(pool, [r["id"] for r in all_])
    loose = [r for r in all_ if r["id"] not in filed and not is_program(r["canonical"])]
    if not loose:
        return []
    family: dict[str, set[uuid.UUID]] = defaultdict(set)
    known = set()
    for r in all_:
        line = _generation(r["canonical"])[0]
        known.add(line)
        if r["id"] in filed:
            family[line].add(filed[r["id"]])
    ids = [r["id"] for r in loose]
    names = [r["canonical"] for r in loose]
    session = {r["object_id"]: r["v"] or "" for r in await pool.fetch(
        "SELECT DISTINCT ON (object_id) object_id, value #>> '{}' AS v FROM current_assertions "
        "WHERE object_id = ANY($1::uuid[]) AND name = 'session' "
        "ORDER BY object_id, confidence DESC, observed_at DESC, id DESC", ids)}
    helpers = {r["object_id"] for r in await pool.fetch(
        "SELECT object_id FROM current_assertions WHERE object_id = ANY($1::uuid[]) "
        "AND name = 'is_sidechain'", ids)}
    lately = {r["agent_id"] for r in await pool.fetch(
        "SELECT DISTINCT agent_id FROM agent_mounts WHERE agent_id = ANY($1::text[]) "
        "AND last_seen > to_timestamp($2)", names, now - QUIET_FOR)}
    did = {r["who"] for r in await pool.fetch(_DID, names, ids, timeout=120)}
    projects = {r["canonical"].removeprefix("repo:").lower(): r["id"] for r in await pool.fetch(
        "SELECT id, canonical FROM objects WHERE type = 'SoftwareProject' AND status = 'active'")}
    words = {i: n for n, i in projects.items()}

    out = []
    for r in loose:
        canon, line = r["canonical"], _generation(r["canonical"])[0]
        what = ("helper" if r["id"] in helpers else "generation" if line != canon
                or canon.startswith("agent:seat-") else "session")
        home = f"agent:{session.get(r['id'], '')[:8]}" if what == "helper" else line
        there = {p for p in family.get(home, set()) if p in words}
        files = chats.get(home.removeprefix("agent:"), []) if re.fullmatch(
            r"agent:[0-9a-f]{8}", home) else []
        there |= {projects[n] for f in files
                  if (n := decode_claude_project_name(f.parent.name).lower()) in projects}
        busy = canon in lately or any(now - f.stat().st_mtime < QUIET_FOR for f in files)
        acted = canon in did
        to, why = None, ""
        if canon in (keep or ()):
            verdict, why = "keep", "it was asked to be left"
        elif busy:
            verdict, why = "keep", "it was here since yesterday"
        elif len(there) == 1 and (acted or what != "session"):
            verdict, to = "place", next(iter(there))
        elif not acted:
            verdict, why = "pass", "it did nothing"
        elif there:
            verdict, why = "keep", "two or more projects: " + ", ".join(
                sorted(words[p] for p in there))
        else:
            verdict, why = "keep", "nothing names its project"
        out.append({"id": r["id"], "canonical": canon, "what": what, "verdict": verdict,
                    "to": to, "project": words.get(to) if to else None, "why": why,
                    "acted": acted, "chat": files if what == "session" else [],
                    "at": r["created_at"]})
    return out


async def carry_out(actions: Actions, rows: list[dict[str, Any]], label: str) -> dict[str, int]:
    """Do what the plan says, under a label. Nothing is deleted and nothing guessed."""
    actor = f"{ACTOR}:{label}"
    done = {"helpers": await link_helpers_to_their_agents(actions, source=actor),
            "place": 0, "pass": 0}
    for r in rows:
        if r["verdict"] == "place":
            got = await derive_or_abstain(actions, r["id"], "works_in", [r["to"]], actor)
            if not got["minted"] and not await actions.pool.fetchval(
                    "SELECT 1 FROM links WHERE from_id = $1 AND to_id = $2 AND type = 'works_in' "
                    "AND (valid_until IS NULL OR valid_until > now())", r["id"], r["to"]):
                # it was placed once and that was taken back
                await actions.create_link(r["id"], r["to"], "works_in", actor, datetime.now(UTC),
                                          0.6, evidence_class="direct_observation")
            done["place"] += 1
        elif r["verdict"] == "pass":
            await actions.set_status(
                r["id"], "retired", f"{r['why']} and is in no project: out of the lists", actor)
            done["pass"] += 1
    return done


async def undo(actions: Actions, label: str) -> dict[str, int]:
    """Take a run back: its passers-by are active again, its links and placements end now. A helper
    it only linked was placed by that link and falls out with it. `stay` counts the agents of the
    run that another program has placed since: that is its word, so it stands."""
    actor, pool = f"{ACTOR}:{label}", actions.pool
    back = await pool.fetch(
        "SELECT o.id, (SELECT p.payload ->> 'status' FROM object_events p WHERE p.object_id = o.id "
        "   AND p.event_type = 'status_change' AND p.id < e.id ORDER BY p.id DESC LIMIT 1) AS was "
        "FROM object_events e JOIN objects o ON o.id = e.object_id "
        "WHERE e.actor = $1 AND e.event_type = 'status_change' AND o.status = 'retired' "
        "AND NOT EXISTS (SELECT 1 FROM object_events n WHERE n.object_id = o.id AND n.id > e.id "
        "  AND n.event_type = 'status_change')", actor)
    for r in back:
        await actions.set_status(r["id"], r["was"] or "active", f"{label} was taken back", actor)
    links = await pool.fetch(
        "SELECT from_id, to_id, type FROM links WHERE source_id = $1 "
        "AND type IN ('works_in', 'spawned_by') "
        "AND (valid_until IS NULL OR valid_until > now())", actor)
    for x in links:
        await actions.invalidate_link(x["from_id"], x["to_id"], x["type"], actor,
                                      datetime.now(UTC), reason=f"{label} was taken back")
    helpers = sum(x["type"] == "spawned_by" for x in links)
    stay = await pool.fetchval(
        "SELECT count(DISTINCT w.from_id) FROM links w WHERE w.type = 'works_in' "
        "AND w.from_id = ANY($1::uuid[]) AND w.source_id <> $2 "
        "AND (w.valid_until IS NULL OR w.valid_until > now()) AND w.created_at > "
        "  (SELECT min(m.created_at) FROM links m WHERE m.source_id = $2)",
        [x["from_id"] for x in links], actor)
    return {"helpers": helpers, "place": len(links) - helpers, "pass": len(back), "stay": stay}
