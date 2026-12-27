"""No reader of a large file keeps the other threads waiting: the server answers pages from one of
them, and a search over a whole conversation file once made it stand still for eleven seconds."""
from __future__ import annotations

import ast
import gzip
import io
import json
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from src.ingest import agent_sessions, pieces, soul_store
from src.ingest.harness import dsh
from src.orchestrator import conversation, greatfold, lineage, provenance_backfill, story_moment

LIMIT_MS = 50.0
MB = 1024 * 1024
_ROOT = Path(__file__).parent.parent / "src"


def longest_hold(work: Callable[[], Any]) -> float:
    """The longest time, in ms, a thread that wants to run every 2 ms had to wait meanwhile."""
    gaps, stop = [0.0], threading.Event()

    def beat() -> None:
        last = time.perf_counter()
        while not stop.is_set():
            time.sleep(0.002)
            now = time.perf_counter()
            gaps.append((now - last - 0.002) * 1000)
            last = now

    th = threading.Thread(target=beat)
    th.start()
    try:
        work()
    finally:
        stop.set()
        th.join(timeout=30)
    return max(gaps)


@pytest.fixture(scope="module")
def large(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An office's conversation of 160 MB, its lines as long as real ones."""
    home = tmp_path_factory.mktemp("projects") / "-home-x--osiris-seats-ada"
    home.mkdir()
    path = home / "aaaaaaaa-0000-4000-8000-000000000000.jsonl"
    line = json.dumps({"type": "assistant", "uuid": "u", "timestamp": "2026-01-01T10:00:00Z",
                       "message": {"model": "m-1", "content": "The door stïcks. " * 1500}},
                      ensure_ascii=False).encode() + b"\n"
    with path.open("wb") as f:
        for _ in range(160 * MB // len(line)):
            f.write(line)
    return path


def _plain_loop() -> None:
    end = time.perf_counter() + 0.7
    while time.perf_counter() < end:
        pass


def _packed(path: Path) -> bytes:
    return gzip.compress(path.read_bytes(), 1)


def test_the_meter_sees_a_hold(large: Path) -> None:
    """Decoding it all in one call is what the readers must not do: the meter must tell."""
    raw = large.read_bytes()
    assert longest_hold(lambda: raw.decode().splitlines()) > LIMIT_MS


@pytest.mark.parametrize("reader", [
    "mounts", "moment", "fold", "models", "tools", "split", "cold", "batches", "page", "sidecar"])
def test_no_reader_of_a_large_file_holds_the_others(
    large: Path, reader: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conversation, "find_job", lambda job: {"sessionId": job})
    monkeypatch.setattr(conversation, "find_transcript", lambda state: large)
    raw = large.read_bytes() if reader == "split" else b""
    packed = _packed(large) if reader == "cold" else b""
    kept = lineage._lines_of(large)[:1500] if reader == "sidecar" else []

    def sidecar() -> None:
        provenance_backfill._write_sidecar(tmp_path / "s", 1, 2.0, kept, {"decision:a": 3})
        assert provenance_backfill._read_sidecar(tmp_path / "s", 1, 2.0) == (
            kept, {"decision:a": 3})
        assert provenance_backfill._read_sidecar(tmp_path / "s", 2, 2.0) is None

    work: dict[str, Callable[[], Any]] = {
        "sidecar": sidecar,
        "mounts": lambda: agent_sessions.scan_transcript(large),
        "moment": lambda: story_moment.route_offset("j", "/else", 0, "not-there"),
        "fold": lambda: greatfold.signed_matches_sync(large.parent.parent, "ada"),
        "models": lambda: lineage._models_of(large),
        "tools": lambda: lineage._tool_use_lines(large),
        "split": lambda: soul_store._split_lines(raw),
        "cold": lambda: soul_store._open_cold(None, packed),
        "batches": lambda: [None for _ in soul_store._iter_complete_line_batches(str(large))],
        "page": lambda: conversation.read_page(large),
    }
    # the least of a few, and only what comes on top of a loop that holds nobody: on a busy
    # computer that one makes the others wait too
    held: list[float] = []
    for _ in range(5):
        held.append(longest_hold(work[reader]))
        if held[-1] < LIMIT_MS:
            return
        held[-1] -= longest_hold(_plain_loop)
        if held[-1] < LIMIT_MS:
            return
    pytest.fail(f"{reader} holds the other threads for {min(held):.0f} ms, every time")


def test_no_file_is_searched_as_a_map() -> None:
    """A search in a mapped file waits for the disk with every other thread waiting for it; warm it
    looks harmless, so no clock finds it."""
    files = sorted(_ROOT.rglob("*.py"))
    assert len(files) > 200
    using = [str(p.relative_to(_ROOT)) for p in files for n in ast.walk(ast.parse(p.read_text()))
             if isinstance(n, ast.Import) and any(a.name == "mmap" for a in n.names)]
    assert using == []


@pytest.mark.parametrize("piece", [4, 7, 64])
def test_pieces_find_and_split_like_the_whole(
    piece: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pieces, "PIECE", piece)
    texts = [b"", b"\n", b"a", b"a\n", b"\n\na\n\n", b"one\ntwo\n\nthree and more words\nlast",
             b"no line end in all of these words", b"abcd\nabcd\n", b"abc\nabc\nabc\n"]
    for text in texts:
        f = io.BytesIO(text)
        for end in range(len(text) + 1):
            assert pieces.split_lines(text, end) == text[:end].split(b"\n"), (text, end)
        for pos in range(len(text)):
            assert pieces.line_start(f, pos) == text.rfind(b"\n", 0, pos) + 1
        for needle in (b"a", b"three", b"\n", b"words\nl", b"zz"):
            for at in range(len(text) + 1):
                assert pieces.find_in(f, needle, at) == text.find(needle, at), (text, needle, at)
        if text.endswith(b"\n"):
            assert soul_store._cold_lines(gzip.compress(text)) == text[:-1].split(b"\n")


@pytest.mark.skipif(shutil.which("zstd") is None, reason="zstd is not installed")
def test_a_packed_session_gives_its_first_lines_without_the_rest(tmp_path: Path) -> None:
    plain = tmp_path / "s.jsonl"
    plain.write_text("".join(f'{{"n":{i}}}\n' + ("\n" if i == 1 else "") for i in range(200_000)))
    packed = tmp_path / "s.jsonl.zstd"
    subprocess.run(["zstd", "-q", str(plain), "-o", str(packed)], check=True, timeout=30)
    assert dsh._decompress(packed, 3) == ['{"n":0}', '{"n":1}', '{"n":2}']
    every = dsh._decompress(packed)
    assert every is not None and len(every) == 200_000 and every[-1] == '{"n":199999}'
    packed.write_bytes(packed.read_bytes()[:200])
    assert dsh._decompress(packed) is None and dsh._decompress(plain) is None
