"""A bad day for a small install: what a session or a person is told, in plain words."""
from __future__ import annotations

import asyncio
import errno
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


def test_the_persons_own_words_in_an_error_never_make_it_a_stopped_database() -> None:
    quoted = "connection was closed; connection refused; no space left on device"
    unique = asyncpg.UniqueViolationError(f"duplicate key: ({quoted})")
    value = type("DataError", (asyncpg.InterfaceError, ValueError), {})(f"invalid input: {quoted}")
    for exc in (unique, value, asyncpg.InvalidTextRepresentationError(quoted),
                RuntimeError(quoted), ValueError(quoted)):
        assert down_words.plain("record_decision", exc) is None, type(exc).__name__
    for stopped in (asyncpg.AdminShutdownError("x"), asyncpg.CrashShutdownError("x")):
        assert "stopped" in (down_words.plain("record_decision", stopped) or "")
    assert "disk is full" in (down_words.plain("settle", OSError(errno.ENOSPC, "x")) or "")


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


def test_the_disk_warning_comes_under_two_gb_or_five_percent_whichever_is_smaller() -> None:
    from src.orchestrator.disk_warning import GB, warning

    assert warning(500 * GB, 1000 * GB) is None                 # plenty
    assert warning(int(1.9 * GB), 1000 * GB) and "nearly full" in str(warning(GB, 1000 * GB))
    assert warning(int(2.1 * GB), 1000 * GB) is None            # 2 GB is the smaller limit here
    assert warning(int(4 * GB), 40 * GB) is None               # 5 % of 40 GB is 2 GB: 4 is fine
    assert warning(int(1.5 * GB), 40 * GB) is not None
    assert warning(int(0.5 * GB), 8 * GB) is None               # 5 % of 8 GB is 0.4 GB: 0.5 is fine
    assert warning(int(0.3 * GB), 8 * GB) is not None
    assert warning(-1, 10 * GB) is None and warning(5, 0) is None   # unreadable: no guess
    text = str(warning(GB // 2, 1000 * GB))
    assert "0.5 GB free of 1000 GB" in text and "docker system df" in text
    assert "50 MB free" in str(warning(50 * 1024 ** 2, 1000 * GB))


def test_the_backup_status_line_and_the_first_day_page_carry_the_warning(
        tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    from src import installer

    monkeypatch.setattr("src.orchestrator.disk_warning.current", lambda: "The disk is nearly full.")
    env = installer.Env(home=Path(tmp_path), repo=Path(tmp_path))
    said: list[str] = []
    installer.backup_status(env, said.append)
    assert said[0] == "The disk is nearly full."
    js = (Path(__file__).resolve().parent.parent / "src/ui/static/firstday.js").read_text()
    assert "FIRSTDAY.data.disk" in js and "role=\"alert\"" in js


def test_the_warning_measures_the_folder_docker_reports_and_says_which_disk(
        tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    from collections import namedtuple

    from src.orchestrator import disk_warning as dw

    usage = namedtuple("usage", "total used free")
    seen: list[str] = []

    def fake_usage(path: str) -> Any:
        seen.append(str(path))
        return usage(100 * dw.GB, 99 * dw.GB, dw.GB // 2) if str(path) == str(tmp_path) \
            else usage(1000 * dw.GB, 10 * dw.GB, 990 * dw.GB)         # the root has room

    def fake_run(cmd: Any, **kw: Any) -> Any:
        assert kw.get("timeout") == dw.ASK_LIMIT_SECS and cmd[:2] == ["docker", "info"]
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{tmp_path}\n", stderr="")

    monkeypatch.setattr(dw, "_asked", (-1e12, None))
    monkeypatch.setattr(dw.subprocess, "run", fake_run)
    monkeypatch.setattr(dw.shutil, "disk_usage", fake_usage)
    said = dw.current()
    assert said is not None and "holds Docker's data" in said and str(tmp_path) in said
    # asked once an hour, not every time
    monkeypatch.setattr(dw.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert dw.current() == said


def test_without_an_answer_from_docker_the_root_is_measured_and_named_as_such(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from src.orchestrator import disk_warning as dw

    def hang(cmd: Any, **kw: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(dw, "_asked", (-1e12, None))
    monkeypatch.setattr(dw.subprocess, "run", hang)
    monkeypatch.setattr("src.orchestrator.disk_brake.disk_usage",
                        lambda: (dw.GB // 4, 500 * dw.GB))
    said = dw.current()
    assert said is not None and "this computer runs from" in said
    assert dw.docker_root() is None                         # and the failure is remembered
    monkeypatch.setattr("src.orchestrator.disk_brake.disk_usage",
                        lambda: (400 * dw.GB, 500 * dw.GB))
    assert dw.current() is None
