"""The Backups page: five plain answers on top, the existing controls below.

The wording and the verdicts are pure functions (run under node); the wiring is pinned as source
guards. Nothing here presses a button: the page only gives the existing controls a home.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_JS = (_STATIC / "backups.js").read_text()
_CONSOLE = (_STATIC / "console.js").read_text()
_INDEX = (_STATIC / "index.html").read_text()
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="node not available")

NOW = "2026-12-23T22:00:00Z"
_STATUS: dict[str, Any] = {
    "restore_points": {"overdue": False, "last_backup": "2026-12-23T20:00:00Z",
                       "oldest_restorable": "2026-10-05T03:39:00Z", "gaps": [], "stale": False},
    "vault": {"dumps": {"count": 3, "newest_at": "2026-12-23T14:00:00Z",
                        "newest_size_bytes": 10845140734},
              "base_backups": {"count": 1, "newest_at": "2026-12-20T21:00:00Z"}},
    "offbox": {"warnings": [], "offload_targets": [
        {"name": "nas", "kind": "restic", "enabled": True,
         "last_successful_offload": "2026-12-23T20:00:00Z",
         "offload_verdict": "current: last success 0 days ago"}]},
    "pitr_drill": {"last_result": {"ok": True, "last_attempt_at": "2026-12-22T17:00:00Z"}},
    "missed_runs": {"problems": []}, "disk": {"headroom_ok": True},
    "storage_brake": {"paused": False}, "prune_hold": {"state": {"over_ceiling": False}},
    "envelope": {"ok": True}, "at_home": {"pending": 0},
}


def _answers(status: Any, restore: Any) -> dict[str, Any]:
    assert _NODE is not None
    script = (f"const h=require({json.dumps(str(_STATIC / 'backups.js'))});"
              "const [s,r]=JSON.parse(require('fs').readFileSync(0,'utf8'));"
              f"process.stdout.write(JSON.stringify(h.backupsAnswers(s,r,Date.parse({json.dumps(NOW)}))))")
    done = subprocess.run([_NODE, "-e", script], input=json.dumps([status, restore]),
                          capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)  # type: ignore[no-any-return]


@needs_node
def test_a_healthy_set_of_copies_answers_yes_and_says_nothing_is_wrong() -> None:
    out = _answers(_STATUS, {"ok": True, "when": "2026-12-23T03:00:00Z"})
    assert out["backedUp"]["ok"] is True and out["back"]["ok"] is True
    assert out["wrong"] == {"ok": True, "text": "Nothing is wrong."} and out["problems"] == []
    assert "nas" in out["where"]["text"] and "3 full copies" in out["where"]["text"]


@needs_node
def test_an_overdue_copy_a_failed_test_and_a_late_run_are_all_named() -> None:
    bad = json.loads(json.dumps(_STATUS))
    bad["restore_points"]["overdue"] = True
    bad["missed_runs"]["problems"] = ["the nightly pass ran 5 h late"]
    bad["offbox"]["offload_targets"][0]["last_error"] = "no route"
    out = _answers(bad, {"ok": False, "when": "2026-12-23T03:00:00Z"})
    assert out["backedUp"]["ok"] is False and out["back"]["ok"] is False
    joined = " ".join(out["problems"])
    assert "overdue" in joined and "5 h late" in joined and "no route" in joined
    assert "restore test failed" in joined


@needs_node
def test_a_missing_status_is_unknown_never_a_false_yes() -> None:
    out = _answers({"error": "no"}, None)
    assert out["backedUp"]["ok"] is None
    assert "Nowhere else" in out["where"]["text"]
    assert "No restore test has run yet" in out["back"]["text"]


def test_the_page_is_wired_in_after_the_other_pages_and_settings_links_to_it() -> None:
    # the menu is built from one list (SURFACES): Backups sits after the day-to-day pages
    keys = [k for k in ("home", "conversations", "mailbox", "browse", "backups", "settings")]
    at = [_CONSOLE.index("{ key: '" + k + "'") for k in keys]
    assert at == sorted(at)
    assert '<script src="/ui/backups.js"></script>' in _INDEX
    assert "if (surface === 'backups') renderBackups();" in _CONSOLE
    pane = _CONSOLE.split("async function renderSettingsPane(section) {", 1)[1][:2200]
    assert "Open Backups" in pane and "settingsSectionShell('vault'" not in pane
    assert "settingsSectionShell('backups'" not in pane
    assert "settingsSectionShell('waiting'" not in pane


def test_the_page_reuses_the_existing_controls_and_shows_no_key_material() -> None:
    for existing in ("athomeKeysBlockHtml()", "athomeWaitingHtml()", "athomeRestoreBlockHtml()",
                     "renderOffloadInto('settings-offload-targets')", "renderThinningApproval()",
                     "runOffloadTick()", "tmInit()", "athomeLoadAll()"):
        assert existing in _JS
    # it adds no button of its own that changes a backup, and no route that writes
    assert "method: 'POST'" in _JS and _JS.count("method: 'POST'") == 1  # the status read only
    for secret in ("recovery-blob", "recovery-material", "private", "secret_key", "passphrase"):
        assert secret not in _JS
    assert "\u2014" not in _JS


def test_the_checklist_puts_open_steps_first_and_folds_the_done_ones() -> None:
    athome = (_STATIC / "athome.js").read_text()
    body = athome.split("function athomeChecklistHtml(data) {", 1)[1][:900]
    assert "it.status !== 'done'" in body and "<details" in body and "steps are" in body
    assert athome.count("function athomeItemsHtml(") == 1


def test_the_tidy_up_approval_says_what_it_frees_and_forgets_before_the_button() -> None:
    html = _CONSOLE.split("function thinningApprovalHtml(d, nowMs) {", 1)[1][:2600]
    assert html.index("thinningEffectText(plan)") < html.index('id="thinning-apply"')
    effect = _CONSOLE.split("function thinningEffectText(plan) {", 1)[1][:700]
    assert "frees " in effect and "forgets " in effect


def test_the_old_settings_entries_open_the_backups_page() -> None:
    opener = _CONSOLE.split("function openSettings(section) {", 1)[1][:300]
    for section in ("vault", "backups", "waiting"):
        assert f"section === '{section}'" in opener
    # a reload stays on the page
    assert "'backups', 'settings'].indexOf(last)" in _CONSOLE


def test_the_shell_menu_names_pages_for_what_they_are_and_drops_the_gear_and_raw_footer() -> None:
    assert "label: 'Map'" in _CONSOLE and "label: 'Messages'" in _CONSOLE
    assert "Search the graph and commands" in _INDEX
    assert "fleet-pulse" not in _INDEX and "focused-badge" not in _INDEX
    assert '<footer id="statusbar" hidden>' in _INDEX
    assert "Console</span>" not in _INDEX
    conv = (_STATIC / "conversation.js").read_text()
    assert "talkLatest(" in conv.split("async function renderConversations() {", 1)[1][:2400]
