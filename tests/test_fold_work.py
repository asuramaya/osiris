# ruff: noqa: E501
"""A project is drawn by the details view; the duplicates it lists can be cut to the project."""
from __future__ import annotations

from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_TALK = (_STATIC / "conversation.js").read_text()
_CREW = (_STATIC / "crew.js").read_text()
_APP = (Path(__file__).parent.parent / "src" / "api" / "app.py").read_text()


def test_a_project_or_every_project_is_drawn_by_its_own_page_and_the_details_view_not_by_the_chat() -> None:
    paint = _TALK.split("function talkPaint(older) {", 1)[1][:1200]
    # a project (or every project) has a page of its own in the middle (overview.js) and the details view
    # (details.js, whose Work filter is the same list) beside it; the chat no longer draws the Work page's list
    assert "if (TALK.project) { if (!CREW.who && typeof overviewPaint === 'function') overviewPaint(); talkLatestShow(); return; }" in paint
    assert "detScope(name === '*' ? 'global' : who ? 'agent' : 'project'" in _TALK
    assert 'data-crew="project" data-id="*"' in _CREW and "<span>Global</span>" in _CREW


def test_the_duplicates_route_can_be_cut_to_a_project() -> None:
    route = _APP.split('@app.get("/merge-candidates")', 1)[1][:1500]
    assert "project: str | None = None" in route and "projects_of" in route
