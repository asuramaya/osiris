# ruff: noqa: E501
"""The operator is told about the login and the version of the program: a line only when
something needs doing, with what to type, and nothing is renewed, updated or restarted for them."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import harness_process as hp
from src.orchestrator import program_notes as pn

from tests.node_page import NODE, js

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _forget() -> None:
    pn._kept.clear()


def _login(logged_in: bool = True, ends: datetime | None = None, known: bool = True) -> dict[str, Any]:
    return {"known": known, "logged_in": logged_in,
            "expires": ends.isoformat() if ends else None, "why": ""}


def test_no_line_while_the_login_is_in_force_for_more_than_three_days() -> None:
    assert pn.login_line(_login(ends=NOW + timedelta(days=4)), NOW) is None
    assert pn.login_line(_login(ends=None), NOW) is None
    assert pn.login_line(_login(known=False), NOW) is None      # nothing known, nothing said


def test_a_login_that_ends_within_three_days_is_said_with_what_to_type() -> None:
    got = pn.login_line(_login(ends=NOW + timedelta(days=2, hours=3)), NOW)
    assert got is not None and got["do"] == "claude auth login"
    assert "ends on 31 December 2026, in 2 days" in got["line"]
    one = pn.login_line(_login(ends=NOW + timedelta(hours=5)), NOW)
    assert one is not None and "in 1 day." in one["line"]


def test_a_login_that_ran_out_or_is_not_there_is_said_plainly() -> None:
    ran = pn.login_line(_login(ends=NOW - timedelta(days=1)), NOW)
    assert ran is not None and ran["line"] == "The login of Claude Code ran out on 28 December 2026."
    out = pn.login_line(_login(logged_in=False), NOW)
    assert out is not None and "not logged in" in out["line"] and out["do"] == "claude auth login"


def test_a_version_line_only_when_an_agent_runs_an_older_one_or_the_update_failed() -> None:
    quiet = {"known": True, "current": "2.1.358", "newest": "2.1.358", "older": []}
    assert pn.version_lines(quiet, None) == []
    assert pn.version_lines(quiet, {"result": "succeeded", "on": "2026-12-29"}) == []
    older = {"known": True, "newest": "2.1.358",
             "older": [{"id": "a1", "name": "[x] Ada", "version": "2.1.357"},
                       {"id": "b2", "name": "Bo", "version": "2.1.357"}]}
    (line,) = pn.version_lines(older, None)
    assert line["line"].startswith("Ada and Bo run an older Claude Code (2.1.357) than the one installed (2.1.358)")
    assert "nothing is restarted by itself" in line["line"] and line["do"] == ""
    failed = pn.version_lines(quiet, {"result": "failed (install_failed)", "on": "2026-12-29"})
    assert [(x["line"], x["do"]) for x in failed] == [
        ("The last attempt to update Claude Code failed, on 29 December 2026.", "claude update")]


def test_the_last_try_to_update_is_read_from_what_doctor_prints() -> None:
    text = ("Auto-updates: enabled\r\n\x1b[1mLast update attempt: failed (install_failed) "
            "\u2014 2026-12-29\x1b[0m\r\nManaged settings")
    assert hp.last_update_attempt(text) == {"result": "failed (install_failed)", "on": "2026-12-29"}
    assert hp.last_update_attempt("nothing about it") is None


def test_the_version_of_a_running_process_is_told_from_its_executable() -> None:
    import os

    assert hp.version_of_process(os.getpid()) is None        # not the program: no version
    assert hp.version_of_process(2 ** 22 + 12345) is None    # no such process
    assert hp._version_key("2.1.358") > hp._version_key("2.1.99")   # numbers, not text


class _Fake:
    """A made-up second program that answers the two questions."""

    name = "pocket"

    def __init__(self, login: dict[str, Any], version: dict[str, Any],
                 attempt: dict[str, str] | None = None) -> None:
        self._l, self._v, self._a, self.asked = login, version, attempt, 0

    async def login(self) -> dict[str, Any]:
        self.asked += 1
        return self._l

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return self._v

    async def update_attempt(self) -> dict[str, str] | None:
        return self._a


def test_the_worker_keeps_the_lines_and_the_page_only_reads_them(tmp_path: Path) -> None:
    fake = _Fake(_login(ends=NOW + timedelta(days=1)), {"known": True, "newest": "1.2", "older": []},
                 {"result": "failed", "on": "2026-12-28"})
    kept = tmp_path / "notes.json"
    got = asyncio.run(pn.refresh([], NOW, adapter=fake, path=kept))
    assert [g["kind"] for g in got] == ["login", "version"]
    assert asyncio.run(pn.read(NOW + timedelta(minutes=30), kept)) == got
    asyncio.run(pn.refresh([], NOW, adapter=fake, path=kept))
    assert fake.asked == 1                    # the login was asked once, then kept
    assert asyncio.run(pn.read(NOW + timedelta(hours=2), kept)) == []   # nothing kept lately: nothing said
    assert asyncio.run(pn.read(NOW, tmp_path / "none.json")) == []
    (tmp_path / "bad.json").write_text("{not json")
    assert asyncio.run(pn.read(NOW, tmp_path / "bad.json")) == []


def test_the_page_starts_no_program_to_find_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import programs

    def boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("a page must not start a program")

    monkeypatch.setattr(programs, "start", boom)
    monkeypatch.setattr(pn, "_path", lambda: tmp_path / "nothing.json")
    assert asyncio.run(pn.read(NOW)) == []


def test_the_worker_asks_once_in_a_while(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    async def asked(*a: Any, **k: Any) -> list[dict[str, str]]:
        calls.append(1)
        return []

    monkeypatch.setattr(pn, "refresh", asked)
    pn._last_asked[0] = 0.0
    assert asyncio.run(pn.refresh_when_due()) is True
    assert asyncio.run(pn.refresh_when_due()) is False
    assert len(calls) == 1


def test_trouble_in_asking_is_a_missing_line_not_a_failed_worker(tmp_path: Path) -> None:
    class Broken(_Fake):
        async def login(self) -> dict[str, Any]:
            raise RuntimeError("no program")

    assert asyncio.run(pn.refresh([], NOW, adapter=Broken({}, {}), path=tmp_path / "n.json")) == []


def test_claude_says_what_its_own_status_says(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import programs

    async def said(*argv: str, limit: float) -> bytes:
        assert list(argv) == ["claude", "auth", "status", "--json"]
        return b'{"loggedIn": true, "loginExpiresAt": "2027-01-15T21:05:25.762Z"}'

    monkeypatch.setattr(programs, "printed", said)
    got = asyncio.run(hp.ClaudeAdapter().login())
    assert got == {"known": True, "logged_in": True, "expires": "2027-01-15T21:05:25.762Z", "why": ""}

    async def out(*argv: str, limit: float) -> bytes:
        return b'{"loggedIn": false, "authMethod": "none"}'

    monkeypatch.setattr(programs, "printed", out)
    assert asyncio.run(hp.ClaudeAdapter().login())["logged_in"] is False

    async def missing(*argv: str, limit: float) -> bytes:
        raise OSError("no such program")

    monkeypatch.setattr(programs, "printed", missing)
    lost = asyncio.run(hp.ClaudeAdapter().login())
    assert lost["known"] is False and "no such program" in lost["why"]


def test_the_versions_on_the_computer_are_listed_by_number(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".local" / "share" / "claude" / "versions"
    folder.mkdir(parents=True)
    for name in ("2.1.99", "2.1.358", "2.1.357"):
        (folder / name).write_text("")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert hp.installed_versions() == ["2.1.99", "2.1.357", "2.1.358"]
    got = asyncio.run(hp.ClaudeAdapter().version([]))
    assert got["newest"] == "2.1.358" and got["older"] == []


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_page_shows_a_line_per_note_and_nothing_when_all_is_well() -> None:
    def run(expression: str) -> Any:
        return js("homeitems.js", expression)

    assert run("h.homeitemsProgramHtml({program:[]})") == ""
    assert run("h.homeitemsProgramHtml(null)") == ""
    html = run("h.homeitemsProgramHtml({program:[{kind:'login',line:'The login of Claude Code ran out on 28 December 2026.',do:'claude auth login'},"
               "{kind:'version',line:'Ada runs an older one.',do:''}, {kind:'x',line:'<b>x</b>',do:''}]})")
    assert html.count("<p ") == 3 and "<code>claude auth login</code>" in html
    assert "To put it right" in html.split("</p>")[0] and "To put it right" not in html.split("</p>")[1]
    assert "<b>" not in html                  # words are escaped
