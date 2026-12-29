"""The search's vectors in memory: one matrix, read as the database keeps it, and no copies."""
from __future__ import annotations

import tracemalloc
import uuid
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import semantics

np = pytest.importorskip("numpy")
_WIDE = 256


async def _vectors(actions: Actions, model: str, n: int, wide: int = _WIDE) -> None:
    await actions.pool.execute(
        "WITH o AS (INSERT INTO objects (type, canonical) SELECT 'Decision', $1 || i "
        "FROM generate_series(1, $2::int) i RETURNING id) "
        "INSERT INTO search_vectors (object_id, field, model, text_hash, vec) "
        "SELECT id, 'summary', $1, 'h', ARRAY(SELECT (random() - 0.5)::real "
        "  FROM generate_series(1, $3::int) WHERE o.id IS NOT NULL) FROM o", model, n, wide)


async def _build(actions: Actions, model: str) -> tuple[bytes, list[str], Any]:
    try:
        got: tuple[bytes, list[str], Any] = await semantics._build_matrix(actions.pool, model, "f")
        return got
    finally:
        semantics._matrix_cache.clear()


async def test_every_row_has_its_own_id_field_and_numbers(actions: Actions) -> None:
    await _vectors(actions, "one", 2500, 5)
    ids, fields, mat = await _build(actions, "one")
    assert len(ids) == 2500 * 16 and fields == ["summary"] * 2500 and mat.shape == (2500, 5)
    kept = {r["object_id"]: r["vec"] for r in await actions.pool.fetch(
        "SELECT object_id, vec FROM search_vectors WHERE model = 'one'")}
    for i in (0, 999, 1000, 2499):
        row = np.asarray(kept.pop(uuid.UUID(bytes=ids[16 * i:16 * i + 16])), dtype=np.float32)
        assert np.allclose(mat[i], row / np.linalg.norm(row), atol=1e-6)


async def test_rows_written_while_they_are_read_are_kept_too(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _vectors(actions, "two", 40, 4)
    monkeypatch.setattr(semantics, "_AT_ONCE", 3)
    real = semantics.asyncpg.Connection.fetchval

    async def too_few(self: Any, query: str, *args: Any, **kw: Any) -> Any:
        n = await real(self, query, *args, **kw)
        return 10 if "count(*) FROM search_vectors" in query else n

    monkeypatch.setattr(semantics.asyncpg.Connection, "fetchval", too_few)
    ids, fields, mat = await _build(actions, "two")
    assert len(ids) == 40 * 16 and len(fields) == 40 and mat.shape == (40, 4)
    assert np.allclose(np.linalg.norm(mat, axis=1), 1.0)


async def test_building_needs_little_more_than_what_is_kept(actions: Actions) -> None:
    await _vectors(actions, "three", 12000)
    await _build(actions, "three")      # what is loaded once is not counted
    tracemalloc.start()
    try:
        _, _, mat = await _build(actions, "three")
        top = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert top < 2 * mat.nbytes, f"{top >> 20} MB for {mat.nbytes >> 20} MB"


async def test_a_model_without_vectors_closes_the_route(actions: Actions) -> None:
    with pytest.raises(LookupError):
        await _build(actions, "none")
