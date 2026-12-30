"""Reading a session's conversation inside the console: pages read backwards from the end,
nothing read whole, tool results folded into their calls, machine text never shown as something
the user typed, and the private routes refusing other origins."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import conversation as conv

SID = "0a1b2c3d-0000-4000-8000-00000000abcd"


def _line(kind: str, content: Any, **extra: Any) -> str:
    return json.dumps({"type": kind, "timestamp": "2026-12-23T10:00:00.000Z",
                       "message": {"role": kind, "content": content}, **extra})


def _talk(n: int) -> list[str]:
    out = []
    for i in range(n):
        out.append(_line("user", f"question {i}"))
        out.append(_line("assistant", [{"type": "text", "text": f"answer {i}"}]))
    return out


def _write(path: Path, lines: list[str], tail: str = "\n") -> Path:
    path.write_text("\n".join(lines) + tail)
    return path


def test_pages_cover_the_file_once_newest_first(tmp_path: Path) -> None:
    f = _write(tmp_path / "t.jsonl", _talk(50))
    first = conv.read_page(f, limit=30)
    assert [i["text"] for i in first["items"]][-2:] == ["question 49", "answer 49"]
    assert first["older"] is not None and first["latest"] == str(f.stat().st_size)
    seen, page = list(first["items"]), first
    while page["older"] is not None:
        page = conv.read_page(f, before=int(page["older"]), limit=30)
        seen = page["items"] + seen
    assert [i["text"] for i in seen] == [t for i in range(50)
                                         for t in (f"question {i}", f"answer {i}")]
    assert len({i["id"] for i in seen}) == 100
    # the whole file read forwards gives the same items: this is what the live stream sees
    forward, _, cursor = conv.read_after(f, 0)
    assert [i["id"] for i in forward] == [i["id"] for i in seen] and cursor == f.stat().st_size


def test_small_chunks_do_not_change_the_answer(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = _write(tmp_path / "t.jsonl", _talk(40))
    want = conv.read_page(f, limit=200)
    monkeypatch.setattr(conv, "CHUNK", 37)
    assert conv.read_page(f, limit=200) == want
    assert [i["id"] for i in conv.read_after(f, 0)[0]] == [i["id"] for i in want["items"]]


def test_a_half_written_last_line_waits_and_nothing_repeats(tmp_path: Path) -> None:
    lines = _talk(2)
    f = tmp_path / "t.jsonl"
    f.write_text("\n".join(lines) + "\n" + lines[0][:25])
    page = conv.read_page(f)
    assert [i["text"] for i in page["items"]] == ["question 0", "answer 0", "question 1",
                                                  "answer 1"]
    with f.open("a") as fh:
        fh.write(lines[0][25:] + "\n")
    more, _, cursor = conv.read_after(f, int(page["latest"]))
    assert [i["text"] for i in more] == ["question 0"] and cursor == f.stat().st_size
    assert conv.read_after(f, cursor)[0] == []


def test_a_huge_line_is_left_out_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(conv, "MAX_LINE", 2000)
    monkeypatch.setattr(conv, "CHUNK", 512)
    big = _line("user", [{"type": "tool_result", "tool_use_id": "t", "content": "x" * 9000}])
    f = _write(tmp_path / "t.jsonl", [*_talk(1), big, *_talk(1)])
    texts = [(i["who"], i["text"]) for i in conv.read_page(f)["items"]]
    assert ("note", "A very large entry was left out here.") in texts
    assert [t for _, t in texts if t.startswith(("question", "answer"))] == [
        "question 0", "answer 0", "question 0", "answer 0"]
    forward = [i["text"] for i in conv.read_after(f, 0)[0]]
    assert forward.count("A very large entry was left out here.") == 1 and len(forward) == 5


def test_a_call_gets_its_result_even_when_the_result_is_on_the_next_page(tmp_path: Path) -> None:
    call = _line("assistant", [{"type": "tool_use", "id": "toolu_1", "name": "Bash",
                                "input": {"command": "ls -la", "description": "List files"}}])
    result = _line("user", [{"type": "tool_result", "tool_use_id": "toolu_1",
                             "content": [{"type": "text", "text": "a.txt"}], "is_error": False}])
    f = _write(tmp_path / "t.jsonl", [call, *_talk(3), result])
    older = conv.read_page(f, limit=3)
    assert older["older"] is not None
    page = conv.read_page(f, before=int(older["older"]), limit=50)
    tool = page["items"][0]["tool"]
    assert tool["name"] == "Command" and tool["summary"] == "List files" and tool["ok"] is True
    assert tool["detail"].startswith("ls -la") and tool["detail"].endswith("a.txt")
    pending = conv.read_page(_write(tmp_path / "p.jsonl", [call]))["items"][0]["tool"]
    assert pending["ok"] is None


def test_a_long_result_is_cut_and_says_so(tmp_path: Path) -> None:
    call = _line("assistant", [{"type": "tool_use", "id": "t", "name": "mcp__osiris__inbox",
                                "input": {"q": "x"}}])
    result = _line("user", [{"type": "tool_result", "tool_use_id": "t", "is_error": True,
                             "content": "y" * 10000}])
    tool = conv.read_page(_write(tmp_path / "t.jsonl", [call, result]))["items"][0]["tool"]
    assert tool["ok"] is False and tool["name"] == "Osiris: inbox"
    assert len(tool["detail"]) < 4100 and "(cut, " in tool["detail"]


def test_only_typed_words_are_the_operators(tmp_path: Path) -> None:
    lines = [
        _line("user", "please look at the backup"),
        _line("user", "┌─ osiris mail · DM #1 ──\n│ from : thoth"),
        _line("user", "<task-notification>done</task-notification>"),
        _line("user", "the launch brief"),
        _line("user", "caveat text", isMeta=True),
        _line("user", [{"type": "text", "text": "typed as a block"}]),
        _line("assistant", [{"type": "thinking", "thinking": "", "signature": "sealed"},
                            {"type": "text", "text": "visible"}]),
        _line("assistant", [{"type": "text", "text": "side"}], isSidechain=True),
        json.dumps({"type": "queue-operation", "content": "x"}), "not json at all",
    ]
    items = conv.read_page(_write(tmp_path / "t.jsonl", lines), intent="the launch brief")["items"]
    assert [(i["who"], i["text"][:12]) for i in items] == [
        ("you", "please look "), ("note", "┌─ osiris ma"), ("note", "<task-notifi"),
        ("note", "the launch b"), ("note", "caveat text"), ("you", "typed as a b"),
        ("agent", "visible")]


def test_the_transcript_is_found_by_the_sessions_own_id(tmp_path: Path) -> None:
    mine, other = tmp_path / "-a-b" / f"{SID}.jsonl", tmp_path / "-a-b" / "newer.jsonl"
    mine.parent.mkdir()
    mine.write_text("")
    other.write_text("")
    assert conv.find_transcript({"sessionId": SID}, tmp_path) == mine
    assert conv.find_transcript({"sessionId": "../../etc/passwd"}, tmp_path) is None
    assert conv.find_transcript({"sessionId": "1" + SID[1:]}, tmp_path) is None
    assert conv.find_transcript({}, tmp_path) is None


def test_of_two_copies_the_one_written_last_is_read(tmp_path: Path) -> None:
    old, new = tmp_path / "-a-seat" / f"{SID}.jsonl", tmp_path / "-z-work" / f"{SID}.jsonl"
    for at, f in ((1_000, old), (2_000, new)):
        f.parent.mkdir()
        f.write_text("{}")
        os.utime(f, (at, at))
    gone = tmp_path / "-moved-away" / f"{SID}.jsonl"      # the session has just changed folders
    assert conv.find_transcript({"sessionId": SID, "linkScanPath": str(gone)}, tmp_path) == new
    os.utime(old, (3_000, 3_000))
    assert conv.find_transcript({"sessionId": SID}, tmp_path) == old


def test_job_ids_cannot_leave_the_jobs_folder(tmp_path: Path) -> None:
    (tmp_path / "ok1").mkdir()
    (tmp_path / "ok1" / "state.json").write_text("{}")
    assert conv.find_job("ok1", tmp_path) == {}
    assert conv.find_job("../ok1", tmp_path) is None and conv.find_job("a/b", tmp_path) is None


@pytest.mark.timeout(120)   # a stream that never ends is a hang; 23 s alone
async def test_the_routes_serve_a_page_and_refuse_other_origins(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.app import create_app, get_pool
    from src.orchestrator.trigger import HarnessListUnreadable

    jobs, projects = tmp_path / "jobs", tmp_path / "projects"
    (jobs / "cafe1234").mkdir(parents=True)
    (projects / "-x").mkdir(parents=True)
    (jobs / "cafe1234" / "state.json").write_text(json.dumps({
        "sessionId": SID, "name": "[OS] Ada", "state": "done", "cwd": "/home/x/ada",
        "updatedAt": "2026-12-01T10:00:00Z"}))
    _write(projects / "-x" / f"{SID}.jsonl", _talk(3))
    monkeypatch.setattr("src.orchestrator.home.JOBS", jobs)
    monkeypatch.setattr(conv, "PROJECTS", projects)

    async def unreadable() -> list[dict[str, Any]]:
        raise HarnessListUnreadable("no answer")

    monkeypatch.setattr("src.orchestrator.trigger._claude_agents_json_strict", unreadable)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def get(path: str, host: str = "127.0.0.1", base: str = "http://127.0.0.1:8011",
                  **headers: str) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
            return await c.get(path, headers=headers)

    ok = await get("/sessions/cafe1234/conversation?limit=4")
    body = ok.json()
    assert ok.status_code == 200 and body["name"] == "Ada" and body["state"] == "finished"
    assert set(body) >= {"id", "name", "project", "state", "can", "url", "items", "older",
                         "latest"}
    assert [i["text"] for i in body["items"]] == ["question 1", "answer 1", "question 2",
                                                  "answer 2"]
    assert (await get(f"/sessions/cafe1234/conversation?before={body['older']}")
            ).json()["items"][0]["text"] == "question 0"
    assert (await get("/sessions/cafe1234/conversation?before=abc")).status_code == 400
    assert (await get("/sessions/nope0000/conversation")).status_code == 404
    refused = [await get("/sessions/cafe1234/conversation", host="10.0.0.9"),
               await get("/sessions/cafe1234/conversation", origin="https://evil.example"),
               await get("/sessions/cafe1234/conversation", base="http://evil.example:8011"),
               await get("/sessions/cafe1234/conversation", **{"sec-fetch-site": "cross-site"}),
               await get("/sessions/cafe1234/conversation/stream", host="10.0.0.9")]
    assert [r.status_code for r in refused] == [403] * 5
    # a brief look gives what there is now, says when to come again, and ends by itself
    brief = await asyncio.wait_for(
        get("/sessions/cafe1234/conversation/stream?after=0&brief=1"), 10)
    assert brief.text.startswith("retry: 1000") and brief.text.count("event: item") == 6
    none = await asyncio.wait_for(
        get(f"/sessions/cafe1234/conversation/stream?after={body['latest']}&brief=1"), 10)
    assert none.text == "retry: 1000\n\n"
    app.state.shutting_down.set()
    # a reconnecting browser's Last-Event-ID beats the old ?after=
    assert (await get("/sessions/cafe1234/conversation/stream?after=0",
                      **{"last-event-id": "oops"})).status_code == 400
    ended = await get(f"/sessions/cafe1234/conversation/stream?after={body['latest']}")
    assert ended.status_code == 200 and ended.text == ""
    # asking to replay from further back than a stream should: the page reloads instead
    monkeypatch.setattr(conv, "AFTER_REACH", 10)
    far = await get("/sessions/cafe1234/conversation/stream?after=0")
    assert far.text.startswith("event: reset")


def test_where_the_line_says_it_came_from_decides_who_spoke(tmp_path: Path) -> None:
    human, task = {"origin": {"kind": "human"}}, {"origin": {"kind": "task-notification"}}
    lines = [
        _line("user", "<b>bold</b> is what I typed", **human),
        _line("user", "Caveat: I typed this", **human),
        _line("user", "<task-notification>x</task-notification>", **task),
        _line("user", "Project: x  [thread:open] a reminder", entrypoint="sdk-cli"),
        _line("user", "You are Ada g1, agent:abc-g1, working osiris, bound.", **human),
        _line("user", "┌─ osiris mail · DM #1 ──\n│ from : a", **human),
        _line("user", "Project: x  [thread:open] an old line with no record"),
        _line("user", "words typed long ago"),
    ]
    items = conv.read_page(_write(tmp_path / "t.jsonl", lines))["items"]
    assert [i["who"] for i in items] == ["you", "you", "note", "note", "note", "note", "note",
                                         "you"]


def test_every_event_carries_the_end_of_its_own_line(tmp_path: Path) -> None:
    call = _line("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash",
                                "input": {"command": "ls"}}])
    result = _line("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}])
    two = _line("assistant", [{"type": "text", "text": "first"},
                              {"type": "text", "text": "second"}])
    f = _write(tmp_path / "t.jsonl", [*_talk(1), call, result, two])
    events, end = conv.events_after(f, 0)
    ends, starts = [], []
    pos = 0
    for raw in f.read_bytes().split(b"\n")[:-1]:
        starts.append(pos)
        pos += len(raw) + 1
        ends.append(pos)
    assert [(k, c) for k, _, c in events] == [
        ("item", ends[0]), ("item", ends[1]), ("item", ends[2]), ("update", ends[3]),
        ("item", starts[4]), ("item", ends[4])] and end == ends[4]
    # read one of five, drop, reconnect from that event's cursor: the other four still arrive
    again, _ = conv.events_after(f, events[0][2])
    assert [e for _, e, _ in again] == [e for _, e, _ in events[1:]]
