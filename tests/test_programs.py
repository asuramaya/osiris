"""Small programs are started from a thread, so the server goes on answering meanwhile, and the
settings that belong to one service ask for it once."""
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from src.config.settings_registry import SETTINGS
from src.orchestrator import programs, settings_service


async def test_a_program_is_started_away_from_the_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    here, seen = threading.get_ident(), []
    real = programs.subprocess.Popen

    def popen(*a: Any, **k: Any) -> Any:
        seen.append(threading.get_ident())
        return real(*a, **k)

    monkeypatch.setattr(programs.subprocess, "Popen", popen)
    assert await programs.printed("echo", "hello", limit=10) == b"hello\n"
    assert seen and here not in seen


async def test_a_program_that_is_not_there_says_so_and_a_slow_one_is_ended() -> None:
    with pytest.raises(OSError):
        await programs.start("osiris-no-such-program")
    proc = await programs.start("sleep", "30")
    began = time.monotonic()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(proc.communicate(), timeout=0.1)
    proc.kill()
    assert await proc.wait() == -9 and proc.returncode == -9
    with pytest.raises(TimeoutError):
        await programs.printed("sleep", "30", limit=0.1)
    assert time.monotonic() - began < 10


async def test_no_thread_waits_for_ever_when_the_caller_sets_no_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(programs, "LONGEST", 0.1)
    proc = await programs.start("sleep", "30")
    with pytest.raises(TimeoutError):
        await proc.communicate()
    assert proc.returncode == -9


async def test_a_program_whose_asker_went_away_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    procs: list[Any] = []
    real = programs.subprocess.Popen

    def popen(*a: Any, **k: Any) -> Any:
        time.sleep(0.2)                       # a busy computer: still starting when the asker goes
        procs.append(real(*a, **k))
        return procs[-1]

    monkeypatch.setattr(programs.subprocess, "Popen", popen)
    task = asyncio.create_task(programs.printed("sleep", "30", limit=20))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(100):
        if procs and procs[0].poll() is not None:
            break
        await asyncio.sleep(0.05)
    assert procs and procs[0].poll() == -9


async def test_the_settings_of_one_service_ask_for_it_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fifteen programs used to start in a row, and the console answered nobody meanwhile."""
    asked: list[str] = []

    async def printed(*argv: str, limit: float) -> bytes:
        asked.append(argv[3])
        await asyncio.sleep(0.02)
        return f"{os.getpid()}\n".encode()

    async def nothing_saved(_pool: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(programs, "printed", printed)
    monkeypatch.setattr(settings_service, "_overlay_map", nothing_saved)
    monkeypatch.setattr(settings_service, "_unit_env_cache", {})
    monkeypatch.setattr(settings_service, "_unit_env_asking", {})
    values = await asyncio.gather(*(settings_service.live_value(None, s) for s in SETTINGS))  # type: ignore[arg-type]
    assert len(values) == len(SETTINGS) and len(asked) == len(set(asked)) >= 2
    await asyncio.gather(*(settings_service.live_value(None, s) for s in SETTINGS))  # type: ignore[arg-type]
    assert len(asked) == len(set(asked))      # and what was heard is kept for a while


async def test_no_reading_of_the_console_starts_a_program_from_the_loop() -> None:
    """What the pages read (services, timers, git) goes through programs.py. Only acts a person
    asks for by a click may still start a program directly."""
    import ast
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"
    readers = ["api/app.py", *(f"orchestrator/{n}.py" for n in (
        "home", "global_bar", "settings_service", "deploy_status", "compositions", "needs", "work",
        "conversation", "agent_status", "permissions", "conversations"))]
    for name in readers:
        tree = ast.parse((src / name).read_text())
        found = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                 and n.attr in ("create_subprocess_exec", "create_subprocess_shell")]
        assert not found, f"{name} starts a program from the server's loop, lines {found}"


def test_the_console_is_started_on_the_loop_that_does_not_copy_the_process() -> None:
    """uvicorn takes uvloop by itself where it is installed, and that one copies the whole server
    for every program it starts."""
    root = Path(__file__).parent.parent
    places = [root / "Dockerfile", *(p for d in ("src", "scripts", "deploy", "docs")
              for p in sorted((root / d).rglob("*"))
              if p.suffix in (".py", ".sh", ".service", ".md", ".yml"))]
    found = 0
    for p in places:
        text = p.read_text(encoding="utf-8")
        for m in re.finditer(r"uvicorn[^`#]{0,40}?src\.api\.app:(?:app|create_app)\b", text):
            rest = re.sub(r"[\s\",]+", " ", text[m.end():m.end() + 80])
            if "--host" in rest:            # a command, not a word about it
                found += 1
                assert rest.startswith(" --loop asyncio "), f"{p.relative_to(root)}: {rest}"
    assert found >= 8
    assert "uvloop" not in repr(uvicorn.Config("x:y", loop="asyncio").get_loop_factory())
