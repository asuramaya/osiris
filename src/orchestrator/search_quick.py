"""The search while somebody is still typing.

The full search (compositions `search`) reads the text of every record that matches to rank it,
and looks for misspellings when nothing matches: seconds on a large installation, and a word that
is half typed is always one that matches nothing. This one answers each key press: the last word
may be unfinished, and only the CONSIDERED best matches by grade and age are read and ranked by
their words. It is a first answer, not another opinion: it writes nothing into the search log, and
the page asks the full search as soon as the typing rests."""
from __future__ import annotations

import re
from typing import Any

import asyncpg

from src.orchestrator.compositions import (
    _FTS_FIELDS,
    _GRADE_W,
    _attach_labels,
    _hide_foreign_reflections,
    _name_projects,
)

CONSIDERED = 120
LONGEST = 100       # characters of query read
# an unfinished word shorter than this begins too many words to say anything
_SHORTEST = 3

_SQL = (
    "WITH tq AS (SELECT CASE WHEN $2::text IS NULL THEN websearch_to_tsquery('english', $1) "
    "  WHEN $1 = '' THEN to_tsquery('english', $2) "
    "  ELSE websearch_to_tsquery('english', $1) && to_tsquery('english', $2) END AS v), "
    # which records match is read off the index; their texts are not opened for it
    "best AS MATERIALIZED (SELECT a.id, a.object_id, (" + _GRADE_W + " * "
    "   (1.0 / (1.0 + EXTRACT(epoch FROM (now() - a.observed_at)) / 7776000.0)))::real AS w "
    "  FROM current_assertions a, tq WHERE a.name IN (" + _FTS_FIELDS + ") "
    "   AND to_tsvector('english', a.value #>> '{}') @@ tq.v "
    "  ORDER BY w DESC, a.id DESC LIMIT $3), "
    "ranked AS (SELECT DISTINCT ON (o.id) o.id, o.type, o.canonical, a.name AS field, "
    "   a.value #>> '{}' AS text, a.source_id, a.evidence_class, a.observed_at, "
    "   (ts_rank(to_tsvector('english', a.value #>> '{}'), tq.v, 1) * best.w "
    "    * CASE WHEN EXISTS (SELECT 1 FROM current_assertions h WHERE h.object_id = o.id "
    "       AND h.name = 'is_handoff') THEN 0.5 ELSE 1.0 END)::real AS rank "
    "  FROM best JOIN current_assertions a ON a.id = best.id "
    "  JOIN objects o ON o.id = best.object_id AND o.status = 'active', tq "
    "  ORDER BY o.id, rank DESC), "
    "top AS (SELECT * FROM ranked ORDER BY rank DESC, id LIMIT $4) "
    "SELECT top.*, ts_headline('english', top.text, tq.v, "
    "  'MaxWords=20, MinWords=8, MaxFragments=1') AS snippet FROM top, tq "
    "ORDER BY top.rank DESC, top.id")


def split(q: str) -> tuple[str, str | None]:
    """(the finished words, the last one as "begins with" or None). Quotes, OR and a leading minus
    are the search's own language: whoever writes it means the words as they stand."""
    q = " ".join(q.split())[:LONGEST]
    words = q.split(" ")
    if '"' in q or " or " in f" {q.lower()} " or any(w.startswith("-") for w in words):
        return q, None
    last = words[-1]
    if len(last) < _SHORTEST or not re.fullmatch(r"[^\W_]+", last):
        return q, None
    return " ".join(words[:-1]), f"{last}:*"


async def quick_search(pool: asyncpg.Pool, q: str, limit: int) -> dict[str, Any]:
    """`{hits, q, quick}`; each hit has the fields the full search gives it that a list shows."""
    done, unfinished = split(q)
    rows = await pool.fetch(_SQL, done, unfinished, CONSIDERED, limit)
    hits: list[dict[str, Any]] = [
        {"id": str(r["id"]), "type": r["type"], "canonical": r["canonical"], "field": r["field"],
         "snippet": r["snippet"], "source": r["source_id"], "grade": r["evidence_class"],
         "when": r["observed_at"].isoformat(), "rank": round(float(r["rank"]), 6),
         "via": "lexical"} for r in rows]
    hits = await _hide_foreign_reflections(pool, hits, "console")
    hits = await _name_projects(pool, await _attach_labels(pool, hits))
    return {"hits": hits, "q": q, "quick": True}
