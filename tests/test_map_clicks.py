"""What a click on the map does (the map-clicks change), pinned as source guards.

The behaviour itself was checked in a real browser; these keep the rules from drifting:
one click selects and moves nothing, crowded dots mean their project, Back and Esc undo one
step, "Show connections" is the only way into the rearranged view, an object with no dot still
selects, and the rings for running agents stay.
"""
from __future__ import annotations

from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_JS = (_STATIC / "space.js").read_text()
_CSS = (_STATIC / "osiris.css").read_text()


def _body(start: str, end: str = "\n  }\n") -> str:
    return _JS.split(start, 1)[1].split(end, 1)[0]


def test_a_click_selects_and_does_not_rearrange() -> None:
    click = _JS.split('renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:1200]
    assert "selectObject(hit.id)" in click and "focusObject(" not in click
    select = _body("async function selectObject(id, opts = {}) {")
    # no layout, no walk of the graph, no refit: selection, brightening, a pan only if hidden
    for moving in ("focusObject(", "applyEgoLayout", "frameBox(", "fitToNodes("):
        assert moving not in select
    assert "keepInView(id)" in select and "paintSelection()" in select


def test_the_camera_only_pans_for_an_object_out_of_sight() -> None:
    keep = _body("function keepInView(id) {")
    assert "setCamera({ x: nd.x || 0, y: nd.y || 0, viewSize })" in keep  # pan, never zoom
    assert "return;" in keep.split("setCamera(", 1)[0]  # in sight: nothing moves


def test_dots_too_close_to_tell_apart_mean_their_project() -> None:
    assert "const CROWD_PX = 5;" in _JS
    click = _JS.split('renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:1200]
    # every dot under the pointer counts (by position), not only the one drawn on top
    assert "dotsUnder(ev.clientX, ev.clientY)" in click and "crowd.count >= 2" in click
    assert "selectProject(project)" in click
    counted = _body("function dotsUnder(clientX, clientY) {")
    assert "for (const nd of idToNode)" in counted and "nodeVisible(nd)" in counted
    # a click in a project's circle with no dot under it is the project too
    assert "const fill = fillAt(ev.clientX, ev.clientY);" in click
    project = _body("function selectProject(canonical) {")
    assert "frameBox(" in project and "pushStep();" in project


def test_empty_space_clears_and_back_and_esc_undo_one_step() -> None:
    assert "else clearSelection();" in _JS
    back = _body("function goBack() {")
    assert "leaveConnections();" in back and "undoStack.pop()" in back
    esc = _JS.split('if (ev.key !== "Escape"', 1)[1][:700]
    assert "goBack();" in esc and "stopImmediatePropagation" in esc
    assert 'INPUT' in esc  # typing in a field never undoes the map


def test_show_connections_is_the_only_way_into_the_rearranged_view() -> None:
    api = _JS.split("const api = {", 1)[1][:600]
    assert "focusObject: selectObject" in api  # from outside, "focus" only selects
    assert "showConnections: focusObject" in api
    panel = _body("async function showPanel(id) {", "\n  const inspect")
    assert "await Osiris.showObject(rightRail, id, {" in panel  # the one shared panel
    assert "onShowConnections: (pickId) => focusObject(pickId)" in panel
    leave = _body("function clearFocus(opts = {}) {", "\n  fitBtn")
    assert "opts.keepSelection" in leave and "mapView" in leave  # back to the exact earlier camera


def test_the_rearranged_view_frames_everything_it_draws() -> None:
    frame = _body("function frameBox(")
    assert "labelPx" in frame and "topPx" in frame and "(h * H) / roomY" in frame
    settle = _body("function settleFrame(")
    assert "positionLabels();" in settle and "camera.updateMatrixWorld(true)" in settle
    # all three views (connections, container, timeline) go through it
    assert _JS.count("settleFrame();") >= 3
    # the layout's own scale (maxViewSize) must not drift with every frame
    assert "maxViewSize = Math.max(maxViewSize" not in _JS


def test_an_object_with_no_dot_still_selects_and_says_so() -> None:
    panel = _body("async function showPanel(id) {", "\n  const inspect")
    assert "idById.has(id)" in panel and "has no dot on the map yet" in panel
    trail = _JS.split("get trail() {", 1)[1][:400]
    assert "unplacedLabels.get(id)" in trail  # a name, never a raw id


def test_running_agent_rings_stay() -> None:
    assert "positionRunningRings();" in _JS and "function setRings(sessions)" in _JS


def test_the_trail_stops_where_the_toolbar_starts_and_names_avoid_every_control() -> None:
    # space.js moves the trail's right edge to the toolbar's left edge; the trail is one line
    measure = _body("function measureControls() {")
    assert "trail.style.right" in measure and "statusEl" in measure
    trail_css = _CSS.split(".graph-breadcrumbs {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: nowrap" in trail_css and "max-width" not in trail_css
    tools_css = _CSS.split(".graph-canvas-controls {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: nowrap" in tools_css


def test_the_toolbar_is_fit_back_legend_and_the_panel_and_badges_speak_plainly() -> None:
    page = (_STATIC / "index.html").read_text()
    assert 'id="up-btn"' not in page and 'id="downstream-btn" hidden' in page
    assert "downstreamBtn.hidden = !pathFocusId" in _JS  # only in a connections view
    assert "Show what came after" in _JS
    assert "Click anything on the map to see what it is." in _JS
    badges = _JS.split("function buildHighDegreeBadges", 1)[1][:1500]
    assert "wrote ${n}" in badges and "${t}`" not in badges


def test_a_running_agent_ring_is_the_agent() -> None:
    click = _JS.split('renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:400]
    assert "ringAt(ev.clientX, ev.clientY)" in click and "selectObject(ringed)" in click
    names = _body("function positionRunningRings() {", "\n  function ringAt")
    # a name beside the ring only where it fits: never over a name, a control or another tag
    assert "labelBoxes.some" in names and "controlBoxes.some" in names and "taken.some" in names
    assert 'run-ring-link' not in _JS
