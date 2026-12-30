"""Decisions and references that are in no project, placed where a fact says so.

A fact is something that can be looked up, never what a text seems to be about:

- the words of a reference stand, whole, in a file of one repository and of no other, in any
  version of the file that git still has;
- the commits a decision names are in one repository and in no other.

Two more can only object: where the writer was working when the decision was written, and the
project a reference's topic begins with. Facts that name different projects leave it where it is.
Who read a reference in (`vendor`) is no fact about where it belongs.

`plan` writes nothing; `carry_out` links under a label, and `undo` takes that label's links back."""
from __future__ import annotations

import asyncio
import re
import subprocess
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.orchestrator.agents import lineage_works_in_at
from src.orchestrator.filing import projects_of

ACTOR = "hygiene:placed-by-fact"
KINDS = ("Decision", "Reference")
LEAST = 200                 # letters: shorter words may stand in many places by chance
BLACKED_OUT = "[REDACTED]"
_TEXTS = re.compile(r"\.(md|markdown|txt|tex|rst)$", re.I)
_WORDS = re.compile(rb"[a-z0-9]+")
# at least one letter and one digit: a plain number or a plain word is no commit
_COMMIT = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{7,40}\b")


def plain(text: str) -> str:
    """Words only, so that marks, line ends and headings do not tell two copies apart."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def pieces(text: str) -> list[str]:
    """The words of a text, cut where a secret was blacked out when it was read in: all of the
    pieces must then stand in the same file. None where there are too few words to tell."""
    some = [p for part in text.split(BLACKED_OUT) if (p := plain(part))]
    return some if sum(map(len, some)) >= LEAST else []


def _git(root: Path, *words: str, told: str = "") -> bytes:
    return subprocess.run(["git", "-C", str(root), *words], input=told.encode(),
                          capture_output=True, timeout=120, check=True).stdout


def look(root: Path, commits: list[str], words: dict[uuid.UUID, list[str]]
         ) -> tuple[set[str], dict[uuid.UUID, str]]:
    """What one repository knows: which of these commits are in it, and in which file, today or
    earlier, each of these texts stands."""
    known: set[str] = set()
    if commits:
        said = _git(root, "cat-file", "--batch-check", told="\n".join(commits) + "\n")
        known = {c for c, line in zip(commits, said.decode().splitlines(), strict=True)
                 if " commit " in line}
    found: dict[uuid.UUID, str] = {}
    if words:
        files = dict(line.split(" ", 1) for line in _git(
            root, "rev-list", "--objects", "--all").decode(errors="replace").splitlines()
            if " " in line and _TEXTS.search(line))
        raw, at = _git(root, "cat-file", "--batch", told="".join(f"{f}\n" for f in files)), 0
        # a file that lacks a word of a text cannot hold it, and most are passed over so. The first
        # and last word of a piece may be cut, so they are not asked for
        needed = {i: {x.encode() for p in some for x in p.split()[1:-1]}
                  for i, some in words.items()}
        while at < len(raw):
            end = raw.index(b"\n", at)
            name, _kind, size = raw[at:end].decode().split()
            body = raw[end + 1:end + 1 + int(size)].lower()
            at = end + 2 + int(size)
            there = set(_WORDS.findall(body))
            if maybe := [i for i in words if i not in found and needed[i] <= there]:
                text = plain(body.decode(errors="replace"))
                found |= {i: files[name] for i in maybe if all(p in text for p in words[i])}
    return known, found


async def repositories(pool: asyncpg.Pool) -> dict[Path, uuid.UUID | None]:
    """The folder of every project that has one, and every other repository beside them: a text
    that also stands in one of those belongs to nobody for certain."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (o.id) o.id, a.value #>> '{}' AS path FROM objects o "
        "JOIN current_assertions a ON a.object_id = o.id AND a.name = 'on_disk_path' "
        "WHERE o.type = 'SoftwareProject' AND o.status = 'active' "
        "ORDER BY o.id, a.confidence DESC, a.observed_at DESC, a.id DESC")
    ours: dict[Path, uuid.UUID | None] = {
        Path(r["path"]): r["id"] for r in rows if (Path(r["path"]) / ".git").exists()}
    beside = {p for home in {f.parent for f in ours} for p in home.iterdir()
              if (p / ".git").exists()}
    return ours | {p: None for p in beside if p not in ours}


async def plan(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """One row for each decision and reference in no project: `to` where the facts agree, else
    None, with the reason. `alone` marks one that rests on its commits only."""
    rows = await pool.fetch(
        "SELECT o.id, o.type, o.created_at, "
        "  (SELECT jsonb_object_agg(a.name, a.value #>> '{}') FROM ("
        "     SELECT DISTINCT ON (c.name) c.name, c.value FROM current_assertions c "
        "     WHERE c.object_id = o.id "
        "     ORDER BY c.name, c.confidence DESC, c.observed_at DESC, c.id DESC) a) AS said, "
        "  w.source_id AS writer, w.observed_at AS at "
        "FROM objects o LEFT JOIN LATERAL (SELECT a.source_id, a.observed_at "
        "  FROM assertions a WHERE a.object_id = o.id AND a.name = 'summary' "
        "  ORDER BY a.id LIMIT 1) w ON true "
        "WHERE o.type = ANY($1::text[]) AND o.merged_into IS NULL "
        "AND o.status NOT IN ('archived','merged','retired')", list(KINDS))
    filed = await projects_of(pool, [r["id"] for r in rows])
    loose = [r for r in rows if r["id"] not in filed]
    names = {r["id"]: r["canonical"].removeprefix("repo:") for r in await pool.fetch(
        "SELECT id, canonical FROM objects WHERE type = 'SoftwareProject' AND status = 'active'")}
    texts, cited = {}, {}
    for r in loose:
        said = r["said"] or {}
        if r["type"] == "Reference":
            if body := pieces(said.get("body") or ""):
                texts[r["id"]] = body
        else:
            cited[r["id"]] = set(_COMMIT.findall(" ".join(
                v or "" for k, v in said.items() if k in ("summary", "rationale", "protocol")
                or k.startswith(("note:", "addendum:")))))
    every = sorted(set().union(*cited.values())) if cited else []
    places = await repositories(pool)
    with ThreadPoolExecutor(3) as some:
        loop = asyncio.get_running_loop()
        seen = await asyncio.gather(*(
            loop.run_in_executor(some, look, root, every, texts) for root in places))
    where: dict[uuid.UUID, dict[Path, str]] = defaultdict(dict)
    for root, (known, found) in zip(places, seen, strict=True):
        for i, file in found.items():
            where[i][root] = file
        for i, commits in cited.items():
            if here := commits & known:
                where[i][root] = f"{len(here)} of the {len(commits)} commit(s) it may name"

    out = []
    for r in loose:
        said, hits = r["said"] or {}, where.get(r["id"], {})
        to, why, alone = None, "", False
        if len(hits) == 1:
            root, fact = next(iter(hits.items()))
            to = places[root]
            why = (f"its words stand in {fact}" if r["type"] == "Reference" else fact)
            if to is None:
                why = f"found only in {root.name}, which is no project here"
        elif hits:
            why = "found in several: " + ", ".join(sorted(p.name for p in hits))
        else:
            why = "no fact found"
        if to is not None:
            if r["type"] == "Decision":
                worked = (await lineage_works_in_at(pool, r["writer"], r["at"])
                          if (r["writer"] or "").startswith("agent:") else {"candidate_ids": []})
                others = set(worked["candidate_ids"])
                alone = not others
            else:
                topic = said.get("topic") or ""
                others = {i for i, n in names.items() if topic.startswith(n + "-")}
            if others and to not in others:
                why = (f"facts disagree: {names[to]}, but "
                       + ("its writer worked in " if r["type"] == "Decision" else "its topic says ")
                       + ", ".join(sorted(names.get(i, "one that is gone") for i in others)))
                to, alone = None, False
        out.append({"id": r["id"], "type": r["type"], "at": r["created_at"], "to": to,
                    "project": names[to] if to else None, "why": why, "alone": alone,
                    "words": " ".join((said.get("headline") or said.get("summary")
                                       or said.get("name") or "").split())})
    return out


async def carry_out(actions: Actions, rows: list[dict[str, Any]], label: str) -> int:
    """Link what the plan places, under a label. A record placed since the plan stays there."""
    done = 0
    filed = await projects_of(actions.pool, [r["id"] for r in rows if r["to"]])
    for r in rows:
        if r["to"] and r["id"] not in filed:
            await actions.create_link(
                r["id"], r["to"], "in_repo", f"{ACTOR}:{label}", datetime.now(UTC), 0.6,
                evidence_class="direct_observation",
                properties={"origin": "derived", "fact": r["why"]})
            done += 1
    return done


async def undo(actions: Actions, label: str) -> dict[str, int]:
    """End the links of a run. `stay` counts those that another has placed since."""
    actor = f"{ACTOR}:{label}"
    links = await actions.pool.fetch(
        "SELECT from_id, to_id FROM links WHERE source_id = $1 AND type = 'in_repo' "
        "AND (valid_until IS NULL OR valid_until > now())", actor)
    for x in links:
        await actions.invalidate_link(x["from_id"], x["to_id"], "in_repo", actor,
                                      datetime.now(UTC), reason=f"{label} was taken back")
    still = await projects_of(actions.pool, [x["from_id"] for x in links])
    return {"taken back": len(links), "stay": len(still)}
