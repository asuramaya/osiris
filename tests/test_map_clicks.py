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
_OSIRIS_JS = (_STATIC / "osiris.js").read_text()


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
    click = _JS.split('renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:2400]
    # every dot under the pointer counts (by position), not only the one drawn on top
    assert "dotsUnder(ev.clientX, ev.clientY)" in click and "crowd.count >= 2" in click
    assert "selectProject(project)" in click
    counted = _body("function dotsUnder(clientX, clientY) {")
    assert "for (const nd of idToNode)" in counted and "nodeVisible(nd)" in counted
    # a click in a project's circle with no dot under it is the project too
    assert "const fill = fillAt(ev.clientX, ev.clientY);" in click
    project = _body("function selectProject(canonical) {")
    assert "frameBox(" in project and "pushStep();" in project
    # a dot wide enough to aim at is itself, whatever lies near it; and inside a project that
    # is already chosen, a crowd brings you closer instead of choosing it again
    assert click.index("nodeScreenPx(hit) >= CROWD_PX") < click.index("dotsUnder(")
    assert "zoomAt(ev.clientX, ev.clientY, -Math.log(4) * 1000)" in click


def test_empty_space_clears_and_back_and_esc_undo_one_step() -> None:
    assert "else clearSelection();" in _JS
    back = _body("function goBack() {", "\n  // Esc leaves")
    assert "undoStack.pop()" in back and "connHistory.pop()" in back
    assert "closeConnections();" in back
    esc = _JS.split('if (ev.key !== "Escape"', 1)[1][:900]
    # Esc leaves the connections view whole (the map and selection exactly as they were)
    assert "leaveConnections();" in esc and "goBack();" in esc and "stopImmediatePropagation" in esc
    assert 'INPUT' in esc  # typing in a field never undoes the map


def test_show_connections_is_the_only_way_into_the_diagram() -> None:
    api = _JS.split("const api = {", 1)[1][:700]
    assert "focusObject: selectObject" in api  # from outside, "focus" only selects
    assert "showConnections: openConnections" in api
    panel = _body("async function showPanel(id) {", "\n  const inspect")
    assert "await Osiris.showObject(rightRail, id, {" in panel  # the one shared panel
    assert "onShowConnections: (pickId) => openConnections(pickId)" in panel
    # the map under the diagram is never moved, so leaving is exactly the earlier camera
    opened = _body("function openConnections(id) {")
    for moving in ("setCamera(", "frameBox(", "fitToNodes(", "mapView ="):
        assert moving not in opened
    leave = _body("function leaveConnections() {")
    assert "closeConnections();" in leave


def test_the_diagram_is_html_over_the_map_with_osiris_own_words() -> None:
    conn = (_STATIC / "connections.js").read_text()
    assert "/links?limit=" in conn  # GET /objects/{id}/links, the panel's own route
    assert "words.linkWords(g.link, g.dir)" in conn  # the panel's headings, so they agree
    assert "linkWords, typeWords, panelTitle" in _OSIRIS_JS
    assert "polygon" not in conn.lower() and "projectFill" not in conn
    assert "document.createElement(" in conn  # cards are ordinary elements: they wrap and scroll


def test_the_timeline_is_behind_show_over_time_and_only_for_agents() -> None:
    conn = (_STATIC / "connections.js").read_text()
    assert 'info.type === "Agent" && onOverTime' in conn and "Show over time" in conn
    timeline = _body("async function showTimeline(id) {")
    assert "isAgentFocus(id)" in timeline and "renderStoryline(id" in timeline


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
    assert 'id="up-btn"' not in page and 'id="downstream-btn"' not in page
    assert "downstreamBtn" not in _JS and "includeDownstream" not in _JS
    assert "Click anything on the map to see what it is." in _JS
    badges = _JS.split("function buildHighDegreeBadges", 1)[1][:1500]
    # the words come from spacewords.js (tests/test_map_words.py), never from the edge's own name
    assert "hubCaption(t, who, lm.count)" in badges and "${t}`" not in badges


def test_a_running_agent_ring_is_the_agent() -> None:
    click = _JS.split('renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:400]
    assert "ringAt(ev.clientX, ev.clientY)" in click and "selectObject(ringed)" in click
    names = _body("function positionRunningRings() {", "\n  function ringAt")
    # a name beside the ring only where it fits: never over a name, a control or another tag
    assert "labelBoxes.some" in names and "controlBoxes.some" in names and "taken.some" in names
    assert 'run-ring-link' not in _JS


def _node(script: str, payload: object) -> object:
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        import pytest

        pytest.skip("node not available")
    done = subprocess.run([node, "--input-type=module", "-e", script], cwd=_STATIC,
                          input=json.dumps(payload), capture_output=True, text=True,
                          timeout=30, check=True)
    return json.loads(done.stdout)


def test_groups_split_left_and_right_biggest_first_newest_six_and_a_count() -> None:
    out = _node("""
import { arrange } from './connections.js';
import { readFileSync } from 'node:fs';
process.stdout.write(JSON.stringify(arrange(JSON.parse(readFileSync(0, 'utf8')))));
""", [
        {"link": "authored_by", "dir": "out", "count": 1, "items": [{"id": "a"}]},
        {"link": "follows", "dir": "out", "count": 40,
         "items": [{"id": str(i)} for i in range(10)]},
        {"link": "resolved_by", "dir": "in", "count": 14808,
         "items": [{"id": str(i)} for i in range(6)]},
    ])
    assert isinstance(out, dict)
    assert [g["link"] for g in out["left"]] == ["follows", "authored_by"]  # biggest first
    assert len(out["left"][0]["items"]) == 6 and out["left"][0]["more"] == "and 34 more"
    assert out["left"][1]["more"] == ""
    assert out["right"][0]["more"] == "and 14,802 more"


def test_the_timeline_dates_fit_say_it_in_words_and_the_wheel_zooms_along_time() -> None:
    # dates: as many as fit, one per STORYLINE_AXIS_LABEL_PX of width, "12 Sep"
    axis = _body("function buildStorylineAxis(fromT, toT) {")
    assert "wrap.clientWidth / STORYLINE_AXIS_LABEL_PX" in axis
    assert "axisDate(t, toT - fromT)" in axis
    assert "toISOString" not in axis
    date = _body("function axisDate(t, spanSeconds) {")
    assert "`${d.getDate()} ${MONTHS[d.getMonth()]}`" in date
    # the status line says what it is drawing in words
    assert '"generation", "generations"' in _JS and '"helper", "helpers"' in _JS
    assert '"note", "notes"' in _JS and "storyline:" not in _JS
    # the wheel narrows the stretch of time shown instead of zooming the picture
    assert "if (storylineActive) { zoomTimeline(clientX, deltaY); return; }" in _JS
    zoom = _body("function zoomTimeline(clientX, deltaY) {")
    assert "storylineW0" in zoom and "placeStorylineX();" in zoom
    assert "buildStorylineLines();" in zoom
    # the picture uses the width and the height of its space
    assert "wrap.clientWidth * 0.85 * wpp" in _JS and "wrap.clientHeight * 0.34" in _JS


def test_captions_of_a_kind_step_down_instead_of_overlapping() -> None:
    body = _body("function positionHighDegreeBadges() {")
    # where each one goes is captionY's work, run for real in tests/test_map_words.py
    assert "captionY(x, y, w, h, taken, barBox)" in body
    assert body.index("captionY(") < body.index("taken.push(")
    reserve = _body("function reserveCounts() {")
    assert "dy: b.shift" in reserve  # and names keep off it where it ended up


def test_opening_the_map_builds_its_lines_once_whatever_asks_for_them() -> None:
    held = "  function linesOnce(work) {" + _body("  function linesOnce(work) {") + "\n  }\n"
    got = _node("""
      let linesHeld = false, linesAsked = false, built = [], idToNode = ["now"], edges = [];
      function buildEdgeLines(nodes) {
        if (linesHeld) { linesAsked = true; return; }
        built.push(nodes[0]);
      }
      """ + held + """
      const out = {};
      linesOnce(() => { idToNode = ["old"]; buildEdgeLines(idToNode);
        linesOnce(() => { buildEdgeLines(idToNode); }); idToNode = ["new"]; });
      out.once = built; built = [];
      linesOnce(() => {}); out.unasked = built.length;
      // after a failure inside, the next one still builds
      try { linesOnce(() => { throw new Error("x"); }); } catch (e) { out.failed = true; }
      buildEdgeLines(["after"]); out.after = built;
      process.stdout.write(JSON.stringify(out));
    """, None)
    assert got == {"once": ["new"], "unasked": 0, "failed": True, "after": ["after"]}


def test_the_points_are_painted_before_the_lines_are_built() -> None:
    held = "  function linesAfterPoints(work) {" + _body(
        "  function linesAfterPoints(work) {") + "\n  }\n"
    got = _node("""
      let linesHeld = false, linesAsked = false, left = false, idToNode = ["now"], edges = [];
      const did = [], frames = [], later = [];
      const requestAnimationFrame = (f) => frames.push(f), setTimeout = (f) => later.push(f);
      function buildEdgeLines(nodes) {
        if (linesHeld) { linesAsked = true; return; }
        did.push("lines of " + nodes[0]);
      }
      """ + held + """
      linesAfterPoints(() => { did.push("points"); buildEdgeLines(idToNode); });
      buildEdgeLines(idToNode);            // asked again before the picture stands
      did.push("painted"); frames.shift()(); did.push("next"); idToNode = ["new"]; later.shift()();
      buildEdgeLines(["after"]);
      const out = { did: did.slice() }; did.length = 0;
      // the page was left before the lines came: none are built, and nothing stays held
      linesAfterPoints(() => buildEdgeLines(idToNode)); left = true;
      frames.shift()(); later.shift()(); out.left = did.slice(); out.held = linesHeld;
      try { linesAfterPoints(() => { throw new Error("x"); }); }
      catch (e) { out.failed = linesHeld; }
      process.stdout.write(JSON.stringify(out));
    """, None)
    assert got == {"did": ["points", "painted", "next", "lines of new", "lines of after"],
                   "left": [], "held": False, "failed": False}
    assert "linesAfterPoints(() => { buildScene(nodes, edges); fitToNodes(nodes); });" in _JS
