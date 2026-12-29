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
    # the menu is built from two lists (surfaces.js): Backups and Settings come after the two
    # pages, and open over the page in view instead of replacing it
    surfaces = (_STATIC / "surfaces.js").read_text()
    keys = ("conversations", "browse", "backups", "settings")
    at = [surfaces.index("['" + k + "'") for k in keys]
    assert at == sorted(at)
    assert '<script src="/ui/backups.js"></script>' in _INDEX
    assert "if (target.overlay) return openOverlay(target.overlay);" in _CONSOLE
    assert "renderBackups(host)" in _CONSOLE
    settings = (_STATIC / "settings.js").read_text()
    assert "Open Backups" in settings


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


def test_a_reload_stays_on_the_page() -> None:
    assert "return surfaceFirst(last, location.search, location.hash);" in _CONSOLE


def test_the_shell_menu_names_pages_for_what_they_are_and_drops_the_gear_and_raw_footer() -> None:
    assert "['browse', 'Map'" in (_STATIC / "surfaces.js").read_text()
    assert "label: 'Go to Messages'" in _CONSOLE
    assert "Search agents, work, mail, settings, commands" in _INDEX
    assert "fleet-pulse" not in _INDEX and "focused-badge" not in _INDEX
    assert '<footer id="chin"' in _INDEX and 'id="statusbar"' not in _INDEX   # the status bar
    assert "Console</span>" not in _INDEX
    conv = (_STATIC / "conversation.js").read_text()
    drawn = conv.split("async function talkRender(turn) {", 1)[1].split("\n}\n", 1)[0]
    # nothing kept and no address: Global, not the latest conversation
    assert "talkLatest(" in drawn and "talkOpenProject('*', false)" in drawn
    opened = conv.split("async function renderConversations() {", 1)[1].split("\n}\n", 1)[0]
    assert "talkRender(turn)" in opened


@needs_node
def test_a_skipped_home_storage_copy_turns_the_top_answer_amber_and_says_why() -> None:
    skipped = json.loads(json.dumps(_STATUS))
    t = skipped["offbox"]["offload_targets"][0]
    t["last_successful_offload"] = "2026-12-23T08:00:00Z"
    t["skipped_since"] = "2026-12-23T08:30:00Z"
    t["last_skip_reason"] = "not on the local network (the route to 192.168.4.198 goes via x)"
    out = _answers(skipped, {"ok": True, "when": "2026-12-23T03:00:00Z"})
    assert out["backedUp"]["ok"] == "warn"
    assert "Not copied to nas since" in out["backedUp"]["text"]
    assert "not on the home network" in out["backedUp"]["text"]
    assert "192.168" not in out["backedUp"]["text"]  # the plain reason, not the network detail
    # a skip that is recent (a good copy within six hours) says nothing
    recent = json.loads(json.dumps(skipped))
    recent["offbox"]["offload_targets"][0]["last_successful_offload"] = "2026-12-23T20:00:00Z"
    assert _answers(recent, None)["backedUp"]["ok"] is True


def test_the_page_paints_each_part_as_it_arrives_and_keeps_the_last_status() -> None:
    body = _JS.split("async function renderBackups(host) {", 1)[1]
    assert "await Promise.all([bkReadStatus()" not in body  # nothing waits for the slowest read
    assert body.index("athomeLoadAll()") > body.index("bkReadStatus().then(")  # started together
    assert "bkCacheGet()" in body and "bkCachePut(st, STATE.restore)" in body
    assert "Reading it again" in body and "BACKUPS_FOCUS" in body


def test_wording_names_the_two_terminal_steps_and_the_notices_name_the_page() -> None:
    assert "except two that need a terminal" in _JS and "it uses a model" in _JS
    assert "thinningPlanText(plan.text)" in _CONSOLE
    items = (_STATIC / "homeitems.js").read_text()
    assert "openBackupsAt('bk-sec-waiting')" in items
    assert "raw.who === 'cron:at_home'" in (_STATIC / "side.js").read_text()
    notice = (Path(__file__).parent.parent / "src" / "orchestrator" / "at_home.py").read_text()
    assert "CONSOLE_STEPS" in notice and "open Backups" in notice and "thing(s)" not in notice


def test_a_page_switch_can_never_leave_another_page_or_the_maps_bar_behind() -> None:
    body = _CONSOLE.split("async function switchSurface(surface) {", 1)[1][:3600]
    # an unknown page name returns before anything changes
    assert body.index("if (!target) return;") < body.index("ACTIVE_SURFACE = page")
    assert "closeAllDropdowns();" in body.split("ACTIVE_SURFACE = page", 1)[0]
    # the map's slow list load may not draw once another page has the screen
    assert "if (ACTIVE_SURFACE !== 'browse') return;" in body
    for fn in ("async function renderEntityExplorer() {", "function renderEntityToolbar() {"):
        assert "if (ACTIVE_SURFACE !== 'browse') return;" in _CONSOLE.split(fn, 1)[1][:260]
