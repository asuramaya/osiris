"""THE SETTINGS PANE: ONE console pane replacing the three formerly-
separate palette panels (Key…, Offload Targets…, Settings…) with five embedded
sections -- KEY, BACKUP & OFFLOAD, REGISTRY, OPERATOR DESK, THE BOX. Every section reads
through an EXISTING REST door except four genuinely thin new ones (GET /restic-key/
status, GET /deploy-status, GET /operator/desk, POST /operator/desk/reply; API tests in
tests/test_settings_pane_api.py). Every section degrades independently.

Mirrors the repo's existing static-source-guard convention: string/substring proofs
against the served JS, no browser harness."""
from __future__ import annotations

from pathlib import Path

_CONSOLE_JS = (Path(__file__).parent.parent / "src" / "ui" / "static" / "console.js").read_text()
_INDEX_HTML = (Path(__file__).parent.parent / "src" / "ui" / "static" / "index.html").read_text()


# --- reachable from CMD-K and the header, the three old panels consolidated -----------

def test_settings_is_a_line_in_the_menu_and_not_a_gear() -> None:
    assert 'title="Settings"' not in _INDEX_HTML
    surfaces = Path(__file__).parent.parent / "src" / "ui" / "static" / "surfaces.js"
    assert "['settings', 'Settings'" in surfaces.read_text()
    for label in ("At home…", "Vault keys…", "Backups…", "Browse a past moment…"):
        entry = _CONSOLE_JS.split("label: '" + label + "'", 1)[1].split("\n", 1)[0][:400]
        assert "switchSurface('backups')" in entry, label




# --- section 1: KEY, embedded not re-implemented ---------------------------------------

# --- section 2: BACKUP & OFFLOAD ------------------------------------------------------

def test_backup_status_flags_a_schedule_configured_but_not_taken_effect() -> None:
    body = _CONSOLE_JS.split("function renderBackupStatusHtml(status) {", 1)[1][:900]
    assert "t.configured_schedule && t.configured_schedule !== t.schedule" in body


def test_backup_status_shows_offload_target_presence_and_last_offload() -> None:
    body = _CONSOLE_JS.split("function renderBackupStatusHtml(status) {", 1)[1][:1500]
    assert "status.offbox && status.offbox.offload_targets" in body
    assert "t.last_successful_offload" in body
    assert "Connection is not checked automatically" in body


# --- section 3: REGISTRY --------------------------------------------------------------

# --- the operator desk left Settings: its filing suggestions and duplicates are on the Work page
# (tests/test_work_page.py); its mail part is on the Messages page.


def test_the_operator_desk_is_no_longer_a_settings_section() -> None:
    assert "'Operator desk" not in _CONSOLE_JS and "renderSettingsSectionDesk" not in _CONSOLE_JS
    assert "label: 'To decide…'" in _CONSOLE_JS
    assert "run: () => openNeeds()" in _CONSOLE_JS   # Details, on what needs you


# --- section 5: THE FIRST-RUN STEPPER ---------------------------------------------------
# The aggregation itself (whether a restic target's reachability is ever probed live, the
# ordering/flag logic) moved server-side into src.orchestrator.readiness -- see
# tests/test_readiness.py, e.g. test_restic_target_with_no_live_presence_is_still_done.
# This file only proves the console's own display/action wiring.

# THE STALE-STEPPER CHROME-WALK FINDING: the Key/Backup & Offload panels' own action
# functions each re-render only their OWN section on success, so the stepper -- right
# there on the same pane, reporting the exact same underlying facts -- stayed visibly
# stale after clicking, say, "Set up the encryption key" until a manual reload.
# Confirmed live before the fix, in a real browser: initResticKey() succeeded, its own
# section updated, and the stepper's "Backup password set" row kept reading "Not set
# up yet." refreshReadinessIfShown() (a no-op when the stepper isn't the current view)
# now closes every one of these paths.

def test_every_key_and_offload_action_refreshes_the_stepper_on_success() -> None:
    for fn in ("initKey", "rotateKey", "finishKeyRotate", "restoreDrillKey",
               "enrollRecoveryBrowser", "recoverKeyBrowser", "initResticKey",
               "saveOffloadTargets", "runOffloadTick"):
        body = _CONSOLE_JS.split("async function " + fn + "(", 1)[1].split(
            "\nasync function ", 1)[0]
        assert "refreshReadinessIfShown();" in body, f"{fn} never refreshes the stepper"


def test_embedded_panels_drop_their_own_title_and_centring_wrapper() -> None:
    # the Settings pane's own section heading already names each panel: no second "REGISTRY"
    assert "function panelEmbedded(containerId)" in _CONSOLE_JS
    for panel, container in (("Key", "KEY_CONTAINER_ID"),
                             ("Offload targets", "OFFLOAD_CONTAINER_ID")):
        assert f"panelTitleHtml({container}, '{panel}')" in _CONSOLE_JS, panel


def test_panel_tables_wrap_instead_of_clipping_and_browse_keeps_its_one_line_rows() -> None:
    # .ee-table clips every cell to one line (right for Browse's object list); the panels that
    # show prose and form fields carry .ee-form so a setting name or a reason is never cut off.
    assert _CONSOLE_JS.count('class="ee-table ee-form"') == 2
    assert '<table class="ee-table"><thead><tr><th style="width:105px' in _CONSOLE_JS
    css = (Path(__file__).parent.parent / "src" / "ui" / "static" / "osiris.css").read_text()
    form = css.split(".ee-table.ee-form td {", 1)[1][:200]
    assert "white-space: normal" in form and "overflow: visible" in form


def test_phone_widths_drop_the_menu_rail_and_float_the_inspector_over_the_stage() -> None:
    css = (Path(__file__).parent.parent / "src" / "ui" / "static" / "osiris.css").read_text()
    phone = css.split("PHONE WIDTHS", 1)[1][:1200]
    assert "grid-template-columns: minmax(0, 1fr) 0" in phone
    assert "#left, #rail-btn { display: none; }" in phone
    assert "position: absolute" in phone
    setup = _CONSOLE_JS.split("function closeRailsOnPhone()", 1)[1][:300]
    assert "matchMedia('(max-width: 720px)')" in setup and "m.classList.add('righthidden')" in setup


def test_timestamps_are_shown_to_a_person_not_as_raw_iso() -> None:
    assert "function fmtWhen(iso)" in _CONSOLE_JS
    assert "esc(fmtWhen(status.as_of))" in _CONSOLE_JS


# --- the advanced doors stay out of the setup path; no inline prose on the panels ----------

def test_replace_key_and_test_restore_live_in_one_collapsed_advanced_section() -> None:
    panel = _CONSOLE_JS.split("function renderKeyPanelHtml(s) {", 1)[1][:3200]
    adv = panel.split('<details class="adv-section">', 1)[1].split("</details>", 1)[0]
    assert "rotateKey()" in adv and "restoreDrillKey()" in adv and "key-rotate-confirm" in adv
    assert "<details class=\"adv-section\" open" not in _CONSOLE_JS  # closed by default
    # the one setup action (a recovery method) stays outside it
    assert "enrollRecoveryBrowser()" not in adv


def test_panel_descriptions_are_one_line_captions_with_the_detail_in_a_tooltip() -> None:
    for caption in ("The key that protects stored data.",
                    "Copies for a drive or server that is only sometimes connected."):
        assert caption in _CONSOLE_JS, caption
    # the paragraphs they replaced
    for gone in ("Extra backup copies that are only sometimes connected",
                 "These are copies only. The main working data is never stored here.",
                 "Every configuration setting, in one place.",
                 "The eight backfill repair verbs. Dry run always writes nothing."):
        assert gone not in _CONSOLE_JS, gone


def test_phone_scrolls_wide_result_tables_and_clears_the_search_icon() -> None:
    css = (Path(__file__).parent.parent / "src" / "ui" / "static" / "osiris.css").read_text()
    phone = css.split("PHONE WIDTHS", 1)[1][:4200]
    assert ".r-table { display: block; max-width: 100%; overflow-x: auto; }" in phone
    # the search icon no longer sits on the gear: its own column, no 140px floor
    assert "#bar { grid-template-columns: minmax(0, 1fr) auto auto;" in phone
    assert ".bar-center { min-width: 0; width: auto; margin: 0; }" in phone
    assert ".app-brand, .bar-divider { display: none; }" in phone
    assert ("body .r-table td, body .r-table th "
            "{ word-break: normal; overflow-wrap: break-word; }") in phone


def test_backups_show_a_thinning_line_from_the_restore_points() -> None:
    body = _CONSOLE_JS.split("function thinningText(h, now) {", 1)[1][:1500]
    assert "h.thinning" in body and "t.last_run" in body and "run.failure" in body
    assert "t.plan && !t.approved" in body and "Next weekly run" in body
    page = Path(__file__).parent.parent / "src" / "ui" / "static" / "backups.js"
    assert 'id="bk-tidy"' in page.read_text() and "rp.thinning" in page.read_text()


def test_thinning_approval_is_one_click_on_the_plan_and_never_on_load() -> None:
    html = _CONSOLE_JS.split("function thinningApprovalHtml(d, nowMs) {", 1)[1].split("\n}\n", 1)[0]
    assert "plan.text" in html and "24 * 3600 * 1000" in html and "plan.problems" in html
    assert 'data-plan="' in html and "Approve and apply" in html
    load = _CONSOLE_JS.split("async function renderThinningApproval() {", 1)[1].split("\n}\n", 1)[0]
    assert "'POST'" not in load and "athomeRunPost" not in load
    apply = _CONSOLE_JS.split("async function thinningApply(btn) {", 1)[1].split("\n}\n", 1)[0]
    assert "'/backup/thinning/apply', { plan_id: id }" in apply
    fresh = _CONSOLE_JS.split("async function thinningFreshPlan() {", 1)[1].split("\n}\n", 1)[0]
    assert "'/backup/thinning/plan'" in fresh


def test_a_plan_the_last_run_already_applied_is_not_offered_again() -> None:
    html = _CONSOLE_JS.split("function thinningApprovalHtml(d, nowMs) {", 1)[1].split("\n}\n", 1)[0]
    assert "last.plan_id === plan.id" in html and "plan = null;" in html
