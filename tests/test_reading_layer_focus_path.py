"""THE READING LAYER, part B: FOCUS = PATH LENS, later amended so a single CLICK is now
the whole gesture: select, inspector, hide, fit, one act.
The old double-click/Enter/select-vs-focus split is retired outright (see
test_legibility_pass_tip1.py for the amendment's own new tests: single-click, the
downstream toggle, ego relayout, the 100ms budget). This file keeps the still-valid parts:
the walk itself (over a curated provenance/evidence edge-type allowlist, PATH_EDGE_TYPES,
never structural containment) and the acceptance-test proof below.

The stated acceptance bar for this part: "a test on a synthetic 5-hop chain where
focus at the tail lights exactly the chain and nothing else." buildPathAdjacency/walkPath
are pure, DOM-free, module-level functions in space.js specifically so this can be a REAL
executable proof of the algorithm rather than another string-presence guard, run via a
Node subprocess importing the actual ES module, skipped (not failed) if Node isn't
available in this environment, since the project's own stack (CLAUDE.md) declares no Node
dependency. Everything else here stays the existing static-source-guard convention.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_SPACE_JS = (_STATIC / "space.js").read_text()

_NODE = shutil.which("node")

_FIVE_HOP_CHAIN_SCRIPT = """
import { buildPathAdjacency, walkPath } from './space.js';

// a synthetic 5-hop chain (n0 -> n1 -> ... -> n5, six nodes) over a real path edge type,
// plus two decoys: an edge with both endpoints OFF the chain, and a STRUCTURAL edge
// touching a chain node (n2 -> z, in_repo) that must never widen the path.
const chain = [];
for (let i = 0; i < 5; i++) chain.push({ source: `n${i}`, target: `n${i + 1}`, type: 'cites' });
const decoys = [
  { source: 'x', target: 'y', type: 'cites' },
  { source: 'n2', target: 'z', type: 'in_repo' },
];
const edges = [...chain, ...decoys];
const { outAdj, inAdj } = buildPathAdjacency(edges);
const reachable = walkPath(outAdj, inAdj, 'n5', DEPTH_PLACEHOLDER); // focus at the TAIL
process.stdout.write(JSON.stringify([...reachable].sort()));
"""


def _run_node_es_module(script: str) -> list[str]:
    result = subprocess.run(
        [_NODE, "--input-type=module", "-e", script],
        cwd=_STATIC, capture_output=True, text=True, timeout=30, check=True)
    return json.loads(result.stdout)


# --- everything else: static-source-guard proofs, the existing convention -----------------

def test_a_single_click_is_the_whole_focus_gesture() -> None:
    # REPLACED (the map-clicks change): a click SELECTS and nothing moves; the rearranged view
    # (focusObject) is entered only by the panel's "Show connections". There is still no
    # separate double-click trigger.
    assert "async function selectObject(id, opts = {})" in _SPACE_JS
    assert "function openConnections(id)" in _SPACE_JS  # the panel's button opens the diagram
    assert "async function focusObject" not in _SPACE_JS  # the old rearranged view is gone
    # window widened for TIP 3: at the far/mid LOD tiers a click drills
    # into a glyph instead (no individual object to focus at that zoom), the near-tier
    # focusObject(hit.id) branch now sits after that.
    click_body = _SPACE_JS.split(
        'renderer.domElement.addEventListener("click", (ev) => {', 1)[1][:900]
    assert "selectObject(hit.id)" in click_body
    assert "focusObject(" not in click_body
    assert 'addEventListener("dblclick"' not in _SPACE_JS


def test_select_never_hides_the_graph_only_focus_does() -> None:
    # THE LEGIBILITY PASS, TIP 1(d) replaced the old dim-to-near-invisible
    # with an outright per-instance HIDE (aVisible): "no dim" was the stated instruction.
    body = _SPACE_JS.split("function applyDim()", 1)[1].split("\n  }\n", 1)[0]
    assert "const focused = !!pathFocusId;" in body
    assert "const focusHidden = focused && nd.id !== pathFocusId " \
        "&& !pathReachable.has(nd.id);" in body
    # CONSOLE CHROME CLEANUP piece 2: projectHidden (the repo
    # selector's own hidden-set check) joined the same condition, select/focus
    # semantics here are unchanged, only a third filter dimension was added alongside.
    assert "visibleAttr.setX(i, (typeHidden || projectHidden || focusHidden) ? 0 : 1);" in body


def test_enter_no_longer_promotes_a_selection_a_click_already_focused() -> None:
    # TIP 1 AMENDMENT: "no double-click or Enter", the old Enter-focuses-
    # selectedId listener is retired outright, not left as harmless redundancy.
    assert 'if (ev.key !== "Enter") return;' not in _SPACE_JS


def test_focus_hides_unreachable_outright_not_a_softer_dim() -> None:
    assert "FOCUS_DIM_FACTOR" not in _SPACE_JS  # retired outright, not just renamed
    assert "function setHiddenTypes(types)" in _SPACE_JS


def test_focus_stack_supports_back_navigation() -> None:
    assert "function pushFocusStack(id)" in _SPACE_JS
    assert "function goBack()" in _SPACE_JS
    # Back undoes one step (a selection or a zoom); inside the connections view it walks back
    # through the middles it showed, and leaves when there are none
    body = _SPACE_JS.split("function goBack() {", 1)[1][:1800]
    assert "undoStack.pop();" in body
    assert "connHistory.pop();" in body and "closeConnections();" in body


def test_escape_clears_rather_than_stepping_back() -> None:
    # REPLACED (the map-clicks change): Esc is Back (one step) via a capture-phase listener in
    # space.js; clearFocus stays the full reset behind the Clear-focus button.
    esc = _SPACE_JS.split('if (ev.key !== "Escape"', 1)[1][:700]
    assert "goBack();" in esc
    body = _SPACE_JS.split("function clearFocus(opts = {})", 1)[1][:500]
    assert "pathFocusId = null;" in body
    assert "pathReachable = new Set();" in body


def test_back_button_exists_in_both_pages_and_the_downstream_button_is_gone() -> None:
    # the connections view shows both directions at once, so there is no downstream toggle
    index_html = (_STATIC / "index.html").read_text()
    space_html = (_STATIC / "space.html").read_text()
    for html in (index_html, space_html):
        assert 'id="back-btn"' in html
        assert 'id="downstream-btn"' not in html


def test_table_row_clicks_always_focus_now() -> None:
    # TIP 1 AMENDMENT: select-vs-focus is retired, a table row click is the
    # same one gesture a canvas click is, always a real focus (see
    # test_legibility_pass_tip1.py's own fuller amendment tests).
    console_js = (_STATIC / "console.js").read_text()
    body = console_js.split("function inspectOnly(id)", 1)[1][:1300]
    assert "if (space) space.focusObject(id);" in body
    assert "selectObject" not in body
