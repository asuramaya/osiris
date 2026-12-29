"""The dormant-history confession never offers a running session, nor another seat's."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from src.ingest.sessions import dormant_history_confession, transcript_stems_by_cwd
from src.orchestrator import trigger

CWD = "/home/x/code/shared"
MINE = "11111111-aaaa-4000-8000-000000000001"
THEIRS = "22222222-bbbb-4000-8000-000000000002"
RUNNING = "33333333-cccc-4000-8000-000000000003"


def _folder(tmp_path: Path) -> None:
    proj = tmp_path / "-home-x-code-shared"
    proj.mkdir()
    for i, sid in enumerate((MINE, THEIRS, RUNNING)):  # newest last
        f = proj / f"{sid}.jsonl"
        f.write_text('{"type":"user"}\n' * 4000)
        os.utime(f, (10**9 + i, 10**9 + i))


def test_confession_skips_listed_sessions(tmp_path: Path) -> None:
    _folder(tmp_path)
    plain = dormant_history_confession(CWD, root=tmp_path)
    assert plain is not None and plain["session_id"] == RUNNING  # the bug: newest wins
    out = dormant_history_confession(
        CWD, root=tmp_path, skip_sessions=frozenset({RUNNING, THEIRS}))
    assert out is not None and out["session_id"] == MINE
    assert dormant_history_confession(
        CWD, root=tmp_path, skip_sessions=frozenset({RUNNING, THEIRS, MINE})) is None


@pytest.mark.asyncio
async def test_skip_set_names_live_and_foreign_sessions(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _folder(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path.parent / "nohome")
    monkeypatch.setattr(
        "src.ingest.sessions.transcript_stems_by_cwd",
        lambda c, root=None: transcript_stems_by_cwd(c, root=tmp_path))

    async def _roster(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return [{"sessionId": RUNNING, "state": "running", "pid": os.getpid()},
                {"sessionId": "dead", "state": "failed"}]

    async def _seat(pool: Any, row: dict[str, Any]) -> str | None:
        return {THEIRS: "seat:other"}.get(row["sessionId"])

    monkeypatch.setattr(trigger, "_harness_row_seat", _seat)
    skip = await trigger._dormant_skip_sessions(
        None, _roster, [CWD], seat_id="seat:me", read_cmdline=lambda pid: b"")  # type: ignore[arg-type]
    assert skip == frozenset({RUNNING, THEIRS})


@pytest.mark.asyncio
async def test_a_folder_full_of_other_seats_sessions_offers_none_of_them(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.ingest.sessions.transcript_stems_by_cwd", lambda c: [f"s{i}" for i in range(80)])

    async def _roster(**k: Any) -> list[dict[str, Any]]:
        return []

    async def _seat(pool: Any, row: dict[str, Any]) -> str | None:
        return "seat:other" if row["sessionId"] != "s70" else "seat:me"

    monkeypatch.setattr(trigger, "_harness_row_seat", _seat)
    skip = await trigger._dormant_skip_sessions(
        None, _roster, [CWD], seat_id="seat:me")  # type: ignore[arg-type]
    assert skip == {f"s{i}" for i in range(70)}  # everything newer than this seat's own
