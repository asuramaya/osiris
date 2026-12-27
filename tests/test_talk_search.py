"""Search in conversations: what was said is found in the transcript files, newest first, in pieces;
tool output and thoughts are not searched; a line that looks like a key is hidden; one search at a
time. Made-up conversations only."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.api.app import create_app
from src.orchestrator import conversation as conv
from src.orchestrator import talk_search as ts

SID1 = "11111111-1111-4111-8111-111111111111"
SID2 = "22222222-2222-4222-8222-222222222222"


def _turn(kind: str, content: Any, at: str = "2026-12-20T10:00:00.000Z",
          ascii_only: bool = False, **extra: Any) -> str:
    body = {"parentUuid": None, "isSidechain": False, "type": kind, "timestamp": at,
            "message": {"role": kind, "content": content}, **extra}
    return json.dumps(body, ensure_ascii=ascii_only)


def _world(tmp_path: Path, files: dict[str, tuple[str, list[str]]]) -> tuple[Path, Path]:
    jobs, projects = tmp_path / "jobs", tmp_path / "projects"
    (projects / "-x").mkdir(parents=True)
    for job, (sid, lines) in files.items():
        (jobs / job).mkdir(parents=True)
        (jobs / job / "state.json").write_text(json.dumps({
            "sessionId": sid, "name": f"[OS] {job}", "intent": "the launch brief"}))
        (projects / "-x" / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")
    return jobs, projects


def _piece(tmp: tuple[Path, Path], q: str, **kw: Any) -> dict[str, Any]:
    ts.begin("t")
    return ts.search_piece(q, kw.pop("cursor", None), run="t", jobs_root=tmp[0],
                           projects=tmp[1], **kw)


def test_what_was_said_is_found_with_its_place_and_nothing_else(tmp_path: Path) -> None:
    lines = [
        _turn("user", "please look at the saffron invoice"),
        _turn("assistant", [{"type": "text", "text": "The saffron total is in cents."}]),
        _turn("assistant", [{"type": "thinking", "thinking": "saffron in a thought"}]),
        _turn("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "saffron output"}]),
        _turn("assistant", [{"type": "tool_use", "id": "t2", "name": "Bash",
                             "input": {"command": "grep saffron"}}]),
        json.dumps({"type": "api-request-blob", "message": "saffron bookkeeping"}),
        _turn("user", "saffron", isMeta=True),
    ]
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    out = _piece(world, "SAFFRON")
    assert [h["who"] for h in out["hits"]] == ["agent", "you"] or len(out["hits"]) == 2
    assert {h["job"] for h in out["hits"]} == {"ada1"} and out["next"] is None
    assert all(h["name"] == "Ada1" for h in out["hits"])
    assert any("cents" in h["line"] for h in out["hits"])
    # the place is one the conversation page itself gives to an item
    ids = [i["id"] for i in conv.read_page(world[1] / "-x" / f"{SID1}.jsonl", intent="")["items"]]
    assert all(h["at_item"] in ids for h in out["hits"])


def test_words_and_files_an_agent_sent_are_found_and_other_calls_are_not(tmp_path: Path) -> None:
    def call(n: int, name: str, args: dict[str, Any]) -> str:
        # as the harness writes it, without spaces
        body = {"parentUuid": None, "type": "assistant", "timestamp": f"2026-12-20T10:0{n}:00.000Z",
                "message": {"role": "assistant", "content": [
                    {"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": args}]}}
        return json.dumps(body, separators=(",", ":"))
    lines = [
        call(1, "SendMessage", {"to": "bo", "summary": "the invoice",
                                "message": "The saffron total is right."}),
        call(2, "mcp__osiris__send", {"to_agent": "cy",
                                      "body": "Please count the saffron again."}),
        call(3, "SendUserFile", {"files": ["/x/a.png"], "caption": "The saffron shelf"}),
        call(4, "Bash", {"command": "echo saffron"}),
        call(5, "mcp__osiris__search", {"query": "saffron"}),
        call(6, "SendMessage", {"to": "bo", "message": "saffron password: not-a-real-password"}),
    ]
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    hits = _piece(world, "saffron")["hits"]
    assert [(h["at_item"], h["who"], h["hidden"]) for h in hits] == [
        ("toolu_6", "agent", True), ("toolu_3", "agent", False), ("toolu_2", "agent", False),
        ("toolu_1", "agent", False)]
    assert hits[0]["line"] == "" and hits[2]["line"] == "Please count the saffron again."
    ids = [i["id"] for i in conv.read_page(world[1] / "-x" / f"{SID1}.jsonl", intent="")["items"]]
    assert all(h["at_item"] in ids for h in hits)


def test_all_words_must_be_there_and_case_does_not_matter(tmp_path: Path) -> None:
    lines = [_turn("user", "The Blue door is open"), _turn("user", "a blue window")]
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    assert len(_piece(world, "door BLUE")["hits"]) == 1
    assert _piece(world, "door window")["hits"] == []


def test_words_as_json_writes_them(tmp_path: Path) -> None:
    lines = [
        _turn("user", "Über die Brücke", ascii_only=True),      # escaped: \u00dcber
        _turn("user", "über die Brücke", ascii_only=False),     # as written
        _turn("user", "first line\nbridge on the second", ascii_only=True),
        _turn("user", 'she said "bridge" twice'),
    ]
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    assert len(_piece(world, "über")["hits"]) == 2
    assert len(_piece(world, "brücke")["hits"]) == 2
    both = _piece(world, "line bridge")["hits"]
    assert len(both) == 1 and both[0]["line"] in ("first line", "bridge on the second")
    assert _piece(world, "bridge second")["hits"][0]["line"] == "bridge on the second"
    assert len(_piece(world, "bridge")["hits"]) == 2


def test_a_line_that_looks_like_a_key_is_hidden_but_still_a_place(tmp_path: Path) -> None:
    secret = "sk-ant-" + "a1B2c3D4" * 4
    lines = [_turn("user", f"the deploy key is {secret} for the deploy"),
             _turn("user", "password = not-a-real-password for the deploy"),
             _turn("user", "the deploy went well, commit 4ec55088f1d2a3b4c5d6e7f8091a2b3c4d5e6f70")]
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    hits = _piece(world, "deploy")["hits"]
    assert len(hits) == 3
    hidden = [h for h in hits if h["hidden"]]
    assert len(hidden) == 2 and all(h["line"] == "" and h["at_item"] for h in hidden)
    assert [h["line"] for h in hits if not h["hidden"]][0].startswith("the deploy went well")
    assert secret not in json.dumps(hits)


def test_newest_first_and_in_pieces(tmp_path: Path) -> None:
    old = [_turn("user", "walnut one", at="2026-12-01T10:00:00.000Z")]
    new = [_turn("user", "walnut two", at="2026-12-24T10:00:00.000Z"),
           _turn("user", "walnut three", at="2026-12-24T11:00:00.000Z")]
    world = _world(tmp_path, {"old1": (SID1, old), "new1": (SID2, new)})
    import os
    os.utime(world[1] / "-x" / f"{SID1}.jsonl", (1_000_000_000, 1_000_000_000))
    whole = _piece(world, "walnut")
    assert [h["line"] for h in whole["hits"]] == ["walnut three", "walnut two", "walnut one"]
    # no time at all: nothing is read, and the cursor says so; going on from it finds the same
    assert _piece(world, "walnut", budget=0.0)["hits"] == []
    cur: dict[str, Any] | None = None
    got: list[str] = []
    for _ in range(20):
        piece = _piece(world, "walnut", cursor=cur, budget=0.02)
        got += [h["line"] for h in piece["hits"]]
        cur = piece["next"]
        if cur is None:
            break
    assert sorted(got) == sorted(["walnut one", "walnut two", "walnut three"])


def test_one_file_read_in_pieces_finds_every_line_once(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(ts, "CHUNK", 4096)
    lines = [_turn("user", f"filler {i} " + "x" * 700) for i in range(80)]
    lines[10] = _turn("user", "needle early")
    lines[70] = _turn("user", "needle late")
    world = _world(tmp_path, {"ada1": (SID1, lines)})
    path = world[1] / "-x" / f"{SID1}.jsonl"
    ts.begin("t")
    seen: list[str] = []
    end: int | None = None
    for _ in range(200):
        calls = [0]

        def stop(c: list[int] = calls) -> bool:
            c[0] += 1
            return c[0] > 3          # three chunks at a time

        found, end = ts.scan_file(path, ["needle"], ts.needles_of(["needle"]), end=end,
                                  deadline=1e12, stop=stop, room=lambda: 20)
        seen += [h["line"] for h in found]
        if end is None:
            break
    assert sorted(seen) == ["needle early", "needle late"]


def test_a_new_search_ends_the_old_one(tmp_path: Path) -> None:
    world = _world(tmp_path, {"ada1": (SID1, [_turn("user", "pear")])})
    ts.begin("first")
    ts.begin("second")
    out = ts.search_piece("pear", None, run="first", jobs_root=world[0], projects=world[1])
    assert out.get("ended") is True and out["hits"] == []
    stopped = threading.Event()
    stopped.set()
    ts.begin("third")
    out = ts.search_piece("pear", None, run="third", cancelled=stopped, jobs_root=world[0],
                          projects=world[1])
    assert out["hits"] == []


def test_only_sessions_the_conversation_page_can_open(tmp_path: Path) -> None:
    world = _world(tmp_path, {"ada1": (SID1, [_turn("user", "plum")])})
    (world[0] / "ghost").mkdir()
    (world[0] / "ghost" / "state.json").write_text(json.dumps({"sessionId": SID2}))
    (world[1] / "-x" / "loose.jsonl").write_text(_turn("user", "plum") + "\n")
    assert [r["job"] for r in ts.searchable(world[0], world[1])] == ["ada1"]


def test_key_check() -> None:
    for bad in ("-----BEGIN " + "RSA PRIVATE KEY-----", "ghp_" + "a" * 24, "api_key: abcdef123456",
                "postgresql://osiris:hunter2x@db/x", "token=abcdefghijk", "Zx9" * 12):
        assert ts.looks_like_key(bad), bad
    for fine in ("commit 4ec55088f1d2a3b4c5d6e7f8091a2b3c4d5e6f70", "the token budget is low",
                 "a plain sentence about keys on a piano", "session 7f55e73e-c2c7-4f65-87a5"):
        assert not ts.looks_like_key(fine), fine


async def test_the_route_is_the_conversation_pages_own_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _world(tmp_path, {"ada1": (SID1, [_turn("user", "quince jam")])})
    monkeypatch.setattr("src.orchestrator.home.JOBS", world[0])
    monkeypatch.setattr(conv, "PROJECTS", world[1])
    app = create_app()

    async def post(host: str = "127.0.0.1", base: str = "http://127.0.0.1:8011",
                   ctype: str = "application/json", **headers: str) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=base) as c:
            return await c.post("/find/conversations", content=json.dumps(
                {"q": "quince", "run": "r1"}), headers={"content-type": ctype, **headers})

    ok = await post()
    assert ok.status_code == 200 and [h["job"] for h in ok.json()["hits"]] == ["ada1"]
    assert (await post(host="10.0.0.9")).status_code == 403
    assert (await post(origin="https://evil.example")).status_code == 403
    assert (await post(ctype="text/plain")).status_code in (403, 422)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        assert (await c.get("/find/conversations?q=quince")).status_code in (404, 405)


def test_the_page_rows_say_where_it_is_and_hide_what_is_hidden() -> None:
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    static = Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "search.js"
    script = f"""
    global.openAddress = (a) => a;
    const s = require({json.dumps(str(static))});
    const T = s.TALKFIND;
    Object.assign(T, {{started: true, done: false, note: 'Looking further back, now at Tuesday',
      cap: 20, hits: [{{job: 'j1', at_item: '5.0', at: '2026-12-24T10:00:00Z', name: 'Ada',
        who: 'you', line: 'a plain line', hidden: false}},
        {{job: 'j2', at_item: '9.1', at: '2026-12-23T10:00:00Z', name: 'Bo', who: 'agent',
        line: '', hidden: true}}]}});
    const rows = s.talkFindRows();
    const out = {{cats: [...new Set(rows.map(r => r.cat))], labels: rows.map(r => r.label),
      keeps: rows.map(r => !!r.keep), hint: rows[0].hint, opens: rows[1].run()}};
    T.done = true; T.hits = [];
    out.none = s.talkFindRows().map(r => r.label);
    T.ended = true;
    out.ended = s.talkFindRows().map(r => r.label);
    process.stdout.write(JSON.stringify(out));
    """
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True)
    out = json.loads(done.stdout)
    assert out["cats"] == ["In conversations"]
    assert out["labels"] == ["a plain line", "A line here is hidden, it looks like it holds a key.",
                             "Looking further back, now at Tuesday\u2026"]
    assert out["keeps"] == [False, False, True]
    assert "Ada" in out["hint"] and out["hint"].endswith("you")
    assert out["opens"] == {"open": "agent:j2", "v": "chat", "at": "9.1"}
    assert out["none"] == ["Nothing said in a conversation matches."]
    # a search another tab ended does not say that nothing matches
    assert out["ended"] == ["This search stopped, another one began. Search again"]


def test_the_words_never_travel_in_an_address_or_reach_the_search_log() -> None:
    root = Path(__file__).resolve().parents[1] / "src"
    page = (root / "ui" / "static" / "search.js").read_text()
    assert "method: 'POST'" in page and "'/find/conversations?" not in page
    assert "/find/conversations?" not in (root / "ui" / "static" / "console.js").read_text()
    code = (root / "orchestrator" / "talk_search.py").read_text()
    assert "search_log" not in code and "logging" not in code and "print(" not in code


def test_a_file_written_to_during_the_search_is_not_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    import time

    monkeypatch.setattr(ts, "THREADS", 1)
    monkeypatch.setattr(ts, "MAX_HITS", 1)
    sids = [f"{n}{n}{n}{n}{n}{n}{n}{n}-1111-4111-8111-111111111111" for n in (3, 4, 5)]
    world = _world(tmp_path, {f"job{n}": (sid, [_turn("user", f"cherry from job{n}")])
                              for n, sid in zip((3, 4, 5), sids, strict=True)})
    now = time.time()
    for n, sid in zip((3, 4, 5), sids, strict=True):
        os.utime(world[1] / "-x" / f"{sid}.jsonl", (now - 100 * n, now - 100 * n))
    seen: list[str] = []
    first = _piece(world, "cherry")
    seen += [h["job"] for h in first["hits"]]
    assert seen == ["job3"] and first["next"] is not None
    # a file that was never started is written to now: newer than where the search has got to
    os.utime(world[1] / "-x" / f"{sids[2]}.jsonl", (now + 50, now + 50))
    cur = first["next"]
    for _ in range(10):
        piece = _piece(world, "cherry", cursor=cur)
        seen += [h["job"] for h in piece["hits"]]
        cur = piece["next"]
        if cur is None:
            break
    assert sorted(seen) == ["job3", "job4", "job5"]
