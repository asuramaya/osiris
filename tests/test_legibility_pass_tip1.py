"""THE LEGIBILITY PASS, TIP 1. Screenshots plus live measurement at fit (9 world units/px,
median nearest-neighbour 19 units = 2px, average node radius 8.4px = 75 units -- every node
covering ~60 neighbours; a focus on a degree-8 Decision reaching only itself and fitting the
camera to a point at 300x). Six pieces: (a) world-unit node size with a
screen floor/cap, (b) a log-scale degree curve, (c) labels are real names not a wall of
garbage text, (d) focus hides (not dims) and is never empty, (e) one search (the header
omnibox) plus a shared type-visibility flag for header pills and the legend, (f) canvas
controls move off the table drawer's bottom edge. Mirrors the existing static-source-guard
convention -- no browser test harness exists in this repo; the live render (before/after at
fit and at one cluster) was verified via claude-in-chrome, not re-proven here.

AMENDED before this tip even
shipped its first review: (1) a single CLICK on a node is the WHOLE gesture -- select,
inspector, hide, fit, one act; no double-click, no Enter, click on empty canvas clears;
(2) the hidden/fitted state renders within 100ms of the click from the client-side edge
index, the inspector fetch fills in after and never gates the visual; (3) the lens is
upstream by default until roots (no depth cap), downstream is a toggle off by default,
grounded_by/decided_in/answers added to the walk; (4) an EGO RELAYOUT while focused --
focused object at centre, ancestors ranked leftward by hop (roots farthest left), siblings
spread within their rank, spacing in screen pixels converted to world at the current zoom,
temporary, Clear restores the real stored positions.
"""
from __future__ import annotations

from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_SPACE_JS = (_STATIC / "space.js").read_text()
_CONSOLE_JS = (_STATIC / "console.js").read_text()
_INDEX_HTML = (_STATIC / "index.html").read_text()
_SPACE_HTML = (_STATIC / "space.html").read_text()
_OSIRIS_CSS = (_STATIC / "osiris.css").read_text()


# --- (a)+(b): world-unit radius, floor/cap in screen px, log-scale degree curve -----------

def test_node_size_is_a_constant_screen_px_degree_curve_not_world_units() -> None:
    # THE LAST RENDERER retired the world-unit
    # sizing scheme this test used to assert -- "points at a constant SCREEN size in px on a
    # steep degree curve... no world-unit sizing, no 48px cap." See
    # test_legibility_pass_tip5.py for the new nodeScreenPx curve's own tests.
    assert "function nodeRadiusWorld(nd)" not in _SPACE_JS
    assert "CATEGORY_BASE_WORLD" not in _SPACE_JS
    assert "function nodeScreenPx(nd)" in _SPACE_JS


# --- (c): labels are names, per-type formatting, hard truncation, a hover card ------------

def test_labels_resolve_real_names_off_the_wire_header_now() -> None:
    # TIP 1b: "swap the client label fallback for the header labels" --
    # the `labels` array (graph_stream.py's _short_label, tip 2g, fixed live
    # to resolve a real title for every type, Commit included)
    # is the source now, synchronous off nd.label, no per-node fetch for any type at all --
    # the earlier Commit-only client-side upgrade (review flaw #6) is retired outright now
    # that the gap it patched closed at the source.
    assert "function labelTextFor(nd)" in _SPACE_JS
    assert "label: snap.labels ? snap.labels[i] : undefined," in _SPACE_JS
    body = _SPACE_JS.split("function labelTextFor(nd)", 1)[1][:200]
    assert "{ return nd.label || fallbackLabel(nd); }" in body
    assert "async function fetchCommitSubject" not in _SPACE_JS
    assert "function truncateLabel" not in _SPACE_JS


def test_hover_card_exists_and_shows_label_plus_type_and_project() -> None:
    assert 'hoverEl.className = "hover-card";' in _SPACE_JS
    body = _SPACE_JS.split("function updateHoverCard(nd)", 1)[1].split("\n  }\n", 1)[0]
    assert "labelTextFor(nd)" in body
    assert "nd.type" in body and "nd.project" in body
    # never fires while dragging (would fight a pan) and is debounced, not per-mousemove
    mm_body = _SPACE_JS.split('addEventListener("mousemove"', 1)[1][:400]
    assert "if (dragging)" in mm_body
    assert "setTimeout(() => {" in mm_body


def test_hover_card_css_exists_in_both_pages() -> None:
    for html in (_INDEX_HTML, _SPACE_HTML):
        assert ".hover-card {" in html


# --- (d): focus hides (per-instance aVisible), never dims; never empty --------------------

def test_focus_uses_a_per_instance_visibility_flag_not_a_dim_scalar() -> None:
    assert 'geo.setAttribute("aVisible", visibleAttr);' in _SPACE_JS
    assert "attribute float aVisible;" in _SPACE_JS
    assert "* aVisible;" in _SPACE_JS


def test_base_edge_layer_hides_edges_touching_an_invisible_node() -> None:
    body = _SPACE_JS.split("function nodeVisible(nd)", 1)[1][:600]
    assert "hiddenNodeTypes.has(nd.type)" in body
    # CONSOLE CHROME CLEANUP piece 2: the repo selector's own
    # hidden-set must ALSO gate edge-geometry visibility here, the same as applyDim's
    # own per-instance flag: an edge touching a project-hidden node must not still draw.
    assert "hiddenProjects.has(nd.project)" in body
    assert "pathReachable.has(nd.id)" in body
    build_body = _SPACE_JS.split("function buildEdgeLines(nodes, edgeList)", 1)[1][:3200]
    assert "nodeVisible(na) && nodeVisible(nb)" in build_body
    assert "const na = byId.get(e.source), nb = byId.get(e.target);" in build_body


# --- (e): one search (header omnibox), type filters share the visibility flag -------------

def test_the_in_canvas_find_a_node_box_is_gone() -> None:
    for html in (_INDEX_HTML, _SPACE_HTML):
        assert 'id="graph-search"' not in html
        assert 'id="graph-search-dd"' not in html
    assert "searchInput" not in _SPACE_JS
    assert "searchDd" not in _SPACE_JS


def test_header_omnibox_graph_hits_always_focus() -> None:
    # SUPERSEDED by THE LEGIBILITY PASS TIP 1's own amendment: select-vs-focus
    # (click selects, Enter focuses) is retired -- a Graph hit focuses either way now.
    body = _CONSOLE_JS.split("const graphHits = hits.map", 1)[1][:700]
    # a found thing opens its story, a project or an agent the map (tests/test_story_foot.py)
    assert "run: () => searchOpenThing(h)," in body
    assert "selectFromOmni" not in _CONSOLE_JS
    assert "runFocus" not in _CONSOLE_JS


def test_header_type_filters_and_the_legend_drive_the_same_visibility_flag() -> None:
    assert "function setHiddenTypes(types)" in _SPACE_JS
    assert "function syncSpaceTypeFilter()" in _CONSOLE_JS
    body = _CONSOLE_JS.split("function toggleEntityType(t)", 1)[1][:300]
    assert "syncSpaceTypeFilter();" in body
    legend_body = _SPACE_JS.split("[data-legend-node-type]", 1)[1][:400]
    assert "hiddenNodeTypes.delete(type)" in legend_body


def test_header_repo_selector_drives_the_same_visibility_flag_by_project() -> None:
    """CONSOLE CHROME CLEANUP piece 2, a follow-up finding: setHiddenProjects is the
    repo pill's own sibling to setHiddenTypes above, same per-instance aVisible flag,
    filtered by nd.project instead of nd.type."""
    assert "function setHiddenProjects(projects)" in _SPACE_JS
    assert "function syncSpaceProjectFilter()" in _CONSOLE_JS
    body = _CONSOLE_JS.split("function applyRepoFilter()", 1)[1][:400]
    assert "syncSpaceProjectFilter();" in body
    apply_dim_body = _SPACE_JS.split("function applyDim()", 1)[1][:800]
    assert "hiddenProjects.has(nd.project)" in apply_dim_body


def test_legend_gains_a_node_types_section() -> None:
    body = _SPACE_JS.split("function renderLegend(edgeList, nodeList)", 1)[1][:2200]
    assert "legend-node-type" in body
    assert "node types" in body


# --- (f): canvas controls move to the top strip, the drawer owns the bottom edge ----------

def test_canvas_controls_sit_at_the_top_not_colliding_with_the_drawer() -> None:
    body = _OSIRIS_CSS.split(".graph-canvas-controls {", 1)[1][:200]
    assert "top: 14px;" in body
    assert "bottom: 14px;" not in body


def test_status_line_and_legend_panel_moved_off_the_drawers_bottom_band() -> None:
    assert "#space-status-line { position: absolute; bottom: 44px;" in _INDEX_HTML
    assert ".legend-panel { position: absolute; top: 52px; right: 14px;" in _INDEX_HTML


# --- AMENDMENT item 1: a single click is the whole gesture --------------------------------

def test_click_on_empty_canvas_still_clears() -> None:
    click_body = _SPACE_JS.split(
        'renderer.domElement.addEventListener("click", (ev) => {', 1)[1].split("\n  });", 1)[0]
    # a click on empty canvas clears the SELECTION now (the rearranged view is left by Back,
    # Esc or the toolbar), never the whole focus
    assert "else clearSelection();" in click_body
    assert "clearFocus()" not in click_body


def test_a_click_on_a_name_opens_what_it_names() -> None:
    click_body = _SPACE_JS.split(
        'renderer.domElement.addEventListener("click", (ev) => {', 1)[1].split("\n  });", 1)[0]
    # looked up before the dots: a name often sits over somebody else's dot
    assert click_body.index("labelAt(") < click_body.index("pickAt(")


def test_leaving_a_focus_returns_to_the_map_it_was_opened_from() -> None:
    clear = _SPACE_JS.split("function clearFocus(opts = {})", 1)[1].split("\n  }\n", 1)[0]
    assert "viewSize = mapView.viewSize;" in clear
    assert "focusStack = []" not in clear  # Back undoes a stray click on empty canvas


# --- AMENDMENT item 2: the 100ms budget -- client-side, inspector fetch never gates it -----

# --- AMENDMENT item 3: upstream until roots, downstream a toggle off by default -----------

# --- AMENDMENT item 4: ego relayout while focused, temporary, restored on clear -----------

def test_ego_layout_moves_only_gpu_instances_for_the_moved_nodes_not_a_full_rebuild() -> None:
    # O(moved), never O(49k) -- the perf discipline this whole arc has held throughout.
    assert "function syncMovedInstancePositions(movedIds)" in _SPACE_JS
    body = _SPACE_JS.split("function syncMovedInstancePositions(movedIds)", 1)[1][:700]
    assert "if (!movedIds.has(nd.id)) continue;" in body
    assert "mesh.setMatrixAt(i, dummy.matrix);" in body
    assert "pickMesh.setMatrixAt(i, dummy.matrix);" in body
