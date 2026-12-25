"""What a project's records say about the request at hand, for the first call of a session.

orient shows the newest records. A fact told twenty sessions ago is in none of them, and nothing
tells a session to search for it. This asks the one search with the request's own words and hands
back a few whole records: never more than the rest of the answer, and for a replaced one only the
one that replaced it.

Beside them stand the person's own words, as agents wrote them down."""
from __future__ import annotations

import json
import re
import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

import asyncpg

SHOWN = 5
WHY_CHARS = 300
_LOOKED_AT = 50  # the search cuts its list before it looks at the project, so ask for plenty
_CHAIN = 20      # replacements followed; a circle ends too

_READ = """
SELECT o.id, o.type, o.created_at, a.name, a.value #>> '{}' AS text
FROM objects o JOIN LATERAL (
  SELECT DISTINCT ON (c.name) c.name, c.value FROM current_assertions c
  WHERE c.object_id = o.id
    AND c.name IN ('summary', 'rationale', 'superseded_by', 'status', 'retracted')
  ORDER BY c.name, c.confidence DESC, c.observed_at DESC, c.id DESC) a ON true
WHERE o.id = ANY($1::uuid[]) AND o.status = 'active'
"""


async def _read(pool: asyncpg.Pool, ids: Collection[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in await pool.fetch(_READ, [uuid.UUID(i) for i in ids]):
        row = out.setdefault(str(r["id"]), {"type": r["type"], "at": r["created_at"]})
        row[r["name"]] = r["text"]
    return out


async def _successor(pool: asyncpg.Pool, ref: str) -> str | None:
    """`superseded_by` holds a decision's id: in full, or in old records its beginning."""
    if len(ref) == 36:
        got = await pool.fetchval("SELECT id FROM objects WHERE type='Decision' AND id=$1",
                                  uuid.UUID(ref))
        return str(got) if got else None
    if not re.fullmatch(r"[0-9a-f-]{8,36}", ref):
        return None
    got = await pool.fetch(
        "SELECT id FROM objects WHERE type='Decision' AND id::text LIKE $1 || '%' LIMIT 2", ref)
    return str(got[0]["id"]) if len(got) == 1 else None


def _reason(text: str, snippet: str) -> str:
    """The beginning, or the passage that matched when the beginning does not hold it."""
    if len(text) <= WHY_CHARS:
        return text
    plain = re.sub(r"</?b>", "", snippet)
    start = text.find(plain) if plain else -1
    if start < 0 or start + len(plain) <= WHY_CHARS:
        return text[:WHY_CHARS].rsplit(None, 1)[0] + " ..."
    start = max(0, min(start - 60, len(text) - WHY_CHARS))
    return "... " + text[start:start + WHY_CHARS].strip() + " ..."


async def speaking(
    pool: asyncpg.Pool, asked: str, project: str, *, caller: str | None = None,
) -> list[tuple[str, dict[str, Any], str, str | None]]:
    """Every live record of `project` that speaks to `asked`, best first: (id, what it holds, the
    passage found, the id of the replaced record that matched in its place)."""
    from src.orchestrator.compositions import _fn_search

    if not re.search(r"\w", asked):
        return []
    found = await _fn_search(pool, None, {
        "q": asked, "project": project, "limit": _LOOKED_AT, "caller": caller})
    hits = [h for h in found["hits"] if h["type"] in ("Decision", "Thread")]
    rows = await _read(pool, [h["id"] for h in hits])
    out: dict[str, tuple[str, dict[str, Any], str, str | None]] = {}
    for hit in hits:
        oid, replaced = hit["id"], []
        for _ in range(_CHAIN):
            newer = await _successor(pool, str(rows.get(oid, {}).get("superseded_by") or ""))
            if newer is None or newer in replaced:
                break
            replaced.append(oid)
            oid = newer
            if oid not in rows:
                rows.update(await _read(pool, [oid]))
        row = rows.get(oid)
        if row is not None and not row.get("retracted"):
            out.setdefault(oid, (oid, row, "" if replaced else str(hit.get("snippet") or ""),
                                 replaced[0] if replaced else None))
    return list(out.values())


def matches(
    found: list[tuple[str, dict[str, Any], str, str | None]], project: str, *,
    already: Collection[str] = (), room: int = 4000,
) -> list[dict[str, Any]]:
    """The first SHOWN of them as a reader sees them, in at most `room` characters. `already`:
    short ids the reader is shown anyway."""
    out: list[dict[str, Any]] = []
    used = 0
    for oid, row, passage, replaced in found:
        if oid[:8] in already:
            continue
        said: dict[str, Any] = {
            "id": oid[:8], "summary": str(row.get("summary") or "")[:400],
            "at": row["at"].date().isoformat(), "project": project}
        if why := str(row.get("rationale") or ""):
            said["reason"] = _reason(why, passage)
        if replaced:
            said["replaces"] = replaced[:8]
        if row["type"] == "Thread" and row.get("status"):
            said["status"] = row["status"]
        size = len(json.dumps(said, ensure_ascii=False)) + 2
        if used + size > room or len(out) == SHOWN:
            break
        used += size
        out.append(said)
    return out


# --- what the person said ------------------------------------------------------------------------

# Set on a ruling written through the small profile, where the word means "the person said so".
# Elsewhere a decision without a kind is a ruling too, so the kind alone proves nothing.
SAID = "person_said"
WORDS_ROOM = 3000
# "Where you would ask first, still ask" stood here for permission (delete, publish, pay). Real
# sessions read it as doubt about the wish: they did nothing when the person changed their mind.
WORDS_NOTE = ("The person's words, as agents wrote them down. What the person says now counts "
              "more: if they change one, do it at once and file the new word as a ruling with "
              "supersedes set to the old one's id. An old word is no permission for something "
              "you would normally ask about.")

# A word leaves this list because the person's later word replaced it: not for its age, and not
# because an agent put a choice of its own in its place. What came in from a file has no kind
# `ruling` here, only a claimed one, so it is never read as this person's word.
_STANDING = """
WITH mine AS (
  SELECT DISTINCT o.id, o.created_at FROM objects o
  JOIN links l ON l.from_id = o.id AND l.type = 'in_repo' AND l.to_id = $1
    AND (l.valid_until IS NULL OR l.valid_until > now())
  WHERE o.type = 'Decision' AND o.status = 'active'
    AND (EXISTS (SELECT 1 FROM current_assertions s WHERE s.object_id = o.id
                   AND s.name = 'person_said' AND s.value #>> '{}' = 'true')
      OR EXISTS (SELECT 1 FROM links r WHERE r.from_id = o.id AND r.type = 'ruled_by'
                   AND (r.valid_until IS NULL OR r.valid_until > now())))
    AND NOT EXISTS (SELECT 1 FROM current_assertions s WHERE s.object_id = o.id
                      AND s.name = 'retracted')
    AND NOT EXISTS (
      SELECT 1 FROM current_assertions s
      LEFT JOIN current_assertions k ON k.name = 'kind' AND k.object_id =
        CASE WHEN length(s.value #>> '{}') = 36 THEN (s.value #>> '{}')::uuid END
      WHERE s.object_id = o.id AND s.name = 'superseded_by' AND s.value #>> '{}' <> ''
        AND coalesce(k.value #>> '{}', 'ruling') = 'ruling'))
SELECT m.id, m.created_at,
  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = m.id AND a.name = 'summary'
   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS said,
  (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = m.id
     AND a.name = 'written_harness'
   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS program
FROM mine m ORDER BY m.created_at DESC, m.id
"""


async def mark_said(actions: Any, ids: Collection[str], actor: str) -> list[str]:
    """Of the decisions just written through the small profile, mark the rulings."""
    got = await actions.pool.fetch(
        "SELECT DISTINCT o.id FROM objects o JOIN current_assertions k ON k.object_id = o.id "
        "AND k.name = 'kind' AND k.value #>> '{}' = 'ruling' "
        "WHERE o.type = 'Decision' AND left(o.id::text, 8) = ANY($1::text[])",
        [i[:8] for i in ids])
    for r in got:
        await actions.assert_property(r["id"], SAID, "true", actor, datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")
    return [str(r["id"]) for r in got]


async def standing(pool: asyncpg.Pool, project: str) -> list[dict[str, Any]]:
    """The person's words that still stand in this project, newest first."""
    from src.orchestrator.capture import _resolve_repo

    where = await _resolve_repo(pool, project) if project else None
    if where is None:
        return []
    return [{"id": str(r["id"])[:8], "said": str(r["said"] or ""),
             "at": r["created_at"].date().isoformat(), "by": r["program"] or "unknown program"}
            for r in await pool.fetch(_STANDING, where)]


def words(
    rows: list[dict[str, Any]], first: list[str],
) -> tuple[dict[str, Any] | None, set[str]]:
    """As orient shows them: those in `first` (short ids, best first), then the newest, whole
    lines up to WORDS_ROOM characters, and how many more there are. A line names the day, the
    program that wrote it down and the record's id, in as few characters as it can.
    Also returned: the ids shown."""
    if not rows:
        return None, set()
    place = {ref: n for n, ref in enumerate(first)}
    shown: list[str] = []
    listed: set[str] = set()
    used = len(WORDS_NOTE)
    for row in sorted(rows, key=lambda r: place.get(r["id"], len(place))):
        line = f"{row['at']} {row['by']} [{row['id']}]: {_short(row['said'], 300, row['id'])}"
        size = len(json.dumps(line, ensure_ascii=False)) + 2
        if used + size > WORDS_ROOM:
            break
        used += size
        shown.append(line)
        listed.add(row["id"])
    out: dict[str, Any] = {"note": WORDS_NOTE, "words": shown}
    if len(rows) > len(shown):
        out["more"] = (f"{len(rows) - len(shown)} more: orient with `about`, or search, "
                       "brings up those that speak to your work")
    return out, listed


def _short(text: str, limit: int, ref: str) -> str:
    return text if len(text) <= limit else (
        text[:limit].rsplit(None, 1)[0] + f" ... (recall {ref} for the rest)")


_COMMON = frozenset("about after also always before command each from have into just keep more "
                    "must only please project should that their them there these they this when "
                    "will with your user person says said".split())


def _telling(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[^\W\d_]{4,}", text.lower())} - _COMMON


def may_replace(said: str, own: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Standing words the new one may take the place of: they share at least two telling words and
    a third of the shorter one's. A hint for the writer, never acted on."""
    mine = _telling(said)
    out = []
    for row in rows:
        theirs = _telling(row["said"])
        both = mine & theirs
        if row["id"] != own[:8] and len(both) >= 2 and 3 * len(both) >= min(len(mine), len(theirs)):
            out.append((len(both), {"id": row["id"], "said": _short(row["said"], 200, row["id"])}))
    return [r for _, r in sorted(out, key=lambda x: -x[0])[:2]]
