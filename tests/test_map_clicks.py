"""What a click on the map does (the map-clicks change), pinned as source guards.

The behaviour itself was checked in a real browser; these keep the rules from drifting:
one click selects and moves nothing, crowded dots mean their project, Back and Esc undo one
step, "Show connections" is the only way into the rearranged view, an object with no dot still
selects, and the rings for running agents stay.
"""
from __future__ import annotations

import re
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
    assert "lastPickCrowd >= 2" in click and "selectProject(hit.project)" in click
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


def test_the_trail_and_the_toolbar_never_share_a_width() -> None:
    def width(selector: str) -> int:
        block = _CSS.split(selector + " {", 1)[1].split("}", 1)[0]
        return int(re.search(r"max-width:\s*(?:calc\()?(\d+)%", block).group(1))  # type: ignore[union-attr]

    assert width(".graph-canvas-controls") + width(".graph-breadcrumbs") <= 100


def test_the_map_is_drawn_to_the_size_of_its_own_space() -> None:
    # names and clicks are placed by the space; the picture used to follow only the window, so
    # coming from Home or hiding a side panel left it lying beside its names
    watch = _body("new ResizeObserver(() => {", "\n  });")
    for part in ("renderer.setSize(", "updateFrustum()", "resizeSceneTarget()", "markDirty()"):
        assert part in watch
    assert 'window.addEventListener("resize"' not in _JS
    # it draws at once, so it starts only when everything a frame uses exists
    assert "spaceWatch.observe(wrap);" in _JS.split("const api = {", 1)[0][-200:]


def test_fit_uses_the_narrow_side_of_the_space() -> None:
    assert "/ Math.min(1, aspect)" in _body("function fitToNodes(list) {")
