"""A resumed agent runs outside the service that resumed it, and sending it a message does not
read its whole session file. Both were live faults: an agent resumed from the MCP server ran a
video job inside the server's memory limit and the kernel took the server down for everyone, and
a message to an agent with a 587 MB session file waited seconds on every read of it."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from src.ingest import sessions
from src.orchestrator import trigger
from src.orchestrator.lineage_memory import claude_memory_dir

_BOUNDARY = b'{"type":"system","subtype":"compact_boundary"}\n'


def _line(n: int) -> bytes:
    return json.dumps({"type": "user", "n": n, "pad": "x" * (n % 90)}).encode() + b"\n"


@pytest.mark.parametrize("boundaries", [(), (0,), (10,), (10, 390), (399,), (200, 201)])
@pytest.mark.parametrize("window", [1, 64, 700, 10_000_000])
def test_the_tail_read_from_the_end_equals_the_full_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundaries: tuple[int, ...], window: int,
) -> None:
    f = tmp_path / "s.jsonl"
    f.write_bytes(b"".join(
        (_BOUNDARY if i in boundaries else b"") + _line(i) for i in range(400)))
    monkeypatch.setattr(sessions, "_TAIL_WINDOW_BYTES", window)
    assert sessions.resume_tail(f) == sessions.resume_diagnostics(f)[1:]


def test_the_tail_of_an_empty_file(tmp_path: Path) -> None:
    f = tmp_path / "s.jsonl"
    f.write_bytes(b"")
    assert sessions.resume_tail(f) == (0, 0)


def test_a_session_started_from_an_osiris_service_gets_a_scope_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "systemd").mkdir()
    (tmp_path / "systemd" / "private").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(trigger.shutil, "which", lambda name: f"/usr/bin/{name}")
    cg = tmp_path / "cgroup"
    cg.write_text("0::/user.slice/user@1000.service/app.slice/osiris-mcp.service\n")
    prefix = trigger.outside_our_service(cg)
    assert prefix[0] == "systemd-run" and "--scope" in prefix and prefix[-1] == "--"

    cg.write_text("0::/user.slice/user@1000.service/app.slice/terminal-1.scope\n")
    assert trigger.outside_our_service(cg) == []           # a person's own terminal
    assert trigger.outside_our_service(tmp_path / "no") == []  # nothing to read
    cg.write_text("0::/app.slice/osiris-mcp.service\n")
    monkeypatch.setattr(trigger.shutil, "which", lambda name: None)
    assert trigger.outside_our_service(cg) == []           # no systemd: start it anyway


def test_a_test_never_writes_among_the_real_session_folders() -> None:
    assert Path.home() / ".claude" not in claude_memory_dir("/x/y").parents


async def test_a_slow_delivery_answers_its_sender_and_still_finishes() -> None:
    finished: list[int] = []

    async def deliver(secs: float) -> dict[str, Any]:
        await asyncio.sleep(secs)
        finished.append(1)
        return {"mode": "resumed"}

    assert await trigger.answer_within(deliver(0), secs=5) == {"mode": "resumed"}
    out = await trigger.answer_within(deliver(0.2), secs=0.01)
    assert out["mode"] == "delivering" and len(finished) == 1
    await asyncio.gather(*trigger._still_delivering)
    assert len(finished) == 2

    async def fail() -> dict[str, Any]:
        raise RuntimeError("no")

    with pytest.raises(RuntimeError):  # a quick failure still reaches the caller's own handler
        await trigger.answer_within(fail(), secs=5)
