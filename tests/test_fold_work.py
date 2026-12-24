"""A project's work inside Conversations is the Work list itself, drawn in the page."""
from __future__ import annotations

from pathlib import Path

_STATIC = Path(__file__).parent.parent / "src" / "ui" / "static"
_WORK = (_STATIC / "work.js").read_text()
_TALK = (_STATIC / "conversation.js").read_text()
_CREW = (_STATIC / "crew.js").read_text()
_APP = (Path(__file__).parent.parent / "src" / "api" / "app.py").read_text()


def test_the_work_list_can_be_drawn_inside_conversations_for_one_project_or_all() -> None:
    assert "async function workEmbed(host, project) {" in _WORK
    assert "function workShowing() {" in _WORK and "WORK.host = null;" in _WORK
    assert "WORK.project = project === '*' ? '' : project;" in _WORK
    paint = _TALK.split("function talkPaint(keepFromBottom) {", 1)[1][:900]
    # replaced: a project (or every project) is drawn by the details view (details.js),
    # whose Work filter is the same list; the chat no longer draws the Work page's list
    assert "if (TALK.project) { talkEl('talk-latest').hidden = true; return; }" in paint
    assert "detScope(name === '*' ? 'global' : who ? 'agent' : 'project'" in _TALK
    assert 'data-crew="project" data-id="*"' in _CREW and "Needs you, every project" in _CREW


def test_inside_conversations_there_is_no_second_title_filter_note_or_detail_panel() -> None:
    html = _WORK.split("function workHtml(st, now) {", 1)[1][:900]
    assert "here ? '' : '<h2>Work</h2>'" in html and "st.project && !here" in html
    assert "no detail panel" in _WORK.split("function workOpen(id) {", 1)[1][:200]


def test_filing_suggestions_and_duplicates_are_cut_to_the_project() -> None:
    assert "'/merge-candidates' + only" in _WORK and "WORK.project.toLowerCase()" in _WORK
    route = _APP.split('@app.get("/merge-candidates")', 1)[1][:1500]
    assert "project: str | None = None" in route and "projects_of" in route
