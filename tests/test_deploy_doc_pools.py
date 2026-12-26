"""The connection-envelope section of docs/DEPLOY.md quotes pool sizes and arithmetic;
this keeps those numbers tied to the settings and to pg_autotune's derivation, so a
change to either one cannot leave the doc quoting the old value (it did once: the doc
cited 20 and 16 long after the defaults became 8 and 4)."""
from __future__ import annotations

import inspect
import re
from pathlib import Path

from src.config.settings import Settings
from src.orchestrator.pg_autotune import compute_recommended

_DOC = (Path(__file__).resolve().parent.parent / "docs" / "DEPLOY.md").read_text()
_SECTION = _DOC.split("## The connection envelope at scale", 1)[1].split("\n## ", 1)[0]
_FIELD = {"osiris-mcp": "osiris_mcp_pool_size", "osiris-worker": "osiris_worker_pool_size",
          "osiris-console": "osiris_api_pool_size", "osiris-manager": "osiris_manager_pool_size"}
_RESERVED = 3  # Postgres superuser_reserved_connections, as the doc states


def _default(field: str) -> int:
    value = Settings.model_fields[field].default
    assert isinstance(value, int)
    return value


def _doc_pools() -> dict[str, int]:
    rows = re.findall(r"^\| `(osiris-[a-z]+)` (?:\(api\) )?\| (\d+) \|", _SECTION, flags=re.M)
    return {name: int(n) for name, n in rows}


def _budget() -> int:
    return sum(_default(f) for f in _FIELD.values())


def _max_connections() -> int:
    headroom = inspect.signature(compute_recommended).parameters["headroom_target"].default
    return _budget() + int(headroom)


def test_pool_table_matches_the_settings_defaults() -> None:
    assert _doc_pools() == {name: _default(f) for name, f in _FIELD.items()}


def test_fixed_budget_and_max_connections_match() -> None:
    m = re.search(r"\| \*\*Fixed budget\*\* \| \*\*(\d+) / (\d+)\*\* \|", _SECTION)
    assert m, "the fixed-budget row is missing"
    assert (int(m.group(1)), int(m.group(2))) == (_budget(), _max_connections())
    assert f"`max_connections = {_max_connections()}`" in _SECTION


def test_headroom_is_max_minus_budget_minus_reserved() -> None:
    m = re.search(r"\*\*(\d+) connections of headroom\*\*", _SECTION)
    assert m
    assert int(m.group(1)) == _max_connections() - _budget() - _RESERVED
