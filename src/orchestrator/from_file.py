"""What came along from a file, shown in orient, marked.

A record read in with `import-records` is data: it earns no authority here (its handoff is
not a handoff, its promise is not open, see open_format). But a person who moves to another
computer and sees nothing will think the move failed. So orient shows, only when there is
something, one part of its own: the newest handoff the file carries, who the file says wrote it
and when, and how many open promises came with it. It says where it comes from and nothing
about what to do. It is never among the person's words. It goes away once a session takes the
handoff on, or leaves a handoff of its own here after the file was read in."""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg

from src.orchestrator import handoffs, open_format

REASON_CHARS = 400
SUMMARY_CHARS = 160
PROMISES_SHOWN = 3
FROM = "A file read in here with import-records, not written in this project."
SAYS = "It says where the work stood according to whoever wrote it."

_IN_PROJECT = ("EXISTS (SELECT 1 FROM links l WHERE l.from_id=o.id AND l.to_id=$1 "
               "AND l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until > now()))")


def _cut(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    return text[:n].rsplit(None, 1)[0] + " ..."


async def came_from_a_file(pool: asyncpg.Pool, project: uuid.UUID) -> dict[str, Any] | None:
    """The part for orient, or None when nothing came along (or it was taken on)."""
    rows = await pool.fetch(
        "SELECT o.id, o.type, "
        " (SELECT a.observed_at FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='imported_from'"
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS read_in, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='claimed_is_handoff'"
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS is_handoff, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='claimed_status'"
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS claimed_status, "
        " EXISTS (SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name=$2) AS taken_on, "
        # the import itself writes status 'imported'; any other status was set here, by a
        # session that dealt with it (resolved, closed), and it no longer counts as open
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='status'"
        "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS status_here "
        "FROM objects o WHERE o.status='active' AND o.type IN ('Decision', 'Thread') "
        f"AND {_IN_PROJECT} "
        "AND EXISTS (SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
        "   AND a.name='imported_from')", project, handoffs.PICKED_UP)
    if not rows:
        return None
    ids = [r["id"] for r in rows]
    words = {(r["object_id"], r["name"]): (r["text"], r["source_id"], r["observed_at"])
             for r in await pool.fetch(
        "SELECT DISTINCT ON (object_id, name) object_id, name, value #>> '{}' AS text, "
        "source_id, observed_at FROM current_assertions "
        "WHERE object_id = ANY($1::uuid[]) AND name IN ('summary', 'rationale') "
        "ORDER BY object_id, name, confidence DESC, observed_at DESC, id DESC", ids)}
    open_handoffs = sorted(
        (r for r in rows if r["is_handoff"] == "true" and not r["taken_on"]
         and (r["type"] == "Decision" or (r["claimed_status"] == "open"
                                          and r["status_here"] in (None, "imported")))),
        key=lambda r: words.get((r["id"], "summary"), ("", "", r["read_in"]))[2], reverse=True)
    promises = [r for r in rows if r["type"] == "Thread" and r["claimed_status"] == "open"
                and not r["taken_on"] and r["is_handoff"] != "true"
                and r["status_here"] in (None, "imported")]
    out: dict[str, Any] = {"from": FROM, "says": SAYS}
    if open_handoffs:
        top = open_handoffs[0]
        own_since = await pool.fetchval(
            "SELECT 1 FROM objects o JOIN assertions a ON a.object_id=o.id "
            "AND a.name='is_handoff' AND a.value #>> '{}'='true' "
            "WHERE o.type IN ('Decision', 'Thread') AND o.status='active' AND "
            f"{_IN_PROJECT} AND NOT EXISTS (SELECT 1 FROM current_assertions i "
            "  WHERE i.object_id=o.id AND i.name='imported_from') "
            "AND a.observed_at > $2 LIMIT 1", project, top["read_in"])
        if own_since:      # a session here has left its own handoff since: this one is behind
            open_handoffs = []
    if open_handoffs:
        top = open_handoffs[0]
        said, source, when = words.get((top["id"], "summary"), ("", "", None))
        claimed = open_format.claimed(source) if source else None
        reason = words.get((top["id"], "rationale"), ("", "", None))[0]
        out["handoff"] = {
            "id": str(top["id"])[:8], "summary": _cut(said or "", SUMMARY_CHARS),
            **({"reason": _cut(reason, REASON_CHARS)} if reason else {}),
            "written_by_according_to_the_file": claimed[0] if claimed else "someone unnamed",
            **({"at": when.isoformat()} if when else {})}
        if len(open_handoffs) > 1:
            out["more_handoffs"] = len(open_handoffs) - 1
    if promises:
        promises.sort(key=lambda r: str(r["id"]))
        out["open_promises"] = {
            "count": len(promises),
            "first": [{"id": str(r["id"])[:8], "summary": _cut(
                words.get((r["id"], "summary"), ("", "", None))[0] or "", SUMMARY_CHARS)}
                for r in promises[:PROMISES_SHOWN]]}
    return out if ("handoff" in out or "open_promises" in out) else None
