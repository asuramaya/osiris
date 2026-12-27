"""Work that takes long does not run on the loop that answers the pages."""
from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import graph_layout, work


async def test_new_objects_are_placed_away_from_the_loop(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An install without a worker places its graph in the console: seconds for a few thousand."""
    here, seen = threading.get_ident(), {}
    for name in ("relax", "_relax_projects"):
        real = getattr(graph_layout, name)

        def spy(*a: Any, _real: Any = real, _name: str = name, **k: Any) -> Any:
            seen[_name] = threading.get_ident()
            return _real(*a, **k)

        monkeypatch.setattr(graph_layout, name, spy)
    await actions.create_or_find_object("SoftwareProject", "repo:shed", actor="test")
    await actions.create_or_find_object("Decision", "decision:shed", actor="test")
    while await graph_layout.layout_batch(actions, limit=500):
        pass
    assert set(seen) == {"relax", "_relax_projects"} and here not in seen.values()


def test_the_title_of_a_text_is_worked_out_once(monkeypatch: pytest.MonkeyPatch) -> None:
    work._title_of.cache_clear()
    work._waits_on_you.cache_clear()
    words = f"[thread:{uuid.uuid4()}] The **shed** needs a roof. " + "And much more is said. " * 90
    row = {"summary": words, "owner": None, "created_at": datetime.now(UTC)}
    for _ in range(3):
        assert work._title(row) == "The shed needs a roof"
        work.pile_of(dict(row), {}, set(), datetime.now(UTC))
    assert work._title_of.cache_info().misses == 1 and work._title_of.cache_info().hits == 2
    assert work._waits_on_you.cache_info().misses == 1
    # changed words are another text: the new title shows at once
    assert work._title({**row, "corrected": "The shed has a roof."}) == "The shed has a roof"


async def test_the_titles_of_open_threads_are_worked_out_beside_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    where: list[bool] = []

    def title(_row: dict[str, Any]) -> str:
        where.append(threading.current_thread() is threading.main_thread())
        return "The shed needs a roof"

    async def live(*_a: Any) -> tuple[dict[str, str], set[str]]:
        return {}, set()

    class Pool:
        async def fetch(self, *_a: Any) -> list[dict[str, Any]]:
            return [{"id": "1", "created_at": datetime.now(UTC), "summary": "a roof"}]
    monkeypatch.setattr(work, "_title", title)
    monkeypatch.setattr(work, "_live", live)
    items = await work.read_items(Pool())  # type: ignore[arg-type]
    assert [i["title"] for i in items] == ["The shed needs a roof"] and where == [False]
