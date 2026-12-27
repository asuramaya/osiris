"""One search over what the graph search does not cover: threads, decisions and mail.

Read only, bounded (a few of each, a short query), and private like the other pages of the
console: only a page of this console on this machine may read it. Conversations are listed by
the page itself from the sessions Home already holds."""
from __future__ import annotations

import asyncio
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.api.deps import get_pool
from src.api.read_guard import from_this_machine
from src.orchestrator import messages

router = APIRouter()
SHOWN = 6          # hits per kind
LONGEST = 100      # characters of query read
_NAMES = messages.Names()

# the newest are looked at first and the looking stops at the sixth with the words
_THREADS = """
WITH hit AS (
  SELECT t.id FROM (SELECT id, created_at FROM objects WHERE type = 'Thread'
                    ORDER BY created_at DESC OFFSET 0) t,
    LATERAL (SELECT 1 FROM current_assertions a
      WHERE a.object_id = t.id AND a.name IN ('summary', 'corrected_summary')
        AND (a.value #>> '{}') ILIKE $1 ESCAPE '\\' LIMIT 1) said
  LIMIT $2)
SELECT o.id,
  (SELECT value #>> '{}' FROM current_assertions
    WHERE object_id = o.id AND name = 'corrected_summary'
    ORDER BY confidence DESC NULLS LAST, observed_at DESC, id DESC LIMIT 1) AS corrected,
  (SELECT value #>> '{}' FROM current_assertions WHERE object_id = o.id AND name = 'summary'
    ORDER BY confidence DESC NULLS LAST, observed_at DESC, id DESC LIMIT 1) AS summary,
  (SELECT value #>> '{}' FROM current_assertions WHERE object_id = o.id AND name = 'status'
    ORDER BY confidence DESC NULLS LAST, observed_at DESC, id DESC LIMIT 1) AS status,
  (SELECT p.canonical FROM links l JOIN objects p ON p.id = l.to_id
    WHERE l.from_id = o.id AND l.type = 'in_repo' LIMIT 1) AS repo,
  o.created_at
FROM objects o JOIN hit ON hit.id = o.id ORDER BY o.created_at DESC
"""


_DECISIONS = """
WITH hit AS (
  SELECT t.id FROM (SELECT id, created_at FROM objects WHERE type = 'Decision'
                    ORDER BY created_at DESC OFFSET 0) t,
    LATERAL (SELECT 1 FROM current_assertions a
      WHERE a.object_id = t.id AND a.name = 'summary'
        AND (a.value #>> '{}') ILIKE $1 ESCAPE '\\' LIMIT 1) said
  LIMIT $2)
SELECT o.id,
  (SELECT value #>> '{}' FROM current_assertions WHERE object_id = o.id AND name = 'summary'
    ORDER BY confidence DESC NULLS LAST, observed_at DESC, id DESC LIMIT 1) AS summary,
  (SELECT p.canonical FROM links l JOIN objects p ON p.id = l.to_id
    WHERE l.from_id = o.id AND l.type = 'in_repo' LIMIT 1) AS repo,
  o.created_at
FROM objects o JOIN hit ON hit.id = o.id ORDER BY o.created_at DESC
"""


def _guard(request: Request) -> JSONResponse | None:
    h = request.headers
    if from_this_machine(request.client.host if request.client else "", h.get("host"),
                         h.get("origin"), h.get("sec-fetch-site"), h.get("sec-fetch-mode"),
                         h.get("sec-fetch-dest"), page_load_ok=True):
        return None
    return JSONResponse({"ok": False, "detail": "This only works from the console, on the "
                         "machine it runs on."}, status_code=403)


def _title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= 160 else line[:160].rsplit(" ", 1)[0] + "…"


@router.get("/find", response_model=None)
async def find(
    request: Request, q: str = "", p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any] | JSONResponse:
    """`threads`: [{id, title, state: open|closed, project, at}]; `decisions`: [{id, title, project,
    at}] (opened from the graph); `messages`: [{id, text, people, project, at}] (the exchange id
    opens it in Mail). Newest first."""
    if (denied := _guard(request)) is not None:
        return denied
    q = " ".join(q.split())[:LONGEST]
    if len(q) < 2:
        return {"threads": [], "decisions": [], "messages": []}
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    # the three reads do not wait on one another
    rows, decided, mail = await asyncio.gather(
        p.fetch(_THREADS, like, SHOWN), p.fetch(_DECISIONS, like, SHOWN),
        messages.find_exchanges(p, _NAMES, q, limit=SHOWN))
    threads = [{
        "id": str(r["id"]), "title": _title(r["corrected"] or r["summary"] or ""),
        "state": "open" if r["status"] == "open" else "closed",
        "project": str(r["repo"] or "").removeprefix("repo:") or None,
        "at": r["created_at"].isoformat(),
    } for r in rows]
    decisions = [{
        "id": str(r["id"]), "title": _title(r["summary"] or ""),
        "project": str(r["repo"] or "").removeprefix("repo:") or None,
        "at": r["created_at"].isoformat(),
    } for r in decided]
    return {"threads": threads, "decisions": decisions, "messages": mail}
