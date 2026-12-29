"""Reading the conversation of an agent that does not run: one page at a time from its file or
from the store, the cursor going on into the session before, and nothing started or written."""
from __future__ import annotations

import asyncio
import gzip
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import inside

SID_A = "0a1b2c3d-0000-4000-8000-00000000abcd"
SID_B = "1b2c3d4e-0000-4000-8000-00000000abcd"


def _line(kind: str, text: str) -> str:
    content: Any = text if kind == "user" else [{"type": "text", "text": text}]
    return json.dumps({"parentUuid": None, "type": kind, "timestamp": "2026-12-23T10:00:00.000Z",
                       "message": {"role": kind, "content": content}})


def _talk(n: int, tag: str) -> list[str]:
    return [x for i in range(n) for x in (_line("user", f"{tag} question {i}"),
                                          _line("assistant", f"{tag} answer {i}"))]


def _file(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n")
    return path


def _session(sid: str, path: Path | None, day: int) -> inside.Session:
    at = datetime(2026, 12, day, tzinfo=UTC)
    return inside.Session(sid, path, at, at, "file" if path else "store")


def test_a_cursor_names_the_session_and_the_place_in_it() -> None:
    assert inside.parse_joint(None) == (0, None)
    assert inside.parse_joint("2:") == (2, None)
    assert inside.parse_joint("1:4096") == (1, 4096)
    for bad in ("x", "-1:3", "0:y", "0:-5"):
        with pytest.raises(ValueError):
            inside.parse_joint(bad)


def test_a_page_runs_back_over_the_joint_into_the_session_before(tmp_path: Path) -> None:
    newer = _file(tmp_path / f"{SID_A}.jsonl", _talk(3, "new"))
    older = _file(tmp_path / f"{SID_B}.jsonl", _talk(3, "old"))
    rows = [_session(SID_A, newer, 28), _session(SID_B, older, 20)]
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(6):
        page: Any = asyncio.run(inside.seat_page(None, "seat:x", before=cursor, limit=4,  # type: ignore[arg-type]
                                                 sessions=rows))
        seen = [i["text"] for i in page["items"]] + seen
        cursor = page["older"]
        if cursor is None:
            break
    assert cursor is None
    assert seen[0] == "old question 0" and seen[-1] == "new answer 2"
    assert len(seen) == 12 and len(set(seen)) == 12      # every line once, none twice


def test_the_page_says_which_session_it_is_and_whether_an_earlier_one_follows(
        tmp_path: Path) -> None:
    f = _file(tmp_path / f"{SID_A}.jsonl", _talk(2, "x"))
    rows = [_session(SID_A, f, 28), _session(SID_B, f, 20)]
    page: Any = asyncio.run(inside.seat_page(None, "seat:x", before=None, limit=50,  # type: ignore[arg-type]
                                             sessions=rows))
    assert page["session"]["id"] == SID_A and page["earlier"] is True and page["older"] == "1:"
    assert page["sessions"] == 2


def test_a_seat_without_any_session_has_nothing_to_show() -> None:
    assert asyncio.run(inside.seat_page(None, "seat:x", before=None, sessions=[])) is None  # type: ignore[arg-type]


class _Pool:
    """The store's two tables for one session: a cold blob of the first lines, hot rows after."""

    def __init__(self, cold: list[bytes], hot: list[bytes]) -> None:
        self.cold, self.hot = cold, hot

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if "soul_lines_cold" not in sql or not self.cold:
            return None
        return {"content_gzip": gzip.compress(b"".join(x + b"\n" for x in self.cold))}

    async def fetch(
        self, sql: str, _harness: str, _anchor: str, *args: Any,
    ) -> list[dict[str, Any]]:
        first = len(self.cold)
        rows = [{"line_idx": first + i, "raw_line": r} for i, r in enumerate(self.hot)]
        if "DESC" in sql:
            low, below, n = args
            rows = [r for r in rows
                    if r["line_idx"] >= low and (below is None or r["line_idx"] < below)]
            return sorted(rows, key=lambda r: -r["line_idx"])[:n]
        start, n = args
        return [r for r in rows if r["line_idx"] >= start][:n]


def _store(monkeypatch: pytest.MonkeyPatch, cold: list[str], hot: list[str]) -> _Pool:
    async def nothing(_pool: Any) -> None:
        return None

    monkeypatch.setattr("src.ingest.soul_dicts.ensure_dictionaries", nothing)
    return _Pool([x.encode() for x in cold], [x.encode() for x in hot])


def test_a_session_only_in_the_store_is_read_from_hot_and_cold_lines(
        monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _talk(6, "stored")
    pool = _store(monkeypatch, lines[:7], lines[7:])
    seen: list[str] = []
    before: int | None = None
    for _ in range(8):
        page = asyncio.run(inside._store_page(pool, "0a1b2c3d", before=before, limit=4, intent=""))  # type: ignore[arg-type]
        seen = [i["text"] for i in page["items"]] + seen
        if page["older"] is None:
            break
        before = int(page["older"])
    assert seen[0] == "stored question 0" and seen[-1] == "stored answer 5"
    assert len(seen) == 12 and len(set(seen)) == 12


def test_nothing_in_it_writes_or_starts_anything() -> None:
    text = Path(inside.__file__).read_text()
    for word in (r"write_bytes", r"write_text", r"(?<![_\w])open\(", r"rematerialize",
                 r"subprocess", r"launch"):
        assert not re.search(word, text), word


def test_a_search_goes_over_every_session_and_each_hit_opens_a_page_with_it_on(
        tmp_path: Path) -> None:
    newer = _file(tmp_path / f"{SID_A}.jsonl",
                  _talk(3, "new") + [_line("user", "the harbor plan")])
    older = _file(tmp_path / f"{SID_B}.jsonl",
                  [_line("user", "an old harbor note")] + _talk(2, "old"))
    rows = [_session(SID_A, newer, 28), _session(SID_B, older, 20)]
    out: Any = asyncio.run(inside.find(None, "seat:x", "harbor", None, sessions=rows))  # type: ignore[arg-type]
    assert out["next"] is None and [h["line"] for h in out["hits"]] == [
        "the harbor plan", "an old harbor note"]
    assert [h["cursor"].split(":")[0] for h in out["hits"]] == ["0", "1"]
    page: Any = asyncio.run(inside.seat_page(None, "seat:x", before=out["hits"][1]["cursor"],  # type: ignore[arg-type]
                                             limit=50, sessions=rows))
    assert "an old harbor note" in [i["text"] for i in page["items"]]


def test_an_agent_is_found_in_the_session_it_worked_in() -> None:
    a, b = _session(SID_A, None, 28), _session(SID_B, None, 20)
    a.agents, b.agents = {"agent:one-ii"}, {"agent:one"}
    assert inside.start_of([a, b], "agent:one") == "1:"
    assert inside.start_of([a, b], "agent:other") is None


def test_reading_on_from_a_place_reaches_the_newest_over_the_joints(tmp_path: Path) -> None:
    newer = _file(tmp_path / f"{SID_A}.jsonl", _talk(3, "new"))
    older = _file(tmp_path / f"{SID_B}.jsonl", _talk(3, "old"))
    rows = [_session(SID_A, newer, 28), _session(SID_B, older, 20)]
    # a page that ends in the middle of the old session says where the newer part begins
    mid: Any = asyncio.run(inside.seat_page(None, "seat:x", before="1:", limit=2,  # type: ignore[arg-type]
                                            sessions=rows))
    assert mid["newer"] == "0:0"                      # its own end is the start of the newer one
    cursor = mid["older"]
    seen: list[str] = []
    for _ in range(10):
        got: Any = asyncio.run(inside.seat_forward(None, "seat:x", after=cursor, limit=4,  # type: ignore[arg-type]
                                                   sessions=rows))
        seen += [i["text"] for i in got["items"]]
        if got["newer"] is None:
            break
        cursor = got["newer"]
    assert seen[-1] == "new answer 2" and "old answer 2" in seen
    assert len(seen) == len(set(seen))


def test_the_search_through_all_conversations_also_reads_agents_that_do_not_run(
        tmp_path: Path) -> None:
    import functools

    from src.orchestrator import talk_search

    f = _file(tmp_path / f"{SID_A}.jsonl", _talk(2, "x") + [_line("user", "the harbor plan")])
    row = {"job": f"seat:ab/{SID_A}", "path": f, "mtime_ns": f.stat().st_mtime_ns,
           "size": f.stat().st_size, "name": "Ada", "intent": "",
           "hit": {"seat": "seat:ab", "project": "harbor"},
           "opens": functools.partial(inside._opens, f, 3)}
    talk_search.begin("t")
    out = talk_search.search_piece("harbor", None, run="t", extra_rows=[row],
                                   jobs_root=tmp_path / "none", projects=tmp_path / "none")
    [hit] = out["hits"]
    assert hit["seat"] == "seat:ab" and hit["name"] == "Ada" and hit["line"] == "the harbor plan"
    assert hit["cursor"].startswith("3:")
