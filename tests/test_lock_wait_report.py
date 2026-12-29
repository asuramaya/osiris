"""A test that fails on a lock timeout is followed in the output by what the database's own log
says about lock waits: who waited and who held."""
from __future__ import annotations

import pytest

from tests import conftest


class _Box:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_wrapped_container(self) -> _Box:
        return self

    def logs(self, tail: int = 0) -> bytes:
        return self._text.encode()


def test_the_lines_about_lock_waits_are_written_beside_a_lock_timeout(
        capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    log = ("LOG: checkpoint starting\n"
           "LOG:  process 41 still waiting for ShareLock on transaction 900 after 1000.1 ms\n"
           "DETAIL:  Process holding the lock: 40. Wait queue: 41.\n"
           "STATEMENT:  INSERT INTO outbox (event_type) VALUES ('x')\n"
           "LOG: connection received\n")
    monkeypatch.setitem(conftest._CONTAINER, "pg", _Box(log))
    conftest._say_who_held_the_lock("tests/test_x.py::test_y")
    err = capsys.readouterr().err
    assert "[lock timeout in tests/test_x.py::test_y]" in err
    assert "still waiting for ShareLock" in err and "Process holding the lock: 40" in err
    assert "checkpoint" not in err and "connection received" not in err


def test_nothing_is_written_when_there_is_no_container(
        capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(conftest._CONTAINER, "pg", raising=False)
    conftest._say_who_held_the_lock("tests/test_x.py::test_y")
    assert capsys.readouterr().err == ""
