"""THE OPPORTUNISTIC OFFLOAD RUNNER (src/orchestrator/offload_runner.py, operator
ruling), one tick per test, exercising the real
receipt-file mechanics and the real presence/skip/error branches. `restic` itself is
never actually invoked here for the happy path (no repository to sync to in a test
sandbox), `_run_restic_backup` is monkeypatched at its own call site, the same
seam `test_soul_store.py`'s own rewrap tests use for their own subprocess-free
edges; the REAL subprocess boundary (`restic snapshots`/`init`/`backup`) is
exercised once, against a genuinely local `local:` repository, to prove the
plumbing (env vars, timeout, return-convention) actually works end to end."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import offload_runner
from src.orchestrator.backup_settings import write_backup_settings


@pytest.fixture(autouse=True)
def _receipts_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "offload_receipts.json"
    monkeypatch.setenv(offload_runner._RECEIPTS_ENV, str(path))
    return path


@pytest.fixture(autouse=True)
def _restic_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_RESTIC_PASSWORD", "a-test-password")


@pytest.fixture(autouse=True)
def _no_ssh_look(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The tick looks at the NAS for the two old folders; here nothing goes over ssh."""
    from src.orchestrator import plaintext_copy

    looks: list[tuple[str, str]] = []

    async def record(target: dict[str, Any], by: str, deps: Any = None) -> None:
        looks.append((str(target.get("name")), by))

    monkeypatch.setattr(plaintext_copy, "record_look", record)
    return looks


def test_the_first_successful_offload_is_stamped_once_and_kept() -> None:
    offload_runner._write_receipt("nas", {"last_attempt_at": "T0", "last_error": "unreachable"})
    assert "first_successful_offload" not in offload_runner.offload_receipts()["nas"]

    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T1", "last_attempt_at": "T1", "last_error": None})
    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T2", "last_attempt_at": "T2", "last_error": None})
    offload_runner._write_receipt("nas", {"last_attempt_at": "T3", "last_error": "unreachable"})

    receipt = offload_runner.offload_receipts()["nas"]
    assert receipt["first_successful_offload"] == "T1"
    assert receipt["last_successful_offload"] == "T2"


def test_an_older_receipt_without_the_stamp_starts_from_its_own_last_success() -> None:
    offload_runner._receipts_path().write_text(
        '{"nas": {"last_successful_offload": "T5", "last_attempt_at": "T5", "last_error": null}}')

    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T6", "last_attempt_at": "T6", "last_error": None})

    assert offload_runner.offload_receipts()["nas"]["first_successful_offload"] == "T5"


def test_receipts_round_trip_and_merge_never_clobber_a_prior_success() -> None:
    assert offload_runner.offload_receipts() == {}
    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T1", "last_attempt_at": "T1", "last_error": None})
    offload_runner._write_receipt("nas", {"last_attempt_at": "T2", "last_error": "unreachable"})
    receipts = offload_runner.offload_receipts()
    assert receipts["nas"]["last_successful_offload"] == "T1"  # NEVER clobbered
    assert receipts["nas"]["last_attempt_at"] == "T2"
    assert receipts["nas"]["last_error"] == "unreachable"


async def test_run_offload_tick_skips_a_disabled_target(actions: Actions) -> None:
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic",
                          "path_or_url": "sftp://nas/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": False}])
    out = await offload_runner.run_offload_tick(actions.pool)
    assert out["targets"] == [{"name": "nas", "skipped": "disabled"}]
    assert offload_runner.offload_receipts() == {}  # never even attempted


async def test_run_offload_tick_skips_a_local_target_with_no_mountpoint(
    actions: Actions,
) -> None:
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "drive", "kind": "local",
                          "path_or_url": "/mnt/drive", "expected_mountpoint": "/mnt/drive",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])
    out = await offload_runner.run_offload_tick(actions.pool)
    assert out["targets"] == [
        {"name": "drive", "skipped": "not present (mountpoint absent)"}]
    receipt = offload_runner.offload_receipts()["drive"]
    assert receipt["last_skip_reason"] == "not present (mountpoint absent)"
    assert "last_successful_offload" not in receipt  # a skip is not a success
    assert not receipt.get("last_error")  # and not a failure


async def test_run_offload_tick_records_a_success_receipt(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(offload_runner, "_run_restic_backup", lambda **kw: None)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic",
                          "path_or_url": "sftp://nas/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])
    out = await offload_runner.run_offload_tick(actions.pool)
    assert out["targets"] == [{"name": "nas", "ok": True}]
    receipt = offload_runner.offload_receipts()["nas"]
    assert receipt["last_successful_offload"] is not None
    assert receipt["last_error"] is None


async def test_the_backup_start_is_taken_before_the_backup_and_the_end_after_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file written while the upload runs is NOT in the snapshot, so `last_backup_start` (what
    the prune ladder trusts) must precede the backup, and `last_backup_end` must follow it."""
    import time
    from datetime import UTC, datetime

    seen: dict[str, datetime] = {}

    def slow_backup(**kw: Any) -> None:
        seen["called"] = datetime.now(UTC)
        time.sleep(0.05)

    monkeypatch.setattr(offload_runner, "_run_restic_backup", slow_backup)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic", "path_or_url": "sftp://nas/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])
    await offload_runner.run_offload_tick(actions.pool)
    receipt = offload_runner.offload_receipts()["nas"]

    start = datetime.fromisoformat(receipt["last_backup_start"])
    end = datetime.fromisoformat(receipt["last_backup_end"])
    assert start <= seen["called"] < end
    assert (end - start).total_seconds() >= 0.05


async def test_run_offload_tick_records_a_failure_receipt_never_raises(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        offload_runner, "_run_restic_backup", lambda **kw: "restic backup failed: boom")
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic",
                          "path_or_url": "sftp://nas/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])
    out = await offload_runner.run_offload_tick(actions.pool)
    assert out["targets"] == [{"name": "nas", "ok": False, "error": "restic backup failed: boom"}]
    receipt = offload_runner.offload_receipts()["nas"]
    assert receipt["last_error"] == "restic backup failed: boom"
    assert "last_successful_offload" not in receipt  # never had one yet, not fabricated


async def test_run_offload_tick_degrades_the_whole_tick_on_a_missing_password(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OSIRIS_RESTIC_PASSWORD", raising=False)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    out = await offload_runner.run_offload_tick(actions.pool)
    assert "error" in out
    assert "restic-key init" in out["error"]
    assert out["targets"] == []


async def test_the_tick_copies_the_recovery_file_before_any_backup_runs(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """The vault copy must exist BEFORE the restic backup, so the backup carries it; and the
    plain copy beside a present target happens even when that target's backup then fails."""
    from src.orchestrator import recovery_copies

    order: list[str] = []

    async def _sync(targets: list[dict[str, object]], vault: Path) -> list[dict[str, object]]:
        order.append("copies:" + ",".join(str(t["name"]) for t in targets))
        return [{"dest": "(vault)", "ok": True}, {"dest": "nas", "ok": True}]

    def _backup(**kw: object) -> str | None:
        order.append("backup")
        return "restic backup failed: boom"

    monkeypatch.setattr(recovery_copies, "sync_recovery_copies", _sync)
    monkeypatch.setattr(offload_runner, "_run_restic_backup", _backup)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic", "path_or_url": "sftp:nas:/r",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])

    out = await offload_runner.run_offload_tick(actions.pool, vault=tmp_path)

    assert order == ["copies:nas", "backup"]
    assert out["recovery_copies"] == [{"dest": "(vault)", "ok": True},
                                      {"dest": "nas", "ok": True}]


async def test_a_target_that_has_ever_offloaded_is_never_allowed_to_init(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """The tick tells the backup whether it may initialise: not for a target that already
    holds a successful offload (its repository exists, a failed probe is a transient error)."""
    seen: list[dict[str, object]] = []

    def _backup(**kw: object) -> str | None:
        seen.append(kw)
        return None

    monkeypatch.setattr(offload_runner, "_run_restic_backup", _backup)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[
            {"name": "nas", "kind": "restic", "path_or_url": "sftp:nas:/r",
             "schedule": "*-*-* 03:00:00", "enabled": True},
            {"name": "fresh", "kind": "restic", "path_or_url": "sftp:fresh:/r",
             "schedule": "*-*-* 03:00:00", "enabled": True}])
    offload_runner._write_receipt("nas", {"last_successful_offload": "2026-10-11T00:00:00+00:00"})

    await offload_runner.run_offload_tick(actions.pool, vault=tmp_path)

    by_repo = {str(kw["repository"]): kw["init_if_needed"] for kw in seen}
    assert by_repo == {"sftp:nas:/r": False, "sftp:fresh:/r": True}


async def test_the_recovery_copies_still_happen_when_the_backup_password_is_missing(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from src.orchestrator import recovery_copies

    async def _sync(targets: list[dict[str, object]], vault: Path) -> list[dict[str, object]]:
        return [{"dest": "(vault)", "ok": True}]

    monkeypatch.setattr(recovery_copies, "sync_recovery_copies", _sync)
    monkeypatch.delenv("OSIRIS_RESTIC_PASSWORD", raising=False)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)

    out = await offload_runner.run_offload_tick(actions.pool, vault=tmp_path)

    assert "error" in out
    assert out["targets"] == []
    assert out["recovery_copies"] == [{"dest": "(vault)", "ok": True}]


async def test_the_tick_never_runs_a_restore_drill_even_when_one_is_due(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The drill re-reads data, so it has its own timer and must never delay an offload tick:
    a tick that just made a first successful offload (a drill is due) still runs none."""
    from src.orchestrator import scheduled_drill

    def _drill(url: str) -> str | None:
        raise AssertionError("the offload tick must never run a restore drill")

    monkeypatch.setattr(scheduled_drill, "_real_run_drill", _drill)
    monkeypatch.setattr(offload_runner, "_run_restic_backup", lambda **kw: None)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic", "path_or_url": "sftp:nas:/r",
                          "schedule": "*-*-* 03:00:00", "enabled": True}])

    out = await offload_runner.run_offload_tick(actions.pool)

    assert out["targets"] == [{"name": "nas", "ok": True}]
    assert "drills" not in out


@pytest.mark.skipif(shutil.which("restic") is None, reason="restic not installed on this box")
def test_run_restic_backup_real_round_trip_against_a_local_repository(tmp_path: Path) -> None:
    """The ONE real subprocess exercise of the actual restic boundary, a genuine
    `local:` repository under tmp_path, no network, proving the env-var contract
    (RESTIC_REPOSITORY/RESTIC_PASSWORD), the init-if-needed guard, and the return
    convention (None on success) all actually work, not just the mocked-out unit
    tests above."""
    repo = tmp_path / "repo"
    source = tmp_path / "source"
    source.mkdir()
    (source / "file.txt").write_text("real content")
    fail = offload_runner._run_restic_backup(
        repository=f"local:{repo}", password=b"a-real-password", source=source)
    assert fail is None, fail
    assert repo.exists()



async def test_a_tick_that_reaches_the_nas_writes_down_a_look_at_the_old_folders(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, _no_ssh_look: list[tuple[str, str]],
) -> None:
    monkeypatch.setattr(offload_runner, "_run_restic_backup", lambda **kw: None)
    await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[{"name": "nas", "kind": "restic", "path_or_url": "sftp://nas/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": True},
                         {"name": "off", "kind": "restic", "path_or_url": "sftp://off/repo",
                          "schedule": "*-*-* 03:00:00", "enabled": False}])
    await offload_runner.run_offload_tick(actions.pool)
    assert _no_ssh_look == [("nas", "the offload check")]  # only a target that answered
