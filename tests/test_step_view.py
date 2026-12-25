"""What a step looks like: real changes and output, bounded, never the lines of a secret file."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.orchestrator import conversation, step_view


def _patch(*lines: str, at: int = 5) -> list[dict[str, Any]]:
    return [{"oldStart": at, "oldLines": 2, "newStart": at, "newLines": 2, "lines": list(lines)}]


def test_a_command_shows_what_it_printed_its_code_and_the_files_it_changed() -> None:
    view = step_view.call_view("Bash", {"command": "make x"})
    done = {"stdout": "one\n\x1b[31mtwo\x1b[0m", "stderr": "warned", "interrupted": False,
            "bashEditDiff": {"files": [{"filePath": "/w/a.py", "hunks": _patch(" s", "-a", "+b")}],
                             "moreFiles": 2}}
    view |= step_view.result_view(done, "one two")
    assert view["kind"] == "command" and view["output"] == "one\ntwo\nwarned"
    d = view["diffs"][0]
    assert (d["path"], d["added"], d["removed"], d["more_files"]) == ("/w/a.py", 1, 1, 2)
    assert d["hunks"] == [{"old": 5, "new": 5, "lines": [" s", "-a", "+b"]}]
    failed = step_view.result_view(None, "Exit code 2\nno such file")
    assert failed == {"exit": 2, "output": "no such file"}
    assert step_view.result_view({"stdout": "", "backgroundTaskId": "b1"}, "") == {
        "background": True}


def test_an_edit_shows_what_is_meant_and_then_what_was_done() -> None:
    call = step_view.call_view("Edit", {"file_path": "/w/a.py", "old_string": "a",
                                        "new_string": "b\nc"})
    assert call["diffs"][0]["hunks"][0]["lines"] == ["-a", "+b", "+c"]
    assert call["diffs"][0]["hunks"][0]["new"] is None                # no line number is guessed
    done = step_view.result_view({"filePath": "/w/a.py", "structuredPatch": _patch("-a", "+b"),
                                  "originalFile": "never sent"}, "The file has been updated")
    assert done["diffs"][0]["hunks"][0]["new"] == 5 and "output" not in done
    assert "never sent" not in json.dumps(done)
    made = step_view.result_view({"type": "create", "filePath": "/w/n.py", "content": "x\ny",
                                  "structuredPatch": []}, "")
    assert made["diffs"][0]["new_file"] is True and made["diffs"][0]["added"] == 2


def test_the_lines_of_a_file_the_console_never_shows_are_not_shown_here_either() -> None:
    home = str(Path.home())
    for path in ("/w/.env", f"{home}/.ssh/config", "/w/api_token.txt"):
        for view in (step_view.call_view("Write", {"file_path": path, "content": "hush-hush"}),
                     step_view.result_view({"bashEditDiff": {"files": [
                         {"filePath": path, "hunks": _patch("+hush-hush")}]}}, "")):
            assert view["diffs"][0]["why"] and view["diffs"][0]["added"] == 1
            assert "hush-hush" not in json.dumps(view["diffs"]), path


def test_everything_is_bounded_and_every_file_gets_its_share() -> None:
    big = {"filePath": "/w/big.py", "hunks": _patch(*["+x"] * 5000)}
    small = {"filePath": "/w/small.py", "hunks": _patch(*["+y"] * 10)}
    d = step_view.result_view({"bashEditDiff": {"files": [big, small] + [big] * 30}}, "")["diffs"]
    assert len(d) == step_view.DIFF_FILES and d[-1]["more_files"] == 20
    assert "more" not in d[1] and d[0]["more"] == 5000 - len(d[0]["hunks"][0]["lines"])
    assert all(len(f["hunks"][0]["lines"]) >= 10 for f in d)
    out = step_view.result_view(None, "a" * 50_000 + "THE END")["output"]
    assert len(out) < 4200 and out.endswith("THE END") and "left out here" in out


def test_a_page_of_a_conversation_carries_the_view_and_when_it_ended(tmp_path: Path) -> None:
    rows = [
        {"type": "assistant", "timestamp": "2026-12-25T10:00:00Z", "message": {"content": [
            {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}},
            {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pwd"}}]}},
        {"type": "user", "timestamp": "2026-12-25T10:00:03Z", "toolUseResult": {"stdout": "whose?"},
         "message": {"content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": "a"},
             {"type": "tool_result", "tool_use_id": "t2", "content": "b"}]}}]
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    tools = [i["tool"] for i in conversation.read_page(path)["items"]]
    # two results on one line: the harness's one record belongs to neither for certain
    assert [t["view"]["output"] for t in tools] == ["a", "b"]
    assert tools[0]["ended"] == "2026-12-25T10:00:03Z"
