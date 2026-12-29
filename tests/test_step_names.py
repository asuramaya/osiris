# ruff: noqa: E501
"""Plain names for steps: the harness's own tools by a small table, a connection's tool as
"Connection: what it did", and a tool nobody here knows by its own name split into words."""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from src.orchestrator.conversation import tool_label, tool_summary

_USE = re.compile(r'"type":"tool_use","id":"[^"]*","name":"([^"]+)"')


def test_the_calls_the_examples_name() -> None:
    assert tool_label("mcp__claude-in-chrome__tabs_close_mcp") == "Browser: close a tab"
    assert tool_label("mcp__osiris__search") == "Osiris: search"
    assert tool_label("mcp__osiris__record_decision") == "Osiris: record decision"
    assert tool_label("ToolSearch") == "Looked up a tool"
    assert tool_label("Monitor") == "Watch started"
    assert tool_label("Agent") == "Asked a helper"
    assert tool_label("Bash") == "Command" and tool_label("Read") == "Read"


def test_a_tool_lookup_says_which_tools_in_plain_words() -> None:
    name, said = tool_summary("ToolSearch", {
        "query": "select:mcp__claude-in-chrome__resize_window,mcp__claude-in-chrome__tabs_close_mcp"})
    assert name == "Looked up a tool"
    assert said == "browser resize the window, browser close a tab" and "mcp" not in said and "__" not in said
    assert tool_summary("ToolSearch", {"query": "notebook jupyter"}) == ("Looked up a tool", "notebook jupyter")
    assert tool_summary("ToolSearch", {"query": "select:Read,Grep"})[1] == "Read, Grep"


def test_the_browsers_computer_tool_says_what_it_did_from_its_call() -> None:
    assert tool_summary("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": 3}) == (
        "Browser: take a picture of the page", "")
    assert tool_summary("mcp__claude-in-chrome__computer", {"action": "type", "text": "hello"}) == (
        "Browser: type", "hello")
    assert tool_label("mcp__claude-in-chrome__computer", {"action": "unheard_of"}) == "Browser: use the page"


def test_a_connection_nobody_here_knows_is_its_own_name_in_words_and_nothing_is_guessed() -> None:
    assert tool_label("mcp__rotten-apple__host_info") == "Rotten apple: host info"
    assert tool_label("mcp__claude_ai_Google_Drive__authenticate") == "Google drive: authenticate"
    assert tool_label("mcp__claude-in-chrome__brand_new_tool") == "Browser: brand new tool"
    assert tool_label("SomethingNew") == "Something new" and tool_label("some_new_tool") == "Some new tool"
    assert tool_label("mcp__x") == "X"                # not a connection's call: only words
    assert tool_label("") == "Tool"


def _names_on_this_machine(seconds: float = 4.0) -> set[str]:
    """Tool names in the newest conversations here, within a time budget (only the names are read)."""
    out: set[str] = set()
    root = Path.home() / ".claude" / "projects"
    if not root.is_dir():
        return out
    files = sorted((p for p in root.rglob("*.jsonl") if p.is_file()),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    stop = time.monotonic() + seconds
    for path in files:
        if time.monotonic() > stop:
            break
        try:
            with open(path, errors="ignore") as fh:
                for line in fh:
                    if '"tool_use"' in line:
                        out.update(_USE.findall(line))
        except OSError:
            continue
    return out


def test_every_tool_name_in_the_real_conversations_on_this_machine_gets_a_plain_name() -> None:
    names = _names_on_this_machine()
    if not names:
        pytest.skip("no conversations here")
    for raw in sorted(names):
        label = tool_label(raw)
        assert label and "__" not in label and "mcp" not in label.lower().split(), (raw, label)
        assert not re.search(r"[a-z]_[a-z]", label), (raw, label)         # no snake_case on a page
        if raw.startswith("mcp__") and raw.count("__") == 2:
            assert ": " in label, (raw, label)                             # a connection and what it did


def test_a_step_on_a_task_says_the_tasks_own_words_and_never_its_number() -> None:
    from src.orchestrator.conversation import tool_summary

    assert tool_summary("TaskStop", {"task_id": "b1a2c3d4"}) == ("Stopped a background task", "")
    assert tool_summary("TaskUpdate", {"taskId": "193", "status": "completed"}) == ("Updated a task", "")
    assert tool_summary("TaskCreate", {"subject": "Mend the lamp"}) == ("Added a task", "Mend the lamp")
