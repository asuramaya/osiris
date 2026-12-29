"""The rule that folds the records of sessions that never had anything of their own.

The matcher finds agent records that "look like another view of the same session" (class
view-alias). Most of them are a bookkeeping row made when a session switched model and nothing
more. The operator approved folding exactly those, and only those that meet ALL FIVE facts below,
through the existing merge path (merge -> fold_agent): every fold is its own event with its reason,
undoable with unmerge, and never a Person (the rule only ever looks at agents). A record that
fails any one fact is refused and left to a person; refusing is always the safe answer.

THE FIVE FACTS, each checked fresh at the moment of the run:
  1. no conversation: no transcript file for its session under the projects folder;
  2. no job: no state file for its session under the jobs folder;
  3. no mail: nothing sent by it and nothing sent to it;
  4. no seat: it never held one;
  5. no links of its own: nothing linked to or from it except its birth bookkeeping
     (the project it works in, who it acts for, who it succeeded).

Dry run by default (`execute=False`): it lists what would be folded and why anything is refused,
and writes nothing.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.orchestrator import harness_process

# The sanctioned automatic fold actor fold_agent already accepts: a rule run, not a person typing.
RULE_ACTOR = "cron:fleet_reconcile_heartbeat"
APPROVED = "2026-12-24"
BIRTH_LINKS = ("works_in", "acts_for", "succeeded_from", "succeeds_seat")
FACTS = (
    ("conversation", "it has a conversation of its own (a transcript for its session exists)"),
    ("job", "it has a job of its own (a state file for its session exists)"),
    ("mail", "it sent or received mail"),
    ("seat", "it held a seat"),
    ("links", "it is linked to something beyond its birth bookkeeping"),
)
_SID = re.compile(r"^agent:([0-9a-f]{8})(?:-[0-9a-z]+)*$")


def session_of(canonical: str) -> str | None:
    m = _SID.match(canonical or "")
    return m.group(1) if m else None


def _on_disk(sid: str | None, projects: Path, jobs: Path) -> tuple[bool, bool]:
    """(has a transcript, has a job state file) for a session id."""
    if sid is None:
        return True, True
    return any(projects.glob(f"*/{sid}*.jsonl")), (jobs / sid / "state.json").exists()


async def failed_facts(
    pool: asyncpg.Pool, dupe: str, *, projects: Path, jobs: Path,
) -> list[str]:
    """Which of the five facts do NOT hold for `dupe` (an empty list: all five hold)."""
    sid = session_of(dupe)
    failed: list[str] = []
    transcript, job = await asyncio.to_thread(_on_disk, sid, projects, jobs)
    if transcript:
        failed.append("conversation")
    if job:
        failed.append("job")
    if await pool.fetchval(
            "SELECT count(*) FROM fleet_messages WHERE from_agent=$1 OR to_agent=$1", dupe):
        failed.append("mail")
    oid = await pool.fetchval("SELECT id FROM objects WHERE canonical=$1 AND type='Agent'", dupe)
    if oid is None:
        return [*failed, "conversation"] if "conversation" not in failed else failed
    if await pool.fetchval(
            "SELECT count(*) FROM links WHERE from_id=$1 AND type='holds'", oid):
        failed.append("seat")
    if await pool.fetchval(
            "SELECT count(*) FROM links WHERE (from_id=$1 OR to_id=$1) AND type <> ALL($2::text[]) "
            "AND type <> 'holds'", oid, list(BIRTH_LINKS)):
        failed.append("links")
    return failed


async def plan(
    pool: asyncpg.Pool, *, projects: Path | None = None, jobs: Path | None = None,
) -> dict[str, Any]:
    """Every unresolved view-alias pair: `eligible` (all five facts hold, both records are live
    agents of different lineages) and `refused` (with the facts that failed or why it cannot be
    folded). Reads only."""
    projects = projects or Path.home() / ".claude" / "projects"
    jobs = jobs or harness_process.jobs_root()
    eligible: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    rows = await pool.fetch(
        "SELECT id, a_id, b_id, reasons FROM merge_candidates WHERE resolved IS NULL ORDER BY id")
    seen = 0
    for r in rows:
        why = json.loads(r["reasons"]) if isinstance(r["reasons"], str) else r["reasons"]
        if not isinstance(why, dict) or why.get("kind") != "agent-fold" \
                or why.get("class") != "view-alias":
            continue
        seen += 1
        dupe, into = str(why.get("dupe") or ""), str(why.get("into") or "")
        row = {"candidate": int(r["id"]), "dupe": dupe, "into": into}
        objs = {o["canonical"]: o for o in await pool.fetch(
            "SELECT canonical, type, status FROM objects WHERE canonical = ANY($1::text[])",
            [dupe, into])}
        d, i = objs.get(dupe), objs.get(into)
        if d is None or i is None or d["type"] != "Agent" or i["type"] != "Agent":
            refused.append({**row, "because": "not two agents"})
        elif d["status"] != "active" or i["status"] != "active":
            refused.append({**row, "because": "one of them is already folded or retired"})
        elif dupe == into or session_of(dupe) == session_of(into):
            refused.append({**row, "because": "they are the same session"})
        else:
            failed = await failed_facts(pool, dupe, projects=projects, jobs=jobs)
            if failed:
                refused.append({**row, "because": "failed: " + ", ".join(failed), "failed": failed})
            else:
                eligible.append(row)
    return {"view_alias_pairs": seen, "eligible": eligible, "refused": refused}


def evidence(row: dict[str, Any]) -> str:
    return (f"Folded by the view-fold rule the operator approved on {APPROVED}: {row['dupe']} has "
            "no conversation, no job, no mail, no seat and no links of its own beyond its birth "
            f"bookkeeping (all five checked at the time of the fold), and it stands beside "
            f"{row['into']}. Undo with unmerge.")


async def apply_rule(
    pool: asyncpg.Pool, *, execute: bool = False, projects: Path | None = None,
    jobs: Path | None = None,
) -> dict[str, Any]:
    """The rule. Dry run unless `execute`: then each eligible record is folded on its own through
    the existing merge path, re-checked on its own just before, and each result is reported."""
    from src.orchestrator.merge import merge

    got = await plan(pool, projects=projects, jobs=jobs)
    out: dict[str, Any] = {
        "executed": execute, "view_alias_pairs": got["view_alias_pairs"],
        "eligible": len(got["eligible"]), "refused": len(got["refused"]),
        "refused_by": {}, "folded": [], "failed": [], "list": got["eligible"]}
    for r in got["refused"]:
        key = r["because"]
        out["refused_by"][key] = out["refused_by"].get(key, 0) + 1
    if not execute:
        return out
    acts = Actions(pool)
    for row in got["eligible"]:
        again = await failed_facts(pool, row["dupe"], projects=projects or
                                   Path.home() / ".claude" / "projects",
                                   jobs=jobs or harness_process.jobs_root())
        if again:
            out["failed"].append({**row, "because": "failed at the moment of folding: "
                                  + ", ".join(again)})
            continue
        res = await merge(acts, dupe=row["dupe"], into=row["into"], evidence=evidence(row),
                          actor=RULE_ACTOR)
        if res.get("error"):
            out["failed"].append({**row, "because": str(res["error"])})
        else:
            out["folded"].append(row)
    return out


def lines(out: dict[str, Any]) -> list[str]:
    """The dry run or the result, in words."""
    verb = "Folded" if out["executed"] else "Would fold"
    n = len(out["folded"]) if out["executed"] else out["eligible"]
    rows = [f"{out['view_alias_pairs']} records look like another view of a session. "
            f"{verb} {n}; {out['refused']} refused" + (
                " (" + "; ".join(f"{v} x {k}" for k, v in out["refused_by"].items()) + ")"
                if out["refused_by"] else "") + "."]
    for row in out["list"] if not out["executed"] else out["folded"]:
        rows.append(f"  {row['dupe']} into {row['into']} (pair {row['candidate']})")
    for row in out["failed"]:
        rows.append(f"  NOT folded: {row['dupe']}: {row['because']}")
    if not out["executed"]:
        rows.append("Dry run: nothing was written. Run again with --execute to fold these.")
    return rows
