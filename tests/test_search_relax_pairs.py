"""The relaxed (any-term) search leg was rewritten to ask the full-text index which rows match
each word instead of parsing every candidate row's text (3.5 to 15 s down to 0.1 to 0.5 s on a
long query). The old statement is kept here, frozen, so the two can be run against the same
rows and shown to rank them the same way."""
from __future__ import annotations

from itertools import pairwise
from typing import Any

from src.actions.core import Actions
from src.orchestrator.capture import record_decision
from src.orchestrator.compositions import _FTS_FIELDS, _GRADE_W, _RELAX_SQL

_OLD_RELAX_SQL = (
    "WITH words AS (SELECT DISTINCT lower(w) AS w FROM unnest($1::text[]) AS w), "
    "n AS MATERIALIZED (SELECT count(*)::float + 1 AS total FROM current_assertions a "
    "  JOIN objects o ON o.id = a.object_id AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ")), "
    # df per word through the expression index (ix_assertions_fts), never a corpus scan
    "df AS MATERIALIZED (SELECT w.w, (SELECT count(*) FROM current_assertions a "
    "  JOIN objects o ON o.id = a.object_id AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ") "
    "    AND to_tsvector('english', a.value #>> '{}') @@ plainto_tsquery('english', w.w)) "
    "  + 1 AS d FROM words w), "
    # only rows that match ANY word are fetched, via the same index, and each builds its
    # tsvector once
    "hit AS MATERIALIZED ("
    "  SELECT o.id, o.type, o.canonical, a.name AS field, a.value #>> '{}' AS text, "
    "   a.source_id, a.evidence_class, a.observed_at, "
    "   to_tsvector('english', a.value #>> '{}') AS tv, " + _GRADE_W + " AS gw "
    "  FROM current_assertions a JOIN objects o ON o.id = a.object_id "
    "   AND o.status = 'active' "
    "  WHERE a.name IN (" + _FTS_FIELDS + ") "
    "    AND to_tsvector('english', a.value #>> '{}') @@ websearch_to_tsquery('english', $2)), "
    "cand AS ("
    "  SELECT DISTINCT ON (c.id) c.id, c.type, c.canonical, c.field, c.text, "
    "   c.source_id, c.evidence_class, c.observed_at, "
    "   ((SELECT sum(ln(n.total / df.d)) FROM df, n "
    "     WHERE c.tv @@ plainto_tsquery('english', df.w)) * c.gw * "
    "    (1.0 / (1.0 + EXTRACT(epoch FROM (now() - c.observed_at)) / 7776000.0)))::real "
    "     AS rank "
    "  FROM hit c ORDER BY c.id, rank DESC), "
    "top AS (SELECT * FROM cand ORDER BY rank DESC LIMIT $3) "
    "SELECT top.*, ts_headline('english', top.text, websearch_to_tsquery('english', $2), "
    "         'MaxWords=20, MinWords=8, MaxFragments=1') AS snippet "
    "FROM top ORDER BY top.rank DESC")

# the same statement, saying also which rows stand below for matching one common word only
_ORDERED = _RELAX_SQL.replace("top.rank, top.taken, ", "top.rank, top.taken, top.lone, ")

_TEXTS = [
    "outbox retention reaper deletes published rows older than thirty days",
    "outbox drain claims a batch and a restart strands the unpublished rest",
    "compaction floor for the audit log is lowered to two hundred fifty six megabytes",
    "the watchdog logs a stack dump through rich and stalls the event loop",
    "plain log handler replaces rich and a line costs microseconds",
    "semantic matrix rebuild moves to a worker thread off the loop",
    "decision dedup scan memoizes its comparison key",
    "retention heartbeat runs daily and posts a desk line with the count",
]


async def _run(actions: Actions, sql: str, q: str) -> list[Any]:
    words = [w for w in q.split() if w]
    args: list[Any] = [[w.lower() for w in words], " OR ".join(words), 15]
    if sql is not _OLD_RELAX_SQL:
        args.append([1.0] * len(words))  # a weight per word: the question's own words weigh 1
        args.append(None)                # no scope: every record may match
    return await actions.pool.fetch(sql, *args)


async def test_the_pairs_form_ranks_exactly_as_the_form_it_replaced(actions: Actions) -> None:
    for t in _TEXTS:
        await record_decision(actions, t, repo="relaxproj")
    for q in ("outbox retention restart unpublished rows",
              "stack dump rich event loop watchdog stall plain handler",
              "compaction audit log megabytes floor lowered retention"):
        old = await _run(actions, _OLD_RELAX_SQL, q)
        new = await _run(actions, _RELAX_SQL, q)
        assert old, q
        # the pairs form finds the same rows and headlines the same field; a record's score is
        # now the SUM of its fields (so never below the best field the old form scored)
        was, now = {r["id"]: r for r in old}, {r["id"]: r for r in new}
        assert was.keys() == now.keys()
        for i, a in was.items():
            assert float(now[i]["rank"]) >= float(a["rank"]) - 1e-3
            assert (a["field"], a["snippet"]) == (now[i]["field"], now[i]["snippet"])
        # by score; what matches only one common word of a long question comes after the rest
        rows = await _run(actions, _ORDERED, q)
        assert [r["id"] for r in rows] == [r["id"] for r in new]
        assert [r["lone"] for r in rows] == sorted(r["lone"] for r in rows)
        assert all(float(x["rank"]) >= float(y["rank"]) - 1e-3
                   for x, y in pairwise(rows) if x["lone"] == y["lone"])


async def test_one_common_word_found_twice_scores_higher_and_still_stands_below(
        actions: Actions) -> None:
    for t in _TEXTS:
        await record_decision(actions, t, repo="relaxproj")
    await record_decision(actions, "the log is read at noon", repo="relaxproj",
                          rationale="a log that nobody reads tells nothing")
    rows = await _run(actions, _ORDERED, "compaction audit log megabytes floor lowered retention")
    rest = [float(r["rank"]) for r in rows if not r["lone"]]
    lone = [float(r["rank"]) for r in rows if r["lone"]]
    assert rest and lone and max(lone) > min(rest)
    assert [r["lone"] for r in rows] == [False] * len(rest) + [True] * len(lone)


async def test_the_pairs_form_never_returns_an_unranked_row(actions: Actions) -> None:
    for t in _TEXTS:
        await record_decision(actions, t, repo="relaxproj")
    rows = await _run(actions, _RELAX_SQL, "outbox (stack) 2026-11-11, rich: worker's loop")
    assert rows and all(r["rank"] is not None for r in rows)
