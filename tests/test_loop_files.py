"""What is read again and again opens no file in the server's own loop.

A small file is there at once while it is in memory. When the disk is busy and the file is not,
the thread that reads it waits, up to seconds; when that thread is the loop, nobody is answered."""
from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from src.actions.core import Actions

_WATCHED = {"open", "os.listdir", "os.scandir"}
_seen: list[str] | None = None
_loop_thread = 0


def _hook(event: str, args: tuple[Any, ...]) -> None:
    if _seen is None or event not in _WATCHED or threading.get_ident() != _loop_thread:
        return
    frame, ours = sys._getframe(1), ""
    while frame is not None:
        name = frame.f_code.co_filename
        if "importlib" in name or "linecache" in name:
            return              # a module at its first use: tests/test_first_use.py
        if not ours and "/src/" in name:
            ours = f"{name.rsplit('/src/', 1)[1]}:{frame.f_lineno} {frame.f_code.co_name}"
        frame = frame.f_back    # type: ignore[assignment]
    if ours:
        _seen.append(f"{ours} ({args[0]})")


@pytest.fixture
def opened() -> Iterator[list[str]]:
    """The files our code opens on this test's own thread, which is the loop's."""
    global _seen, _loop_thread
    if not getattr(sys, "_osiris_file_hook", False):
        sys.addaudithook(_hook)     # it cannot be taken off again; it sleeps while _seen is None
        sys._osiris_file_hook = True    # type: ignore[attr-defined]
    _seen, _loop_thread = [], threading.get_ident()
    try:
        yield _seen
    finally:
        _seen = None


async def test_the_reads_that_repeat_open_no_file_in_the_loop(
    actions: Actions, opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    from src.config.settings_registry import SETTINGS
    from src.orchestrator import global_bar, programs, seats, settings_service, soul_key

    monkeypatch.setenv("HOME", str(tmp_path))

    async def printed(*_a: Any, **_k: Any) -> bytes:
        return b""

    monkeypatch.setattr(programs, "printed", printed)
    await global_bar.services_part()
    await global_bar.never_set_up(actions.pool)
    timers = [s.key for s in SETTINGS if s.key.startswith("backup.timer_schedule.")]
    got = await settings_service.get_settings_many(actions.pool, timers)
    assert any(v["live"] for v in got.values()), "no timer's file was read, so nothing is shown"
    await soul_key.soul_key_status(actions.pool)
    await seats.roster(actions.pool)
    assert opened == []


async def test_opening_the_console_reads_its_files_beside_the_loop(
    actions: Actions, opened: list[str],
) -> None:
    from src.api.app import create_app

    app = create_app(pool=actions.pool)
    assert opened, "the start itself reads them here: the watching works"
    opened.clear()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1:8011") as c:
        page = await c.get("/ui/")
        plain = await c.get("/ui/", params={"files": "1"})
        scripts = await c.get("/ui/joined.js")
    assert page.status_code == plain.status_code == scripts.status_code == 200
    assert "joined.js" in page.text and "joined.js" not in plain.text
    assert opened == []


async def test_where_somebody_looked_is_kept_beside_the_loop_and_two_at_once_are_both_kept(
    opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any,
) -> None:
    """It is written with every conversation that is opened: on a busy disk it held the console
    for eight seconds."""
    from src.api import looked
    from starlette.requests import Request

    monkeypatch.setattr(looked, "FILE", tmp_path / "kept" / "looked.json")
    monkeypatch.setattr(looked, "_guard", lambda *_a, **_k: None)
    ask = Request({"type": "http", "headers": []})
    jobs = [f"job{i}" for i in range(12)]
    await asyncio.gather(*(looked.looked_now(j, ask) for j in jobs))
    answers = [await looked.looked(j, ask) for j in jobs]
    assert all(isinstance(a, dict) and a["at"] for a in answers)
    assert opened == []


async def test_a_page_of_titles_lets_others_in_between(actions: Actions) -> None:
    from src.orchestrator.compositions import object_items

    ids = [await actions.create_or_find_object("Thread", f"thread:oil{i}", "t") for i in range(48)]
    turns = 0

    async def other() -> None:
        nonlocal turns
        while True:
            turns += 1
            await asyncio.sleep(0)

    class Pool:         # answers at once, so every turn of the other is one the titles gave
        async def fetch(self, sql: str, *_a: Any) -> list[dict[str, Any]]:
            if "FROM objects" in sql:
                return [{"id": i, "type": "Thread", "canonical": f"thread:{i}"} for i in ids]
            return []

    beside = asyncio.create_task(other())
    try:
        got = await object_items(Pool(), ids)   # type: ignore[arg-type]
    finally:
        beside.cancel()
    assert [g["id"] for g in got] == [str(i) for i in ids] and turns >= 3
