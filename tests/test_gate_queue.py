"""Gates take turns: at most two test runs at a time, with a fake lock and a fake clock, and
once with the real file locks (one of them let go by a process that is killed)."""
from __future__ import annotations

import inspect
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from scripts import gate_hook
from scripts.gate_queue import FileLocker, Turn, _words


class FakeLocker:
    def __init__(self, slots: int = 2) -> None:
        self.held: dict[int, str] = {}
        self.names: dict[int, str] = {}
        self.slots = slots
        self.tried: list[int] = []

    def try_lock(self, slot: int) -> int | None:
        self.tried.append(slot)
        if slot in self.held:
            return None
        self.held[slot] = ""
        return slot

    def release(self, token: int) -> None:
        self.held.pop(token, None)

    def write_holder(self, token: int, text: str) -> None:
        self.held[token] = text
        self.names[token] = text

    def holder(self, slot: int) -> str:
        return self.held.get(slot) or "another gate run"


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.said: list[str] = []
        self.on_sleep: list[Any] = []

    def now(self) -> float:
        return self.t

    def sleep(self, secs: float) -> None:
        self.t += secs
        for fn in list(self.on_sleep):
            fn(self.t)


def turn(lock: FakeLocker, clock: Clock, who: str, **kw: Any) -> Turn:
    return Turn(who=who, locker=lock, slots=2, ceiling=kw.pop("ceiling", 600.0),
                say=clock.said.append, now=clock.now, sleep=clock.sleep, clock=lambda: "12:00:00",
                **kw)


def test_two_gates_run_at_once_and_say_nothing() -> None:
    lock, clock = FakeLocker(), Clock()
    a, b = turn(lock, clock, "a"), turn(lock, clock, "b")
    a.ensure()
    b.ensure()
    assert set(lock.held) == {0, 1} and clock.said == [] and clock.t == 1000.0
    assert a.line() is None and b.line() is None            # no wait, nothing to report


def test_a_third_waits_says_whose_turn_every_30_seconds_then_runs_and_reports_the_wait() -> None:
    lock, clock = FakeLocker(), Clock()
    a, b, c = turn(lock, clock, "the gate of alpha"), turn(lock, clock, "the gate of beta"), \
        turn(lock, clock, "the gate of gamma")
    a.ensure()
    b.ensure()
    clock.on_sleep.append(lambda t: a.release() if t >= 1000 + 95 else None)
    c.ensure()
    waits = [s for s in clock.said if "waiting for a turn" in s]
    assert len(waits) == 3                                  # at 30, 60 and 90 seconds
    assert all("at most 2 test runs" in s and "alpha" in s and "beta" in s for s in waits)
    assert "waited 30 s so far" in waits[0] and "waited 1 min 30 s so far" in waits[2]
    assert "gate_hook: my turn, after waiting 1 min 35 s" in clock.said
    assert c.token is not None and c.waited == 95.0
    assert c.line() == ("gate_hook: waited 1 min 35 s for a turn (at most 2 test runs at a "
                        "time)")
    c.release()
    c.release()                                             # twice is harmless
    assert set(lock.held) == {1}                            # b still holds its own slot


def test_the_ceiling_runs_anyway_and_says_so_and_never_blocks_the_commit() -> None:
    lock, clock = FakeLocker(), Clock()
    a, b = turn(lock, clock, "alpha"), turn(lock, clock, "beta")
    a.ensure()
    b.ensure()
    c = turn(lock, clock, "gamma", ceiling=120.0)
    c.ensure()
    assert c.token is None and c.ran_anyway and c.waited >= 120
    last = clock.said[-1]
    assert "ceiling" in last and "running anyway" in last and "alpha" in last
    assert "ceiling was reached" in (c.line() or "")
    before = list(clock.said)
    c.ensure()                                              # asked again: no second wait
    assert clock.said == before
    c.release()                                             # nothing held, nothing freed
    assert set(lock.held) == {0, 1}


def test_ensure_is_idempotent_and_a_released_slot_is_taken_by_the_next() -> None:
    lock, clock = FakeLocker(), Clock()
    a = turn(lock, clock, "a")
    a.ensure()
    a.ensure()
    assert lock.tried == [0]                                # the second call asked nobody
    a.release()
    assert lock.held == {}
    b = turn(lock, clock, "b")
    b.ensure()
    assert 0 in lock.held and "b" in lock.held[0]


def test_nothing_queues_when_off_or_when_the_gate_runs_inside_its_own_tests(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    lock, clock = FakeLocker(), Clock()
    off = Turn(who="x", locker=lock, slots=0, say=clock.said.append, now=clock.now,
               sleep=clock.sleep)
    off.ensure()
    assert lock.tried == []
    # not explicit: inside a test run (PYTEST_CURRENT_TEST is set right now) it does not queue
    monkeypatch.setenv("OSIRIS_GATE_LOCK_DIR", str(tmp_path / "slots"))
    inner = Turn(who="x", slots=2, say=clock.said.append)
    inner.ensure()
    assert inner.token is None and not (tmp_path / "slots").exists()
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("OSIRIS_GATE_IN_TURN", "1")
    assert Turn(who="x", slots=2).off is True               # the gate's own pytest children


def test_waiting_words() -> None:
    assert _words(5) == "5 s" and _words(59.6) == "1 min 00 s" and _words(125) == "2 min 05 s"


def test_real_file_locks_are_two_wide_say_who_holds_and_die_with_the_process(
        tmp_path: Path) -> None:
    locker = FileLocker(tmp_path / "slots")
    first, second = locker.try_lock(0), locker.try_lock(1)
    assert first is not None and second is not None
    assert locker.try_lock(0) is None and locker.try_lock(1) is None     # both held: full
    locker.write_holder(first, '{"who": "the gate of alpha", "since": "01:02:03"}')
    assert locker.holder(0) == "the gate of alpha (since 01:02:03)"
    assert locker.holder(5) == "another gate run"                       # never written
    locker.release(first)
    again = locker.try_lock(0)
    assert again is not None
    locker.release(again)
    locker.release(second)
    # a process that takes a slot and is killed does not leave it locked
    code = ("import sys, time; sys.path.insert(0, '.')\n"
            "from pathlib import Path\n"
            "from scripts.gate_queue import FileLocker\n"
            f"l = FileLocker(Path({str(tmp_path / 'slots')!r}))\n"
            "t = l.try_lock(0); l.write_holder(t, '{\"who\": \"a gate that will die\", "
            "\"since\": \"now\"}')\nprint('held', flush=True); time.sleep(60)\n")
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                            cwd=Path(__file__).resolve().parents[1])
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "held"
        assert locker.try_lock(0) is None
        assert "a gate that will die" in locker.holder(0)
    finally:
        proc.kill()
        proc.wait(timeout=30)
    gone = None
    for _ in range(50):
        gone = locker.try_lock(0)
        if gone is not None:
            break
        time.sleep(0.1)
    assert gone is not None                                  # the system let go, nothing stale
    locker.release(gone)


def test_a_gate_asks_for_its_turn_after_ruff_and_mypy_and_before_the_first_test(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_gate_hook import _write  # the gate's own test helper

    events: list[str] = []

    class Probe:
        waited = 7.0
        ran_anyway = False

        def ensure(self) -> None:
            events.append("turn")

        def release(self) -> None:
            events.append("released")

        def line(self) -> str:
            return "gate_hook: waited 7 s for a turn (at most 2 test runs at a time)"

    def fake_run(cmd: list[str], cwd: Path) -> tuple[bool, str]:
        events.append("static:" + Path(cmd[0]).name)
        return True, ""

    class Proc:
        returncode, stdout, stderr = 0, "1 passed", ""

    def fake_subprocess(cmd: list[str], **kw: Any) -> Proc:
        events.append("pytest")
        assert kw["env"]["OSIRIS_GATE_IN_TURN"] == "1"       # its own children never queue
        return Proc()

    monkeypatch.setattr(gate_hook, "_run", fake_run)
    monkeypatch.setattr(gate_hook.subprocess, "run", fake_subprocess)
    _write(tmp_path, "src/pkg/mod.py")
    _write(tmp_path, "tests/test_mod.py", "from src.pkg.mod import thing\n")
    info: dict[str, Any] = {}
    results = gate_hook.run_gates(tmp_path, ["src/pkg/mod.py"], info, turn=Probe())  # type: ignore[arg-type]
    assert results["pytest"][0] is True
    assert events == ["static:ruff", "static:mypy", "turn", "pytest", "released"]
    assert info["queue_wait_secs"] == 7.0 and "waited 7 s" in info["queue_line"]


def test_a_simple_mistake_is_told_at_once_and_no_turn_is_asked_for(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from tests.test_gate_hook import _write

    asked: list[str] = []

    class Probe:
        waited = None
        ran_anyway = False

        def ensure(self) -> None:
            asked.append("turn")

        def release(self) -> None:
            asked.append("released")

        def line(self) -> None:
            return None

    monkeypatch.setattr(gate_hook, "_run", lambda cmd, cwd: (
        (False, "E501 line too long") if cmd[0].endswith("ruff") else (True, "")))
    _write(tmp_path, "src/pkg/mod.py")
    _write(tmp_path, "tests/test_mod.py", "from src.pkg.mod import thing\n")
    info: dict[str, Any] = {}
    results = gate_hook.run_gates(tmp_path, ["src/pkg/mod.py"], info, turn=Probe())  # type: ignore[arg-type]
    assert results["ruff"][0] is False and "pytest" not in results
    assert asked == ["released"] and info["tests_not_started"] == ["ruff"]
    assert "ruff failed, so the tests were not started" in capsys.readouterr().out


def test_four_real_gates_never_run_more_than_two_at_once(tmp_path: Path) -> None:
    """Four processes, real file locks, each holds its turn for a moment: at no time are more
    than two inside it, and all four get through."""
    log = tmp_path / "log"
    code = ("import sys, time; sys.path.insert(0, '.')\n"
            "from pathlib import Path\n"
            "from scripts.gate_queue import Turn\n"
            f"t = Turn(who='gate ' + sys.argv[1], slots=2, ceiling=120, say=lambda s: None)\n"
            "t.ensure()\n"
            f"f = open({str(log)!r}, 'a')\n"
            "f.write('in\\n'); f.flush(); time.sleep(1.5); f.write('out\\n'); f.flush()\n"
            "t.release()\n")
    env = {"PATH": "/usr/bin:/bin", "OSIRIS_GATE_LOCK_DIR": str(tmp_path / "slots")}
    procs = [subprocess.Popen([sys.executable, "-c", code, str(i)], env=env,
                              cwd=Path(__file__).resolve().parents[1]) for i in range(4)]
    for p in procs:
        assert p.wait(timeout=120) == 0
    inside = peak = 0
    for line in log.read_text().split():
        inside += 1 if line == "in" else -1
        peak = max(peak, inside)
    assert peak == 2 and inside == 0 and log.read_text().split().count("in") == 4


def test_without_the_queue_file_the_gate_still_runs_and_says_it_does_not_take_turns(
        capsys: pytest.CaptureFixture[str]) -> None:
    quiet = gate_hook._NoQueue(who="x")
    quiet.ensure()
    quiet.ensure()
    quiet.release()
    assert quiet.line() is None
    assert capsys.readouterr().out.count("does not take turns") == 1


def test_the_copy_beside_the_script_is_the_one_loaded() -> None:
    """The hook runs the calling tree's gate_hook.py with the main checkout's interpreter, where
    `scripts` can be another folder: the queue must come from beside this very file."""
    # asked of the class itself: another test file loads a second copy of the hook, and
    # sys.modules then holds that one's queue, not this one's
    assert Path(inspect.getfile(gate_hook.Turn.__init__)).resolve() == Path(
        gate_hook.__file__).resolve().with_name("gate_queue.py")
