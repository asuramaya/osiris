# ruff: noqa: E501
"""A chat cut at the end of a finished turn is the file of a new chat: it knows what the first part
said and nothing after, a turn is never cut in the middle, and the first chat is not touched."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import conversation, transcript_cut
from src.orchestrator import harness_process as hp

OLD = "3f6e068c-12f1-4704-8887-23d36aeacb55"


def _turn(sid: str, word: str, at: str, *, say: str = "ok") -> list[dict[str, Any]]:
    return [
        {"type": "user", "uuid": f"u-{word}", "sessionId": sid, "timestamp": at,
         "message": {"role": "user", "content": f"Remember the word {word}."}},
        {"type": "assistant", "uuid": f"a1-{word}", "sessionId": sid, "timestamp": at,
         "message": {"role": "assistant", "stop_reason": "tool_use", "content": [{"type": "tool_use", "id": f"t-{word}", "name": "Bash"}]}},
        {"type": "user", "uuid": f"r-{word}", "sessionId": sid, "timestamp": at,
         "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t-{word}", "content": "fine"}]}},
        {"type": "assistant", "uuid": f"a2-{word}", "sessionId": sid, "timestamp": at,
         "message": {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": say}]}},
        {"type": "system", "subtype": "turn_duration", "uuid": f"d-{word}", "sessionId": sid, "timestamp": at},
        {"type": "cost-state", "sessionId": sid},
    ]


def _chat(sid: str = OLD, unfinished: bool = False) -> tuple[bytes, dict[str, int]]:
    rows = [{"type": "custom-title", "sessionId": sid, "customTitle": "trial"}]
    rows += _turn(sid, "apple", "2026-12-29T05:00:00Z") + _turn(sid, "banana", "2026-12-29T05:01:00Z")
    third = _turn(sid, "cherry", "2026-12-29T05:02:00Z")
    rows += third[:-2] if unfinished else third
    raw, where = b"", {}
    for row in rows:
        where[str(row.get("uuid") or row["type"] + str(len(where)))] = len(raw)
        raw += (json.dumps(row) + "\n").encode()
    return raw, where


def _file(tmp_path: Path, raw: bytes) -> Path:
    path = tmp_path / f"{OLD}.jsonl"
    path.write_bytes(raw)
    return path


def test_a_cut_after_turn_two_keeps_two_turns_and_never_the_third(tmp_path: Path) -> None:
    raw, at = _chat()
    cut = transcript_cut.cut_after_turn(_file(tmp_path, raw), at["a2-banana"])
    kept = raw[:cut.end].decode()
    assert "apple" in kept and "banana" in kept and "cherry" not in kept
    assert kept.rstrip().endswith('"d-banana"') or '"uuid": "d-banana"' in kept.splitlines()[-1]
    assert cut.inside_turn is False and cut.ended_at == "2026-12-29T05:01:00+00:00"


def test_a_message_inside_a_turn_takes_the_end_of_that_turn_and_says_so(tmp_path: Path) -> None:
    raw, at = _chat()
    path = _file(tmp_path, raw)
    for inside in ("u-banana", "a1-banana", "r-banana"):
        cut = transcript_cut.cut_after_turn(path, at[inside])
        text = raw[:cut.end].decode()
        assert "banana" in text and "cherry" not in text and cut.inside_turn is True, inside
        assert '"tool_use"' in text and '"tool_result"' in text        # a call and its result stay together
    # a byte in the middle of a line is the line it is in
    middle = transcript_cut.cut_after_turn(path, at["u-apple"] + 5)
    assert middle.inside_turn is True and "banana" not in raw[:middle.end].decode()


def test_a_turn_that_has_not_finished_or_a_place_that_is_no_message_is_refused_in_words(
        tmp_path: Path) -> None:
    raw, at = _chat(unfinished=True)
    path = _file(tmp_path, raw)
    with pytest.raises(transcript_cut.CannotCut, match="has not finished"):
        transcript_cut.cut_after_turn(path, at["u-cherry"])
    with pytest.raises(transcript_cut.CannotCut, match="not a message"):
        transcript_cut.cut_after_turn(path, at["custom-title0"])
    with pytest.raises(transcript_cut.CannotCut, match="not a message"):
        transcript_cut.cut_after_turn(path, len(raw) + 10)


def test_the_copy_has_the_new_id_on_every_line_and_the_first_chat_is_untouched(tmp_path: Path) -> None:
    raw, at = _chat()
    path = _file(tmp_path, raw)
    cut = transcript_cut.cut_after_turn(path, at["a2-banana"])
    target = tmp_path / "new-id-1.jsonl"
    transcript_cut.copy_of(path, cut, OLD, "new-id-1", target)
    copy = target.read_bytes()
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    with pytest.raises(FileExistsError):                 # never over a file that is there
        transcript_cut.copy_of(path, cut, OLD, "new-id-1", target)
    ids = {json.loads(line).get("sessionId") for line in copy.splitlines() if b"sessionId" in line}
    assert ids == {"new-id-1"} and OLD.encode() not in copy
    assert raw.count(OLD.encode()) > copy.count(b"new-id-1") and len(copy.splitlines()) == cut.lines
    assert path.read_bytes() == raw


def test_the_adapter_writes_the_copy_beside_the_first_chat_and_starts_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projects = tmp_path / "projects"
    folder = projects / "-work-ada"
    folder.mkdir(parents=True)
    raw, at = _chat()
    (folder / f"{OLD}.jsonl").write_bytes(raw)
    state = {"sessionId": OLD, "linkScanPath": str(folder / f"{OLD}.jsonl")}
    monkeypatch.setattr(conversation, "PROJECTS", projects)
    monkeypatch.setattr(conversation, "find_job", lambda job: state if OLD.startswith(job) else None)
    started: list[dict[str, Any]] = []

    async def resume(self: Any, **kw: Any) -> dict[str, Any]:
        started.append(kw)
        return {"resumed": True}

    monkeypatch.setattr(hp.ClaudeAdapter, "resume", resume)
    got = asyncio.run(hp.ClaudeAdapter().fork(session_id=OLD[:8], at=f"{at['a1-banana']}.0", repo="/work/ada",
                                              notice="System notice: a copy."))
    assert got["forked"] is True and got["inside_turn"] is True and got["lines"] == 12
    new = got["session_id"]
    made = folder / f"{new}.jsonl"
    assert made.is_file() and oct(made.stat().st_mode & 0o777) == "0o600"
    assert (folder / f"{OLD}.jsonl").read_bytes() == raw               # the first chat is as it was
    assert b"cherry" not in made.read_bytes() and new.encode() in made.read_bytes()
    assert started == [{"repo": "/work/ada", "session_id": new, "prompt": "System notice: a copy.", "model": None}]


def test_the_adapter_refuses_in_words_and_a_program_that_cannot_says_so(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conversation, "find_job", lambda job: None)
    monkeypatch.setattr(conversation, "PROJECTS", tmp_path / "no-chats-here")
    gone = asyncio.run(hp.ClaudeAdapter().fork(session_id=OLD, at="0.0", repo="/x"))
    assert gone == {"forked": False, "why": "This chat was not kept where it can be copied from."}
    for cls in (hp.DshAdapter, hp.CrushAdapter, hp.CursorAdapter):
        no = asyncio.run(cls().fork(session_id="x", at="0", repo="/x"))
        assert no["forked"] is False and no["why"] == "This agent's program cannot do that."
        plan = asyncio.run(cls().fork_plan(session_id="x", at="0"))
        assert plan == {"possible": False, "why": "This agent's program cannot do that."}


def test_the_plan_says_where_the_copy_would_end_and_makes_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projects = tmp_path / "projects"
    folder = projects / "-work-ada"
    folder.mkdir(parents=True)
    raw, at = _chat()
    (folder / f"{OLD}.jsonl").write_bytes(raw)
    state = {"sessionId": OLD, "linkScanPath": str(folder / f"{OLD}.jsonl")}
    monkeypatch.setattr(conversation, "PROJECTS", projects)
    monkeypatch.setattr(conversation, "find_job", lambda job: state if OLD.startswith(job) else None)
    adapter = hp.ClaudeAdapter()
    got = asyncio.run(adapter.fork_plan(session_id=OLD[:8], at=f"{at['u-banana']}.0"))
    assert got == {"possible": True, "ended_at": "2026-12-29T05:01:00+00:00", "inside_turn": True}
    assert [p.name for p in folder.iterdir()] == [f"{OLD}.jsonl"]          # nothing was written
    unfinished, where = _chat(unfinished=True)
    (folder / f"{OLD}.jsonl").write_bytes(unfinished)
    no = asyncio.run(adapter.fork_plan(session_id=OLD[:8], at=str(where["u-cherry"])))
    assert no == {"possible": False, "why": "That turn has not finished yet. Wait until it ends."}
    assert asyncio.run(adapter.fork_plan(session_id=OLD[:8], at="x"))["possible"] is False


def _big_chat(path: Path, megabytes: int) -> dict[str, int]:
    """A made-up chat file of about `megabytes` MB: many ordinary turns, two of them named."""
    where: dict[str, int] = {}
    pad = "x" * 900
    with path.open("wb") as fh:
        n = 0
        while fh.tell() < megabytes * 1024 * 1024:
            for row in _turn(OLD, f"w{n}", "2026-12-29T05:00:00Z", say=pad):
                where.setdefault(str(row.get("uuid") or ""), fh.tell())
                fh.write((json.dumps(row) + "\n").encode())
            n += 1
        where["end"] = fh.tell()
    return where


async def test_a_chat_of_a_hundred_megabytes_is_cut_and_copied_in_little_memory_and_never_holds_the_loop(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import resource
    import threading
    import time
    import tracemalloc

    path = tmp_path / f"{OLD}.jsonl"
    where = _big_chat(path, 100)
    assert path.stat().st_size >= 100 * 1024 * 1024
    ran_in: set[str] = set()
    for name in ("cut_after_turn", "copy_of"):
        real = getattr(transcript_cut, name)

        def watched(*a: Any, _real: Any = real, **k: Any) -> Any:
            ran_in.add(threading.current_thread().name)
            return _real(*a, **k)

        monkeypatch.setattr(transcript_cut, name, watched)
    gaps: list[float] = []
    stop = asyncio.Event()

    async def ticker() -> None:
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    projects = tmp_path / "projects"
    folder = projects / "-work-ada"
    folder.mkdir(parents=True)
    (folder / path.name).write_bytes(b"")                   # the adapter looks the file up by id
    (folder / path.name).unlink()
    path.rename(folder / path.name)
    state = {"sessionId": OLD, "linkScanPath": str(folder / path.name)}
    monkeypatch.setattr(conversation, "PROJECTS", projects)
    monkeypatch.setattr(conversation, "find_job", lambda job: state if OLD.startswith(job) else None)
    started: list[Any] = []

    async def resume(self: Any, **kw: Any) -> dict[str, Any]:
        started.append(kw)
        return {"resumed": True}

    monkeypatch.setattr(hp.ClaudeAdapter, "resume", resume)
    adapter = hp.ClaudeAdapter()
    middle = where["a2-w700"]
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    tracemalloc.start()
    task = asyncio.create_task(ticker())
    plan = await adapter.fork_plan(session_id=OLD[:8], at=f"{middle}.0")
    got = await adapter.fork(session_id=OLD[:8], at=f"{middle}.0", repo="/work/ada", notice="n")
    stop.set()
    await task
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert plan["possible"] is True and got["forked"] is True and plan["inside_turn"] is False
    made = folder / f"{got['session_id']}.jsonl"
    assert made.is_file() and 1 < made.stat().st_size < (folder / path.name).stat().st_size
    assert peak < 30 * 1024 * 1024, f"python memory peaked at {peak / 1e6:.1f} MB"
    assert (after - before) / 1024 < 30, f"the process grew by {(after - before) / 1024:.1f} MB"
    assert "MainThread" not in ran_in and ran_in, ran_in      # the reading is off the loop's own thread
    assert max(gaps) < 0.25, f"the loop was held for {max(gaps) * 1000:.0f} ms"
    assert started and started[0]["session_id"] == got["session_id"]
