"""What the picture of everything does not draw the table shows: the same things it counted."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.actions.core import Actions
from src.orchestrator import global_map
from src.orchestrator.compositions import run_spec


async def _titles(actions: Actions, **scope: Any) -> list[str]:
    spec = {"op": "select", "scope": {"limit": 50, "exclude_types": ["Type"], "direction": "desc",
                                      **scope}}
    got = await run_spec(actions.pool, spec)
    return sorted(i["canonical"] for i in got["items"])


async def test_the_table_lists_what_was_counted_beside_the_map(actions: Actions) -> None:
    repo = await actions.create_or_find_object("SoftwareProject", "repo:garden", "t")
    for canonical, project in (("thread:lost", None), ("thread:oil lost", None),
                               ("thread:filed", "garden")):
        one = await actions.create_or_find_object("Thread", canonical, "t")
        await actions.assert_property(one, "summary", canonical, "t", datetime.now(UTC), 0.9)
        if project:
            await actions.assert_property(one, "project", project, "t", datetime.now(UTC), 0.9)
    note = await actions.create_or_find_object("Message", "message:9", "cron:housekeeping")
    await actions.assert_property(note, "summary", "A note", "t", datetime.now(UTC), 0.9)
    counted = await global_map.count(actions.pool)
    for sort in ("made", "moved", "kind", None):
        extra = {"sort": sort} if sort else {}
        lost = await _titles(actions, apart="unfiled", **extra)
        assert lost == ["thread:lost", "thread:oil lost"]
        assert await _titles(actions, apart="upkeep", **extra) == ["message:9"]
    assert sum(s.total[-1] for s in counted.unfiled.values()) == 2
    assert await _titles(actions, apart="unfiled", sort="made", q="oil") == ["thread:oil lost"]
    assert repo is not None and "thread:filed" in await _titles(actions, sort="made")
    assert "thread:filed" in await _titles(actions, sort="made", apart="something else")
