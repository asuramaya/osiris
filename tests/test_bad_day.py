"""A bad day for a small install: what a session or a person is told, in plain words."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.db import down_words
from src.orchestrator.agents import AgentIdentity


def test_a_database_that_stopped_is_told_in_plain_words_and_other_errors_are_not() -> None:
    for exc in (asyncpg.ConnectionDoesNotExistError("connection was closed in the middle of "
                                                    "operation"),
                asyncpg.InterfaceError("cannot call Transaction.__aexit__(): the underlying "
                                       "connection is closed"),
                asyncpg.CannotConnectNowError("the database system is starting up")):
        wrapped = RuntimeError("Error executing tool settle")
        wrapped.__cause__ = exc
        saved = down_words.plain("settle", wrapped)
        assert saved is not None and "run the same call again" in saved.lower()
        assert "not saved twice" in saved
        read = down_words.plain("orient", wrapped)
        assert read is not None and "Nothing was changed" in read
        assert "Transaction" not in saved and "asyncpg" not in saved
        sent = down_words.plain("send", wrapped)      # a repeat would send it twice
        assert sent is not None and "look whether" in sent and "not saved twice" not in sent
    assert down_words.plain("settle", ValueError("a summary is needed")) is None
    assert down_words.plain("settle", asyncpg.UniqueViolationError("duplicate key")) is None


def test_a_refused_connection_counts_only_when_the_database_refused_it() -> None:
    # raised inside a module of the driver, the way a refused connect reaches us
    driver: dict[str, Any] = {"__name__": "asyncpg.connect_utils"}
    exec("def connect():\n    raise ConnectionRefusedError(111, 'Connection refused')", driver)
    try:
        driver["connect"]()
    except OSError as exc:
        assert "stopped" in (down_words.plain("settle", exc) or "")
    for other in (ConnectionRefusedError(111, "Connection refused"),        # the queue, say
                  RuntimeError("Connection closed by server.")):
        assert down_words.plain("launch", other) is None


async def test_a_database_that_is_down_at_the_first_call_does_not_end_the_daily_pruning(
        monkeypatch: pytest.MonkeyPatch) -> None:
    async def down() -> Any:
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(srv, "_small_retention_asked", False)
    monkeypatch.setattr(srv, "_pool_get", down)
    await srv._ensure_small_retention()               # says nothing, costs nothing
    assert srv._small_retention_asked is False        # and the next call asks again


def _as(agent: str, project: str = "widget") -> Any:
    live = SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name="x")))
    request = SimpleNamespace(headers={"mcp-session-id": agent})
    ctx = SimpleNamespace(session=live,
                          request_context=SimpleNamespace(request=request, session=live))
    srv._agents[f"sid:{agent}"] = AgentIdentity(
        agent_id=agent, session=agent, project=project, model=None, cwd=None)
    return ctx


async def test_running_a_settle_again_after_a_stop_does_not_save_anything_twice(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(srv, "_pool", actions.pool)
    monkeypatch.setattr(srv, "_agents", {})
    six = [{"kind": "choice", "summary": f"Bad day decision {n}", "rationale": "x"}
           for n in range(6)]
    await srv.settle(decisions=six[:5], ctx=_as("agent:aa000001"))     # the stop left five
    again = await srv.settle(decisions=six, ctx=_as("agent:aa000001"))  # the repeat of all six
    assert len(again["accepted"]["decisions"]) == 6
    n = await actions.pool.fetchval(
        "SELECT count(DISTINCT object_id) FROM current_assertions WHERE name='summary' "
        "AND value #>> '{}' LIKE 'Bad day decision %'")
    assert n == 6                                                      # six, not eleven
    await asyncio.sleep(0)


def test_nobody_answering_at_the_memory_servers_address_says_what_to_run(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from src import cli

    monkeypatch.setattr("src.missing.small_install", lambda: True)
    line = cli._mcp_error_line(
        "osiris search", "unhandled errors in a TaskGroup (1 sub-exception)")
    assert "memory server is not running" in line and "./osiris setup --yes" in line
    assert "TaskGroup" not in line and "systemctl" not in line


def test_a_full_disk_is_said_in_plain_words_for_a_read_and_a_write() -> None:
    exc = asyncpg.DiskFullError('could not extend file "base/16384/16623": No space left on '
                                "device")
    for tool in ("settle", "orient"):
        words = down_words.plain(tool, RuntimeError("wrapped"))
        assert words is None                              # an unrelated error stays untouched
        wrapped = RuntimeError(f"Error executing tool {tool}")
        wrapped.__cause__ = exc
        said = down_words.plain(tool, wrapped)
        assert said is not None and "disk is full" in said and "base/16384" not in said
        assert "docker system df" in said
