"""The Time Machine throwaway lifecycle, against a fake docker: refusals, limits, cleanup."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import time_machine as tm


class FakeDocker:
    def __init__(self, *, live_volumes: str = "livevol", fail_on: str | None = None,
                 objects: str = "42") -> None:
        self.calls: list[list[str]] = []
        self.containers: set[str] = set()
        self.volumes: set[str] = set()
        self.live_volumes = live_volumes
        self.fail_on = fail_on
        self.objects = objects

    def __call__(self, cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        joined = " ".join(cmd)
        if self.fail_on and self.fail_on in joined:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        ok = subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:3] == ["docker", "info", "--format"]:
            return subprocess.CompletedProcess(cmd, 0, "/var/lib/docker\n", "")
        if cmd[:2] == ["docker", "inspect"]:
            if "Mounts" in joined:
                return subprocess.CompletedProcess(cmd, 0, self.live_volumes + " \n", "")
            return subprocess.CompletedProcess(cmd, 0, "osiris-pg:16-repack\n", "")
        if cmd[:3] == ["docker", "volume", "create"]:
            self.volumes.add(cmd[-1])
        elif cmd[:3] == ["docker", "volume", "rm"]:
            self.volumes.discard(cmd[-1])
        elif cmd[:3] == ["docker", "volume", "ls"]:
            return subprocess.CompletedProcess(cmd, 0, "\n".join(self.volumes), "")
        elif cmd[:3] == ["docker", "run", "-d"]:
            self.containers.add(cmd[cmd.index("--name") + 1])
        elif cmd[:3] == ["docker", "rm", "-f"]:
            self.containers.discard(cmd[-1])
        elif cmd[:3] == ["docker", "ps", "-a"]:
            return subprocess.CompletedProcess(cmd, 0, "\n".join(self.containers), "")
        elif "SELECT count(*)" in joined:
            return subprocess.CompletedProcess(cmd, 0, self.objects + "\n", "")
        return ok


@pytest.fixture
def dump(tmp_path: Path) -> tm.Moment:
    p = tmp_path / "osiris-20261115-201856.dump"
    p.write_bytes(b"x" * 1000)
    return tm.Moment(p.stem, "dump", "dump", "2026-11-15T20:18:56+00:00", str(p), 1000)


def go(dump: tm.Moment, docker: FakeDocker, tmp_path: Path, **kw: object) -> tm.Throwaway:
    return tm.start(dump, sh=docker, record_path=tmp_path / "rec.json",
                    sleep=lambda _s: None, free=lambda _p: 10**12, **kw)  # type: ignore[arg-type]


def test_moments_newest_first_and_skip_junk(tmp_path: Path) -> None:
    (tmp_path / "osiris-20261113-043006.dump").write_bytes(b"a")
    (tmp_path / "osiris-20261115-201856.dump").write_bytes(b"b")
    (tmp_path / "osiris-20261116-100434.dump").write_bytes(b"")          # half-written
    (tmp_path / "osiris-20261114-085137.dump.tmp").write_bytes(b"c")     # not a dump
    (tmp_path / "notes.txt").write_bytes(b"d")
    got = [Path(m.path).name for m in tm.list_moments(tmp_path)]
    assert got == ["osiris-20261115-201856.dump", "osiris-20261113-043006.dump"]


def test_start_makes_a_labelled_local_only_throwaway(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    assert rec.state == "ready"
    run_cmd = next(c for c in d.calls if c[:3] == ["docker", "run", "-d"])
    assert f"{tm.LABEL}=1" in run_cmd
    pub = run_cmd[run_cmd.index("-p") + 1]
    assert pub.startswith("127.0.0.1:") and pub.endswith(":5432")
    assert int(pub.split(":")[1]) not in tm.LIVE_PORTS
    assert "livevol" not in " ".join(run_cmd)
    assert rec.container in d.containers and rec.volume in d.volumes
    assert any("/tm/restore.dump:ro" in a for a in run_cmd)
    # the record on disk carries the passwords, the public view never does
    assert tm.read_record(tmp_path / "rec.json") is not None
    pub_view = rec.public()
    assert "reader_password" not in pub_view and "superuser_password" not in pub_view
    assert rec.reader_dsn().startswith("postgresql://tm_reader:")


def test_reader_role_cannot_write() -> None:
    sql = tm.reader_role_sql("abcDEF_123-x")
    assert "default_transaction_read_only = on" in sql
    assert "statement_timeout" in sql
    assert "GRANT SELECT" in sql and "INSERT" not in sql and "ALL PRIVILEGES" not in sql
    with pytest.raises(tm.TimeMachineError):
        tm.reader_role_sql("x'; DROP TABLE objects; --")


def test_second_start_is_refused_while_one_exists(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    go(dump, d, tmp_path)
    with pytest.raises(tm.TimeMachineError, match="already"):
        go(dump, d, tmp_path)
    assert len(d.containers) == 1


def test_disk_check_refuses_before_creating_anything(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    with pytest.raises(tm.TimeMachineError, match="not enough disk"):
        tm.start(dump, sh=d, record_path=tmp_path / "rec.json", free=lambda _p: 2500)
    assert not d.containers and not d.volumes
    assert tm.read_record(tmp_path / "rec.json") is None
    assert tm.disk_problem(1000, 3000) is None
    assert tm.disk_problem(1000, 2999) is not None


@pytest.mark.parametrize("step", ["volume create", "run -d", "pg_isready", "pg_restore",
                                  "SELECT count(*)", "CREATE ROLE"])
def test_any_failure_tears_everything_down(dump: tm.Moment, tmp_path: Path, step: str) -> None:
    d = FakeDocker(fail_on=step)
    t = tm
    t_sleep_calls = {"n": 0}

    def sleep(_s: float) -> None:
        t_sleep_calls["n"] += 1

    clock = iter(range(0, 10**6, 30))
    with pytest.raises(tm.TimeMachineError):
        tm.start(dump, sh=d, record_path=tmp_path / "rec.json", sleep=sleep,
                 free=lambda _p: 10**12, now=lambda: float(next(clock)))
    assert not d.containers and not d.volumes
    assert t.read_record(tmp_path / "rec.json") is None


def test_an_empty_restore_is_a_failure(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker(objects="0")
    with pytest.raises(tm.TimeMachineError, match="no objects"):
        go(dump, d, tmp_path)
    assert not d.containers and not d.volumes


def test_timeout_is_reported_and_cleaned(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()

    def slow(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if "pg_restore" in cmd:
            raise subprocess.TimeoutExpired(cmd, timeout)
        return d(cmd, timeout)

    with pytest.raises(tm.TimeMachineError, match="timed out"):
        tm.start(dump, sh=slow, record_path=tmp_path / "rec.json",
                 sleep=lambda _s: None, free=lambda _p: 10**12)
    assert not d.containers and not d.volumes


def test_a_missing_dump_is_refused(tmp_path: Path) -> None:
    gone = tm.Moment("no", "dump", "x", "2026-01-01T00:00:00+00:00", str(tmp_path / "no.dump"), 5)
    with pytest.raises(tm.TimeMachineError, match="gone"):
        tm.start(gone, sh=FakeDocker(), record_path=tmp_path / "rec.json")


def test_unsupported_moment_kind_is_refused(tmp_path: Path) -> None:
    m = tm.Moment("p", "bogus", "x", "2026-01-01T00:00:00+00:00", "/x", 5)
    with pytest.raises(tm.TimeMachineError, match="not supported"):
        tm.start(m, sh=FakeDocker(), record_path=tmp_path / "rec.json")


def test_the_port_is_never_a_live_port() -> None:
    for _ in range(20):
        assert tm.pick_port() not in tm.LIVE_PORTS
    # even if the kernel kept handing back a live port the picker would refuse, not use it
    with pytest.raises(tm.TimeMachineError):
        tm.pick_port(taken=frozenset(range(1, 65536)))


def test_extend_once_only(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    before = rec.expires_at
    again = tm.extend(record_path=tmp_path / "rec.json", now=lambda: before - 100)
    assert again.expires_at == before + tm.TTL_SECS and again.extensions == 1
    with pytest.raises(tm.TimeMachineError, match="already extended"):
        tm.extend(record_path=tmp_path / "rec.json")
    with pytest.raises(tm.TimeMachineError, match="no throwaway"):
        tm.extend(record_path=tmp_path / "none.json")


def test_reap_leaves_a_live_throwaway_and_removes_an_expired_one(
        dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    p = tmp_path / "rec.json"
    assert tm.reap(sh=d, record_path=p, now=lambda: rec.expires_at - 1) == []
    assert rec.container in d.containers
    removed = tm.reap(sh=d, record_path=p, now=lambda: rec.expires_at + 1)
    assert f"container {rec.container}" in removed
    assert not d.containers and not d.volumes and tm.read_record(p) is None


def test_reap_sweeps_orphans_even_while_one_is_live(dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    d.containers.add("osiris-tm-deadbeef")
    d.volumes.add("osiris-tm-vol-deadbeef")
    removed = tm.reap(sh=d, record_path=tmp_path / "rec.json", now=lambda: rec.expires_at - 5)
    assert "container osiris-tm-deadbeef" in removed
    assert "volume osiris-tm-vol-deadbeef" in removed
    assert rec.container in d.containers and rec.volume in d.volumes


def test_teardown_never_touches_the_live_container_or_volume(tmp_path: Path) -> None:
    d = FakeDocker(live_volumes="osiris-tm-vol-livelook")
    d.containers |= {"osiris-pg", "osiris-tm-aa"}
    d.volumes |= {"osiris-tm-vol-livelook", "osiris-tm-vol-aa", "somethingelse"}
    tm.teardown(sh=d, record_path=tmp_path / "rec.json")
    assert "osiris-pg" in d.containers
    assert "osiris-tm-vol-livelook" in d.volumes and "somethingelse" in d.volumes
    assert "osiris-tm-aa" not in d.containers and "osiris-tm-vol-aa" not in d.volumes


def test_failed_record_is_kept_briefly_then_reaped_before_its_ttl(
        dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    rec.state = "failed"
    tm._write_record(rec, tmp_path / "rec.json")
    tm.reap(sh=d, record_path=tmp_path / "rec.json", now=lambda: rec.started_at + 1)
    assert tm.read_record(tmp_path / "rec.json") is not None       # its message stays readable
    tm.reap(sh=d, record_path=tmp_path / "rec.json",
            now=lambda: rec.started_at + tm.FAILED_KEEP_SECS + 1)
    assert not d.containers and tm.read_record(tmp_path / "rec.json") is None


def test_free_bytes_walks_up_from_an_unreadable_directory(tmp_path: Path) -> None:
    assert tm.free_bytes(tmp_path / "no" / "such" / "dir") > 0


def test_moments_have_a_stable_id_and_can_be_found(tmp_path: Path) -> None:
    (tmp_path / "osiris-20261115-201856.dump").write_bytes(b"b")
    (m,) = tm.list_moments(tmp_path)
    assert m.id == "osiris-20261115-201856"
    assert tm.find_moment("osiris-20261115-201856", tmp_path) == m
    with pytest.raises(tm.TimeMachineError, match="no such moment"):
        tm.find_moment("../../etc/passwd", tmp_path)


def test_status_carries_plain_text_and_never_a_password(dump: tm.Moment, tmp_path: Path) -> None:
    rec = go(dump, FakeDocker(), tmp_path)
    pub = tm.status(record_path=tmp_path / "rec.json")
    assert pub is not None and pub["state_text"].startswith("Ready")
    assert rec.reader_password not in str(pub) and rec.superuser_password not in str(pub)
    rec.state = "restoring"
    assert rec.public()["state_text"].startswith("Restoring")


@pytest.mark.asyncio
async def test_the_worker_reaps_on_a_timer_and_skips_a_late_tick(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import time as _time

    from src.workers.arq_worker import WorkerSettings, time_machine_reap_heartbeat

    calls: list[int] = []

    def fake_reap(**_kw: object) -> list[str]:
        calls.append(1)
        return ["container osiris-tm-x"]

    monkeypatch.setattr(tm, "reap", fake_reap)
    assert await time_machine_reap_heartbeat({"score": _time.time() * 1000}) == 1
    assert await time_machine_reap_heartbeat({"score": (_time.time() - 600) * 1000}) == 0
    assert calls == [1]                                    # the late tick did not reap
    names = {c.name for c in WorkerSettings.cron_jobs}
    assert "cron:time_machine_reap_heartbeat" in names


def test_a_failed_start_leaves_its_reason_and_the_next_start_replaces_it(
        dump: tm.Moment, tmp_path: Path) -> None:
    p = tmp_path / "rec.json"
    tm.record_failure(dump, "the restore did not finish", record_path=p)
    st = tm.status(record_path=p)
    assert st and st["state"] == "failed" and st["error"] == "the restore did not finish"
    assert "password" not in str(st)
    rec = tm.start(dump, sh=FakeDocker(), record_path=p, sleep=lambda _s: None,
                   free=lambda _p: 10**12)
    assert rec.state == "ready"


def test_the_detached_runner_records_why_it_failed(
        dump: tm.Moment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_TIME_MACHINE_STATE", str(tmp_path / "rec.json"))
    monkeypatch.setattr(tm, "find_moment", lambda _i, _v=None, **_k: dump)

    def boom(*_a: object, **_k: object) -> None:
        raise tm.TimeMachineError("not enough disk for a throwaway restore")

    monkeypatch.setattr(tm, "start", boom)
    assert tm.run_detached("x") == 1
    st = tm.status()
    assert st and st["state"] == "failed" and "not enough disk" in st["error"]


def test_spawn_run_detaches_and_logs_to_a_file(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    class P:
        pid = 4242

    def fake_popen(cmd: list[str], **kw: object) -> P:
        seen["cmd"], seen["kw"] = cmd, kw
        return P()

    pid = tm.spawn_run("osiris-20261115-201856", popen=fake_popen, log_path=tmp_path / "x.log")
    assert pid == 4242
    assert seen["cmd"][-3:] == ["time-machine", "run", "osiris-20261115-201856"]  # type: ignore[index]
    assert seen["kw"]["start_new_session"] is True                                # type: ignore[index]


def test_an_unknown_key_in_the_record_is_ignored_not_fatal(
        dump: tm.Moment, tmp_path: Path) -> None:
    import json

    p = tmp_path / "rec.json"
    go(dump, FakeDocker(), tmp_path)
    body = json.loads(p.read_text())
    body["some_future_field"] = 1
    p.write_text(json.dumps(body))
    rec = tm.read_record(p)
    assert rec is not None and rec.state == "ready"


def test_progress_lives_in_its_own_file_so_an_older_reader_is_never_broken(
        dump: tm.Moment, tmp_path: Path) -> None:
    import json

    p = tmp_path / "rec.json"
    rec = go(dump, FakeDocker(), tmp_path)
    tm._write_progress(rec, "pulling base 1.0/3.8 GB", p)
    assert "progress" not in json.loads(p.read_text())          # the record itself is unchanged
    st = tm.status(record_path=p)
    assert st and "pulling base 1.0/3.8 GB" in st["state_text"]
    tm._write_record(rec, p)                                    # a new phase clears it
    rec.progress = ""
    tm._write_record(rec, p)
    st2 = tm.status(record_path=p)
    assert st2 and "pulling base" not in st2["state_text"]


def test_a_record_that_cannot_be_read_is_never_taken_for_no_throwaway(
        dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    d.containers.add("osiris-tm-live")
    d.volumes.add("osiris-tm-vol-live")
    p = tmp_path / "rec.json"
    p.write_text("{ this is not json")
    assert tm.record_unreadable(p)
    assert tm.reap(sh=d, record_path=p, now=lambda: 10**12) == []
    assert "osiris-tm-live" in d.containers and "osiris-tm-vol-live" in d.volumes
    assert not tm.record_unreadable(tmp_path / "no-such.json")


def test_the_reaper_clears_old_orphan_scratch_directories_only(
        dump: tm.Moment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os as _os
    import time as _time

    root = tmp_path / "scratch"
    root.mkdir()
    monkeypatch.setenv("OSIRIS_TM_SCRATCH", str(root))
    old, young, owned, other = (root / "osiris-tm-old", root / "osiris-tm-young",
                                root / "osiris-tm-owned", root / "keep-me")
    for d in (old, young, owned, other):
        d.mkdir()
    ancient = _time.time() - (tm.TTL_SECS + 7200)
    for d in (old, owned, other):
        _os.utime(d, (ancient, ancient))
    rec = go(dump, FakeDocker(), tmp_path)
    rec.scratch = str(owned)
    tm._write_record(rec, tmp_path / "rec.json")
    removed = tm.reap(sh=FakeDocker(), record_path=tmp_path / "rec.json",
                      now=lambda: rec.started_at + 5)
    assert removed == ["scratch osiris-tm-old"]
    assert not old.exists() and young.exists() and owned.exists() and other.exists()


def test_the_two_hours_start_when_it_is_ready_not_when_the_open_began(
        dump: tm.Moment, tmp_path: Path) -> None:
    clock = {"t": 1000.0}

    def now() -> float:
        clock["t"] += 100.0           # every look at the clock is a little later: a slow open
        return clock["t"]

    rec = tm.start(dump, sh=FakeDocker(), record_path=tmp_path / "rec.json",
                   sleep=lambda _s: None, free=lambda _p: 10**12, now=now)
    assert rec.state == "ready"
    assert rec.expires_at > rec.started_at + tm.TTL_SECS          # counted from ready
    assert rec.expires_at - clock["t"] <= tm.TTL_SECS


def test_the_reaper_leaves_a_slow_open_alone_until_the_opening_cap(
        dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    for state in ("starting", "pulling", "restoring"):
        rec.state = state
        tm._write_record(rec, tmp_path / "rec.json")
        # three hours in: past the two a READY throwaway lives, still opening
        assert tm.reap(sh=d, record_path=tmp_path / "rec.json",
                       now=lambda: rec.started_at + 3 * 3600) == []
        assert rec.container in d.containers
    gone = tm.reap(sh=d, record_path=tmp_path / "rec.json",
                   now=lambda: rec.started_at + tm.OPENING_CAP_SECS + 1)
    assert f"container {rec.container}" in gone and not d.containers


def test_a_ready_one_still_expires_after_its_two_hours(
        dump: tm.Moment, tmp_path: Path) -> None:
    d = FakeDocker()
    rec = go(dump, d, tmp_path)
    assert rec.state == "ready"
    assert tm.reap(sh=d, record_path=tmp_path / "rec.json",
                   now=lambda: rec.expires_at - 1) == []
    assert tm.reap(sh=d, record_path=tmp_path / "rec.json", now=lambda: rec.expires_at + 1)


def test_extending_before_it_is_ready_is_refused(dump: tm.Moment, tmp_path: Path) -> None:
    rec = go(dump, FakeDocker(), tmp_path)
    rec.state = "pulling"
    tm._write_record(rec, tmp_path / "rec.json")
    with pytest.raises(tm.TimeMachineError, match="still being opened"):
        tm.extend(record_path=tmp_path / "rec.json")
    st = tm.status(record_path=tmp_path / "rec.json")
    assert st and 0 < st["seconds_left"] <= tm.OPENING_CAP_SECS     # the opening cap, not 2 h


def test_start_refuses_an_unreadable_record_instead_of_overwriting_it(
        dump: tm.Moment, tmp_path: Path) -> None:
    p = tmp_path / "rec.json"
    p.write_text("{ not json")
    d = FakeDocker()
    with pytest.raises(tm.TimeMachineError, match="cannot be read.*osiris time-machine teardown"):
        tm.start(dump, sh=d, record_path=p, sleep=lambda _s: None, free=lambda _p: 10**12)
    assert p.read_text() == "{ not json" and not d.containers and not d.volumes
    tm.teardown(sh=d, record_path=p)                                  # the clearing it names
    assert not p.exists()
    assert tm.start(dump, sh=d, record_path=p, sleep=lambda _s: None,
                    free=lambda _p: 10**12).state == "ready"


def _runner(tmp_path: Path, *tail: str) -> Any:
    import sys

    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", *tail],
        start_new_session=True)


def test_teardown_stops_the_runner_that_is_still_opening_it(tmp_path: Path) -> None:
    import time as _time

    p = tmp_path / "rec.json"
    proc = _runner(tmp_path, "time-machine", "run", "osiris-20261115-201856")
    try:
        tm._runner_pid_path(p).write_text(str(proc.pid))
        removed = tm.teardown(sh=FakeDocker(), record_path=p)
        assert "the opening process" in removed
        for _ in range(50):
            if proc.poll() is not None:
                break
            _time.sleep(0.1)
        assert proc.poll() is not None                       # it was ended
        assert not tm._runner_pid_path(p).exists()
    finally:
        proc.kill()
        proc.wait()


def test_teardown_never_touches_a_process_that_is_not_our_runner(tmp_path: Path) -> None:
    p = tmp_path / "rec.json"
    stranger = _runner(tmp_path)                             # same shape, but not our command
    try:
        tm._runner_pid_path(p).write_text(str(stranger.pid))
        assert "the opening process" not in tm.teardown(sh=FakeDocker(), record_path=p)
        assert stranger.poll() is None                       # still running
        assert not tm._runner_pid_path(p).exists()
        tm._runner_pid_path(p).write_text("not a pid")
        tm.teardown(sh=FakeDocker(), record_path=p)          # garbage in the file is harmless
    finally:
        stranger.kill()
        stranger.wait()


def test_the_runner_stops_what_it_started_below_it(tmp_path: Path) -> None:
    import sys
    import time as _time

    p = tmp_path / "rec.json"
    # the runner starts a child in a session of its own (as a copy from the NAS does)
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
            "start_new_session=True); time.sleep(120)")
    runner = subprocess.Popen([sys.executable, "-c", code, "time-machine", "run", "x"],
                              start_new_session=True)
    try:
        _time.sleep(1.0)
        kids = tm._descendants(runner.pid)
        assert kids, "the runner's child was not found"
        tm._runner_pid_path(p).write_text(str(runner.pid))
        tm.teardown(sh=FakeDocker(), record_path=p)
        _time.sleep(0.5)
        assert runner.poll() is not None
        assert all(not Path(f"/proc/{k}").exists() or
                   Path(f"/proc/{k}/stat").read_text().split(")")[1].split()[0] == "Z"
                   for k in kids)
    finally:
        runner.kill()
        runner.wait()


def test_spawn_run_records_the_runner_pid_beside_the_record(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_TIME_MACHINE_STATE", str(tmp_path / "rec.json"))

    class P:
        pid = 4242

    tm.spawn_run("osiris-20261115-201856", popen=lambda *_a, **_k: P(),
                 log_path=tmp_path / "x.log")
    assert tm._runner_pid_path().read_text() == "4242"


def test_a_runner_that_clears_up_after_itself_never_stops_itself(tmp_path: Path) -> None:
    import os as _os

    p = tmp_path / "rec.json"
    tm._runner_pid_path(p).write_text(str(_os.getpid()))        # this very process
    assert tm.stop_runner(p) is False
    assert not tm._runner_pid_path(p).exists()                   # and the file is cleared


class KilledDocker(FakeDocker):
    """pg_restore ends with no output: the first `kills` times, then it works."""

    def __init__(self, kills: int, state: str = "true|exited|137|", **kw: Any) -> None:
        super().__init__(**kw)
        self.kills, self.state = kills, state

    def __call__(self, cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "exec"] and "pg_restore" in cmd and self.kills > 0:
            self.kills -= 1
            self.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 137, "", "")
        if cmd[:2] == ["docker", "inspect"] and "OOMKilled" in " ".join(cmd):
            self.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, self.state + "\n", "")
        return super().__call__(cmd, timeout)


def _restore_jobs_used(d: FakeDocker) -> list[str]:
    return [c[c.index("-j") + 1] for c in d.calls if "pg_restore" in c]


def test_a_restore_that_dies_silently_is_retried_once_with_one_worker(
        dump: tm.Moment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tm, "_restore_jobs", lambda *a, **k: 4)
    d = KilledDocker(kills=1)
    rec = go(dump, d, tmp_path)
    assert rec.state == "ready"
    assert _restore_jobs_used(d) == ["4", "1"]
    removed = [c for c in d.calls if c[:3] == ["docker", "rm", "-f"]]
    assert removed and any(c[:3] == ["docker", "volume", "rm"] for c in d.calls)


def test_when_it_dies_again_the_reason_is_in_words_never_empty(
        dump: tm.Moment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tm, "_restore_jobs", lambda *a, **k: 2)
    with pytest.raises(tm.TimeMachineError) as why:
        go(dump, KilledDocker(kills=9), tmp_path)
    assert "memory limit" in str(why.value) and not str(why.value).endswith("failed: ")
    for state, words in (("false|exited|137|", "stopped from outside"),
                         ("false|running|0|", "something outside ended it")):
        with pytest.raises(tm.TimeMachineError) as other:
            go(dump, KilledDocker(kills=9, state=state), tmp_path)
        assert words in str(other.value), str(other.value)


def test_a_silent_exit_that_is_not_a_kill_still_says_its_code(
        dump: tm.Moment, tmp_path: Path) -> None:
    class Quiet(FakeDocker):
        def __call__(self, cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            if cmd[:2] == ["docker", "exec"] and "pg_restore" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            if cmd[:2] == ["docker", "inspect"] and "OOMKilled" in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 0, "false|running|0|\n", "")
            return super().__call__(cmd, timeout)

    with pytest.raises(tm.TimeMachineError, match="exit code 1 and printed nothing"):
        go(dump, Quiet(), tmp_path)


def test_a_busy_machine_gets_fewer_restore_workers() -> None:
    assert tm._restore_jobs(load=0.2, cpus=8) == 4
    assert tm._restore_jobs(load=6.0, cpus=8) == 2
    assert tm._restore_jobs(load=50.0, cpus=20) == 1
