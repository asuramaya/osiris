# ruff: noqa: E501
"""What a session at work does now, when its own status line does not say so (doing_now.py), and
what the Status makes of it."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import doing_now, home

from tests.test_navigation_ui import _console, _run, chromium_available  # noqa: F401

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)


def _said(*blocks: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}} | more


def _text(words: str) -> dict[str, Any]:
    return {"type": "text", "text": words}


def _call(name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": "t", "name": name, "input": args}


def _user(content: Any, **more: Any) -> dict[str, Any]:
    return {"type": "user", "message": {"role": "user", "content": content}} | more


RESULT = _user([{"type": "tool_result", "tool_use_id": "t", "content": "ok"}])
ASKED = [_said(_text("Should I build it?")), _user("yes, do")]


@pytest.mark.parametrize(("entries", "now"), [
    (ASKED, ""),                                     # given an answer, nothing said yet
    ([*ASKED, _said(_text("I build it now. Then the tests."))], "I build it now"),
    ([*ASKED, _said(_text("I build it.")), _said(_call("Bash", command="make", description=(
        "Build the page"))), RESULT], "Build the page"),
    # a step without words of its own: what was said before it in the same turn
    ([*ASKED, _said(_text("Reading both parts:"), _call("Read", file_path="/a")), RESULT],
     "Reading both parts"),
    ([*ASKED, _said(_call("Read", file_path="/a")), RESULT], "Read"),
    ([*ASKED, _said(_call("Bash", command="secret --key x")), RESULT], ""),
    # a helper's words and the program's own notes are not the agent's
    ([*ASKED, _said(_text("I build it.")), _said(_text("Helper here."), isSidechain=True),
      _user("a note", isMeta=True)], "I build it"),
])
def test_the_newest_words_of_the_turn_that_goes_on(
    tmp_path: Path, entries: list[dict[str, Any]], now: str,
) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps(e, separators=(",", ":")) + "\n" for e in entries))
    assert doing_now.of_transcript(path) == now


def test_a_session_without_a_transcript_says_nothing(tmp_path: Path) -> None:
    assert doing_now.of({"sessionId": "x"}, tmp_path) == ""


@pytest.mark.parametrize(("minutes", "job", "asked", "line"), [
    (1, {"state": "working", "detail": "running the full check"}, False, "running the full check"),
    (9, {"state": "working", "detail": "running the full check"}, True, "Builds the page"),
    (1, {"state": "working", "detail": "Running python3 x.py"}, True, "Builds the page"),
    (1, {"state": "blocked", "detail": "Should I build it?"}, True, "Builds the page"),
])
def test_the_transcript_is_asked_only_where_the_line_tells_little(
    minutes: int, job: dict[str, Any], asked: bool, line: str,
) -> None:
    calls: list[dict[str, Any]] = []

    def doing(state: dict[str, Any]) -> str:
        calls.append(state)
        return "Builds the page"

    state = job | {"name": "ada", "updatedAt": (NOW - timedelta(minutes=minutes)).isoformat()}
    row = home.sessions([{"id": "a", "pid": 1, "status": "busy"}], {"a": state}, {}, NOW, None, doing)[0]
    assert (row["line"], bool(calls)) == (line, asked)


def test_a_long_wait_is_there_whole_for_the_one_who_opens_it() -> None:
    needs = "Restart the machine, " * 12 + "then tell me."
    state = {"state": "blocked", "needs": needs, "updatedAt": NOW.isoformat()}
    row = home.sessions([{"id": "a", "pid": 1, "status": "idle"}], {"a": state}, {}, NOW)[0]
    assert len(row["line"]) <= 160 and row["whole"] == needs
    short = home.sessions([{"id": "a", "pid": 1, "status": "idle"}], {"a": state | {"needs": "A or B?"}},
                          {}, NOW)[0]
    assert "whole" not in short


SAYS = """() => {
  const old = '2026-12-22T10:00:00Z', late = '2026-12-22T12:30:00Z', at = '2026-12-22T12:00:00Z';
  const says = (when, row) => { HARN.by.j = when ? {recap: {text: 'Summary.', at: when}} : {}; const r = harnessSays('j', '', row); return [r.text, r.at]; };
  const row = (state, kind, before, words, own) => ({id: 'j', state: state, at: at, says: {before: before, words: words, at: own ? at : null, kind: kind}});
  const wait = row('waiting', 'asks', 'Asks you:', 'A or B?', true), rest = row('idle', 'last', 'Last:', 'Builds it', true);
  return { works: says(late, row('working', 'works', '', 'Builds it')), rests: says(late, rest), since: says(old, rest),
    waits: says(late, wait), other: says(null, row('waiting', 'waits', 'Waiting:', 'the review', true)), quiet: says(late, row('waiting', 'paused', '', 'Paused.')),
    nothing: says(old, row('finished', 'none', '', 'Has said nothing yet.')), gone: says(old, undefined), html: (() => { HARN.by.j = {}; const d = document.createElement('div'); d.innerHTML = harnessStatusHtml('j', '', rest); return d.innerText; })(), silent: harnessStatusHtml('j', '', undefined) }; }"""


def test_the_status_says_what_it_does_now_or_what_it_waits_for(
    chromium_available: bool,  # noqa: F811
) -> None:
    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser, page, _errors = await _console(p, 1440, [])
            got: dict[str, Any] = await page.evaluate(SAYS)
            await browser.close()
            return got

    got = _run(go())
    late, old = "2026-12-22T12:30:00Z", "2026-12-22T10:00:00Z"
    at = "2026-12-22T12:00:00Z"
    assert got["works"] == ["Builds it", None]              # its summary is of before this turn
    assert got["rests"] == ["Last: Summary.", late]               # written after the last thing it did
    assert got["since"] == ["Last: Builds it", at]
    assert got["waits"] == ["Asks you: A or B?", at]
    assert got["other"] == ["Waiting: the review", at]    # not said to be the operator's
    assert got["quiet"] == ["Paused.", None]
    assert got["nothing"] == ["Last: Summary.", old] and got["gone"] == ["Summary.", old]
    assert got["silent"] == ""
    assert got["html"].count("ago") == 1 and "Idle" in got["html"]      # its age once
