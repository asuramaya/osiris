"""One sentence on what each agent does now, made in one place: its own words, what makes them readable in front, and an age only
where it is the age of these words."""
# ruff: noqa: E501
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import home
from src.orchestrator.home_start import startable

from tests.test_home_start import _seat

NOW = datetime(2026, 12, 30, 12, tzinfo=UTC)
AT = NOW - timedelta(minutes=3)
BUSY, REST = {"id": "a", "pid": 1, "status": "busy"}, {"id": "a", "pid": 1, "status": "idle"}
RUNS = {"tempo": "idle", "inFlight": {"tasks": 1, "kinds": ["local_bash"]}}


@pytest.mark.parametrize(("listed", "job", "sentence", "kind", "aged"), [
    (REST, {"state": "blocked", "needs": "red or green?"}, "Asks you: red or green?", "asks", True),
    (None, {"state": "blocked", "needs": "red or green?"}, "Asks you: red or green?", "asks", True),
    (REST, {"state": "blocked", "detail": "the review"}, "Waiting: the review", "waits", True),
    (REST, {"state": "blocked"}, "Waiting.", "waits", True),
    (BUSY, {"state": "working", "detail": "painting the door"}, "Painting the door", "works", False),
    (BUSY, {"state": "working"}, "Has just begun.", "begins", False),
    (BUSY, {"state": "done", "detail": "full run, 30 min left", **RUNS}, "Waiting for a running command: full run, 30 min left", "waits", False),
    (BUSY, {"state": "done", **RUNS}, "Waiting for a running command.", "waits", False),
    (REST, {"state": "working", "detail": "door is green"}, "Last: door is green", "last", True),
    (REST, {"state": "done", "output": {"result": "The door is green."}}, "Last: The door is green.", "last", True),
    (REST, {"state": "working"}, "Has said nothing yet.", "none", False),
    (None, {"state": "stopped", "detail": "door half painted"}, "Not running. Left off: door half painted", "off", True),
    (None, {"state": "stopped"}, "Not running.", "off", False),
    (REST, {"state": "blocked", "needs": "You have hit your 5-hour limit, resets 3:20am"}, None, "paused", False),
])
def test_each_case_has_its_sentence_and_an_age_only_where_it_is_true(
    listed: dict[str, Any] | None, job: dict[str, Any], sentence: str | None, kind: str, aged: bool,
) -> None:
    row = home.sessions([listed] if listed else [], {"a": job | {"name": "ada", "updatedAt": AT.isoformat()}}, {}, NOW)[0]
    got = row["says"]
    assert set(got) == {"before", "words", "at", "kind"} and got["kind"] == kind
    assert got["at"] == (AT.isoformat() if aged else None)
    if sentence is not None:
        assert f"{got['before']} {got['words']}".strip() == sentence


def test_what_was_said_before_its_memory_is_condensed_is_not_what_it_does_now() -> None:
    got = home.says("condensing", "painting the door", AT.isoformat())
    assert (got["before"], got["words"], got["at"]) == ("", "Its memory is being condensed.", None)


async def test_who_does_not_run_says_where_it_left_off_or_since_when(actions: Actions) -> None:
    await _seat(actions, "Ada", "agent:aaaa1111-g41", running=False)
    await _seat(actions, "Bo", "agent:bbbb2222", running=False)
    await _seat(actions, "Cy", "agent:cccc3333-iii", running=False)
    seats = {s["name"]: s["says"] for s in await startable(actions.pool)}
    day = datetime.now(UTC).astimezone()
    assert seats["Ada"]["words"].startswith("Not running since ") and str(day.year) not in seats["Ada"]["words"]
    now = datetime.now(UTC)
    # the generation before wrote it: the one that holds the seat has done nothing yet
    for source, words, when in (("agent:aaaa1111-g40", "The door is half painted", now), ("agent:bbbb2222", None, now),
                                ("agent:cccc3333", "The first of three", now - timedelta(hours=2)), ("agent:cccc3333-ii", "The second of three", now - timedelta(hours=1))):
        oid = await actions.create_or_find_object("Thread", f"thread:{source}", source)
        await actions.assert_property(oid, "is_handoff", True, source, when, 0.9)
        if words:
            await actions.assert_property(oid, "headline", words, source, when, 0.9)
    seats = {s["name"]: s["says"] for s in await startable(actions.pool)}
    assert (seats["Ada"]["before"], seats["Ada"]["words"]) == ("Not running. Left off:", "The door is half painted") and seats["Ada"]["at"]
    assert seats["Bo"]["words"].startswith("Not running since ") and seats["Bo"]["at"] is None      # a hand-over without a headline is not guessed at
    assert seats["Cy"]["words"] == "The second of three"
    old = home.says_off(None, None, datetime(2025, 9, 5, 12, tzinfo=UTC), NOW)
    assert old["words"] == "Not running since 5 September 2025." and home.says_off(None, None, None, NOW)["words"] == "Not running."
