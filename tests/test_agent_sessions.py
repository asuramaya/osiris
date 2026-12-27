"""Every session an agent works in is recorded, and a thing it made leads back to its moment."""
# ruff: noqa: E501
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from src.actions.core import Actions
from src.ingest.agent_sessions import (
    backfill_agent_sessions,
    find_commit_moment,
    find_moment,
    record_agent_session,
    record_mount_session,
    scan_transcript,
    touch_session,
)

T0 = dt.datetime(2026, 12, 20, 10, 0, tzinfo=dt.UTC)


def _stamp(minutes: int) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _hook(minutes: int, agent: str) -> dict[str, Any]:
    return {"type": "attachment", "timestamp": _stamp(minutes), "uuid": f"h{minutes:035d}"[:36],
            "attachment": {"content": f"ALREADY MOUNTED as {agent} (project demo)"}}


def _call(minutes: int, tool: str, **inp: Any) -> dict[str, Any]:
    return {"type": "assistant", "timestamp": _stamp(minutes), "uuid": f"c{minutes:035d}"[:36],
            "message": {"content": [{"type": "tool_use", "name": tool, "input": inp}]}}


def _file(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n")
    return path


def test_scan_finds_each_agent_with_its_time_and_the_file_end(tmp_path: Path) -> None:
    f = _file(tmp_path / "aaaaaaaa-1111.jsonl", [
        {"type": "user", "timestamp": _stamp(0)}, _hook(1, "agent:aaaaaaaa-g1"),
        _call(5, "x"), _hook(30, "agent:aaaaaaaa-g2"), _hook(31, "agent:aaaaaaaa-g2"), _call(60, "y")])
    spans = scan_transcript(f)
    assert [s.agent_id for s in spans] == ["agent:aaaaaaaa-g1", "agent:aaaaaaaa-g2"]
    assert spans[0].to_at == spans[1].from_at and spans[1].to_at == T0 + dt.timedelta(minutes=60)
    assert scan_transcript(tmp_path / "missing.jsonl") == []
    assert scan_transcript(_file(tmp_path / "bbbbbbbb-2.jsonl", [{"type": "user", "timestamp": _stamp(0)}])) == []


async def test_a_resumed_session_is_recorded_and_the_thing_leads_to_its_line(
    actions: Actions, tmp_path: Path,
) -> None:
    pool = actions.pool
    # two sessions of one agent: the first (the agent's own `session` fact) ends early, the
    # resumed one carries the later work
    first = _file(tmp_path / "cccccccc-1111.jsonl", [_hook(0, "agent:cccccccc-g1"), _call(10, "x")])
    second = _file(tmp_path / "dddddddd-2222.jsonl", [
        _hook(600, "agent:cccccccc-g1"),
        _call(610, "record_decision", summary="Use the shared title rule for every row of the list",
              rationale="one rule"),
        _call(620, "Bash", command="git commit -m 'The rows share one title rule'")])
    await record_agent_session(pool, agent_id="agent:cccccccc-g1", session_id="cccccccc-1111",
                               source_path=str(first), at=T0)
    assert await record_mount_session(pool, agent_id="agent:cccccccc-g1",
                                      transcript_path=str(second), now=T0 + dt.timedelta(minutes=600))
    await touch_session(pool, session_id="dddddddd-2222", source_path=str(second),
                        seen_at=T0 + dt.timedelta(minutes=700))
    rows = await pool.fetch("SELECT session_id, derived, to_at FROM agent_sessions WHERE agent_id = 'agent:cccccccc-g1' ORDER BY from_at")
    assert [r["session_id"] for r in rows] == ["cccccccc-1111", "dddddddd-2222"]
    assert not any(r["derived"] for r in rows) and rows[1]["to_at"] == T0 + dt.timedelta(minutes=700)
    m = await find_moment(pool, agent_id="agent:cccccccc-g1",
                          text="Use the shared title rule for every row of the list",
                          at=T0 + dt.timedelta(minutes=610), root=tmp_path)
    assert m is not None and m.session_id == "dddddddd-2222" and m.sure == "exact"
    assert m.line_uuid and m.offset > 0
    # a thing whose words are in no line gets no jump
    assert await find_moment(pool, agent_id="agent:cccccccc-g1", text="something nobody wrote down here",
                             at=T0 + dt.timedelta(minutes=610), root=tmp_path) is None
    # a stale stored path is searched for by session id and healed
    await pool.execute("UPDATE agent_sessions SET source_path = '/nowhere/x.jsonl' WHERE session_id = 'dddddddd-2222'")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "p").mkdir()
    second.rename(root / "p" / "dddddddd-2222.jsonl")
    again = await find_moment(pool, agent_id="agent:cccccccc-g1",
                              text="Use the shared title rule for every row of the list",
                              at=T0 + dt.timedelta(minutes=610), root=root)
    assert again is not None and again.path.endswith("p/dddddddd-2222.jsonl")
    assert await pool.fetchval("SELECT source_path FROM agent_sessions WHERE session_id = 'dddddddd-2222'") == again.path
    # the worker's own commit is found in the worker's own transcript, by its words
    got = await find_commit_moment(pool, subject="The rows share one title rule",
                                   authored_at=T0 + dt.timedelta(minutes=621), root=root)
    assert got is not None and got[0] == "agent:cccccccc-g1" and got[1].sure == "exact"


async def test_the_past_is_filled_from_the_transcripts_and_marked_derived(
    actions: Actions, tmp_path: Path,
) -> None:
    pool = actions.pool
    (tmp_path / "p").mkdir()
    _file(tmp_path / "p" / "eeeeeeee-3333.jsonl", [_hook(0, "agent:eeeeeeee-g1"), _hook(40, "agent:eeeeeeee-g2"), _call(50, "x")])
    _file(tmp_path / "p" / "ffffffff-4444.jsonl", [{"type": "user", "timestamp": _stamp(0)}])
    done = await backfill_agent_sessions(pool, projects_dir=tmp_path)
    assert done == {"files": 2, "files_with_agents": 1, "rows": 2}  # (it reads only the folder given)
    again = await backfill_agent_sessions(pool, projects_dir=tmp_path)
    assert again["rows"] == 2 and await pool.fetchval("SELECT count(*) FROM agent_sessions WHERE agent_id LIKE 'agent:eeeeeeee-%'") == 2
    assert await pool.fetchval("SELECT bool_and(derived) FROM agent_sessions WHERE agent_id LIKE 'agent:eeeeeeee-%'")
    # what the agent itself notes is not derived any more
    await record_agent_session(pool, agent_id="agent:eeeeeeee-g1", session_id="eeeeeeee-3333",
                               source_path=None, at=T0, derived=False)
    assert not await pool.fetchval(
        "SELECT derived FROM agent_sessions WHERE agent_id = 'agent:eeeeeeee-g1'")
