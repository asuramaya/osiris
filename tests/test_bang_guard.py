# ruff: noqa: E501
"""A text whose first character is "!" is run by the program as a shell command in the session's
folder (seen on a throwaway session). Words are never that: no caller can make a command of what it
sends as words, whoever typed it and whenever it was queued."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from src.ingest.harness import claude_daemon
from src.orchestrator import harness_process, home_actions

JOB = {"short": "ab12cd34", "_sock": "/made/up.sock", "sessionId": "ab12cd34-0000-4000-8000-000000000001"}


def _door(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def call(sock: Any, msg: dict[str, Any], wait_secs: float = 0) -> dict[str, Any]:
        sent.append(msg)
        return {"ok": True}

    monkeypatch.setattr(claude_daemon, "_call", call)
    monkeypatch.setattr(claude_daemon, "_control_key", lambda: "made-up")
    return sent


def test_the_daemon_door_delivers_words_as_words_whatever_they_begin_with(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _door(monkeypatch)
    for text, arrives in (("!rm -rf x", " !rm -rf x"), ("/clear", " /clear"), ("/model opus", " /model opus"),
                          ("!important: read the mail", " !important: read the mail"), ("hello ! there", "hello ! there"),
                          (" !already plain", " !already plain"), ("", "")):
        assert asyncio.run(claude_daemon.reply(JOB, text)) is True and sent[-1]["text"] == arrives, text
    assert asyncio.run(claude_daemon.reply(JOB, "/compact keep this", command=True)) is True and sent[-1]["text"] == "/compact keep this"
    assert claude_daemon.as_words("/compact x", allow=("/compact",)) == "/compact x" and claude_daemon.as_words("/model", allow=("/compact",)) == " /model"


def test_the_programs_own_words_for_condensing_and_thinking_are_commands_and_nothing_else_is(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _door(monkeypatch)

    async def find(ids: set[str]) -> dict[str, Any]:
        return JOB

    monkeypatch.setattr(harness_process, "find_job", find)
    monkeypatch.setattr(harness_process, "asks_a_person", lambda job: False)
    ad = harness_process.ClaudeAdapter()
    assert asyncio.run(ad.compact(session_id=JOB["sessionId"], keep="the plan"))["said"] is True
    assert asyncio.run(ad.set_effort(session_id=JOB["sessionId"], level="low"))["said"] is True
    assert [m["text"] for m in sent] == ["/compact the plan", "/effort low"]
    assert asyncio.run(ad.say(session_id=JOB["sessionId"], text="/effort low"))["said"] is True and sent[-1]["text"] == " /effort low"
    refused = asyncio.run(ad.say(session_id=JOB["sessionId"], text="!ls"))
    assert refused == {"said": False, "why": harness_process.SHELL_REFUSED} and len(sent) == 3


def test_a_first_message_or_a_waking_word_is_words_too() -> None:
    assert harness_process.continue_argv("sid", "!ls")[-1] == " !ls"
    assert harness_process.continue_argv("sid", "/model opus")[-1] == " /model opus"
    assert harness_process.continue_argv("sid", "/compact keep")[-1] == "/compact keep"      # our own condensing word
    assert harness_process.continue_argv("sid", "plain")[-1] == "plain" and harness_process.continue_argv("sid", None) == ["claude", "--bg", "--resume", "sid"]
    assert harness_process.background_argv(prompt="!ls")[-1] == " !ls"
    assert harness_process.background_argv(prompt="/clear")[-1] == " /clear"


def test_the_persons_typed_line_is_refused_even_after_the_spaces_are_taken_off(monkeypatch: pytest.MonkeyPatch) -> None:
    _door(monkeypatch)

    async def find(ids: set[str]) -> dict[str, Any]:
        return JOB

    monkeypatch.setattr(harness_process, "find_job", find)
    monkeypatch.setattr(harness_process, "asks_a_person", lambda job: False)
    for typed in ("!ls", "  !ls", "\n\n!ls"):
        ok, why = asyncio.run(home_actions.send("ab12cd34", typed, person=True))
        assert ok is False and why == harness_process.SHELL_REFUSED, typed
    ok, _ = asyncio.run(home_actions.send("ab12cd34", "ls is a word", person=True))
    assert ok is True


def test_a_slash_command_is_one_only_where_the_person_typed_it_in_the_box(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _door(monkeypatch)

    async def find(ids: set[str]) -> dict[str, Any]:
        return JOB

    monkeypatch.setattr(harness_process, "find_job", find)
    monkeypatch.setattr(harness_process, "asks_a_person", lambda job: False)
    go = lambda **k: asyncio.run(home_actions.send("ab12cd34", "/compact keep", **k)) and sent[-1]["text"]  # noqa: E731
    assert go(person=True, typed=True) == "/compact keep"
    assert go(person=True) == " /compact keep"                  # a press on an answer an agent wrote
    assert go(person=False) == " /compact keep"
    assert go(person=False, sender="Ada", typed=True).startswith("(from Ada")


def test_no_door_into_a_chat_goes_around_the_one_that_makes_words_of_them() -> None:
    """Every text that reaches a session goes through the daemon's reply (words unless it is the
    one command of ours) or through an argv built by harness_process (words_of). A file that sends
    the reply op itself, or puts a prompt into an argv by hand, fails here."""
    root = Path(__file__).resolve().parents[1]
    files = {p.relative_to(root).as_posix(): p.read_text() for p in (root / "src").rglob("*.py")}
    assert sorted(f for f, t in files.items() if '"op": "reply"' in t) == ["src/ingest/harness/claude_daemon.py"]
    by_hand = sorted(f for f, t in files.items() if '"--", prompt' in t or '"--", words' in t and "words_of" not in t)
    assert by_hand == [], by_hand
    assert sorted(f for f, t in files.items() if "command=True" in t and f != "src/ingest/harness/claude_daemon.py") == [
        "src/orchestrator/harness_process.py"]                 # compact and set_effort, the two commands of ours
