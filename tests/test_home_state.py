"""Whether an agent works, waits or rests, from the list of sessions and its own record."""
from __future__ import annotations

import pytest
from src.orchestrator.home import _state_of


@pytest.mark.parametrize(("status", "listed", "state", "tempo", "want"), [
    ("busy", "working", "working", "active", "working"),
    ("busy", "working", "working", None, "working"),      # nothing more is known: the list's word
    # the turn is over and a server it started still runs
    ("busy", "blocked", "blocked", "blocked", "waiting"),
    ("busy", "done", "done", "idle", "finished"),
    ("busy", "working", "working", "idle", "idle"),
    # it was answered: the record is active again
    ("busy", "blocked", "blocked", "active", "working"),
    ("idle", "blocked", "blocked", "blocked", "waiting"),
    ("idle", "done", "done", "idle", "finished"),
])
def test_a_command_left_running_is_not_a_turn(
    status: str, listed: str, state: str, tempo: str | None, want: str,
) -> None:
    assert _state_of({"status": status, "state": listed}, {"state": state, "tempo": tempo}) == want


def test_a_session_that_does_not_run_is_stopped_or_finished() -> None:
    assert _state_of(None, {"state": "working", "tempo": "active"}) == "stopped"
    assert _state_of(None, {"state": "done"}) == "finished"
