"""The transcripts are read in a process of their own, with the same answers, and it ends."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from src.ingest import agent_sessions, reader_apart
from src.ingest import commit_writers as cw
from src.orchestrator import project_map, story

AT = dt.datetime(2026, 5, 1, 12, tzinfo=dt.UTC)
LINK = cw._LINK + "one"


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[bytes]]:
    made: list[subprocess.Popen[bytes]] = []
    real = subprocess.Popen

    def start(*a: Any, **k: Any) -> subprocess.Popen[bytes]:
        made.append(real(*a, **k))
        return made[-1]
    monkeypatch.setattr(reader_apart.subprocess, "Popen", start)
    return made


def _talk(folder: Path) -> str:
    file = folder / "talk.jsonl"
    said = {"type": "assistant", "timestamp": "2026-05-01T11:59:00Z", "message": {"content": [
        {"type": "tool_use", "input": {"command": f"The shed is “blue” now\n{LINK}"}}]}}
    own = {"type": "attachment", "attachment": {"type": "remote_session_change", "url": LINK}}
    file.write_text("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in (said, own)))
    return str(file)


def _never() -> Any:
    raise AssertionError("read in this process")


async def test_one_process_answers_as_the_reading_here_does_and_ends(
    tmp_path: Path, started: list[subprocess.Popen[bytes]],
) -> None:
    file, apart = _talk(tmp_path), reader_apart.Apart()
    title = "The shed is “blue” now"
    assert cw._says(file, cw._Commit("", AT, False, LINK, title))
    assert await apart.ask("says", [file, AT.isoformat(), LINK, title], _never) is True
    assert await apart.ask("says", [file, AT.isoformat(), LINK, "Another"], _never) is False
    to, links = cw._own_links(file, (0, frozenset()))
    assert await apart.ask("own_links", [file, 0, []], _never) == [to, sorted(links)]
    assert links == {LINK} and len(started) == 1 and started[0].poll() is None
    apart.close()
    assert started[0].poll() is not None


async def test_the_reading_goes_on_here_when_the_process_fails(
    started: list[subprocess.Popen[bytes]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    apart = reader_apart.Apart()
    assert await apart.ask("no such question", [], lambda: "here") == "here"
    assert len(started) == 1 and started[0].poll() is not None
    assert await apart.ask("says", [], lambda: "here again") == "here again"
    assert len(started) == 1                    # not tried again in the same piece of work
    apart.close()
    monkeypatch.setattr(sys, "executable", "/nowhere/python")
    assert await apart.ask("says", [], lambda: "here") == "here"


async def test_a_reading_that_takes_too_long_is_ended(
    started: list[subprocess.Popen[bytes]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    slow = tmp_path / "slow_reader.py"
    slow.write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(reader_apart, "_MODULE", "slow_reader")
    monkeypatch.setattr(reader_apart, "LIMIT", 0.5)
    assert await reader_apart.Apart().ask("says", [], lambda: "here") == "here"
    assert started[0].poll() is not None


def test_the_process_ends_when_nobody_is_left_to_ask() -> None:
    done = subprocess.run([sys.executable, "-m", reader_apart._MODULE], input=b"", timeout=60,
                          cwd=reader_apart._ROOT, capture_output=True, check=False)
    assert (done.returncode, done.stdout) == (0, b"")


def test_the_pages_share_what_was_worked_out() -> None:
    assert story._WRITERS is cw.WRITERS and project_map.Insides().writers is cw.WRITERS


async def test_the_lines_of_a_moment_are_searched_beside_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    where: list[bool] = []
    real = agent_sessions._match

    def match(*a: Any) -> Any:
        where.append(threading.current_thread() is threading.main_thread())
        return real(*a)
    monkeypatch.setattr(agent_sessions, "_match", match)
    span = dt.timedelta(minutes=5)
    got = await agent_sessions._search_session(
        "talk", _talk(tmp_path), "The shed is “blue” now", AT - span, AT + span, tmp_path)
    assert got is not None and got[0].sure == "exact" and where == [False]
