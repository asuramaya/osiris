# ruff: noqa: E501
"""Wake periods: set by the operator or by the agent, kept in one store, woken through mail, never
twice for one time, never in the middle of a turn, never an agent that was stopped."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import wake_periods as wp
from src.orchestrator.seats import bind_holder, ensure_seat

T0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
HOUR = 3600
RUNNING = [{"id": "abcd1234", "pid": 4242, "state": "working", "status": "idle"}]
BUSY = [{"id": "abcd1234", "pid": 4242, "state": "working", "status": "busy"}]


async def _seat(actions: Actions, handle: str = "Ada", agent: str = "agent:aaaa1111") -> str:
    seat = str((await ensure_seat(actions, house="osiris", handle=handle, source="test"))["seat_id"])
    await actions.create_or_find_object("Agent", agent, "test")
    await bind_holder(actions, seat_id=seat, agent_id=agent)
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, project, agent_id, seat_id, last_seen) "
        "VALUES ($1, '/work/ada', 'osiris', $2, $3, $4)",
        f"/home/x/.claude/jobs/{'abcd1234' if handle == 'Ada' else 'ffff0000'}", agent, seat,
        T0 - timedelta(hours=3))
    return seat


async def _mails(actions: Actions) -> list[Any]:
    return await actions.pool.fetch(
        "SELECT id, to_agent, body, grade FROM fleet_messages WHERE from_agent = $1 ORDER BY id", wp.SENDER)


async def test_a_period_is_set_once_for_a_seat_and_checked(actions: Actions) -> None:
    seat = await _seat(actions)
    got = await wp.set_period(actions.pool, seat="Ada", every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)
    assert got["ok"] and got["period"]["brief"] == wp.DEFAULT_BRIEF and got["period"]["name"] == "Ada"
    assert datetime.fromisoformat(got["period"]["next_at"]) == T0 + timedelta(hours=1)
    again = await wp.set_period(actions.pool, seat=seat, every_secs=2 * HOUR, brief="  Look at   the map ", by="agent:aaaa1111", now=T0)
    assert again["period"]["id"] == got["period"]["id"] and again["period"]["brief"] == "Look at the map"
    assert again["period"]["set_by"] == "agent:aaaa1111" and len(await wp.live(actions.pool)) == 1
    for bad in (60, 8 * 86400):
        assert (await wp.set_period(actions.pool, seat="Ada", every_secs=bad, brief=None, by=wp.OPERATOR))["ok"] is False
    assert (await wp.set_period(actions.pool, seat="Nobody", every_secs=HOUR, brief=None, by=wp.OPERATOR))["detail"] == "There is no such agent."
    assert (await wp.set_period(actions.pool, seat="Ada", every_secs=HOUR, brief="x" * 2001, by=wp.OPERATOR))["ok"] is False


async def test_a_time_comes_once_as_mail_from_the_system_and_the_next_is_a_period_on(actions: Actions) -> None:
    seat = await _seat(actions)
    made = await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief="Check the table.", by=wp.OPERATOR, now=T0)
    pid = made["period"]["id"]
    assert await wp.tick(actions.pool, T0 + timedelta(minutes=59), RUNNING) == {"fired": 0, "held": 0, "skipped": 0}
    assert (await wp.tick(actions.pool, T0 + timedelta(hours=1, seconds=5), RUNNING))["fired"] == 1
    mail = await _mails(actions)
    assert len(mail) == 1 and mail[0]["grade"] == "ask" and mail[0]["to_agent"] == seat
    assert mail[0]["body"] == "Check the table.\n\nScheduled wake, every hour, set by the operator."
    assert (await wp.tick(actions.pool, T0 + timedelta(hours=1, seconds=30), RUNNING))["fired"] == 0     # the same time is not used again
    row = (await wp.live(actions.pool))[0]
    assert row["id"] == pid and datetime.fromisoformat(row["next_at"]) == T0 + timedelta(hours=2)
    assert row["last_fired_at"] is not None


async def test_two_passes_at_once_wake_an_agent_once(actions: Actions) -> None:
    seat = await _seat(actions)
    await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)
    now = T0 + timedelta(hours=1, seconds=1)
    await asyncio.gather(wp.tick(actions.pool, now, RUNNING), wp.tick(actions.pool, now, RUNNING))
    assert len(await _mails(actions)) == 1


async def test_after_a_gap_it_wakes_once_and_the_next_time_is_in_the_future(actions: Actions) -> None:
    seat = await _seat(actions)
    await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)
    late = T0 + timedelta(hours=5, minutes=20)                      # the computer was off for five hours
    assert (await wp.tick(actions.pool, late, RUNNING))["fired"] == 1
    assert len(await _mails(actions)) == 1
    assert datetime.fromisoformat((await wp.live(actions.pool))[0]["next_at"]) == T0 + timedelta(hours=6)


async def test_a_turn_a_pause_a_condense_hold_and_a_stopped_agent_each_hold_back_the_wake(actions: Actions) -> None:
    seat = await _seat(actions)
    made = await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)
    pid = made["period"]["id"]
    due = T0 + timedelta(hours=1, seconds=1)
    assert (await wp.tick(actions.pool, due, BUSY)) == {"fired": 0, "held": 1, "skipped": 0}          # in the middle of a turn
    assert datetime.fromisoformat((await wp.live(actions.pool))[0]["next_at"]) == T0 + timedelta(hours=1)    # still due
    await wp.hold(actions.pool, seat, now=due)
    assert (await wp.tick(actions.pool, due + timedelta(minutes=1), RUNNING))["held"] == 1             # condensing
    assert (await wp.tick(actions.pool, due + timedelta(minutes=11), RUNNING))["fired"] == 1           # the hold ran out: it comes, once
    await wp.pause(actions.pool, pid, wp.OPERATOR, now=due)
    assert (await wp.tick(actions.pool, due + timedelta(hours=3), RUNNING)) == {"fired": 0, "held": 0, "skipped": 0}
    assert len(await _mails(actions)) == 1
    await wp.resume(actions.pool, pid, wp.OPERATOR, now=due + timedelta(hours=3))
    row = (await wp.live(actions.pool))[0]
    assert row["paused_at"] is None and datetime.fromisoformat(row["next_at"]) == due + timedelta(hours=4)


async def test_a_stopped_agent_is_not_started_unless_the_row_says_so(actions: Actions) -> None:
    seat = await _seat(actions)
    await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)
    due = T0 + timedelta(hours=1, seconds=1)
    assert (await wp.tick(actions.pool, due, []))["skipped"] == 1                    # nothing runs: the time passes, no mail
    assert await _mails(actions) == []
    assert datetime.fromisoformat((await wp.live(actions.pool))[0]["next_at"]) == T0 + timedelta(hours=2)
    await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, start_if_stopped=True, now=due)
    assert (await wp.tick(actions.pool, due + timedelta(hours=1, seconds=1), []))["fired"] == 1
    assert len(await _mails(actions)) == 1


async def test_an_agent_cannot_lift_or_end_what_the_operator_paused(actions: Actions) -> None:
    seat = await _seat(actions)
    pid = (await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by="agent:aaaa1111", now=T0))["period"]["id"]
    assert (await wp.pause(actions.pool, pid, wp.OPERATOR, now=T0))["ok"]
    assert (await wp.resume(actions.pool, pid, "agent:aaaa1111", now=T0))["ok"] is False
    assert (await wp.stop(actions.pool, pid, "agent:aaaa1111", now=T0))["ok"] is False
    assert (await wp.stop(actions.pool, pid, wp.OPERATOR, now=T0))["ok"]
    assert await wp.live(actions.pool) == []
    assert (await wp.stop(actions.pool, pid, wp.OPERATOR))["ok"] is False           # gone already
    kept = await actions.pool.fetchrow("SELECT ended_at, ended_by FROM wake_periods WHERE id = $1", pid)
    assert kept is not None and kept["ended_by"] == wp.OPERATOR                     # a stop deletes nothing


async def test_wake_now_is_the_same_mail_and_the_next_time_a_period_from_now(actions: Actions) -> None:
    seat = await _seat(actions)
    pid = (await wp.set_period(actions.pool, seat=seat, every_secs=2 * HOUR, brief="Look.", by=wp.OPERATOR, now=T0))["period"]["id"]
    got = await wp.wake_now(actions.pool, pid, wp.OPERATOR, now=T0 + timedelta(minutes=10))
    assert got["ok"] and len(await _mails(actions)) == 1
    assert datetime.fromisoformat((await wp.live(actions.pool))[0]["next_at"]) == T0 + timedelta(hours=2, minutes=10)


def test_the_words_for_a_period() -> None:
    assert [wp._every(s) for s in (900, 1800, 3600, 7200, 5400)] == [
        "every 15 minutes", "every 30 minutes", "every hour", "every 2 hours", "every 90 minutes"]
    due = T0
    assert wp._next_after(due, 3600, T0 - timedelta(minutes=1)) == T0                    # not yet
    assert wp._next_after(due, 3600, T0 + timedelta(hours=2, minutes=30)) == T0 + timedelta(hours=3)


def test_the_minimum_is_the_one_the_table_enforces() -> None:
    assert wp.MIN_SECS == 900 and wp.HOLD_SECS == 600 and isinstance(wp.SENDER, str) and pytest is not None


def test_how_often_is_read_from_the_words_an_agent_is_given() -> None:
    assert [wp.parse_every(t) for t in ("1h", "30m", "2 hours", "90 minutes", "45", "0.5h", "soon", "")] == [
        3600, 1800, 7200, 5400, 2700, 1800, None, None]


async def test_an_agent_sets_shows_pauses_and_stops_only_its_own_period(actions: Actions) -> None:
    seat = await _seat(actions)
    await _seat(actions, handle="Bo", agent="agent:bbbb2222")
    me = "agent:aaaa1111"
    assert (await wp.for_agent(actions.pool, me, "show"))["period"] is None
    assert (await wp.for_agent(actions.pool, me, "set", "soon"))["ok"] is False
    got = await wp.for_agent(actions.pool, me, "set", "1h", "Keep the table tidy.", now=T0)
    assert got["ok"] and got["period"]["seat_id"] == seat and got["period"]["set_by"] == me
    assert (await wp.for_agent(actions.pool, me, "show"))["period"]["brief"] == "Keep the table tidy."
    assert (await wp.for_agent(actions.pool, me, "pause", now=T0))["ok"]
    assert (await wp.for_agent(actions.pool, me, "resume", now=T0))["ok"]
    assert (await wp.for_agent(actions.pool, me, "dance"))["ok"] is False
    # another agent's period is out of reach: Bo has none, and Ada's is not shown to Bo
    assert (await wp.for_agent(actions.pool, "agent:bbbb2222", "show"))["period"] is None
    assert (await wp.for_agent(actions.pool, "agent:bbbb2222", "stop"))["detail"] == "You have no wake period."
    assert (await wp.for_agent(actions.pool, "agent:cccc3333", "show"))["detail"].startswith("You hold no seat")
    assert (await wp.for_agent(actions.pool, me, "stop", now=T0))["ok"] and await wp.live(actions.pool) == []


# ---- the page and the routes ----------------------------------------------------------------------

from tests.node_page import NODE, js  # noqa: E402


@pytest.mark.skipif(NODE is None, reason="node not available in this environment")
def test_the_word_stands_only_where_a_period_is_and_the_box_has_what_was_asked() -> None:
    def run(expression: str) -> Any:
        return js("harness.js", f"(globalThis.netNow=()=>1, {expression})")

    ada = "{id:'j1',name:'Ada',can:['send']}"
    assert run(f"h.wakeWordHtml({ada}, true)") == "" and run(f"h.wakeWordHtml({ada})") == ""          # none: no word
    assert "Wake Ada every so often" in run(f"h.wakeStartRowHtml({ada})")
    period = ("{id:3,name:'Ada',period_secs:3600,next_at:new Date(2026,11,29,1,36).toISOString(),set_by:'operator',"
              "set_at:new Date(2026,11,29,0,40).toISOString(),brief:'Check.',start_if_stopped:false}")
    word = run(f"(h.WAKE.periods=[{period}], h.wakeWordHtml({ada}, true))")
    assert "Every hour, next 01:36" in word                                    # the person's own clock
    assert run(f"(h.WAKE.periods=[{period}], h.wakeStartRowHtml({ada}))") == ""
    paused = run(f"(h.WAKE.periods=[Object.assign({period},{{paused_at:'2026-12-29T01:00:00Z'}})], h.wakeWords(h.WAKE.periods[0]))")
    assert paused == "Every hour, paused"
    assert run("[h.wakeWords({period_secs:7200,next_at:'2026-12-29T03:00:00'}).slice(0, 16), h.wakeWords({period_secs:1800,next_at:'2026-12-29T03:00:00'}).slice(0, 19)]") == ["Every 2 hours, n", "Every 30 minutes, n"]
    box = run(f"(h.WAKE.periods=[{period}], h.WAKE.open='j1', h.WAKE.plan={{five_hour:31,seven_day:4}}, h.wakeBoxHtml({ada}, 'Opus 5.6'))")
    for words in ("15 minutes", "30 minutes", "1 hour", "2 hours", "4 hours", "8 hours", "Own", "What to do",
                  "Also start it when it is not running", "Pause", "Wake now", "Stop", "Change it", "Set by you",
                  "About 24 wakes a day, each one turn of Opus 5.6.", "The plan now: 5 h 31%, 7 d 4%."):
        assert words in box, words
    assert "unchecked" not in box and "checked" not in box.split("Also start it")[0].split("data-wake=\"start\"")[-1]
    none = run(f"(h.WAKE.periods=[], h.WAKE.open='j1', h.wakeBoxHtml({ada}, null))")
    assert "Wake it every so often" in none and "Wake now" not in none and "Pause" not in none
    assert "Go on" in run(f"(h.WAKE.periods=[Object.assign({period},{{paused_at:'2026-12-29T01:00:00Z'}})], h.WAKE.open='j1', h.wakeBoxHtml({ada}, null))")


async def test_the_routes_for_wake_periods_answer_this_console_only_and_the_operator_is_the_setter(
        actions: Actions) -> None:
    import httpx
    from src.api.app import create_app, get_pool

    seat = await _seat(actions)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool

    async def call(method: str, path: str, host: str = "127.0.0.1", **kw: Any) -> Any:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.request(method, path, **kw)

    made = (await call("POST", "/wakes/periods", json={"agent": "Ada", "every_secs": 3600, "brief": "Look."})).json()
    assert made["ok"] and made["period"]["set_by"] == wp.OPERATOR and made["period"]["seat_id"] == seat
    listed = (await call("GET", "/wakes/periods")).json()
    assert [p["name"] for p in listed["periods"]] == ["Ada"] and "plan" in listed
    pid = made["period"]["id"]
    for path in (f"/wakes/periods/{pid}/pause", f"/wakes/periods/{pid}/resume"):
        got = (await call("POST", path, json={})).json()
        assert got["ok"] is True, got
    assert (await call("POST", f"/wakes/periods/{pid}/dance", json={})).status_code == 404
    for method, path, kw in (("GET", "/wakes/periods", {}), ("POST", "/wakes/periods", {"json": {"agent": "Ada", "every_secs": 900}}),
                             ("POST", f"/wakes/periods/{pid}/stop", {"json": {}})):
        assert (await call(method, path, host="10.0.0.9", **kw)).status_code == 403
        assert (await call(method, path, headers={"origin": "https://evil.example"}, **kw)).status_code == 403 or method == "GET"
    assert (await call("POST", f"/wakes/periods/{pid}/stop", json={})).json()["ok"] is True
    assert (await call("GET", "/wakes/periods")).json()["periods"] == []


async def test_the_condense_click_holds_the_wakes_of_that_agent(actions: Actions) -> None:
    from src.orchestrator import agent_chat

    seat = await _seat(actions)
    await actions.pool.execute("UPDATE agent_mounts SET job_dir = '/home/x/.claude/jobs/dead0001' WHERE seat_id = $1", seat)
    await wp.set_period(actions.pool, seat=seat, every_secs=HOUR, brief=None, by=wp.OPERATOR, now=T0)

    class Program:
        name = "pocket"

        async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
            return {"said": True, "why": ""}

    async def listing() -> list[dict[str, Any]]:
        return [{"id": "dead0001", "sessionId": "dead0001-0000-4000-8000-000000000001", "name": "Ada", "cwd": "/w",
                 "pid": 4242, "state": "working", "status": "idle"}]

    got = await agent_chat.compact(actions.pool, "dead0001", "", list_sessions=listing, adapter=Program())
    assert got["ok"] is True
    held = await actions.pool.fetchval("SELECT hold_until FROM wake_periods WHERE seat_id = $1", seat)
    assert held is not None and held > datetime.now(UTC) + timedelta(minutes=5)
