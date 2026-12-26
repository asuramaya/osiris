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
    assert sizes <= {"12", "13", "14"}, sizes


def test_lines_draws_no_stripe_at_the_left() -> None:
    assert "border-left" not in _BODY.replace("border-left-color", "")


def test_every_press_target_is_at_least_32_px() -> None:
    heights = [int(h) for h in re.findall(r"min-height:\s*(\d+)px", _BODY)]
    assert heights and min(heights) >= 32
