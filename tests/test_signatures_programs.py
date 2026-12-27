"""A program that mails from inside a session is no agent of that session: the daemon reads the
newest signed act of a session to know who lives in it, and a program's name there once made it
take the session for another agent and refuse to wake it."""
from __future__ import annotations

from src.orchestrator.signatures import is_agent_id, newest_signatures


def _sent(name: str) -> str:
    return f'{{"sent":9,"from":"{name}","conversation":1}}'


def test_a_program_signing_in_the_tail_does_not_hide_the_sessions_own_agent() -> None:
    tail = [
        _sent("agent:seat-ee55ff66-g72"),
        "... a long turn of work ...",
        _sent("agent:commit-queue"),            # a program's mail, the newest line
        "knows you as agent:commit-queue",
    ]
    assert newest_signatures(tail) == ("agent:seat-ee55ff66-g72", None)


def test_a_tail_with_only_a_program_has_no_resident_and_a_real_one_is_still_found() -> None:
    assert newest_signatures([_sent("agent:commit-queue")]) == (None, None)
    assert newest_signatures([_sent("agent:aa11bb22-g85")]) == ("agent:aa11bb22-g85", None)


def test_what_an_agent_of_the_registry_looks_like() -> None:
    for real in ("agent:cc33dd44-xxvi", "agent:seat-ee55ff66-g72", "agent:0a1b2c3d4e5f60718",
                 "agent:99aabbcc-g84", "agent:abcd1234"):
        assert is_agent_id(real)
    for program in ("agent:commit-queue", "agent:sender", "agent:", "cron:undelivered"):
        assert not is_agent_id(program)


def test_a_name_cut_short_is_not_the_newest_act() -> None:
    """The output of a send piped to `head -c 40` ends in the middle of the sender's name; that
    line named an agent that does not exist and made the daemon refuse every wake of the seat."""
    whole = '{"sent":27800,"from":"agent:seat-aa11bb22-g73","conversation":1}'
    cut = '{\\"sent\\":27833,\\"from\\":\\"agent:seat-aa11bb2\\nShell cwd was reset'
    assert newest_signatures([_sent("agent:seat-aa11bb22-g73"), cut]) == (
        "agent:seat-aa11bb22-g73", None)
    assert newest_signatures([whole, cut]) == ("agent:seat-aa11bb22-g73", None)
    assert newest_signatures([cut]) == (None, None)
    assert newest_signatures(['{"agent":"agent:seat-aa11bb22-g73","project":"p"}']) == (
        "agent:seat-aa11bb22-g73", None)
    greeting = "the server knows you as agent:seat-aa11bb22-g73. Carry on"
    assert newest_signatures([greeting]) == (None, "agent:seat-aa11bb22-g73")
    assert newest_signatures(["knows you as agent:seat-aa11bb2\\nShell cwd"]) == (None, None)
