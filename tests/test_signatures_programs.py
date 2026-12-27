"""A program that mails from inside a session is no agent of that session: the daemon reads the
newest signed act of a session to know who lives in it, and a program's name there once made it
take the session for another agent and refuse to wake it."""
from __future__ import annotations

from src.orchestrator.signatures import is_agent_id, newest_signatures


def _sent(name: str) -> str:
    return f'{{"sent":9,"from":"{name}","conversation":1}}'


def test_a_program_signing_in_the_tail_does_not_hide_the_sessions_own_agent() -> None:
    tail = [
        _sent("agent:seat-af50a33e-g72"),
        "... a long turn of work ...",
        _sent("agent:commit-queue"),            # a program's mail, the newest line
        "knows you as agent:commit-queue",
    ]
    assert newest_signatures(tail) == ("agent:seat-af50a33e-g72", None)


def test_a_tail_with_only_a_program_has_no_resident_and_a_real_one_is_still_found() -> None:
    assert newest_signatures([_sent("agent:commit-queue")]) == (None, None)
    assert newest_signatures([_sent("agent:e08c3850-g85")]) == ("agent:e08c3850-g85", None)


def test_what_an_agent_of_the_registry_looks_like() -> None:
    for real in ("agent:d7bf59aa-xxvi", "agent:seat-af50a33e-g72", "agent:a5fad54b88fc3d776",
                 "agent:c38f8f3b-g84", "agent:abcd1234"):
        assert is_agent_id(real)
    for program in ("agent:commit-queue", "agent:sender", "agent:", "cron:undelivered"):
        assert not is_agent_id(program)
