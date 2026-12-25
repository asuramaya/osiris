"""OpenCode's own record: one SQLite file for every folder, at <data home>/opencode/opencode.db.

Like Crush, OpenCode tells a memory server its name and no session id, and it writes a tool
call down (state "running", with the arguments and the model) before running it. So the
session that is calling can be recognised, and its model read, from its own record. Seen on
OpenCode 1.18.3; times are milliseconds.

An anchor here is <data home>/opencode/<session id>."""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.ingest.harness import SessionLocator, TurnRow
from src.ingest.harness.crush_sqlite import _OPEN_CALL_SECS, CallingSession

_NEWEST = 2000  # a running call is among the newest rows; the table has no index on time


def data_dir() -> Path:
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(home) / "opencode"


def _open(folder: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{folder / 'opencode.db'}?mode=ro", uri=True, timeout=1)


def is_anchor(job_dir: str | None) -> bool:
    at = Path(job_dir or "")
    return at.parent.name == "opencode" and at.name.startswith("ses_")


def calling_session(
    cwd: str | None, *, tool: str = "mount", now: float | None = None,
) -> CallingSession:
    """Which session is making the mount call being served at this moment, if just one is."""
    return _asking([str(data_dir())], tool, lambda args: args.get("cwd") == cwd, now)


def session_asking(
    data_dirs: Iterable[str], tool: str, arguments: dict[str, Any], *, now: float | None = None,
) -> CallingSession:
    """Which session is making exactly this call, when it did not mount on this connection."""
    return _asking(data_dirs, tool, lambda args: args == arguments, now)


def _asking(
    data_dirs: Iterable[str], tool: str, ours: Callable[[dict[str, Any]], bool],
    now: float | None,
) -> CallingSession:
    since = ((time.time() if now is None else now) - _OPEN_CALL_SECS) * 1000
    found: list[str] = []
    for folder in data_dirs:
        try:
            conn = _open(Path(folder))
            try:
                rows = conn.execute(
                    "SELECT session_id, data FROM (SELECT session_id, data, time_updated "
                    "FROM part ORDER BY rowid DESC LIMIT ?) WHERE time_updated > ?",
                    (_NEWEST, since)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        for session_id, raw in rows:
            part = _object(raw)
            state = part.get("state")
            if (part.get("type") == "tool" and isinstance(state, dict)
                    and state.get("status") == "running"
                    and str(part.get("tool")).endswith(f"_{tool}")
                    and isinstance(state.get("input"), dict) and ours(state["input"])):
                found.append(str(Path(folder) / str(session_id)))
    found = list(dict.fromkeys(found))
    return CallingSession(found[0] if len(found) == 1 else None, len(found))


def _object(raw: object) -> dict[str, Any]:
    try:
        got = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


class OpenCodeSqliteAdapter:
    name = "opencode"

    def discover(
        self, *, cwd: str | None, job_dir: str | None, root: Path | None = None,
    ) -> SessionLocator | None:
        """Only the session an anchor names; never the most recent one as a guess."""
        if not job_dir or not is_anchor(job_dir):
            return None
        at = Path(job_dir)
        try:
            conn = _open(at.parent)
            try:
                known = conn.execute("SELECT 1 FROM session WHERE id=?", (at.name,)).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return None
        if known is None:
            return None
        return SessionLocator(
            # past "ses_", the id starts with its creation time: distinct to 16 milliseconds
            anchor_sid=at.name[4:12], session_id=at.name, harness=self.name,
            source_path=str(at.parent / "opencode.db"), cwd=cwd,
            project=Path(cwd).name if cwd else None, anchored=True)

    def enumerate(self, *, root: Path | None = None) -> Iterator[SessionLocator]:
        """Nothing, on purpose: only a session that mounts is read. Sweeping a person's whole
        OpenCode history into the store is a choice nobody has made."""
        return iter(())

    def read_turns(
        self, locator: SessionLocator, *, since_idx: int = 0,
    ) -> Iterator[TurnRow]:
        try:
            conn = _open(Path(locator.source_path).parent)
            try:
                rows = conn.execute(
                    "SELECT rowid, data FROM message WHERE session_id=? AND rowid>? "
                    "ORDER BY rowid", (locator.session_id, since_idx)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            return
        for rid, raw in rows:
            said = _object(raw)
            asked = said.get("model") if isinstance(said.get("model"), dict) else {}
            when = said.get("time") if isinstance(said.get("time"), dict) else {}
            used = said.get("tokens") if isinstance(said.get("tokens"), dict) else {}
            created = (when or {}).get("created")
            yield TurnRow(
                turn_idx=int(rid), role=str(said.get("role")),
                model=said.get("modelID") or (asked or {}).get("modelID"),
                provider=said.get("providerID") or (asked or {}).get("providerID"),
                tokens_in=(used or {}).get("input"), tokens_out=(used or {}).get("output"),
                recorded_at=(datetime.fromtimestamp(created / 1000, tz=UTC)
                             if isinstance(created, int | float) else None),
                is_summary=said.get("summary") is True, source_ref=f"rowid:{rid}")
