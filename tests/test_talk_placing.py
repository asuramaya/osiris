"""A conversation that is opened where its reader left it must not show its end first.

The browser run that proved it (the longest real conversations, the place four pages back):
the right place was seen after 0.5 to 0.8 s instead of 3.5 s, and held. These checks keep the
three things that make it so: the page is kept out of sight from the start, it is shown again on
every way out, and the way back is read in the largest pages."""
from __future__ import annotations

import re
from pathlib import Path

_STATIC = Path(__file__).resolve().parent.parent / "src" / "ui" / "static"
_JS = (_STATIC / "conversation.js").read_text()
_CSS = (_STATIC / "osiris.css").read_text()


def _body_of(name: str) -> str:
    start = _JS.index(f"async function {name}(")
    return _JS[start:_JS.index("\n}\n", start)]


def test_the_page_is_kept_out_of_sight_before_the_first_words_are_drawn() -> None:
    opened = _body_of("talkOpen")
    assert opened.index("classList.toggle('placing'") < opened.index("var got = await reading")


def test_every_way_out_of_the_open_shows_the_page_again() -> None:
    opened = _body_of("talkOpen")
    assert opened.count("classList.remove('placing')") >= 2 
    assert "classList.remove('placing')" in _body_of("talkBackTo")


def test_the_way_back_is_read_in_large_pages_and_the_css_hides_only_while_placing() -> None:
    assert "talkRead(TALK.job, TALK.older, 200)" in _body_of("talkBackTo")
    assert re.search(r"\.talk-body\.placing > \* \{ visibility: hidden; \}", _CSS)
