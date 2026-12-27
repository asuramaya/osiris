"""What some pages need and nothing loads before: loaded while the console starts.

A module is read and run at its first import, in the loop, so the first person to open such a page
made everybody else wait. Together these cost a small part of a second at the start. What is
slow to load and belongs to one rare page stays out.

All of that code stays for as long as the console runs, so it is then set aside from Python's own
clean-up of memory. Otherwise every full clean-up goes through it again, and nobody is answered
meanwhile."""
from __future__ import annotations

import gc
import importlib
import logging

_log = logging.getLogger(__name__)

# the addresses whose first answer should be as quick as the second; the test reads their code
ADDRESSES = (
    "/backup/restore-points", "/soul-key/at-home", "/readiness", "/first-day", "/search",
    "/time-machine/status", "/time-machine/moments",
)

MODULES = (
    "src.cli",
    "src.ingest.soul_envelope",
    "src.installer",
    "src.orchestrator.at_home",
    "src.orchestrator.at_home_readers",
    "src.orchestrator.backup_settings",
    "src.orchestrator.disk_brake",
    "src.orchestrator.disk_warning",
    "src.orchestrator.envelope_drill",
    "src.orchestrator.first_day",
    "src.orchestrator.folds",
    "src.orchestrator.nas_first_offload",
    "src.orchestrator.network_presence",
    "src.orchestrator.offload_confirm",
    "src.orchestrator.offload_runner",
    "src.orchestrator.offload_staleness",
    "src.orchestrator.plaintext_copy",
    "src.orchestrator.readiness",
    "src.orchestrator.recovery_copies",
    "src.orchestrator.repo_thinning",
    "src.orchestrator.restic_credential",
    "src.orchestrator.restore_points",
    "src.orchestrator.search_quick",
    "src.orchestrator.semantics",
    "src.orchestrator.settings_service",
    "src.orchestrator.soul_encrypt_progress",
    "src.orchestrator.soul_key",
    "src.orchestrator.time_machine_console",
    "src.orchestrator.time_machine_drill",
    "src.orchestrator.time_machine_pitr",
    "src.orchestrator.time_machine_restic",
    "src.orchestrator.wal_backlog",
    "src.orchestrator.workspace_trust",
)


_set_aside = False


def load() -> None:
    global _set_aside
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - its own page says what is missing; the start goes on
            _log.info("not loaded at the start: %s", name, exc_info=True)
    if not _set_aside:      # once in a process: what comes later is not the start's
        _set_aside = True
        gc.collect()
        gc.freeze()
