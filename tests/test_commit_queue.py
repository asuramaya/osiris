"""The line of waiting commit jobs: each says what it waits for, a dead one is seen as dead and
passed over, and the one in front commits first."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from scripts import commit_queue as cq


def _ticket(directory: Path, pid: int, since: float, state: str = "waiting",
            beat: float | None = None, worktree: str = "/w/harbor") -> None:
    cq._write(directory / f"{int(since * 1000)}-{pid}.json", {
        "pid": pid, "worktree": worktree, "since": since, "beat": since if beat is None else beat,
        "state": state, "says": "waiting"})


def _gone_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])  # unbounded-wait-ok: it ends at once
    p.wait(timeout=30)
    return p.pid


def test_a_job_whose_process_is_gone_or_whose_heartbeat_is_old_is_dead(tmp_path: Path) -> None:
    now = time.time()
    _ticket(tmp_path, os.getpid(), now - 50, beat=now - 5)             # alive and beating
    _ticket(tmp_path, _gone_pid(), now - 40, beat=now - 5)             # its process is gone
    _ticket(tmp_path, os.getpid() + 0, now - 30, beat=now - 500)       # beat too old
    states = [t["state"] for t in cq.tickets(tmp_path, now)]
    assert states == ["waiting", "dead", "dead"]


def test_the_job_in_front_goes_first_and_a_dead_one_does_not_hold_the_line(
        tmp_path: Path) -> None:
    now = time.time()
    _ticket(tmp_path, _gone_pid(), now - 100)                  # dead, in front
    me = {"pid": os.getpid(), "worktree": "/w/mine", "since": now - 10}
    assert cq.what_stands_before(me, tmp_path, now, lambda pid: []) is None
    front = subprocess.Popen(  # unbounded-wait-ok: killed below, sleeps 30 s at most
        [sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        _ticket(tmp_path, front.pid, now - 60, beat=now, worktree="/w/lamp")
        said = cq.what_stands_before(me, tmp_path, now, lambda pid: [])
        assert said is not None and "lamp" in said and str(front.pid) in said
    finally:
        front.kill()
        front.wait(timeout=30)


def test_a_commit_someone_started_by_hand_is_waited_for_and_named(tmp_path: Path) -> None:
    me = {"pid": os.getpid(), "worktree": "/w/mine", "since": time.time()}
    said = cq.what_stands_before(me, tmp_path, time.time(), lambda pid: [(4242, "/w/other")])
    assert said is not None and "other" in said and "4242" in said and "outside" in said


def test_a_job_waits_saying_so_then_commits_and_leaves_a_done_ticket(tmp_path: Path) -> None:
    log = tmp_path / "job.log"
    calls: list[tuple[str, str]] = []
    blockers = iter([[(77, "/w/other")], [(77, "/w/other")], []])    # a commit stands, then goes
    naps: list[float] = []
    code = cq.take_turn_and_commit("/w/mine", "msg.txt", str(log), directory=tmp_path / "q",
                  commit=lambda w, m: calls.append((w, m)) or 0, sleep=naps.append,
                  other_commits=lambda pid: next(blockers))
    assert code == 0 and calls == [("/w/mine", "msg.txt")] and len(naps) == 2
    text = log.read_text()
    assert "waiting for a commit in other (process 77)" in text
    assert "committing" in text and "done, exit 0" in text and f"process {os.getpid()}" in text
    [done] = cq.tickets(tmp_path / "q")
    assert done["state"] == "done" and done["code"] == 0


def test_the_list_shows_every_job_with_its_last_words(tmp_path: Path, monkeypatch: Any) -> None:
    now = time.time()
    _ticket(tmp_path, os.getpid(), now - 90, beat=now - 3, worktree="/w/harbor")
    _ticket(tmp_path, _gone_pid(), now - 80, worktree="/w/lamp")
    out = io.StringIO()
    assert cq.show(tmp_path, out) == 0
    text = out.getvalue()
    assert "waiting" in text and "dead" in text and "harbor" in text and "lamp" in text
    empty = io.StringIO()
    cq.show(tmp_path / "nothing", empty)
    assert "No commit job" in empty.getvalue()


def test_the_command_line_lists_the_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                          capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("OSIRIS_COMMIT_QUEUE_DIR", str(tmp_path))
    _ticket(tmp_path, os.getpid(), time.time() - 20, worktree="/w/harbor")
    assert cq.main(["list"]) == 0
    assert "harbor" in capsys.readouterr().out


def test_the_owner_is_told_when_the_job_ends_with_the_failing_tests_named(tmp_path: Path) -> None:
    log = tmp_path / "job.log"
    log.write_text("earlier lines of another job\n")
    told: list[tuple[str, str]] = []

    def refused(worktree: str, message: str, out: Any = None) -> int:
        out.write("    FAILED tests/test_a.py::test_one - assert 1 == 2\n"
                  "    FAILED tests/test_b.py::test_two\n"
                  "gate_hook: REFUSED: a gate failed and enforcement is armed\n")
        out.flush()
        return 1

    code = cq.take_turn_and_commit(
        "/w/harbor", "msg.txt", str(log), directory=tmp_path / "q", commit=refused,
        sleep=lambda s: None, other_commits=lambda pid: [], owner="purser",
        tell=lambda who, words: told.append((who, words)))
    assert code == 1 and len(told) == 1
    who, words = told[0]
    assert who == "purser" and words.startswith("The commit of harbor was REFUSED by the gate")
    assert "tests/test_a.py::test_one; tests/test_b.py::test_two" in words
    assert "earlier lines" not in words and str(log) in words


def test_a_job_with_no_owner_tells_nobody_and_a_passed_one_names_the_commit(
        tmp_path: Path) -> None:
    told: list[tuple[str, str]] = []
    cq.take_turn_and_commit("/w/harbor", "msg.txt", directory=tmp_path / "q",
                            commit=lambda w, m: 0, sleep=lambda s: None,
                            other_commits=lambda pid: [], tell=lambda w, x: told.append((w, x)))
    assert told == []
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@example.test"],
                 ["config", "user.name", "T"], ["commit", "-q", "--allow-empty", "-m", "A plank"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, timeout=30)
    cq.take_turn_and_commit(str(repo), "msg.txt", directory=tmp_path / "q2",
                            commit=lambda w, m: 0, sleep=lambda s: None,
                            other_commits=lambda pid: [], owner="purser",
                            tell=lambda w, x: told.append((w, x)))
    assert told and "went through" in told[0][1] and "A plank" in told[0][1]


def test_a_commit_outside_the_queue_is_waited_for_three_minutes_then_started_beside(
        tmp_path: Path) -> None:
    now = time.time()
    one = [(4242, "/w/other")]
    two = [(4242, "/w/other"), (4343, "/w/another")]
    early = {"pid": os.getpid(), "worktree": "/w/mine", "since": now - 60}
    late = {"pid": os.getpid(), "worktree": "/w/mine", "since": now - 200}
    assert cq.what_stands_before(early, tmp_path, now, lambda pid: one) is not None
    assert cq.what_stands_before(late, tmp_path, now, lambda pid: one) is None      # beside it
    assert cq.what_stands_before(late, tmp_path, now, lambda pid: two) is not None  # not three
    assert cq.what_stands_before(late, tmp_path, now, lambda pid: []) is None


def test_the_queue_signs_its_mail_as_a_program_not_as_an_agent(monkeypatch: Any) -> None:
    sent: list[list[str]] = []

    class Done:
        returncode = 0

    monkeypatch.setattr(cq.subprocess, "run", lambda argv, **kw: sent.append(argv) or Done())
    cq.tell_owner("purser", "The commit of harbor went through.")
    [argv] = sent
    assert argv[argv.index("--actor") + 1] == "cron:commit-queue"
    assert argv[argv.index("--grade") + 1] == "ask"
