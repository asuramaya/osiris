# ruff: noqa: E501
"""What Osiris says about waking is only what it knows: a message handed to a session is not "delivered", and no text
promises that an agent is woken "within a minute" (a paused or retired agent never is, nor one a person works with, and a wake that
the harness took may still bring nobody in)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.orchestrator import home_actions

SRC = Path(__file__).resolve().parent.parent / "src"


async def test_a_message_taken_by_the_harness_is_handed_over_not_delivered_and_a_refusal_says_not_sent() -> None:
    async def job_for(_: Any) -> dict[str, str]:
        return {"short": "abcd1234"}

    async def took(_job: Any, _words: str) -> bool:
        return True

    async def refused(_job: Any, _words: str) -> bool:
        return False

    ok, said = await home_actions.send("abcd1234", "hello", find_job=job_for, say=took, person=True)
    assert ok and said.startswith("Handed to the session") and "Delivered" not in said
    ok, said = await home_actions.send("abcd1234", "hello", find_job=job_for, say=refused, person=True)
    assert not ok and "it was not sent" in said and "Delivered" not in said


def test_no_text_promises_a_wake_within_a_minute_or_calls_a_handed_over_message_delivered() -> None:
    promise = re.compile(r"(wakes?|woken|waking)[^\n\"']{0,60}within a minute|gets it within a minute", re.I)
    bad = [f"{path.relative_to(SRC)}:{n}" for path in SRC.rglob("*.py")
           for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
           if not line.lstrip().startswith("#") and promise.search(line)]
    assert not bad, f"a promise nobody checked: {bad}"
    assert '"Delivered.' not in (SRC / "orchestrator" / "home_actions.py").read_text(encoding="utf-8")
