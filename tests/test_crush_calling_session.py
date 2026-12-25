"""Which Crush session is asking: read from its own unanswered mount call, never guessed.

The rows have the shape a real Crush 0.85.0 wrote (parts JSON, epoch seconds): the tool call is
saved before the tool runs, the answer in a later `tool` message."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from src.ingest.harness import crush_sqlite
from src.ingest.harness.crush_sqlite import (
    CallingSession,
    CrushSqliteAdapter,
    calling_session,
    session_asking,
)

NOW = 1_798_172_856


@pytest.fixture(autouse=True)
def _no_real_projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crush_sqlite, "_PROJECTS_JSON", tmp_path / "projects.json")


def _db(folder: Path) -> sqlite3.Connection:
    (folder / ".crush").mkdir(parents=True)
    conn = sqlite3.connect(folder / ".crush" / "crush.db")
    conn.executescript(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, created_at INTEGER, updated_at INTEGER);"
        "CREATE TABLE messages (id TEXT PRIMARY KEY, session_id TEXT, role TEXT, parts TEXT, "
        "created_at INTEGER);")
    return conn


def _call(conn: sqlite3.Connection, session: str, call: str, cwd: str, *,
          at: int = NOW, name: str = "mcp_osiris_mount") -> None:
    parts = [{"type": "tool_call", "data": {
        "id": call, "name": name, "input": json.dumps({"cwd": cwd}), "finished": True}},
        {"type": "finish", "data": {"reason": "tool_use", "time": at}}]
    conn.execute("INSERT OR IGNORE INTO sessions VALUES (?,?,?)", (session, at, at))
    conn.execute("INSERT INTO messages VALUES (?,?,?,?,?)",
                 (f"m-{call}", session, "assistant", json.dumps(parts), at))
    conn.commit()


def _answer(conn: sqlite3.Connection, session: str, call: str) -> None:
    parts = [{"type": "tool_result", "data": {"tool_call_id": call, "content": "{}"}}]
    conn.execute("INSERT INTO messages VALUES (?,?,?,?,?)",
                 (f"r-{call}", session, "tool", json.dumps(parts), NOW))
    conn.commit()


A, B = "aaaaaaaa-1111-4111-8111-111111111111", "bbbbbbbb-2222-4222-8222-222222222222"


def test_the_open_call_names_its_session_not_the_most_recent_one(tmp_path: Path) -> None:
    conn = _db(tmp_path)
    _call(conn, A, "c1", str(tmp_path))
    _call(conn, B, "c2", str(tmp_path), at=NOW + 5)
    _answer(conn, B, "c2")
    got = calling_session(str(tmp_path), now=NOW + 6)
    assert got.anchor == str(tmp_path / ".crush" / A)
    # and the anchor is one the transcript reader takes as this session's own record
    found = CrushSqliteAdapter().discover(cwd=str(tmp_path), job_dir=got.anchor)
    assert found is not None
    assert (found.session_id, found.anchored) == (A, True)


def test_two_sessions_asking_at_once_are_never_told_apart_by_luck(tmp_path: Path) -> None:
    conn = _db(tmp_path)
    _call(conn, A, "c1", str(tmp_path))
    _call(conn, B, "c2", str(tmp_path), at=NOW + 30)
    got = calling_session(str(tmp_path), now=NOW + 31)
    assert (got.anchor, got.rivals) == (None, 2)


@pytest.mark.parametrize("other", [
    {"name": "mcp_osiris_orient"}, {"name": "bash"}, {"at": NOW - 3600}])
def test_only_a_fresh_mount_call_counts(tmp_path: Path, other: dict[str, object]) -> None:
    conn = _db(tmp_path)
    _call(conn, A, "c1", str(tmp_path), **other)  # type: ignore[arg-type]
    assert calling_session(str(tmp_path), now=NOW).anchor is None


def test_the_folder_it_named_must_be_the_folder_being_mounted(tmp_path: Path) -> None:
    conn = _db(tmp_path)
    _call(conn, A, "c1", "/somewhere/else")
    assert calling_session(str(tmp_path), now=NOW).anchor is None


def test_a_subfolder_finds_the_data_at_the_top_of_the_project(tmp_path: Path) -> None:
    sub = tmp_path / "src" / "deep"
    conn = _db(tmp_path)
    _call(conn, A, "c1", str(sub))
    assert calling_session(str(sub), now=NOW).anchor == str(tmp_path / ".crush" / A)


def test_no_crush_here_is_simply_nobody(tmp_path: Path) -> None:
    assert calling_session(str(tmp_path)).rivals == 0
    assert calling_session(None).anchor is None


def test_any_other_call_is_told_by_its_exact_arguments(tmp_path: Path) -> None:
    conn = _db(tmp_path)
    data = [str(tmp_path / ".crush")]
    _call(conn, A, "c1", "/one", name="mcp_osiris_orient")
    _call(conn, B, "c2", "/two", name="mcp_osiris_orient")
    got = session_asking(data, "orient", {"cwd": "/two"}, now=NOW)
    assert got.anchor == str(tmp_path / ".crush" / B)
    assert session_asking(data, "recall", {"cwd": "/two"}, now=NOW).anchor is None
    _call(conn, A, "c3", "/two", name="mcp_osiris_orient")  # both ask the same: nobody is picked
    assert session_asking(data, "orient", {"cwd": "/two"}, now=NOW) == CallingSession(None, 2)
    _answer(conn, B, "c2")
    assert session_asking(data, "orient", {"cwd": "/two"}, now=NOW).anchor == str(
        tmp_path / ".crush" / A)


def test_a_project_inside_a_claude_job_keeps_its_own_sessions(tmp_path: Path) -> None:
    """The folder names a Claude Code job; the two Crush sessions in it are two others."""
    from src.ingest.sessions import _job_id
    from src.mcp_server import _infer_harness
    from src.orchestrator.agents import resolve_identity

    project = tmp_path / ".claude" / "jobs" / "c0ffee00" / "tmp" / "widget"
    conn = _db(project)
    names = []
    for n, session in enumerate((A, B)):
        _call(conn, session, f"c{n}", str(project))
        anchor = calling_session(str(project), now=NOW).anchor
        assert anchor is not None
        names.append(resolve_identity(cwd=str(project), job_dir=anchor).agent_id)
        assert _infer_harness(str(project), anchor, "crush") == "crush"
        _answer(conn, session, f"c{n}")
    assert names == ["agent:aaaaaaaa", "agent:bbbbbbbb"]
    # OpenCode and Codex the same; and the job itself is still the job
    inside = str(project.parent)
    assert _job_id(f"{inside}/opencode/ses_12345678rest") == "12345678"
    codex = "/codex/01a2abc0-b4f9-7e12-b3bc-977f5fa56d17/jobs/977f5fa5"
    assert _job_id(codex) == "977f5fa5"
    assert _infer_harness(str(project), codex, "codex") == "codex"
    dsh = f"{inside}/.dsh/sessions/widget/session-12121212-3333-4333-8333-333333333333"
    assert _job_id(dsh) == "12121212"
    assert _job_id(inside) == "c0ffee00"
    assert _infer_harness(str(project), inside, "claude-code") == "claude-code"
