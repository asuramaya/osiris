# ruff: noqa: E501
"""What each item of a conversation is, decided once on the server, on real shapes of transcripts."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from src.orchestrator import conversation
from src.orchestrator.kinds import classify, files_of, run_outcome


def _line(kind: str, content: Any, ts: str, **extra: Any) -> str:
    return json.dumps({"type": kind, "timestamp": ts, "message": {"role": kind, "content": content},
                       **extra})


def _text(who: str, text: str, ts: str, **extra: Any) -> str:
    return _line(who, [{"type": "text", "text": text}], ts, **extra)


def _call(i: str, name: str, args: dict[str, Any], ts: str) -> str:
    return _line("assistant", [{"type": "tool_use", "id": i, "name": name, "input": args}], ts)


def _result(i: str, text: str, ts: str, error: bool = False) -> str:
    return _line("user", [{"type": "tool_result", "tool_use_id": i, "content": text,
                           "is_error": error}], ts)


def _transcript(tmp_path: Path, lines: list[str]) -> Path:
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(lines) + "\n")
    return p


def _kinds(page: dict[str, Any]) -> list[str]:
    return [i["kind"] for i in page["items"]]


def test_a_turn_is_operator_notes_steps_and_one_answer_after_the_last_step(tmp_path: Path) -> None:
    p = _transcript(tmp_path, [
        _text("user", "please fix it", "2026-12-24T01:00:00Z", origin={"kind": "human"}),
        _text("assistant", "Looking at it now.", "2026-12-24T01:00:05Z"),
        _call("a", "Read", {"file_path": "/x/a.py"}, "2026-12-24T01:00:06Z"),
        _result("a", "code", "2026-12-24T01:00:07Z"),
        _call("b", "Edit", {"file_path": "/x/a.py"}, "2026-12-24T01:00:20Z"),
        _result("b", "ok", "2026-12-24T01:00:21Z"),
        _text("assistant", "Fixed it. Tests are green.", "2026-12-24T01:00:30Z"),
    ])
    page = conversation.read_page(p)
    assert _kinds(page) == ["operator", "note", "step", "step", "answer"]
    edit = page["items"][3]["tool"]
    assert edit["files"] == ["/x/a.py"] and page["items"][2]["tool"]["files"] == []   # only a write changes a file


def test_machine_text_is_automatic_a_question_and_a_failure_are_never_notes(tmp_path: Path) -> None:
    p = _transcript(tmp_path, [
        _text("user", "go", "2026-12-24T01:00:00Z", origin={"kind": "human"}),
        _text("user", "Stop hook feedback: 2 messages", "2026-12-24T01:00:01Z", isMeta=True),
        _call("q", "AskUserQuestion", {"questions": [{"question": "Which one?"}]}, "2026-12-24T01:00:02Z"),
        _result("q", "the first", "2026-12-24T01:00:30Z"),
        _line("assistant", [{"type": "text", "text": "API Error: overloaded"}], "2026-12-24T01:00:40Z",
              isApiErrorMessage=True),
    ])
    page = conversation.read_page(p)
    # the error line is a synthetic assistant message in real transcripts
    assert _kinds(page)[:3] == ["operator", "automatic", "question"]


def test_a_slash_command_reads_as_words_with_its_arguments(tmp_path: Path) -> None:
    raw = "<command-message>mail</command-message>\n<command-name>/mail</command-name>\n<command-args>peek</command-args>"
    p = _transcript(tmp_path, [_text("user", raw, "2026-12-24T01:00:00Z", origin={"kind": "human"})])
    item = conversation.read_page(p)["items"][0]
    assert item["text"] == "/mail peek" and item["kind"] == "operator"


def test_the_command_osiris_puts_in_to_condense_a_memory_is_not_shown_as_the_operators(tmp_path: Path) -> None:
    said = {"theirs": "keep the plan", "ours": "osiris self-compaction at 71% (>= 70%, per the settle-first ruling): done"}
    for who, args in said.items():
        raw = f"<command-name>/compact</command-name>\n<command-args>{args}</command-args>"
        for extra in ({"origin": {"kind": "human"}}, {}):
            p = _transcript(tmp_path, [_text("user", raw, "2026-12-24T01:00:00Z", **extra)])
            kind = conversation.read_page(p)["items"][0]["kind"]
            assert kind == ("operator" if who == "theirs" else "automatic")


def test_a_turn_cut_by_the_page_looks_ahead_before_calling_a_text_the_answer(tmp_path: Path) -> None:
    lines = [_text("user", "go", "2026-12-24T01:00:00Z", origin={"kind": "human"}),
             _text("assistant", "First I will look.", "2026-12-24T01:00:01Z"),
             _call("a", "Read", {"file_path": "/x"}, "2026-12-24T01:00:02Z"),
             _result("a", "x", "2026-12-24T01:00:03Z"),
             _text("assistant", "Done.", "2026-12-24T01:00:04Z")]
    p = _transcript(tmp_path, lines)
    whole = conversation.read_page(p)
    assert _kinds(whole) == ["operator", "note", "step", "answer"]
    at = sum(len(x) + 1 for x in lines[:2])   # where the call line starts: the page ends after the first text
    cut = conversation.read_page(p, before=at)
    assert _kinds(cut) == ["operator", "note"]   # a step follows past the page, so it is not the answer
    alone = conversation.read_page(_transcript(tmp_path / "x", lines[:2]) if (tmp_path / "x").mkdir() is None else p)
    assert _kinds(alone) == ["operator", "answer"]   # nothing follows: it is the answer


def test_a_test_run_and_its_files_are_counted_only_when_the_output_says_so() -> None:
    assert run_outcome("uv run pytest tests/x.py -q", True, "...\n61 passed, 5 warnings in 26.34s") == {"passed": 61, "failed": 0}
    assert run_outcome("pytest", False, "FAILED tests/a.py::t\n1 failed, 60 passed in 3.1s") == {"passed": 60, "failed": 1}
    assert run_outcome("pytest", True, "collected nothing useful") is None      # no summary: no number
    assert run_outcome("ls -la", True, "3 passed") is None                         # not a test run
    assert files_of("Write", {"file_path": "/a"}) == ["/a"] and files_of("Bash", {"command": "rm /a"}) == []


def test_classify_alone_is_all_a_second_harness_needs() -> None:
    items = [{"who": "you", "text": "hi", "tool": None}, {"who": "agent", "text": "a", "tool": None},
             {"who": "tool", "text": "", "tool": {"raw": "Bash"}}, {"who": "agent", "text": "b", "tool": None}]
    classify(items)
    assert [i["kind"] for i in items] == ["operator", "note", "step", "answer"]
    again = [{"who": "agent", "text": "still going", "tool": None}]
    classify(again, "step")
    assert again[0]["kind"] == "note"


def test_a_bash_step_carries_its_command_so_a_streamed_result_can_say_the_same_as_a_reload(tmp_path: Path) -> None:
    p = _transcript(tmp_path, [_call("c", "Bash", {"command": "uv run pytest -q"}, "2026-12-24T01:00:00Z")])
    events, _ = conversation.events_after(p, 0)
    assert events[0][1]["tool"]["command"] == "uv run pytest -q"


def test_a_command_without_a_description_is_its_first_word_and_a_short_rest_never_heredoc_marks() -> None:
    from src.orchestrator.conversation import command_line, tool_summary

    assert command_line("python3 - <<'E'\nimport os\nE") == "python3 script"
    assert command_line("cat <<EOF > f.txt\nx\nEOF") == "cat"
    assert command_line("# note\nls -la /tmp") == "ls -la /tmp"
    # a long web address in a variable is read at once (a pattern that tries every split would take hours)
    began = time.monotonic()
    command_line('U="http://x?' + "&".join(["ab=1"] * 60) + '" curl x')
    assert time.monotonic() - began < 1
    assert tool_summary("Bash", {"command": "ls", "description": "List files"}) == ("Command", "List files")
    assert "<<" not in tool_summary("Bash", {"command": "python3 - <<'E'\nx\nE"})[1]


def test_words_another_agent_sent_through_the_console_are_shown_under_its_name_never_as_the_operator() -> None:
    import asyncio
    import json

    from src.orchestrator import kinds
    from src.orchestrator.conversation import parse_line
    from src.orchestrator.home_actions import peer_words, send

    said: list[str] = []

    async def say(job: object, text: str) -> bool:
        said.append(text)
        return True

    async def find(_ids: object) -> dict[str, str]:
        return {"short": "s"}

    ok, _ = asyncio.run(send("s", "Please look at this", find_job=find, say=say, sender="Ada", person=False))
    assert ok and said == [peer_words("Ada", "Please look at this")]
    ok, _ = asyncio.run(send("s", "Typed by the operator", find_job=find, say=say, person=True))
    assert said[-1] == "Typed by the operator"       # no sender: the page itself, as before

    line = json.dumps({"type": "user", "timestamp": "2026-12-24T01:00:00Z", "message": {"role": "user", "content": [{"type": "text", "text": said[0]}]}}).encode()
    items, _ = parse_line(0, line)
    assert [(i["who"], i["from"], i["text"]) for i in items] == [("peer", "Ada", "Please look at this")]
    kinds.classify(items)
    assert items[0]["kind"] == "peer" and "peer" in kinds.KINDS


def test_a_picture_inside_a_transcript_is_listed_small_and_read_back_from_its_own_line(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import base64
    import json

    from src.orchestrator import conversation

    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 20).decode()
    fake = base64.b64encode(b"<html>not a picture</html>").decode()
    user = {"type": "user", "timestamp": "2026-12-24T01:00:00Z", "message": {"role": "user", "content": [
        {"type": "text", "text": "look at this"}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": fake}}]}}
    result = {"type": "user", "timestamp": "2026-12-24T01:00:01Z", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "shot"}, {"type": "image", "source": {"type": "base64", "data": png}}]}]}}
    call = {"type": "assistant", "timestamp": "2026-12-24T01:00:00Z", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}}
    path = tmp_path / "t.jsonl"
    lines = [json.dumps(x).encode() for x in (user, call, result)]
    path.write_bytes(b"\n".join(lines) + b"\n")
    items, _ = conversation.parse_line(0, lines[0])
    shown = [i for i in items if i.get("images")]
    assert len(shown) == 1 and shown[0]["images"] == [{"ref": "0.1", "mime": "image/png", "bytes": len(png) * 3 // 4}]   # the fake is not listed
    assert "data" not in json.dumps(items)                                    # no bytes in the list
    assert conversation.read_image_ref(path, "0.1") == (b"\x89PNG\r\n\x1a\n" + b"x" * 20, "image/png")
    assert conversation.read_image_ref(path, "0.2") is None and conversation.read_image_ref(path, "0.0") is None   # not a picture; text
    assert conversation.read_image_ref(path, "../x") is None and conversation.read_image_ref(path, "5.1") is None
    start = len(lines[0]) + len(lines[1]) + 2
    _, res = conversation.parse_line(start, lines[2])
    assert res["t1"]["images"][0]["ref"] == f"{start}.0.1"
    assert conversation.read_image_ref(path, f"{start}.0.1") is not None


def test_the_chat_names_a_command_by_its_own_description_else_by_its_first_words() -> None:
    from src.orchestrator.conversation import command_line, tool_summary

    assert tool_summary("Bash", {"command": "ls", "description": "List the files"})[1] == "List the files"      # the agent's own words
    assert tool_summary("Bash", {"command": "cd /a && uv run pytest tests/x.py -q"})[1] == "uv run pytest tests/x.py -q"   # the command, not the directory it went to
    assert tool_summary("Bash", {"command": "sleep 30"})[1] == "sleep 30"                                      # and never a guess like "Waiting a moment"
    assert tool_summary("Bash", {"command": "git commit -m 'a long message about things'"})[1].startswith("git commit -m")
    assert command_line("export A=1; cd /w && make test") == "make test"
    assert command_line("A=1 B=2; ls -la") == "ls -la"
    assert command_line("cd $J/wt\ngit status --short | head -5") == "git status --short | head -5"   # a line of nothing but a cd is passed over
    assert command_line("J=/tmp/x\ncd $J\nmake test") == "make test"
    assert command_line("cd /a") == "cd /a"                                                            # when nothing else is there, it is what it is


def test_a_condensed_memory_is_a_line_of_its_own_with_what_it_held_before_and_after() -> None:
    import json

    from src.orchestrator import kinds
    from src.orchestrator.conversation import parse_line

    line = json.dumps({"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted", "timestamp": "2026-12-24T05:35:00Z",
                       "compactMetadata": {"trigger": "manual", "preTokens": 753379, "postTokens": 18664}}).encode()
    items, _ = parse_line(0, line)
    assert items[0]["who"] == "condense" and items[0]["condensed"] == {"before": 753379, "after": 18664, "by": "you"}
    kinds.classify(items)
    assert items[0]["kind"] == "condensed" and "condensed" in kinds.KINDS
