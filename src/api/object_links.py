"""What an object is linked to, grouped by link and direction, newest first.

One read for the detail panel: it replaces the whole one-hop graph (every neighbour, unsorted,
no dates) with each group's count and its newest few. The page asks again for one group's
full list when the reader chooses "show all". Read-only."""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.deps import get_pool
from src.ontology.labels import fetch_label_props, resolve_label

router = APIRouter()
_ALL_CAP = 500  # one group asked for in full is still bounded; the answer says if it was cut


@router.get("/objects/{object_id}/links")
async def object_links(
    object_id: uuid.UUID,
    link: str | None = None,
    dir: str | None = Query(None, pattern="^(in|out)$"),
    limit: int = Query(5, ge=0, le=_ALL_CAP),
    p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any]:
    """`groups`: [{link, dir ("out" = this object points at them), count, items: [{id, type, label,
    at}]}] with the newest `limit` items each (0 = as many as allowed). `link` and `dir` narrow
    it to one group. `at` is when the other object was first recorded. `self` has this object's
    own `at`."""
    me = await p.fetchrow("SELECT created_at FROM objects WHERE id=$1", object_id)
    if me is None:
        raise HTTPException(404, "object not found")
    keep = limit or _ALL_CAP
    rows = await p.fetch(
        """
        WITH l AS (
          SELECT type AS link, CASE WHEN from_id=$1 THEN 'out' ELSE 'in' END AS dir,
                 CASE WHEN from_id=$1 THEN to_id ELSE from_id END AS other
          FROM links WHERE (from_id=$1 OR to_id=$1)
            AND (valid_until IS NULL OR valid_until > now())
            AND ($2::text IS NULL OR type=$2)
            AND ($3::text IS NULL OR (CASE WHEN from_id=$1 THEN 'out' ELSE 'in' END)=$3)
        ), j AS (
          SELECT l.link, l.dir, o.id, o.type, o.canonical, o.created_at,
                 row_number() OVER (PARTITION BY l.link, l.dir
                                    ORDER BY o.created_at DESC, o.id) AS n,
                 count(*) OVER (PARTITION BY l.link, l.dir) AS total
          FROM l JOIN objects o ON o.id = l.other
        )
        SELECT * FROM j WHERE n <= $4 ORDER BY total DESC, link, dir, n
        """,
        object_id, link, dir, keep,
    )
    labels = await fetch_label_props(p, [r["id"] for r in rows])
    # a commit is named by its subject, which the shared label rule does not carry
    subjects = {r["object_id"]: r["v"] for r in await p.fetch(
        "SELECT DISTINCT ON (object_id) object_id, value #>> '{}' AS v FROM current_assertions "
        "WHERE name='subject' AND object_id = ANY($1::uuid[]) "
        "ORDER BY object_id, confidence DESC NULLS LAST, observed_at DESC, id DESC",
        [r["id"] for r in rows if r["type"] == "Commit"])}
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        g = groups.setdefault((r["link"], r["dir"]), {
            "link": r["link"], "dir": r["dir"], "count": r["total"], "items": []})
        g["items"].append({
            "id": str(r["id"]), "type": r["type"], "at": r["created_at"].isoformat(),
            "label": subjects.get(r["id"])
            or resolve_label(r["type"], labels.get(r["id"], {}), r["canonical"]).label})
    return {"self": {"at": me["created_at"].isoformat()}, "groups": list(groups.values())}
