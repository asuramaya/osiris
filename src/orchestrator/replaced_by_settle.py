"""Mark the decisions that settle was told are replaced, and did not mark.

For its first five months settle ignored a decision's `supersedes`. The call itself is still in the
session's own file, with settle's answer naming the new decision, so the pair is testimony, not
a guess. `read_pairs` takes them out of the files, `plan` says what would be done with each,
`mark` does it as new events under one label, and `unmark` takes back everything under a label."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import asyncpg

from src.actions.core import Actions
from src.orchestrator.capture import _find_decision
from src.parsers.base import EvidenceClass
from src.parsers.evidence import confidence_for

_TOOL = "mcp__osiris__settle"
_LABEL = "replaced-by-settle:"
_EC = EvidenceClass.DIRECT_OBSERVATION   # read in a file, not said again by its writer
_MARKS = ("superseded_by", "superseded_because", "supersedes")


def _items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return [i for i in value if isinstance(i, dict)] if isinstance(value, list) else []


def _answer(content: Any) -> dict[str, Any]:
    if isinstance(content, list):
        content = "".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
    try:
        got = json.loads(content or "")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def read_pairs(lines: Iterable[str]) -> list[dict[str, Any]]:
    """Every decision given to settle with a `supersedes`, oldest first. `new` is None when the
    answer does not say which decision the item became. A call can be in several files, in some
    without its time or its answer: the fullest copy counts."""
    calls: dict[str, tuple[str, dict[str, Any]]] = {}
    answers: dict[str, dict[str, Any]] = {}
    for line in lines:
        if _TOOL not in line and "threads_opened" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        for part in content if isinstance(content, list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "tool_use" and part.get("name") == _TOOL:
                at = entry.get("timestamp") or ""
                if at or part["id"] not in calls:
                    calls[part["id"]] = (at, part.get("input") or {})
            elif part.get("type") == "tool_result":
                if got := _answer(part.get("content")):
                    answers[part["tool_use_id"]] = got
    pairs = []
    for call, (at, given) in calls.items():
        answer = answers.get(call, {})
        refused = [r.get("summary") for r in answer.get("rejected") or [] if isinstance(r, dict)]
        sent = [d for d in _items(given.get("decisions")) if d.get("summary") not in refused]
        became = (answer.get("accepted") or {}).get("decisions") or []
        for n, item in enumerate(sent):
            if old := item.get("supersedes"):
                pairs.append({"at": at, "old": str(old), "said": str(item.get("summary") or ""),
                              "new": became[n].get("id") if len(became) == len(sent) else None})
    return sorted(pairs, key=lambda p: p["at"])


async def _prop(pool: Any, oid: uuid.UUID, name: str) -> str:
    return str(await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1 AND a.name=$2 "
        "ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1", oid, name) or "")


async def _row(pool: Any, ref: str | None) -> dict[str, Any] | None:
    oid = await _find_decision(pool, ref, require_identifier=True) if ref else None
    if oid is None:
        return None
    row = {k: await _prop(pool, oid, k) for k in ("summary", "superseded_by", "is_handoff")}
    live = await pool.fetchval("SELECT status='active' FROM objects WHERE id=$1", oid)
    return {"id": oid, "live": live, **row}


async def _leads_to(pool: Any, start: uuid.UUID, end: uuid.UUID,
                    planned: dict[uuid.UUID, uuid.UUID]) -> bool:
    """Following "replaced by" from `start`, marks of this run included, do we meet `end`?"""
    seen: set[uuid.UUID] = set()
    here: uuid.UUID | None = start
    while here is not None and here not in seen:
        if here == end:
            return True
        seen.add(here)
        following = planned.get(here) or await _prop(pool, here, "superseded_by")
        here = uuid.UUID(str(following)) if following else None
    return False


async def plan(pool: asyncpg.Pool, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each pair with both summaries, and `skip` saying why it is left alone when it is.
    Where two decisions replaced the same one, the later one counts, as it does on a real call."""
    planned: dict[uuid.UUID, uuid.UUID] = {}
    out = []
    for pair in reversed(pairs):
        old, new = await _row(pool, pair["old"]), await _row(pool, pair["new"])
        skip = None
        if pair["new"] is None:
            skip = "the answer does not say which decision it became"
        elif new is None or not new["live"]:
            skip = "the new decision is not there"
        elif old is None or not old["live"]:
            skip = "the old decision is not there"
        elif new["summary"].strip() != pair["said"].strip():
            skip = "the new decision says something else today"
        elif old["superseded_by"]:
            skip = f"already replaced by {old['superseded_by'][:8]}"
        elif old["id"] in planned:
            skip = f"a later call replaced it by {str(planned[old['id']])[:8]}"
        elif await _leads_to(pool, new["id"], old["id"], planned):
            skip = "it would make a circle"
        else:
            planned[old["id"]] = new["id"]
        out.append({"at": pair["at"], "skip": skip,
                    "old": str(old["id"]) if old else pair["old"],
                    "old_summary": old["summary"] if old else "",
                    "handoff": bool(old and old["is_handoff"] == "true"),
                    "new": str(new["id"]) if new else pair["new"],
                    "new_summary": new["summary"] if new else pair["said"]})
    return out[::-1]


async def mark(actions: Actions, rows: list[dict[str, Any]], label: str) -> int:
    """Write the planned ones, all or none, the way record_decision(supersedes=) does."""
    now, count = datetime.now(UTC), 0
    source = _LABEL + label
    async with actions.atomic() as a:
        for r in rows:
            if r["skip"]:
                continue
            old, new = uuid.UUID(r["old"]), uuid.UUID(r["new"])
            because = f"superseded by {r['new'][:8]}: {r['new_summary'][:200]}"
            for oid, name, value in ((old, "superseded_by", r["new"]),
                                     (old, "superseded_because", because),
                                     (new, "supersedes", r["old"])):
                await a.assert_property(oid, name, value, source, now, confidence_for(_EC),
                                        evidence_class=_EC.value)
            count += 1
    return count


async def unmark(actions: Actions, label: str) -> int:
    """Take back everything written under this label: each mark is emptied by a new event, which
    every reader takes for "not replaced". A mark somebody else wrote stays."""
    now, source = datetime.now(UTC), _LABEL + label
    rows = await actions.pool.fetch(
        "SELECT object_id, name FROM current_assertions WHERE source_id=$1 "
        "AND name = ANY($2::text[]) AND value #>> '{}' <> ''", source, list(_MARKS))
    async with actions.atomic() as a:
        for r in rows:
            await a.assert_property(r["object_id"], r["name"], "", source, now,
                                    confidence_for(_EC), evidence_class=_EC.value)
    return sum(r["name"] == "superseded_by" for r in rows)
