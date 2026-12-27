"""Static-source guards for console.js routes that have no browser test coverage.

tagIt() posted to /objects/:id/tag instead of the real /objects/:id/tags route, was fixed once
on a branch, then silently lost when a legitimate full rewrite
superseded that branch without carrying the one-line fix forward: untested, so
nothing caught it live again for three days. This file exists so the same
route can't regress invisibly a second time.
"""
from __future__ import annotations

from pathlib import Path

_JS = (Path(__file__).parent.parent / "src" / "ui" / "static" / "console.js").read_text()
_INDEX_HTML = (Path(__file__).parent.parent / "src" / "ui" / "static" / "index.html").read_text()


def test_tag_it_posts_to_the_real_tags_route() -> None:
    assert "/objects/' + id + '/tags'" in _JS
    assert "/objects/' + id + '/tag'" not in _JS


def test_the_old_mailbox_of_message_counts_is_gone_everywhere() -> None:
    home = (Path(__file__).parent.parent / "src" / "ui" / "static" / "home.js").read_text()
    for source in (_JS, _INDEX_HTML, home):
        assert "mailbox" not in source.lower()
    assert "renderMessages" not in _JS
    assert "if (target.details === 'mail'" in _JS   # messages are the Mail filter of Details


# THE COMPOSER SHELL: pick a room, run/author/
# fork compositions. CMD-K's runTool() used to POST /compositions/{name}/run and dump the raw
# JSON into a <pre>, never reaching osiris.js's generic renderer that piece
# 1 finally wired up for the mailbox. Every saved composition now renders through the same
# Osiris.renderResult() pipeline, room-scoped listing feeds the palette (PICK), a raw-spec save
# flow reaches /compositions (AUTHOR), and forking a running composition's own spec under a new
# name (FORK) is one more POST to the same route.


def test_run_tool_delegates_to_the_generic_composer_runner() -> None:
    assert "async function runTool(name) { await runComposition(name, {}, FOCUS); }" in _JS


def test_composer_runner_renders_through_osiris_render_result_not_a_raw_json_dump() -> None:
    body = _JS.split("async function runComposition(", 1)[1].split("\nfunction ", 1)[0]
    assert "Osiris.renderResult(res" in body
    assert "JSON.stringify(res, null, 2)" not in body


def test_composer_runner_hits_run_spec_for_a_function_drill_in() -> None:
    body = _JS.split("async function runComposition(", 1)[1].split("\nfunction ", 1)[0]
    assert "'/compositions/run-spec'" in body
    assert "op: 'function', name: name, args: args" in body


def test_shell_listens_for_osiris_run_once() -> None:
    needle = "document.addEventListener('osiris:run'"
    hits = [i for i in range(len(_JS)) if _JS.startswith(needle, i)]
    assert len(hits) == 1
    shell_listener = _JS[hits[0]:hits[0] + 700]
    # `bind_subject`: a row_action whose target
    # is an op-tree, not a Function (browse), carries the row's own object as an `_action.
    # subject`, the listener must prefer it over the currently-focused node (FOCUS is
    # unrelated to which row was clicked), never fall back to FOCUS when a real subject rode
    # along on the event.
    assert ("runComposition(e.detail.name, e.detail.args || {}, "
            "e.detail.subject || FOCUS);") in shell_listener


def test_author_composition_opens_an_inline_form_not_a_browser_prompt() -> None:
    body = _JS.split("function authorComposition()", 1)[1].split("\nfunction ", 1)[0]
    assert "prompt(" not in body
    assert "openPeek(" in body


def test_author_composition_previews_before_saving() -> None:
    body = _JS.split(
        "async function submitAuthorComposition()", 1)[1].split("\nasync function ", 1)[0]
    # the preview call comes before the save call: a bad spec must never reach the DB
    preview_at = body.index("'/compositions/run-spec'")
    save_at = body.index("JSON.stringify({ name: name, spec: spec })")
    assert preview_at < save_at


def test_fork_composition_opens_an_inline_form_not_a_browser_prompt() -> None:
    body = _JS.split("function forkComposition()", 1)[1].split("\nasync function ", 1)[0]
    assert "prompt(" not in body
    assert "openPeek(" in body


def test_fork_composition_saves_the_on_screen_spec_under_a_new_name() -> None:
    body = _JS.split(
        "async function submitForkComposition()", 1)[1].split("\nasync function ", 1)[0]
    assert "LAST_COMPOSITION_RUN.spec" in body
    assert "room_id" not in body


def test_load_compositions_is_never_room_scoped() -> None:
    """?ROOM= RESIDUE RETIRED: end to end turned out to mean the still-live ?room= READ
    filter too, not just the
    mint/list surfaces retired earlier: switchRoom itself was already gone; now
    loadCompositions()'s own room-conditional query string, and the ROOM constant it read,
    are gone too. An unscoped fetch, unconditionally, same as the retired ternary's own
    always-falsy branch already produced."""
    assert "const ROOM" not in _JS
    assert "await fetch('/compositions').then(r => r.json());" in _JS
    assert "function switchRoom(" not in _JS
    # read once, when the map or the search first needs them, no longer at the start of the page
    assert "COMP_DATA || (COMP_DATA = loadCompositions())" in _JS


# ROOM RETIREMENT: room-based scoping had died and become obsolete, so it was removed too. The
# workspace pill, its dropdown, and every function that only existed to drive them are
# gone; the header repo selector (#repo-pill) is now the one scoping lever.


def test_workspace_pill_functions_are_gone() -> None:
    for fn in ("toggleWorkspaceDropdown", "renderWorkspaceDropdown", "selectWorkspace",
               "updateWorkspaceScopeUI", "loadRooms", "newRoom"):
        assert f"function {fn}(" not in _JS, f"{fn} should have been removed"
    assert "let ROOMS" not in _JS and "ROOMS =" not in _JS


def test_workspace_pill_markup_is_gone_from_index_html() -> None:
    for needle in ("workspace-pill", "workspace-dropdown", "workspace-dd-items",
                   'id="room"'):
        assert needle not in _INDEX_HTML


def test_object_scope_params_no_longer_reads_a_room_subject() -> None:
    body = _JS.split("function objectScopeParams()", 1)[1].split("\n}", 1)[0]
    assert "ROOMS" not in body
    assert "room.config.subject" not in body


def test_watch_console_no_longer_syncs_room_id_but_keeps_focused_object_id() -> None:
    body = _JS.split("async function consoleRead()", 1)[1]
    assert "s.room_id" not in body
    assert "s.focused_object_id" in body


def test_palette_has_an_author_composition_entry() -> None:
    assert "Author composition…" in _JS
    assert "run: () => authorComposition()" in _JS


def test_leaving_conversations_closes_its_live_connection() -> None:
    assert "if (page !== 'conversations') talkClose();" in _JS


def test_palette_search_includes_saved_compositions_in_both_search_paths() -> None:
    # every word of the query, in any order
    assert "SAVED_COMPOSITIONS.filter(c => every(c.name))" in _JS
    # the one search: what the page holds answers at once (search.js), the server's groups and the
    # graph's own hits (with the client-side agent scan) follow in the debounced assignment
    assert "OMNI_ITEMS = compose(null);" in _JS
    assert "OMNI_ITEMS = compose(found, graphHits.concat(agentHits));" in _JS


# THE CONSOLE CHROME CLEANUP: the left-nav "Projects" surface, redundant with the header's own
# repo selector, is retired: no nav item, no bespoke
# renderProjects()/status-toggle chrome. The "projects" saved composition itself is
# UNTOUCHED and stays reachable exactly like every other saved composition (the omnibox,
# or the CLI/MCP composition-run route), only the surface wrapper around it is gone.
# Superseding test_projects_no_longer_fetches_the_hardcoded_route/
# test_projects_hand_rolled_row_renderer_is_gone/
# test_projects_renders_through_the_generic_composer_pipeline/
# test_projects_status_toggle_still_narrows_client_side_over_every_status, which all
# asserted on renderProjects()'s own body, meaningless once that function is gone.


def test_projects_nav_item_is_gone() -> None:
    assert 'data-surface="projects"' not in _INDEX_HTML
    assert "nav-projects" not in _INDEX_HTML
    assert ">Projects<" not in _INDEX_HTML


def test_projects_surface_chrome_is_gone_from_console_js() -> None:
    assert "function renderProjects(" not in _JS
    assert "PROJECTS_INDEX_DATA" not in _JS
    assert "setProjectsStatusFilter" not in _JS
    assert "if (surface === 'projects')" not in _JS


def test_projects_composition_still_runs_through_the_generic_omnibox_path() -> None:
    # the underlying data access is untouched: SAVED_COMPOSITIONS (loaded by
    # loadCompositions(), the omnibox's own source list) still resolves a "projects" hit
    # to the SAME generic runTool()/runComposition() pipeline every other saved
    # composition uses, never a route this cleanup would have orphaned.
    assert "'/compositions/' + encodeURIComponent(name) + '/run'" in _JS


def test_projects_array_and_its_loader_survive_for_the_repo_pill() -> None:
    # loadProjects()/PROJECTS stay: the repo-scope pill (renderRepoDropdown) depends on
    # them, even though the left-nav Projects SURFACE that also used to read from a
    # similarly-named endpoint is gone.
    assert "async function loadProjects()" in _JS
    assert "PROJECTS = await fetch('/objects?type=SoftwareProject')" in _JS


# THE BROWSE SWAP: the entity set's own load used to
# GET /objects directly; it now runs an ephemeral {"op":"select","scope":{...}} op-tree
# through /compositions/run-spec, the SAME `scope` opt-in (and, since it's the same
# extraction, the same list_objects_scoped SQL) /objects itself calls. Type pills/search/
# sort stay client-side residue, same discipline the Projects swap used.


def test_browse_object_set_no_longer_fetches_objects_directly() -> None:
    assert "fetch(objectSetUrl(" not in _JS
    assert "function objectSetUrl(" not in _JS


def test_browse_select_runs_an_ephemeral_scope_spec_through_run_spec() -> None:
    body = _JS.split("async function runBrowseSelect(", 1)[1].split("\nfunction ", 1)[0]
    assert "'/compositions/run-spec'" in body
    assert "spec: spec" in body and "op: 'select', scope: browseScope(cursor)" in body


def test_browse_scope_carries_the_same_exclude_types_case_project_as_before() -> None:
    body = _JS.split("function browseScope(cursor) {", 1)[1].split("\n}", 1)[0]
    assert "scope.exclude_types = ['Agent']" in body
    assert "scope.case_id = s.case_id" in body
    assert "scope.project = s.project" in body


def test_browse_load_more_reuses_the_exact_same_helper_as_the_initial_load() -> None:
    body = _JS.split("async function loadMoreObjects()", 1)[1].split("\n}\n", 1)[0]
    assert "runBrowseSelect({ created_at: last.created_at, id: last.id, canonical:" in body


# THE TABLE FILTER QUERY SHAPE: the type-filter pill bar and the omnibox's status:/free-text
# portion now drive
# browseScope() server-side, instead of only re-filtering whatever page was already loaded,
# the fix for a real user paging through 26,351 of 30,290 rows to find 5 matches.


def test_browse_scope_carries_the_selected_types_and_parsed_search() -> None:
    body = _JS.split("function browseScope(cursor) {", 1)[1].split("\n}", 1)[0]
    assert "scope.types = Array.from(SELECTED_ENTITY_TYPES)" in body
    assert "scope.status = parsed.status" in body
    assert "scope.q = parsed.text" in body


def test_toggle_entity_type_refetches_the_server_scope_not_just_a_local_rerender() -> None:
    body = _JS.split("function toggleEntityType(t) {", 1)[1].split("\n}", 1)[0]
    assert "refetchFilteredObjectSet()" in body


def test_filter_entity_search_debounces_the_refetch() -> None:
    body = _JS.split("function filterEntitySearch(q) {", 1)[1].split("\n}", 1)[0]
    assert "setTimeout(refetchFilteredObjectSet, 250)" in body


def test_refetch_filtered_object_set_clears_and_reloads_the_scoped_set() -> None:
    body = _JS.split("async function refetchFilteredObjectSet()", 1)[1].split("\n}", 1)[0]
    assert "SET = []" in body
    assert "await loadObjectSet()" in body


def test_entity_toolbar_total_badge_reads_the_scoped_count_when_a_filter_is_active() -> None:
    body = _JS.split("function renderEntityToolbar()", 1)[1].split("\nfunction ", 1)[0]
    # the number follows the choice: typed words read the list, chosen kinds add their exact counts
    assert "textActive ? SET.length" in body and "picked ? kindsChosen()" in body


def test_browse_bridges_composition_items_onto_the_shape_rendering_already_expects() -> None:
    body = _JS.split("async function runBrowseSelect(", 1)[1].split("\nfunction ", 1)[0]
    assert "name: it.display_label || it.label" in body
    assert "status: it.status" in body and "created_at: it.created_at" in body


# THE BACKUP CONFIG PANEL RETIREMENT (THE SETTINGS MENU piece 3): the small dedicated view
# built earlier is
# gone; its 3 fields (vault_path, one schedule per timer, offbox_repositories) now render
# as ordinary registry entries in the generic Settings panel below, grouped under one
# "backup" section by the same key-prefix grouping every other group already uses.


def test_backup_panel_is_fully_retired_from_console_js() -> None:
    assert "renderBackupPanel" not in _JS
    assert "renderBackupPanelHtml" not in _JS
    assert "saveBackupVaultPath" not in _JS
    assert "saveBackupTimerSchedules" not in _JS
    assert "'Backup settings…'" not in _JS
    # the RETIRED panel's own dedicated fetch call is gone, but the route itself
    # (GET /backup-settings) didn't move (backup_settings.py's own module docstring:
    # "storage moved, the route didn't"), and a later, genuinely different caller
    # legitimately reuses it: the Offload Targets panel
    # (tests/test_key_offload_panels.py). This blanket string ban would collide with
    # that legitimate reuse, so it narrows to the one retired call site's own shape.
    assert "async function renderBackupPanel(" not in _JS


# THE SETTINGS MENU: a generic view over
# settings(action='list')/GET /settings, one renderer per field type, never a hand-
# built form per knob. Reached via CMD-K.


# ── Repairs panel ──────────────────────────

# THE MAP-VIEW REMOVAL: the map view was redundant with browse in graph mode, and worse to use,
# so it was cut. The sigma.js/graphology full-graph surface is gone; its useful backend
# (/graph/supernodes, /graph/clusters, the heartbeat layout) folds into browse's own graph
# mode as a separate piece: the removal is frontend-only, backend untouched here.


def test_atlas_surface_is_gone_from_console_js() -> None:
    assert "makeAtlas" not in _JS
    assert "ensureAtlas" not in _JS
    assert "atlasZoomOut" not in _JS
    assert "sigma-atlas" not in _JS


def test_atlas_nav_entry_and_vendor_scripts_are_gone_from_index_html() -> None:
    assert "nav-atlas" not in _INDEX_HTML
    assert "sigma-atlas" not in _INDEX_HTML
    assert "sigma.min.js" not in _INDEX_HTML
    assert "graphology.umd.min.js" not in _INDEX_HTML
