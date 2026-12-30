"""One list of everything that needs the operator, once each, and what it is made of."""
from __future__ import annotations

from typing import Any

import pytest
from src.orchestrator import needs


async def _home(_pool: Any) -> dict[str, Any]:
    return {"older_requests": 1, "needs_you": [
        {"kind": "session", "label": "Waiting", "id": "j1", "session": "j1",
         "title": "Ada needs your input",
         "text": "", "project": "demo", "at": "2026-12-24T01:00:00+00:00", "can": ["send"]},
        {"kind": "request", "label": "Decide", "id": 5, "from": "a sender",
         "title": "Two quick questions", "text": "Two quick questions only you can answer",
         "project": "home", "at": "2026-12-23T20:00:00+00:00", "can": ["answer"]}]}


async def _work(_pool: Any, **kw: Any) -> dict[str, Any]:
    assert kw["pile"] == "yours"
    return {"items": [
        {"id": "t1", "title": "OPERATOR DECISION: two quick questions", "project": "home",
         "who": "Wren", "opened": "2026-12-20T00:00:00+00:00", "touched": "x",
         "why": "It says it is waiting on you.", "can": ["answer", "close", "give", "keep"]},
        {"id": "t2", "title": "Old thing nobody owns", "project": None, "who": "You",
         "opened": "2026-10-01T00:00:00+00:00", "touched": "x", "why": "It is yours.",
         "can": ["close", "keep"]}]}


async def test_one_list_once_each_with_duplicates_joined_and_the_count_explained() -> None:
    out = await needs.read_needs(None, home=_home, work=_work)  # type: ignore[arg-type]
    assert out["count"] == 3
    titles = [i["title"] for i in out["items"]]
    assert titles[0] == "Ada needs your input"  # newest first
    joined = next(i for i in out["items"] if i["title"] == "Two quick questions")
    assert joined["source"] == "request" and joined["also"][0]["source"] == "thread"
    assert set(joined["acts"]) == {"answer", "close", "give", "keep"}
    assert joined["via"] == "/home/answer" and joined["also"][0]["id"] == "t1"
    assert out["made_of"] == {
        "live prompts": 2, "failures and seats": 0, "open threads waiting on you": 0,
        "open threads yours by default": 1, "notes to file": 0, "possible duplicates": 0,
        "written by programs": 0, "joined as duplicates": 1}


def test_a_title_loses_its_shouting_prefix_and_is_cut_short() -> None:
    assert needs.plain_title("OPERATOR DECISION: do we want the new logo?") == \
        "Do we want the new logo?"
    assert len(needs.plain_title("word " * 80)) <= 141


# ── against the real test database: the list follows the routes' own acts ─────────────

import functools  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from src.actions.core import Actions  # noqa: E402
from src.orchestrator import home as home_mod  # noqa: E402
from src.orchestrator import work as work_mod  # noqa: E402
from src.orchestrator.capture import open_thread  # noqa: E402
from src.orchestrator.home_actions import answer as home_answer  # noqa: E402
from src.orchestrator.mailbox import send_message  # noqa: E402


async def _no_sessions() -> list[dict[str, Any]]:
    return []


async def _no_failures() -> list[dict[str, str]]:
    return []


def _real_home(tmp: Path) -> Any:
    return functools.partial(home_mod.read_home, list_sessions=_no_sessions,
                             failures=_no_failures, jobs_root=tmp)


async def _thread(actions: Actions, text: str, owner: str = "operator") -> str:
    return str(await open_thread(actions, text, repo="p1", kind="task", owner=owner,
                                 source="agent:test"))


async def _ids(actions: Actions, tmp: Path) -> set[str]:
    out = await needs.read_needs(actions.pool, home=_real_home(tmp))
    return {i["id"] for i in out["items"]}


async def test_the_list_follows_close_keep_give_and_answer(
        actions: Actions, tmp_path: Path) -> None:
    close = await _thread(actions, "Water the tomatoes before the heatwave")
    keep = await _thread(actions, "Choose a colour for the shed door")
    give = await _thread(actions, "Pick the sprinkler schedule for the lawn")
    reply = await _thread(actions, "Choose a name for the new boat")
    assert {close, keep, give, reply} <= await _ids(actions, tmp_path)
    assert (await work_mod.act(actions.pool, [close], "close", text="Done"))["done"] == [close]
    assert (await work_mod.act(actions.pool, [keep], "keep"))["done"] == [keep]
    assert (await work_mod.act(actions.pool, [give], "give", to="p1"))["done"] == [give]
    assert (await work_mod.act(actions.pool, [reply], "answer", text="Marigold"))["done"] == [reply]
    now = await _ids(actions, tmp_path)
    assert keep in now and not ({close, give, reply} & now)  # only keeping leaves it there
    assert (await work_mod.act(actions.pool, [close], "reopen"))["done"] == [close]
    assert close in await _ids(actions, tmp_path)


async def test_a_mailed_request_is_in_the_list_with_its_text_and_leaves_when_answered(
        actions: Actions, tmp_path: Path) -> None:
    sent = await send_message(actions.pool, from_agent="agent:12345678", from_project="here",
                              to_project="operator", body="May I push the commits?",
                              desk_kind="decision")
    out = await needs.read_needs(actions.pool, home=_real_home(tmp_path))
    req = next(i for i in out["items"] if i["source"] == "request")
    assert req["acts"] == ["answer"] and req["via"] == "/home/answer"
    read = await needs.item_text(actions.pool, "request", req["id"])
    assert read["ok"] and read["text"] == "May I push the commits?"
    ok, _ = await home_answer(actions.pool, int(req["id"]), "Yes, push")
    left = await needs.read_needs(actions.pool, home=_real_home(tmp_path))
    assert ok and not any(i["source"] == "request" for i in left["items"])
    assert sent is not None


async def test_the_whole_text_of_a_thread_and_a_failure_with_what_can_be_done(
        actions: Actions) -> None:
    long = "Decide whether the migration runs tonight. " * 12
    tid = await _thread(actions, long)
    got = await needs.item_text(actions.pool, "thread", tid)
    assert got["ok"] and got["text"].startswith("Decide whether the migration")
    assert len(got["text"]) > 200
    assert (await needs.item_text(actions.pool, "thread", "nope"))["ok"] is False
    assert (await needs.item_text(actions.pool, "session", "x"))["ok"] is False
    failure = needs.from_home({
        "kind": "failure", "label": "Failed", "title": "Nightly job: last run failed",
        "text": "", "command": "journalctl --user -u x -n 50", "project": None, "at": None,
        "can": []})
    assert failure["acts"] == ["copy_command"] and failure["command"].startswith("journalctl")
    seat = needs.from_home({
        "kind": "seat", "label": "No seat", "title": "An agent is running without its seat",
        "text": "", "session": "j9", "command": "claude attach j9", "project": "osiris",
        "at": None, "can": []})
    assert seat["acts"] == ["open_conversation"] and seat["session"] == "j9"


async def test_since_you_last_looked_is_per_project_and_one_count_is_shared(
        actions: Actions, tmp_path: Path) -> None:
    proj = await actions.create_or_find_object("SoftwareProject", "repo:here", "test")
    commit = await actions.create_or_find_object("Commit", "commit:n1", "git")
    await actions.create_link(commit, proj, "in_repo", "git", datetime.now(UTC), 0.9)
    since = await needs.since_looked(actions.pool)
    assert since["projects"] == [{"project": "here", "commits": 1, "decisions": 0, "closed": 0}]
    await _thread(actions, "Something waiting on the operator, said plainly")
    out = await needs.read_needs(actions.pool, home=_real_home(tmp_path))
    assert needs.needs_count(out) == out["made_of"]["live prompts"] + \
        out["made_of"]["open threads waiting on you"] + out["made_of"]["failures and seats"]


async def test_a_request_mailed_by_an_agent_flags_that_agents_session(
        actions: Actions, tmp_path: Path) -> None:
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
        "VALUES ('/h/.claude/jobs/jobA', 'agent:12345678-ii', 'here', '/w')")
    await send_message(actions.pool, from_agent="agent:12345678", from_project="here",
                       to_project="operator", body="May I push?", desk_kind="decision")
    out = await needs.read_needs(actions.pool, home=_real_home(tmp_path))
    req = next(i for i in out["items"] if i["source"] == "request")
    assert req["session"] == "jobA" and out["flags"] == {"jobA": 1}


async def test_the_needs_route_shares_the_reading_the_bar_keeps_ready(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    """The list asked /needs every 8 s and the bar asked /global for the same figure: two readings
    (72 reads, 0.8 s each). Both now ask the one kept-ready answer."""
    import httpx
    from src.api.app import create_app, get_pool
    from src.orchestrator import needs as needs_mod

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    readings = {"needs": 0}
    real = needs_mod.read_needs

    async def counted(*a: Any, **k: Any) -> dict[str, Any]:
        readings["needs"] += 1
        return await real(*a, **k)

    monkeypatch.setattr(needs_mod, "read_needs", counted)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011", timeout=60) as c:
        first = await c.get("/needs")
        await c.get("/global")
        await c.get("/needs")
        assert first.status_code == 200 and "needs_you" in first.json()
        # one reading of "needs" served the list twice and the bar once
        assert readings["needs"] == 1, readings
        # kept ready: needs, global, the two readings of Home they share, and the list of what runs
        assert app.state.warm.computed <= 5, app.state.warm.computed
    await app.state.warm.close()


async def test_an_agent_that_waits_at_its_prompt_and_mailed_the_same_question_is_one_line(
        actions: Actions) -> None:
    from src.orchestrator.mounts import save_mount

    await save_mount(actions.pool, job_dir="/home/t/.claude/jobs/jobabc",
                     agent_id="agent:dddd0001", project="barnyard", cwd="/t",
                     model="claude-opus-5-6", session_key=None)

    async def home(_pool: Any) -> dict[str, Any]:
        return {"older_requests": 0, "needs_you": [
            {"kind": "session", "label": "Waiting", "id": "jobabc", "session": "jobabc",
             "title": "Cy needs your input", "text": "Check the barn lamp, then say when it is on.",
             "project": "barnyard", "at": "2026-12-24T16:31:57+00:00", "can": ["send"]},
            {"kind": "request", "label": "To do", "id": 9, "from": "agent:dddd0001-ii",
             "title": "The barn lamp went dark this morning", "text": "The barn lamp went dark.",
             "project": "barnyard", "at": "2026-12-24T16:31:32+00:00", "can": ["answer"]},
            {"kind": "request", "label": "To do", "id": 10, "from": "agent:eeee0002",
             "title": "Is the harbor gate to stay open", "text": "Is the harbor gate to stay open?",
             "project": "harbor", "at": "2026-12-24T16:00:00+00:00", "can": ["answer"]}]}

    async def work(_pool: Any, **kw: Any) -> dict[str, Any]:
        return {"items": []}

    out = await needs.read_needs(actions.pool, home=home, work=work)
    lines = [(i["source"], i["id"]) for i in out["items"]]
    assert lines == [("session", "jobabc"), ("request", "10")], lines   # lamp: one; gate: another
    cy = out["items"][0]
    assert cy["also"] == [{"source": "request", "id": "9", "acts": ["answer"]}]
    assert set(cy["acts"]) == {"send", "answer"}
    assert out["needs_you"] == 2


async def test_the_needs_list_is_sent_whole_once_and_then_as_not_changed(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011", timeout=60) as c:
        first = await c.get("/needs")
        tag = first.headers["etag"]
        assert first.status_code == 200 and "needs_you" in first.json()
        assert first.headers["cache-control"] == "private, no-cache" and len(first.content) > 100
        again = await c.get("/needs", headers={"If-None-Match": tag})
        assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == tag
        other = await c.get("/needs", headers={"If-None-Match": '"something-else"'})
        assert other.status_code == 200 and other.content == first.content
    await app.state.warm.close()


def test_a_list_asked_every_eight_seconds_is_worked_out_every_other_asking() -> None:
    """An answer kept for 9 s, against an open page that asks every 8 s (a fake clock)."""
    import asyncio
    import time

    from src.api import app as app_mod
    from src.api.warm_cache import WarmCache

    async def run(ttl: float) -> int:
        cache, now, worked = WarmCache(), [1000.0], [0]
        real = time.monotonic
        time.monotonic = lambda: now[0]  # type: ignore[assignment]
        try:
            async def compute() -> int:
                worked[0] += 1
                return worked[0]
            for _ in range(8):             # a minute of asking, every 8 seconds
                await cache.cached("k", compute, ttl=ttl)
                now[0] += 8.0
        finally:
            time.monotonic = real
        return worked[0]

    assert app_mod.POLL_KEPT > 8.0
    assert asyncio.run(run(5.0)) == 8                   # before: worked out at every asking
    assert asyncio.run(run(app_mod.POLL_KEPT)) == 4     # after: at every second asking


async def test_the_mail_list_is_worked_out_once_for_eight_askings_and_again_at_news(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    """Kept a minute under a key of what it shows: no news is a lookup, a new message and a read
    mark each show at the very next asking."""
    import asyncio

    import httpx
    from src.api import app as app_mod
    from src.api.app import create_app, get_pool
    from src.orchestrator import messages

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    worked = [0]
    real = messages.list_exchanges

    async def counted(*a: Any, **kw: Any) -> Any:
        worked[0] += 1
        return await real(*a, **kw)

    monkeypatch.setattr(messages, "list_exchanges", counted)
    pool = actions.pool
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011", timeout=60) as c:
        for _ in range(8):
            assert (await c.get("/messages")).status_code == 200
        assert worked[0] == 1                                   # eight askings, one working out
        mid = await pool.fetchval(
            "INSERT INTO fleet_messages (from_agent, to_agent, body) "
            "VALUES ('agent:aaaa0001', 'agent:bbbb0002', 'hello Bo') RETURNING id")
        await c.get("/messages")
        assert worked[0] == 2                                   # a new message: at the next asking
        await pool.execute(
            "INSERT INTO message_recipients (message_id, agent_id) VALUES ($1, 'agent:bbbb0002')",
            mid)
        before = await app_mod.change_stamp(pool)
        await pool.execute("UPDATE message_recipients SET read_at = now() WHERE message_id = $1",
                           mid)
        for _ in range(60):             # the database shows its own counts within about a second
            if await app_mod.change_stamp(pool) != before:
                break
            await asyncio.sleep(0.25)
        n = worked[0]
        await c.get("/messages")
        assert worked[0] == n + 1                               # a read mark: at the next asking
        await c.get("/messages")
        assert worked[0] == n + 1
    await app.state.warm.close()
