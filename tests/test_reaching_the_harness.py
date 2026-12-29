"""After a restart of the computer the console could not find `claude`: it wrote to nobody, started
nobody, said nothing in its log, and the page blamed a window that was not there."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest
from src.orchestrator import home

from tests.test_conversation_page import _js

_UNITS = Path(__file__).parent.parent / "deploy" / "user"


def test_every_standing_service_names_the_folder_the_harness_is_in() -> None:
    """A service that starts with the computer has no login shell's PATH."""
    units = sorted(_UNITS.glob("*.service"))
    assert {"osiris-console.service", "osiris-pulse.service"} <= {u.name for u in units}
    for unit in units:
        paths = [line for line in unit.read_text().splitlines()
                 if line.startswith("Environment=PATH=")]
        assert paths and "%h/.local/bin" in paths[-1], unit.name


def test_a_list_that_cannot_be_read_is_written_down_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(home, "_said_unreadable", [])
    with caplog.at_level(logging.ERROR):
        for _ in range(3):
            home._say_unreadable("claude did not run")
    assert [r.message for r in caplog.records if "claude did not run" in r.message] == [
        "Claude Code's list of sessions cannot be read, so the console can write to nobody and "
        "start nobody: claude did not run"]


def test_the_page_says_that_the_harness_is_out_of_reach_not_that_a_window_is_open() -> None:
    assert "cannot reach the agents" in str(_js("t.talkReadOnly({unsure:true})"))
    for home_data in ("{unsure:false}", "null"):
        assert "terminal window of its own" in str(_js(f"t.talkReadOnly({home_data})"))


def test_the_place_of_the_box_says_only_the_reason_when_nothing_can_be_written() -> None:
    html = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:[]},{drafts:{}})"))
    assert html.startswith('<p class="home-quiet">') and "undefined" not in html
    said = str(_js("t.talkBoxHtml({id:'a',name:'Ada',can:[]},"
                   "{drafts:{},said:{ok:false,detail:'It did not start.',again:true}})"))
    assert said.index("It did not start.") < said.index("so it can only be read here")
    assert "data-talk-again" in said and "undefined" not in said
