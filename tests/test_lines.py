# ruff: noqa: E501
"""The shared pieces of the lists (lines.css): a line that opens, a small word, a plain row.

They are the one way a list is drawn. What they promise is held here: the stylesheet is
linked, names no colour outside the tokens, uses only the sizes 12, 13 and 14, draws no
stripe at the left of anything, and every press target is at least 32 px.
"""
from __future__ import annotations

import re
from pathlib import Path

_STATIC = Path(__file__).resolve().parent.parent / "src" / "ui" / "static"
_ROOMS = (_STATIC / "lines.css").read_text()
_BODY = re.sub(r"/\*.*?\*/", "", _ROOMS, flags=re.S)


def test_the_page_links_the_rooms_stylesheet_after_the_main_one() -> None:
    page = (_STATIC / "index.html").read_text()
    assert page.index("/ui/osiris.css") < page.index("/ui/lines.css")


def test_lines_names_no_literal_colour() -> None:
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", _BODY)


def test_lines_uses_only_the_four_text_sizes() -> None:
    sizes = set(re.findall(r"font-size:\s*([0-9.]+)px", _BODY))
    assert sizes <= {"12", "13", "14", "16"}, sizes
    # 16 only for a writing field on a phone (a smaller one makes the phone zoom in)
    assert _BODY.count("font-size: 16px") == 1 and ".tb-find input { min-height: 40px; font-size: 16px; }" in _BODY, sizes


def test_lines_draws_no_stripe_at_the_left() -> None:
    assert "border-left" not in _BODY.replace("border-left-color", "")


def test_every_press_target_is_at_least_32_px() -> None:
    heights = [int(h) for h in re.findall(r"min-height:\s*(\d+)px", _BODY)]
    assert heights and min(heights) >= 32


def test_a_cut_list_is_read_in_by_itself_when_its_end_comes_into_view() -> None:
    import shutil
    import subprocess

    import pytest

    if shutil.which("node") is None:
        pytest.skip("node not available")
    js = (_STATIC / "lines.js").read_text()
    src = js + """
      const seen = []; let cb;
      global.IntersectionObserver = class {
        constructor(f) { cb = f; } observe(e) { seen.push(e); } unobserve() {} disconnect() {}
      };
      global.MutationObserver = class { observe() {} };
      global.requestAnimationFrame = f => 0;
      const root = { querySelectorAll: () => [pressed] };
      let clicks = 0; const pressed = { disabled: false, isConnected: true, click() { clicks++; } };
      global.document = { body: {}, querySelectorAll: () => [pressed] };
      linesStart(); linesScan(); linesScan();
      cb([{ target: pressed, isIntersecting: false }]); const before = clicks;
      cb([{ target: pressed, isIntersecting: true }]);
      console.log(JSON.stringify({ watched: seen.length, before, after: clicks }));
    """
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30, check=True).stdout
    assert '"watched":1' in out and '"before":0' in out and '"after":1' in out, out


def test_no_coloured_bar_stands_at_the_left_of_anything() -> None:
    css = re.sub(r"/\*.*?\*/", "", "".join(f.read_text() for f in sorted(_STATIC.glob("*.css"))), flags=re.S)
    bars = re.findall(r"[^{}]*\{[^{}]*(?:border-left:\s*[2-9]px[^;}]*|box-shadow:\s*inset\s+[1-9]px\s+0\s+0[^;}]*)", css)
    assert not bars, bars
    for name in ("conversation.js", "steps.js", "crew.js", "osiris.js", "suggestions.js", "side.js", "convos.js"):
        assert not re.search(r"border-left:\s*[2-9]px", (_STATIC / name).read_text()), name


def test_the_map_says_it_is_reading_while_a_chosen_kind_loads_and_not_zero_listed() -> None:
    js = (_STATIC / "console.js").read_text()
    body = js.split("async function refetchFilteredObjectSet()", 1)[1].split("\n}\n", 1)[0]
    assert "OBJECTS_REFETCHING = true" in body and "finally { OBJECTS_REFETCHING = false; }" in body
    assert js.count("OBJECTS_REFETCHING ?") == 4      # the total, the ALL pill, the table's own count and its empty line, and a project change reads the same way
    assert "syncSpaceProjectFilter();\n  refetchFilteredObjectSet();" in js      # choosing a project says it is reading too


def test_no_text_in_the_stylesheets_is_smaller_than_11_px_and_the_files_tree_shares_the_left_edge() -> None:
    for sheet in sorted(_STATIC.glob("*.css")):
        css = re.sub(r"/\*.*?\*/", "", sheet.read_text(), flags=re.S)
        small = [s for s in re.findall(r"font(?:-size)?:\s*(?:[a-z-]+\s+)*([0-9.]+)px", css) if float(s) < 11]
        assert not small, (sheet.name, small)
    rooms = (_STATIC / "lines.css").read_text()
    assert ".sd-files .fx-caret { width: 12px; }" in rooms      # 8 px of the row and 12 of the arrow: the words stand 20 px in, as in the other tabs


def test_the_empty_messages_tab_says_messages_not_letters() -> None:
    side = (_STATIC / "side.js").read_text()
    assert "No messages here." in side and "No letters here" not in side


def test_on_a_phone_the_for_you_part_is_its_head_and_six_whole_lines() -> None:
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "src" / "ui" / "static" / "lines.css").read_text()
    assert "#ov-flow { max-height: calc(38px + 6 * 40px);" in css      # the head is 38 px, a line 40: no seventh line peeks out
