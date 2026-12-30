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
from tests.test_navigation_ui import chromium_available  # noqa: F401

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


def test_a_version_line_only_when_an_agent_runs_an_older_one_or_a_newer_one_is_published() -> None:
    quiet = {"known": True, "current": "2.1.358", "newest": "2.1.358", "older": []}
    assert pn.version_lines(quiet, None) == []
    assert pn.version_lines(quiet, {"version": "2.1.358", "channel": "latest"}) == []      # the newest is installed
    assert pn.version_lines(quiet, {"version": "2.1.352", "channel": "stable"}) == []      # an older channel says nothing
    older = {"known": True, "newest": "2.1.358",
             "older": [{"id": "a1", "name": "[x] Ada", "version": "2.1.357"},
                       {"id": "b2", "name": "Bo", "version": "2.1.357"}]}
    (line,) = pn.version_lines(older, None)
    assert line["line"].startswith("Ada and Bo run an older Claude Code (2.1.357) than the one installed (2.1.358)")
    assert "nothing is restarted by itself" in line["line"] and line["do"] == ""
    (news,) = pn.version_lines(quiet, {"version": "2.1.360", "channel": "latest"})
    assert news == {"kind": "update", "line": "Claude Code 2.1.358 is installed; 2.1.360 is the newest.", "do": "claude update"}
    assert pn.version_lines({"known": True, "current": "2.1.99", "newest": "2.1.99", "older": []},
                            {"version": "2.1.358", "channel": "latest"})[0]["line"].endswith("2.1.358 is the newest.")   # numbers, not text


def test_a_failed_try_to_update_is_not_a_warning_when_the_newest_is_installed() -> None:
    class Failed(_Fake):
        async def update_attempt(self) -> dict[str, str] | None:
            return {"result": "failed (install_failed)", "on": "2026-12-30"}

    fake = Failed(_login(ends=NOW + timedelta(days=40)), {"known": True, "current": "2.1.358", "newest": "2.1.358", "older": []},
                  release={"version": "2.1.358", "channel": "latest"})
    assert asyncio.run(pn.refresh([], NOW, adapter=fake, path=Path("/nonexistent/x.json"))) == []


def test_the_newest_version_is_read_by_a_plain_get_once_a_day_and_again_on_look_again(tmp_path: Path) -> None:
    fake = _Fake(_login(ends=NOW + timedelta(days=40)), {"known": True, "current": "2.1.358", "newest": "2.1.358", "older": []},
                 release={"version": "2.1.360", "channel": "latest"})
    kept = tmp_path / "n.json"
    got = asyncio.run(pn.refresh([], NOW, adapter=fake, path=kept))
    assert [g["kind"] for g in got] == ["update"] and fake.released == 1
    asyncio.run(pn.refresh([], NOW + timedelta(hours=3), adapter=fake, path=kept))
    assert fake.released == 1                                   # kept for a day
    asyncio.run(pn.refresh([], NOW, adapter=fake, path=kept, again=True))
    assert fake.released == 2 and fake.asked == 2               # look again: nothing kept is believed


def test_the_release_is_one_get_of_a_public_address_that_carries_nothing_about_this_computer() -> None:
    seen: list[Any] = []

    class Got:
        def __init__(self, text: bytes) -> None:
            self.text = text

        def __enter__(self) -> Got:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

        def read(self, n: int) -> bytes:
            return self.text[:n]

    def opener(request: Any, timeout: float) -> Got:
        seen.append((request.full_url, dict(request.header_items()), request.get_method(), timeout))
        return Got(b"2.1.360\n")

    assert hp.read_newest_release("latest", opener=opener) == "2.1.360"
    (url, headers, method, timeout) = seen[0]
    assert url == "https://downloads.claude.ai/claude-code-releases/latest" and method == "GET" and timeout <= 10
    assert headers == {"User-agent": "version-check"}                  # a generic name, nothing else
    assert hp.read_newest_release("stable", opener=lambda r, timeout: Got(b"<html>no</html>")) is None
    def down(request: Any, timeout: float) -> Any:
        raise OSError("no answer")
    assert hp.read_newest_release("latest", opener=down) is None


def test_the_channel_is_the_one_the_programs_own_settings_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "settings.json").write_text('{"autoUpdatesChannel": "stable"}')
    monkeypatch.setattr(hp, "settings_file", lambda: tmp_path / "settings.json")
    assert hp.update_channel() == "stable"
    (tmp_path / "settings.json").write_text('{"autoUpdatesChannel": "odd"}')
    assert hp.update_channel() == "latest"
    (tmp_path / "settings.json").write_text("{}")
    assert hp.update_channel() == "latest"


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
                 attempt: dict[str, str] | None = None, release: dict[str, str] | None = None) -> None:
        self._l, self._v, self._a, self._r, self.asked, self.released = login, version, attempt, release, 0, 0

    async def newest_release(self) -> dict[str, str] | None:
        self.released += 1
        return self._r

    async def login(self) -> dict[str, Any]:
        self.asked += 1
        return self._l

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return self._v

    async def update_attempt(self) -> dict[str, str] | None:
        return self._a


def test_the_worker_keeps_the_lines_and_the_page_only_reads_them(tmp_path: Path) -> None:
    fake = _Fake(_login(ends=NOW + timedelta(days=1)), {"known": True, "current": "1.2", "newest": "1.2", "older": []},
                 release={"version": "1.3", "channel": "latest"})
    kept = tmp_path / "notes.json"
    got = asyncio.run(pn.refresh([], NOW, adapter=fake, path=kept))
    assert [g["kind"] for g in got] == ["login", "update"]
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
    assert html.count("class=\"home-quiet") == 4 and "<code>claude auth login</code>" in html   # three lines and the one place to look again
    assert "To put it right" in html.split("</p>")[0] and "To put it right" not in html.split("</p>")[1]
    assert "<b>" not in html                  # words are escaped
    assert html.count('data-hi="look-again"') == 1          # one place to look again for all of them


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_a_note_with_a_command_has_a_copy_button_and_the_newer_version_is_not_in_orange() -> None:
    html = js("homeitems.js", "h.homeitemsProgramHtml({program:[{kind:'update',line:'Claude Code 2.1.358 is installed; 2.1.360 is the newest.',do:'claude update'},"
                              "{kind:'login',line:'The login ends soon.',do:'claude auth login'}]})")
    first, second = html.split("</p>")[:2]
    assert 'data-copy="claude update"' in first and "Copy</button>" in first and "Look again</button>" in html
    assert " warn " not in first and " warn " in second         # news of a version is no problem; a login is
    assert 'data-copy="claude auth login"' in second


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_looking_again_shows_that_it_is_working_and_what_it_found() -> None:
    html = js("homeitems.js", "(h.HI.busy.look=true, h.homeitemsProgramHtml({program:[{kind:'update',line:'x',do:'claude update'}]}))")
    assert "Looking\u2026" in html and 'aria-busy="true"' in html
    said = js("homeitems.js", "(h.HI.said.look={ok:true,lines:['Looked again: what it says is above.']}, h.homeitemsProgramHtml({program:[{kind:'update',line:'x',do:''}]}))")
    assert "Looked again: what it says is above." in said


def test_the_adapter_answers_with_the_channel_it_read_or_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hp, "update_channel", lambda: "stable")
    monkeypatch.setattr(hp, "read_newest_release", lambda channel: "2.1.352" if channel == "stable" else None)
    assert asyncio.run(hp.ClaudeAdapter().newest_release()) == {"version": "2.1.352", "channel": "stable"}
    monkeypatch.setattr(hp, "read_newest_release", lambda channel: None)
    assert asyncio.run(hp.ClaudeAdapter().newest_release()) is None
    assert asyncio.run(hp._Questions().newest_release()) is None       # a program that says nothing about it


async def test_only_this_console_can_ask_again_and_it_only_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from src.api.app import create_app

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    asked: list[bool] = []
    lines: list[list[dict[str, str]]] = [[], [{"kind": "update", "line": "x", "do": "claude update"}]]

    async def refresh(*a: Any, again: bool = False, **k: Any) -> list[dict[str, str]]:
        asked.append(again)
        return lines[len(asked) - 1]

    monkeypatch.setattr(pn, "refresh", refresh)
    app = create_app()

    async def call(host: str, **h: str) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.post("/program/look-again", json={}, headers=h)

    assert (await call("10.0.0.9")).status_code == 403
    assert (await call("127.0.0.1", origin="https://evil.example")).status_code == 403
    assert asked == []
    assert (await call("127.0.0.1")).json() == {"ok": True, "detail": "Looked again: nothing needs doing."}
    assert (await call("127.0.0.1")).json()["detail"] == "Looked again: what it says is above."
    assert asked == [True, True]


def test_the_lines_stand_in_the_global_work_tab_with_copy_and_look_again_wide_and_narrow(chromium_available: bool) -> None:  # noqa: F811
    from tests import test_navigation_ui as nav

    notes = [{"kind": "update", "line": "Claude Code 2.1.358 is installed; 2.1.360 is the newest.", "do": "claude update"},
             {"kind": "login", "line": "The login of Claude Code ends on 15 January 2027, in 2 days.", "do": "claude auth login"}]
    was = nav._HOME.get("program")
    nav._HOME["program"] = notes
    try:
        for width in (1280, 390):
            async def go(width: int = width) -> dict[str, Any]:
                from playwright.async_api import async_playwright
                async with async_playwright() as p:
                    browser, page, errors = await nav._console(p, width, [])
                    posts: list[str] = []
                    await page.evaluate("""() => { const real = window.fetch; window.__posts = [];
                      window.fetch = async (u, o) => { if (String(u).startsWith('/program/look-again')) { window.__posts.push(String(u)); return new Response(JSON.stringify({ok: true, detail: 'Looked again: what it says is above.'}), {status: 200}); } return real(u, o); }; }""")
                    await page.evaluate("openDetails('global', '', null)")
                    await nav._seen(page, ".hi-program")
                    out: dict[str, Any] = await page.evaluate("""() => { const ps = [...document.querySelectorAll('.hi-program')];
                      const box = document.querySelector('#det-host').getBoundingClientRect();
                      return {n: ps.length, warn: ps.map(p => p.classList.contains('warn')), copies: ps.map(p => (p.querySelector('[data-copy]') || {}).dataset && p.querySelector('[data-copy]').dataset.copy),
                              looks: ps.map(p => !!p.querySelector('[data-hi=look-again]')), look: !!document.querySelector('.hi-program-look [data-hi=look-again]'), inside: ps.every(p => { const r = p.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth; })}; }""")
                    await page.locator("[data-hi=look-again]").first.click()
                    await nav._until(page, "window.__posts.length === 1")
                    await nav._until(page, "document.querySelector('#det-host').innerText.includes('Looked again: what it says is above.')")
                    out["posts"] = await page.evaluate("window.__posts")
                    await browser.close()
                    return out | {"errors": errors, "posts_seen": posts}
            got = nav._run(go())
            assert not got["errors"], got["errors"]
            assert got["n"] == 2 and got["warn"] == [False, True] and got["copies"] == ["claude update", "claude auth login"], (width, got)
            assert got["looks"] == [False, False] and got["look"] is True and got["inside"] and got["posts"] == ["/program/look-again"], (width, got)
    finally:
        if was is None:
            nav._HOME.pop("program", None)
        else:
            nav._HOME["program"] = was
