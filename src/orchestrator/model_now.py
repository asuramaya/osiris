"""The model a session is running at this moment, from the program's own record of it.

The model seen at mount goes stale: a person switches it, or the program does. An entry must
never carry the wrong one, so this answers only what the record proves, else None:

- the session is found by its own anchor, never by guessing at the busiest one;
- Crush and OpenCode write a turn down before running its tools, so the newest turn is the one
  calling;
- elsewhere the newest turn must be from after this program opened its connection. A session
  resumed under another model still ends, on disk, with the old model's turn;
- a switch asked for since that turn means the next model is not on record yet.

One gap stays: a program that writes a turn down only after running its tools (Claude Code)
and that swaps the model by itself is seen one turn late."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from src.ingest.harness import HarnessAdapter, SessionLocator

_found: dict[str, SessionLocator] = {}


def _locate(job_dir: str, cwd: str | None) -> SessionLocator | None:
    """This anchor's session, kept once found: a session's file does not move."""
    from src.ingest.harness.claude_jsonl import ClaudeJsonlAdapter
    from src.ingest.harness.crush_sqlite import CrushSqliteAdapter
    from src.ingest.harness.dsh import DshSessionAdapter
    from src.ingest.harness.opencode_sqlite import OpenCodeSqliteAdapter

    hit = _found.get(job_dir)
    if hit is not None and Path(hit.source_path).is_file():
        return hit
    adapters: tuple[HarnessAdapter, ...] = (
        OpenCodeSqliteAdapter(), ClaudeJsonlAdapter(), CrushSqliteAdapter(), DshSessionAdapter())
    for adapter in adapters:
        at = adapter.discover(cwd=cwd, job_dir=job_dir)
        if at is not None and at.anchored:
            if len(_found) > 256:
                _found.clear()
            _found[job_dir] = at
            return at
    return None


def _when(raw: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


async def _claude(at: SessionLocator) -> tuple[str | None, datetime | None]:
    from src.ingest.sessions import _MODEL_CMD, _model_of, _tail_lines

    model, when = None, None
    for raw in await _tail_lines(Path(at.source_path)):
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        said = _model_of(row)
        if said:
            model, when = said, _when(row.get("timestamp"))
        elif row.get("type") == "user" and _MODEL_CMD in raw:
            model, when = None, None
    return model, when


def _crush(at: SessionLocator) -> str | None:
    conn = sqlite3.connect(f"file:{at.source_path}?mode=ro", uri=True, timeout=2)
    try:
        row = conn.execute(
            "SELECT model FROM messages WHERE session_id=? AND role='assistant' "
            "AND is_summary_message=0 ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (at.session_id,)).fetchone()
    finally:
        conn.close()
    return str(row[0]) if row and row[0] else None


def _last(adapter: HarnessAdapter, at: SessionLocator) -> tuple[str | None, datetime | None]:
    turns = [t for t in adapter.read_turns(at)
             if t.role == "assistant" and t.model and not t.is_summary]
    return (turns[-1].model, turns[-1].recorded_at) if turns else (None, None)


async def model_now(
    job_dir: str | None, cwd: str | None, *, connected: datetime | None,
) -> str | None:
    """See above. Never raises: a record that cannot be read is an unknown model."""
    from src.ingest.harness.dsh import DshSessionAdapter
    from src.ingest.harness.opencode_sqlite import OpenCodeSqliteAdapter

    if not job_dir or connected is None:
        return None
    try:
        at = await asyncio.to_thread(_locate, job_dir, cwd)
        if at is None:
            return None
        if at.harness == "claude-code":
            model, when = await _claude(at)
        elif at.harness == "crush":
            return await asyncio.to_thread(_crush, at)
        elif at.harness == "opencode":
            return (await asyncio.to_thread(_last, OpenCodeSqliteAdapter(), at))[0]
        else:
            model, when = await asyncio.to_thread(_last, DshSessionAdapter(), at)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return None
    # whole seconds: that is all some programs keep
    if model is None or when is None or int(when.timestamp()) < int(connected.timestamp()):
        return None
    return model
