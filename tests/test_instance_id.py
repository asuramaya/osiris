"""The command line refuses, in one line, when its database and the memory server it would
call are different instances."""
from __future__ import annotations

import pytest
from src import instance_id as iid
from src.actions.core import Actions


def test_same_instance_or_unknown_is_quiet() -> None:
    assert iid.check("1:osiris", "1:osiris", "http://h:8790/mcp") is None
    assert iid.check("1:osiris", None, "http://h:8790/mcp") is None
    assert iid.check(None, "1:osiris", "http://h:8790/mcp") is None


def test_different_instances_say_which_is_which() -> None:
    line = iid.check("111:osiris", "222:other", "http://h:8790/mcp")
    assert line is not None and "\n" not in line
    assert "'osiris' (cluster 111)" in line and "'other' (cluster 222)" in line
    assert "8790" in line


async def test_guard_raises_one_line_and_asks_once(monkeypatch: pytest.MonkeyPatch) -> None:
    iid._cache.clear()
    monkeypatch.setattr(iid, "fetch_server_instance", lambda url, **k: "222:other")

    async def mine() -> str:
        return "111:osiris"

    with pytest.raises(SystemExit) as exc:
        await iid.guard("http://h:1/mcp", mine)
    assert "refusing" in str(exc.value)
    await iid.guard("http://h:1/mcp", mine)  # asked once per process: no second refusal


async def test_instance_id_reads_the_database_itself(actions: Actions) -> None:
    got = await iid.instance_id(actions.pool)
    cluster, db = got.split(":", 1)
    assert cluster.isdigit() and db
