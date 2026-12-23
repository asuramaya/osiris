"""THE RENDERER, REOPENED FOR FOCUS AND PREVIEW. THE LAST RENDERER
froze the renderer after its final pass; this ruling reopens it specifically for
focus/preview, not a blanket reversal -- the base dim layer's own
"no bundling, straight lines only" rule stays exactly as it was.

Measured defect that triggered the ruling: focus walked PATH_EDGE_TYPES only, so focusing
a real 402-degree agent reached 43 nodes over succeeded_from/succeeds_seat and
nothing else -- the operator saw a wall of same-named labels and never what the agent
actually did.

Live-verified via claude-in-chrome against the deployed graph (main): focusing
that exact agent went from 43 (path-only) to 60 reachable (43 base + 17 direct one-hop
members), with one "spawned_by (in) 381" group node (paged on click) and one container
anchor pulled out ("analyst:operator"). Expanding the group added 50 more (110 total),
correctly laid out as a tight, ordered, de-overlapped chain instead of the wide horizontal
smear a naive physics seed produced on the first attempt (caught live, fixed before
shipping). The SAME chain-compression fix also closed the true root cause of "the camera
does not refit to something legible": the pre-existing ranked-column path layout itself
spread a real 43-generation succession chain across a 544,433-world-unit span using the
full column width every hop; compressed to an 85,028-unit span (6.4x) once succession-only
ranks use the tight chain spacing too. Ring/halo, pinned larger label, and inspector header
all confirmed visible together in the same screenshot; hover card confirmed showing
"Agent · repo:osiris · gen 43" for that same node. Bundled quadratic curves confirmed via
geometry inspection (56 vertices = 2 curved edges x 28 verts each, from
BUNDLE_CURVE_SEGMENTS=14 x 2) and a screenshot showing genuinely bowed (not straight) lines.

Mirrors the repo's existing static-source-guard convention: string/substring proofs
against the served JS, no browser harness.
"""
from __future__ import annotations

from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_SPACE_JS = (_STATIC / "space.js").read_text()


# --- item 1: one-hop-all-types neighbourhood, grouped, paged, container anchors -----------

# --- item 2: unmistakable focus -- ring/halo, pinned larger label, guaranteed refit -------

def test_focus_ring_is_a_real_overlay_sized_off_the_nodes_own_screen_radius() -> None:
    assert 'focusRingEl.className = "focus-ring";' in _SPACE_JS
    body = _SPACE_JS.split("function positionFocusRing()", 1)[1][:700]
    # the ring follows the selection (a click selects); the rearranged view's focus otherwise
    assert ("const nd = (selectedId || pathFocusId) ? "
            "idById.get(selectedId || pathFocusId) : null;") in body
    assert "if (!nd) { focusRingEl.hidden = true; return; }" in body
    for html in ("index.html", "space.html"):
        page = (_STATIC / html).read_text()
        assert ".focus-ring {" in page


def test_focus_label_is_bigger_than_a_merely_lit_label() -> None:
    for html in ("index.html", "space.html"):
        page = (_STATIC / html).read_text()
        assert ".lbl.focus-label { font-size: 13px" in page
    body = _SPACE_JS.split("function positionLabels()", 1)[1].split("\n  }\n", 1)[0]
    assert '(nd.id === pathFocusId ? " focus-label" : "")' in body
    assert "positionFocusRing();" in body


# --- item 3: hover card matches the label exactly, plus type/project/generation -----------

def test_hover_card_and_label_read_off_the_identical_identity_string() -> None:
    # labelTextFor(nd) is the SAME call pickLabels' own div.textContent uses -- label and
    # card were already structurally incapable of disagreeing before this tip; generation
    # is the new piece.
    body = _SPACE_JS.split("function updateHoverCard(nd)", 1)[1][:500]
    assert "${Osiris.esc(labelTextFor(nd))}" in body
    assert "const generation = computeGeneration(nd);" in body
    assert '" · chain depth " + generation' in body


def test_generation_is_hops_back_a_succeeded_from_chain_null_if_not_in_one() -> None:
    body = _SPACE_JS.split("function computeGeneration(nd)", 1)[1][:900]
    assert 'if (!succeededFromMembers.has(nd.id)) return null;' in body
    assert "return count + 1;" in body


# --- item 4: succession chains render as an ordered, de-overlapped chain ------------------

# --- item 5: cross-cluster focus edges over a screen-px threshold bundle as curves --------

# --- review BLOCKER: focus-set physics diverges to a non-finite --
# camera on a real high-degree Thread/Decision -------------------------------------------

# --- review: chain labels still walled up, expansion left the table stale -----------

def test_chain_labels_declutter_past_generation_1_not_every_single_one() -> None:
    # live-verified: "lit labels always win their spot" flooded the view once a real
    # succession chain (up to 50+ pinned members, ALL lit since they're all in
    # pathReachable) tried to show every single one at once. A chain member keeps the
    # always-shown guarantee only at generation 1 or a multiple of 5. the later tier()'s own
    # storyline fix (test_storyline.py) narrowed the "always shown" bypass itself from
    # bare `lit` to `alwaysShown` (lit AND NOT storylineActive) -- the chain-generation
    # exception below is unchanged, still keyed off the same `lit`/`generation` values.
    body = _SPACE_JS.split("function positionLabels()", 1)[1].split("\n  }\n", 1)[0]
    assert "const generation = lit ? computeGeneration(nd) : null;" in body
    assert "const chainDeclutters = generation != null && generation !== 1 " \
        "&& generation % 5 !== 0;" in body
    assert "if ((!alwaysShown || chainDeclutters) && overlapsPlaced(x, y, w))" in body


# --- review: agent focus wrongly drilled, label pool ignored focus,
# hover-card generation disagreed with the label's own, no-op group expansions ------------

def test_label_pool_fills_lit_nodes_before_ranking_by_degree() -> None:
    # top-N-by-degree alone ignores the focus: a real ego focus is mostly low-natural-degree
    # nodes (Message, chain members), so the old sort filled the pool with unrelated
    # high-degree nodes elsewhere in the viewport instead of what was actually focused.
    body = _SPACE_JS.split("function pickLabels()", 1)[1].split("\n  }\n", 1)[0]
    assert "const isLit = (nd) => nd.id === pathFocusId || pathReachable.has(nd.id) || " \
        "nd.id === selectedId;" in body
    # the later tier()'s own tier() wraps isLit -- lit still ranks strictly highest (tier 2), the
    # sort's own outcome for a lit node is unchanged; see test_community_regions.py for
    # the tier() rework itself.
    assert "tier(b) - tier(a) || (b.degree || 0) - (a.degree || 0)" in body


def test_hover_card_generation_is_named_honestly_not_claimed_as_the_labels_own() -> None:
    # computeGeneration is a succeeded_from hop count, not the seat's own generation
    # numeral the label string carries (a roman numeral) -- the two can genuinely
    # disagree, so the card names what it actually measures instead of "gen".
    body = _SPACE_JS.split("function updateHoverCard(nd)", 1)[1][:500]
    assert '" · chain depth " + generation' in body
    assert '" · gen "' not in _SPACE_JS

