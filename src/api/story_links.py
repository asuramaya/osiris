"""What a thing is linked with, for its story: the groups in words, and one group in full.

Read only. The graph's guesses (`possible_upstream`) are in neither answer."""
from __future__ import annotations

import uuid
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.deps import get_pool
from src.orchestrator.story_thing import GROUP_MAX, linked, one_group

router = APIRouter()


@router.get("/story/links")
async def story_links(
    id: uuid.UUID,
    type: str | None = None,
    dir: str | None = Query(None, pattern="^(in|out)$"),
    p: asyncpg.Pool = Depends(get_pool),
) -> dict[str, Any]:
    """`links`: every group with its number and its newest few. With `type` and `dir`: that one
    group, `n` the number there are and `examples` the newest of them, 500 at most."""
    if await p.fetchval("SELECT 1 FROM objects WHERE id = $1", id) is None:
        raise HTTPException(404, "Nothing is called that.")
    if type and dir:
        return {**await one_group(p, id, type, dir), "most": GROUP_MAX}
    links = await linked(p, id)
    return {"links": links, "links_total": sum(g["n"] for g in links)}
