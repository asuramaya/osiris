"""THE GUARD: no test can resolve a credential or state path under the real home. The
suite-wide fixture in conftest.py redirects them; this proves the redirect is complete, by
resolving every default location the readers use and requiring each to land in scratch. A new
reader that resolves a fresh path under `~/.config` or `~/.local/state` and is not redirected
fails here, instead of silently reading (or writing) a developer's real key or password."""
from __future__ import annotations

import contextlib
import os
import pwd
from pathlib import Path

import pytest
import scripts.osiris_pitr_drill as pitr_drill
import scripts.osiris_prune_ladder as prune_ladder
from src.ingest import soul_crypto, systemd_credential
from src.orchestrator import (
    at_home,
    context_disagreement,
    envelope_drill,
    graph_stream,
    mail_bump,
    offload_confirm,
    offload_runner,
    plaintext_copy,
    recovery_copies,
    repo_thinning,
    restic_credential,
    restore_points,
    soul_encrypt_progress,
    soul_key,
    soul_recompress,
    time_machine,
    time_machine_drill,
    time_machine_restic,
)

from tests import real_state_guard


def _real_home() -> Path:
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def _resolved_paths() -> dict[str, Path]:
    key = soul_crypto._key_file_path()
    pw = restic_credential._password_file_path()
    return {
        "credential store": systemd_credential.user_credstore_encrypted_dir(),
        "soul key (logical)": key,
        "soul key (credential)": soul_crypto._credential_path(key),
        "soul key recovery file": soul_crypto._recovery_path(key),
        "backup password (logical)": pw,
        "backup password (credential)": restic_credential._credential_path(pw),
        "offload receipts": offload_runner._receipts_path(),
        "recovery copies receipts": recovery_copies._receipts_path(),
        "encryption progress": soul_encrypt_progress._progress_path(),
        "recompress progress": soul_recompress._progress_path(),
        "restore drill receipts": soul_key._restore_drill_receipts_path(),
        "recovery verify receipt": soul_key._verify_receipt_path(),
        "graph snapshot": graph_stream.snapshot_file_path(),
        "prune applied record": prune_ladder.applied_path(),
        "mail bump": mail_bump.bump_path(),
        "prune held record": offload_confirm.held_path(),
        "offload receipts (confirm)": offload_confirm.receipts_path(),
        "envelope drill record": envelope_drill.record_path(),
        "at home state": at_home._state_path(),
        "plaintext coverage": at_home.coverage_path(),
        "plaintext choice": plaintext_copy.choice_path(),
        "repository thinning": repo_thinning.state_path(),
        "point in time drill receipt": pitr_drill.receipt_path(),
        "context disagreement log": context_disagreement.log_path(),
        "time machine state": time_machine.state_path(),
        "time machine drill receipt": time_machine_drill.receipt_path(),
        "time machine dump map": time_machine_restic.cache_path(),
        "restore points": restore_points.cache_path(),
    }


_NAMES = [
    "credential store", "soul key (logical)", "soul key (credential)",
    "soul key recovery file", "backup password (logical)", "backup password (credential)",
    "offload receipts", "recovery copies receipts", "encryption progress", "recompress progress",
    "restore drill receipts", "recovery verify receipt", "graph snapshot", "prune applied record",
    "mail bump", "prune held record", "offload receipts (confirm)", "envelope drill record",
    "at home state", "plaintext coverage", "plaintext choice", "repository thinning",
    "point in time drill receipt", "context disagreement log", "time machine state",
    "time machine drill receipt", "time machine dump map", "restore points",
]


@pytest.mark.parametrize("name", _NAMES)
def test_default_locations_never_resolve_under_the_real_home(name: str) -> None:
    resolved = _resolved_paths()[name].expanduser().resolve()
    home = _real_home()
    assert not resolved.is_relative_to(home / ".config"), f"{name}: {resolved}"
    assert not resolved.is_relative_to(home / ".local" / "state"), f"{name}: {resolved}"


def test_the_real_credentials_on_this_box_are_invisible_to_a_test() -> None:
    """Whatever this machine's own deploy minted, the readers see an empty store."""
    assert soul_crypto.soul_key_status()["present"] is False
    assert restic_credential.restic_key_status()["present"] is False


def test_every_listed_location_is_checked() -> None:
    assert sorted(_NAMES) == sorted(_resolved_paths())


def test_the_guard_watches_the_real_folders() -> None:
    home = _real_home()
    assert str(home / ".local" / "state" / "osiris") in real_state_guard.GUARD.roots
    assert str(home / ".config" / "credstore.encrypted") in real_state_guard.GUARD.roots


def test_a_write_to_a_watched_folder_is_refused_and_told_even_when_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a stand-in folder, so a broken guard harms nothing: the drill's own way of saving, a
    plain write, a rename and a removal are refused, a read is not, and what was refused is kept
    for the fixture."""
    folder = tmp_path / "state"
    folder.mkdir()
    record = folder / "envelope_drill.json"
    record.write_text("{}")
    other = tmp_path / "other.json"
    other.write_text("{}")
    guard = real_state_guard.GUARD
    monkeypatch.setattr(guard, "roots", (str(folder),))
    monkeypatch.setenv("OSIRIS_ENVELOPE_DRILL_RECORD_FILE", str(record))

    with contextlib.suppress(OSError):
        envelope_drill.record_result(
            "k1", "made up", "fido2-prf", envelope_drill.PROVED, None, "2026-12-25T00:00:00+00:00")
    for change in (lambda: record.write_text("x"), lambda: os.replace(other, record),
                   record.unlink, lambda: (folder / "new").mkdir()):
        with pytest.raises(PermissionError):
            change()
    assert record.read_text() == "{}"
    other.write_text("still allowed")

    refused = guard.take()
    assert all(str(folder) in line for line in refused)
    assert {line.split()[0] for line in refused} == {"open", "os.rename", "os.remove", "os.mkdir"}
    assert guard.take() == []
