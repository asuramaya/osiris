"""A run that is told to stop stops its containers, and says which of earlier runs still stand."""
from __future__ import annotations

import signal
from typing import Any

import pytest

from tests import host_containers as hc

HOUR = 3600.0
NOW = 1_800_000_000.0


def _row(name: str, hours: float, run: str = "6d894aae-4413") -> dict[str, Any]:
    return {"id": name * 12, "image": "postgres:16", "status": "running",
            "created": NOW - hours * HOUR, "session": run}


def test_old_containers_are_told_with_age_and_run_and_young_ones_are_left_out() -> None:
    lines = hc.describe_standing([_row("a", 72), _row("b", 1), _row("c", 30, "")], NOW)
    assert len(lines) == 2
    assert "72 h old" in lines[0] and "run 6d894aae" in lines[0] and "postgres:16" in lines[0]
    assert "30 h old" in lines[1] and "run unknown" in lines[1]   # the oldest first
    assert not any("b" * 12 in ln for ln in lines)


def test_docker_stamps_are_read_as_utc_and_a_bad_one_is_zero() -> None:
    assert hc._epoch("2026-12-27T08:27:10.123456789Z") == pytest.approx(1798360030.0)
    assert hc._epoch("nonsense") == 0.0


def test_a_term_signal_stops_the_containers_before_the_usual_end(
        monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[str] = []

    class Box:
        def __init__(self, name: str) -> None:
            self.name = name

        def stop(self) -> None:
            stopped.append(self.name)

    killed: list[int] = []
    monkeypatch.setattr("os.kill", lambda pid, sig: killed.append(sig))
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        boxes: dict[str, Any] = {"pg": Box("pg"), "redis": Box("redis")}
        hc.stop_on_signal(boxes)
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        assert sorted(stopped) == ["pg", "redis"] and boxes == {}
        assert killed == [signal.SIGTERM]
    finally:
        for sig, old in before.items():
            signal.signal(sig, old)
