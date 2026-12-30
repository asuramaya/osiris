# ruff: noqa: E501
"""Programs left over by agents: only what is proven to be one is listed, and End hits that one and what it started, with
real processes of the test's own."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import harness_process, leftovers
from src.orchestrator.leftovers import Leftover, Process, Watch, find
from src.orchestrator.trigger import HarnessListUnreadable

from tests.test_navigation_ui import _console, _run, _until, chromium_available  # noqa: F401

OLD, NOW = "0ld00000-0000-4000-8000-000000000000".replace("l", "1"), "aa110000-0000-4000-8000-000000000000"
BODY = "/opt/claude/versions/2.0.0"
UNIT = "/user.slice/app.slice/window.scope"


def _p(pid: int, parent: int = 1, **over: Any) -> Process:
    base = Process(pid, parent, pid * 10, 0, 7, "/usr/bin/python3", ["python3", "server.py"], "/w/shed", UNIT, 1000, (OLD, 900))
    return replace(base, **over)


def _found(*all_: Process, running: tuple[str, ...] = (NOW,)) -> list[list[int]]:
    return [[p.pid for p in one.all] for one in find({p.pid: p for p in all_}, running, 7)]


def test_what_a_session_that_is_over_left_running_is_found_with_what_it_started() -> None:
    assert _found(_p(10), _p(11, 10, by=None), _p(12, 11), _p(20)) == [[10, 11, 12], [20]]


@pytest.mark.parametrize("why", [
    {"by": None},                                                   # nobody says an agent started it
    {"by": (NOW, 900)},                                             # its session runs
    {"tty": 34816},                                                 # a person has it in a terminal
    {"uid": 0},                                                     # somebody else's
    {"unit": "/user.slice/app.slice/osiris-console.service"},       # a service
    {"unit": "/system.slice/docker-0a1b.scope"},                    # in a container
    {"exe": BODY, "argv": ["claude", "bg-spare"]},                  # the program itself, also one kept ready
    {"exe": BODY + " (deleted)"},                                   # and after an update of it
    {"argv": ["claude daemon run"]},
])
def test_what_is_or_may_be_somebodys_is_left_alone(why: dict[str, Any]) -> None:
    assert _found(_p(10, **why)) == []
    if "by" not in why or why["by"]:
        assert _found(_p(10), _p(11, 10, **why)) == []      # nor is anything ended that has such a one under it


def test_a_program_under_a_running_agent_or_whose_starter_still_lives_is_left_alone() -> None:
    agent = _p(900, by=None, exe=BODY, tty=5)
    assert _found(agent, _p(10)) == []                      # the process that started it is still an agent
    assert _found(_p(800, by=None, exe=BODY, tty=5), _p(9, 800, by=None), _p(10, 9)) == []
    assert _found(_p(900, by=None), _p(10)) == [[10]]       # its number belongs to another program by now


def test_the_mark_is_read_whole_or_not_at_all() -> None:
    env = f"AI_AGENT=claude-code_2-0-0_agent\0CLAUDE_CODE_SESSION_ID={OLD}\0CLAUDE_PID=900\0HOME=/h\0"
    assert harness_process.started_by(env.encode()) == (OLD, 900)
    for line in env.split("\0")[:3]:
        assert harness_process.started_by(env.replace(line + "\0", "").encode()) is None
    assert harness_process.started_by(env.replace(OLD, "a name").encode()) is None


def test_a_session_that_restarts_is_not_over_yet() -> None:
    watch, one = Watch(), [Leftover(_p(10), OLD, [_p(10)])]
    assert watch.settled(one, 0) == [] and watch.settled(one, 59) == [] and watch.settled(one, 60) == one
    assert watch.settled([], 61) == [] and watch.settled(one, 62) == []     # it was there in between: counted anew


def test_what_the_page_gets_says_where_it_came_from_and_never_the_command() -> None:
    one = _p(10, folder="/w/shed/.claude/worktrees/new-roof/src", argv=["python3", "server.py", "--password", "hunter2"])
    got = leftovers.shown(Leftover(one, OLD, [one, _p(11, 10)]), lambda a: f"<{a}>", {}, 1000.0)
    assert got["agent"] == "<agent:01d00000>" and got["where"] == "the worktree new-roof" and got["project"] == "shed"
    assert got["memory"] == 2000 and got["others"] == 1 and "hunter2" not in str(got)
    assert leftovers.shown(Leftover(_p(10), OLD, []), str, {"01d00000": "barn"}, 0.0)["project"] == "barn"


# ---- with real processes, started and looked for here --------------------------------------------

_SERVER = """import signal, subprocess, sys, time
if sys.argv[1] == 'deaf': signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
print(child.pid, flush=True); time.sleep(120)"""


@pytest.fixture
def left(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Starts a program with a child of its own as an agent would have; ends what is still there."""
    monkeypatch.setattr(leftovers, "GONE_FOR", 0.0)
    monkeypatch.setattr(leftovers, "_harness", lambda p: False)      # an agent may be running this test
    real = leftovers.read_one

    def read_one(pid: int, root: Path = leftovers.PROC) -> Process | None:
        got = real(pid, root)
        return got and replace(got, unit=UNIT)                       # and it may run inside a service
    monkeypatch.setattr(leftovers, "read_one", read_one)
    started: list[subprocess.Popen[str]] = []

    def start(how: str = "well") -> tuple[subprocess.Popen[str], int]:
        env = {**os.environ, "AI_AGENT": "claude-code_2-0-0_agent", "CLAUDE_CODE_SESSION_ID": OLD, "CLAUDE_PID": "4194304"}
        one = subprocess.Popen([sys.executable, "-c", _SERVER, how], env=env, stdout=subprocess.PIPE, text=True, start_new_session=True)
        started.append(one)
        assert one.stdout is not None
        return one, int(one.stdout.readline())
    yield start
    for one in started:
        if one.poll() is None:
            os.killpg(one.pid, 9)
        one.wait(10)
        assert one.stdout is not None
        one.stdout.close()


async def _listed(*_a: Any, **_k: Any) -> list[dict[str, Any]]:
    mine = os.environ.get("CLAUDE_CODE_SESSION_ID", NOW)             # whoever runs this test is at work
    return [{"id": mine[:8], "sessionId": mine, "pid": 1}]


def _lives(pid: int) -> bool:
    got = leftovers.read_one(pid)
    return got is not None and bool(got.argv)                        # a zombie has no words left


@pytest.mark.parametrize("how", ["well", "deaf"])
async def test_end_ends_it_and_its_child_and_nothing_else(left: Any, how: str) -> None:
    (one, child), (other, others_child) = left(how), left()
    found = await leftovers.current(_listed, Watch())
    mine = next(o for o in found if o.root.pid == one.pid)
    assert [p.pid for p in mine.all] == [one.pid, child] and mine.root.memory > 0
    assert abs(leftovers.booted() + mine.root.start / os.sysconf("SC_CLK_TCK") - time.time()) < 60
    ok, said = await leftovers.end(_listed, Watch(), one.pid, str(mine.root.start), wait=0.5)
    assert ok and said == "Ended." and one.wait(5) is not None and not _lives(child)
    assert other.poll() is None and _lives(others_child)


async def test_nothing_ends_when_it_is_not_the_one_that_was_shown(left: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    one, child = left()
    start = next(o for o in await leftovers.current(_listed, Watch()) if o.root.pid == one.pid).root.start
    assert (await leftovers.end(_listed, Watch(), one.pid, str(start + 1)))[0] is False     # another start: another program
    assert (await leftovers.end(_listed, Watch(), child, str(start)))[0] is False

    async def back(*_a: Any) -> list[dict[str, Any]]:
        return [*await _listed(), {"id": OLD[:8], "pid": 2}]
    assert (await leftovers.end(back, Watch(), one.pid, str(start)))[0] is False            # its session runs again

    async def unread(*_a: Any) -> list[dict[str, Any]]:
        raise HarnessListUnreadable("no answer")
    with pytest.raises(HarnessListUnreadable):
        await leftovers.end(unread, Watch(), one.pid, str(start))
    assert one.poll() is None and _lives(child)


async def test_the_address_lists_and_ends_for_the_console_alone(actions: Actions, left: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app
    from src.api.deps import get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    app.state.listed = _listed
    one, _child = left()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1:8011", timeout=30) as c:
        row = next(i for i in (await c.get("/leftovers")).json()["items"] if i["pid"] == one.pid)
        body = {"pid": row["pid"], "start": row["start"]}
        assert (await c.post("/leftovers/end", json=body, headers={"origin": "https://elsewhere.example"})).status_code == 403
        assert (await c.post("/leftovers/end", content=str(body))).status_code in (403, 422) and one.poll() is None
        assert (await c.post("/leftovers/end", json=body)).json() == {"ok": True, "detail": "Ended."}
        await asyncio.to_thread(one.wait, 5)

        async def unread(*_a: Any) -> list[dict[str, Any]]:
            raise HarnessListUnreadable("no answer")
        app.state.listed = unread
        assert (await c.get("/leftovers")).json() == {"items": [], "unknown": True}
        assert (await c.post("/leftovers/end", json=body)).json()["ok"] is False


# ---- on the page ---------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1440, 390])
def test_they_stand_in_running_only_when_there_are_any_and_end_asks_first(chromium_available: bool, width: int) -> None:  # noqa: F811
    row = {"pid": 77, "start": "123", "name": "A <b>server</b>", "agent": "Ada", "job": "j9", "project": "alpha", "where": "the worktree new-roof",
           "since": time.time() - 7200, "memory": 130 * 2 ** 20, "others": 2}

    async def go() -> dict[str, Any]:
        import json

        from playwright.async_api import async_playwright
        calls: list[tuple[str, str, Any]] = []
        items: list[dict[str, Any]] = []
        async with async_playwright() as p:
            browser, page, errors = await _console(p, width, calls)

            async def answer(r: Any) -> None:
                if r.request.method == "POST":
                    calls.append(("END", r.request.url, json.loads(r.request.post_data)))
                    items.clear()
                await r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "detail": "Ended.", "items": items}))
            await page.route(re.compile(r"/leftovers(/end)?$"), answer)
            await page.evaluate("mapGlobal().then(() => gmPick(false))")
            await page.evaluate("openDetails('global', 'running', null)")
            await _until(page, "LEFT.at > 0 && !LEFT.reading && document.querySelectorAll('#det-host .sd-tab').length === 4")
            text = "document.querySelector('#det-host .sd-body').innerText"
            out: dict[str, Any] = {"none": "Left over" in await page.evaluate(text)}
            items.append(row)
            await page.evaluate("leftRead()")
            await _until(page, "!!document.querySelector('[data-left=ask]')")
            out["shown"] = await page.evaluate(text)
            out["size"] = await page.evaluate("document.querySelector('[data-left=ask]').getBoundingClientRect().height")
            await page.click("[data-left=ask]")
            out["asks"] = await page.evaluate(text)
            await page.click("[data-left=keep]")
            out["kept"] = [c for c in calls if c[0] == "END"]
            await page.click("[data-left=ask]")
            await page.click("[data-left=end]")
            await _until(page, "!document.querySelector('.sd-left')")
            out["gone"] = "Left over" in await page.evaluate(text)
            out["sent"] = [c[2] for c in calls if c[0] == "END"]
            out["other"] = await page.evaluate("[leftRows({kind:'project',id:'beta'}).length]")
            await browser.close()
            return {**out, "errors": errors}

    got = _run(go())
    assert not got["errors"] and got["none"] is False and got["gone"] is False
    assert "Left over from sessions that are over" in got["shown"] and "A <b>server</b>" in got["shown"]
    assert "From Ada in the worktree new-roof" in got["shown"] and "2 hours ago" in got["shown"]
    assert "130 MB" in got["shown"] and "2 more programs under it" in got["shown"] and got["size"] >= 32
    assert "What it has not saved is lost" in got["asks"] and got["kept"] == []
    assert got["sent"] == [{"pid": 77, "start": "123"}] and got["other"] == [0]
