"""An entry carries the program and model that wrote it, and nobody else takes the credit."""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from src import mcp_server as srv
from src.actions.core import Actions
from src.ingest.harness import crush_sqlite
from src.orchestrator.capture import open_thread, record_decision
from src.orchestrator.recall import recall
from src.orchestrator.writer import Writer, current_writer


@pytest.fixture(autouse=True)
def _nobody_writing() -> Iterator[None]:
    token = current_writer.set(None)
    yield
    current_writer.reset(token)


async def test_recall_says_which_program_and_model_wrote_it(actions: Actions) -> None:
    current_writer.set(Writer("agent:c0000001", "crush", "glm-5.2"))
    did = await record_decision(actions, "Exports use UTC names", repo="widget",
                                source="agent:c0000001")
    tid = await open_thread(actions, "Write the export", kind="task", repo="widget",
                            source="agent:c0000001")
    for ref in (did, tid):
        got = await recall(actions.pool, str(ref))
        assert got["written_by"] == {"agent": "agent:c0000001", "harness": "crush",
                                     "model": "glm-5.2", "at": got["written_by"]["at"]}
        assert "written_harness" not in got


async def test_restating_an_entry_does_not_take_the_credit(actions: Actions) -> None:
    current_writer.set(Writer("agent:c0000001", "crush", "glm-5.2"))
    did = await record_decision(actions, "Exports use UTC names", repo="widget",
                                source="agent:c0000001")
    current_writer.set(Writer("agent:c0000002", "claude-code", "some-model"))
    again = await record_decision(actions, "Exports use UTC names", repo="widget",
                                  source="agent:c0000002")
    assert again == did
    by = (await recall(actions.pool, str(did)))["written_by"]
    assert (by["agent"], by["harness"], by["model"]) == ("agent:c0000001", "crush", "glm-5.2")


async def test_a_write_in_another_name_records_no_program(actions: Actions) -> None:
    current_writer.set(Writer("agent:c0000001", "crush", "glm-5.2"))
    did = await record_decision(actions, "Mined later", repo="widget", source="miner:x")
    by = (await recall(actions.pool, str(did)))["written_by"]
    assert (by["agent"], by["harness"], by["model"]) == ("miner:x", None, None)


def _ctx(name: str, session: str = "s-1") -> Any:
    request = SimpleNamespace(headers={"mcp-session-id": session})
    live = SimpleNamespace(client_params=SimpleNamespace(clientInfo=SimpleNamespace(name=name)))
    return SimpleNamespace(request_context=SimpleNamespace(request=request, session=live),
                           session=live)


def test_an_unknown_program_is_filed_under_its_own_name() -> None:
    assert srv._client_name(_ctx("Some-Agent")) == "some-agent"
    assert srv._client_name(_ctx("mcp")) is None  # the plain library names no program
    assert srv._client_name(_ctx("x" * 60)) is None
    assert srv._client_name(None) is None
    assert srv._infer_harness("/w", None, "some-agent") == "some-agent"
    # an anchor's own shape still wins over what the program calls itself
    assert srv._infer_harness("/w", "/w/.crush/abc", "some-agent") == "crush"


async def test_a_crush_session_mounts_with_only_its_folder(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(crush_sqlite, "_PROJECTS_JSON", tmp_path / "none.json")
    monkeypatch.setattr(srv, "_pool", actions.pool)
    folder = tmp_path / "widget"
    (folder / ".crush").mkdir(parents=True)
    sid, now = "abcdef12-0000-4000-8000-000000000000", int(time.time())
    conn = sqlite3.connect(folder / ".crush" / "crush.db")
    conn.executescript(
        "CREATE TABLE sessions (id TEXT, created_at INTEGER, updated_at INTEGER);"
        "CREATE TABLE messages (id TEXT, session_id TEXT, role TEXT, parts TEXT, model TEXT, "
        "provider TEXT, is_summary_message INTEGER DEFAULT 0, created_at INTEGER, "
        "finished_at INTEGER, updated_at INTEGER);")
    conn.execute("INSERT INTO sessions VALUES (?,?,?)", (sid, now, now))
    conn.execute(
        "INSERT INTO messages (id, session_id, role, parts, model, provider, created_at) "
        "VALUES ('m', ?, 'assistant', ?, 'glm-5.2', 'x', ?)",
        (sid, json.dumps([{"type": "tool_call", "data": {
            "id": "c", "name": "mcp_osiris_mount",
            "input": json.dumps({"cwd": str(folder)})}}]), now))
    conn.commit()
    ctx = _ctx("crush", "s-crush")
    srv._note_connection(ctx)
    out = await srv.mount(cwd=str(folder), ctx=ctx)
    assert out["agent"] == "agent:abcdef12"
    assert out["model"] == "glm-5.2"  # read from Crush's record; the call named none
    promise = await srv.open_thread("Write the export", kind="obligation", repo="widget",
                                    ctx=ctx)
    by = (await recall(actions.pool, promise["id"]))["written_by"]
    assert (by["agent"], by["harness"], by["model"]) == ("agent:abcdef12", "crush", "glm-5.2")

    # the person switches the model in the middle of the session: nothing mounts again
    conn.execute("INSERT INTO messages (id, session_id, role, parts, model, provider, created_at)"
                 " VALUES ('m2', ?, 'assistant', '[]', 'other-model', 'x', ?)", (sid, now + 1))
    conn.commit()
    later = await srv.record_decision("Exports use UTC names", repo="widget", ctx=ctx)
    assert (await recall(actions.pool, later["id"]))["written_by"]["model"] == "other-model"

    # its record can no longer be read: unknown, and not the model seen at mount
    conn.execute("DROP TABLE messages")
    conn.commit()
    blind = await srv.record_decision("Exports are gzipped", repo="widget", ctx=ctx)
    assert (await recall(actions.pool, blind["id"]))["written_by"]["model"] == "unknown"


async def test_orient_shows_decisions_before_the_saved_views_exist(actions: Actions) -> None:
    await actions.pool.execute("DELETE FROM compositions WHERE name='project-briefing'")
    await record_decision(actions, "Exports use UTC names", repo="widget", source="agent:c1")
    out = await srv._project_briefing(actions.pool, "widget", {"agent:c2"})
    assert out is not None
    assert [d["summary"] for d in out["recent_decisions"]] == ["Exports use UTC names"]
