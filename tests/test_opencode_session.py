"""OpenCode's running tool call names its session and its model. Rows as OpenCode 1.18.3 wrote."""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from src.ingest.harness import opencode_sqlite as oc
from src.ingest.harness.crush_sqlite import CallingSession
from src.orchestrator import model_now as mod

NOW = 1_798_175_324
A, B = "ses_aaaaaaaa1ffe26iC3mlr7Xoizn", "ses_bbbbbbbb2ffe26iC3mlr7Xoizn"


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(mod, "_found", {})
    (tmp_path / "opencode").mkdir()
    conn = sqlite3.connect(tmp_path / "opencode" / "opencode.db")
    conn.executescript(
        "CREATE TABLE session (id TEXT PRIMARY KEY);"
        "CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT);"
        "CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT, time_updated INTEGER, "
        "data TEXT);")
    conn.executemany("INSERT INTO session VALUES (?)", [(A,), (B,)])
    conn.commit()
    return conn


def _call(conn: sqlite3.Connection, session: str, n: str, tool: str, *, status: str = "running",
          at: int = NOW, **args: str) -> None:
    conn.execute("INSERT OR REPLACE INTO part VALUES (?,?,?,?)", (n, session, at * 1000, json.dumps(
        {"type": "tool", "tool": f"osiris_{tool}", "state": {"status": status, "input": args}})))
    conn.commit()


def _turn(conn: sqlite3.Connection, n: str, model: str) -> None:
    conn.execute("INSERT INTO message VALUES (?,?,?)", (n, A, json.dumps(
        {"role": "assistant", "modelID": model, "providerID": "p",
         "time": {"created": NOW * 1000}})))
    conn.commit()


def test_the_running_mount_names_its_session(db: sqlite3.Connection, tmp_path: Path) -> None:
    assert oc.calling_session("/w", now=NOW) == CallingSession(None, 0)
    _call(db, A, "1", "mount", cwd="/w")
    _call(db, B, "2", "mount", cwd="/w", status="completed")
    _call(db, B, "3", "mount", cwd="/elsewhere")
    assert oc.calling_session("/w", now=NOW).anchor == str(tmp_path / "opencode" / A)
    assert oc.calling_session("/w", now=NOW + 3600).anchor is None  # left by one that died
    _call(db, B, "4", "mount", cwd="/w")
    assert oc.calling_session("/w", now=NOW) == CallingSession(None, 2)


def test_any_other_call_is_told_by_its_exact_arguments(db: sqlite3.Connection) -> None:
    _call(db, A, "1", "recall", ref="abc")
    dirs = [str(oc.data_dir())]
    assert oc.session_asking(dirs, "recall", {"ref": "abc"}, now=NOW).rivals == 1
    assert oc.session_asking(dirs, "recall", {"ref": "abd"}, now=NOW).rivals == 0


def test_only_an_anchor_finds_a_session(db: sqlite3.Connection) -> None:
    found = oc.OpenCodeSqliteAdapter()
    at = found.discover(cwd="/w", job_dir=str(oc.data_dir() / A))
    assert at is not None and at.anchor_sid == "aaaaaaaa" and at.anchored
    assert found.discover(cwd="/w", job_dir=None) is None
    assert found.discover(cwd="/w", job_dir=str(oc.data_dir() / "ses_unknown")) is None
    assert list(found.enumerate()) == []


async def test_the_model_is_the_calling_turns(db: sqlite3.Connection) -> None:
    opened = datetime.fromtimestamp(NOW + 60, tz=UTC)
    _turn(db, "m1", "one")
    assert await mod.model_now(str(oc.data_dir() / A), "/w", connected=opened) == "one"
    _turn(db, "m2", "two")
    assert await mod.model_now(str(oc.data_dir() / A), "/w", connected=opened) == "two"
