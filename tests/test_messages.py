"""Messages: which list an exchange is in, that reading settles nothing, and that writing reaches
the right agent. The page's own code runs in node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import messages as M
from src.orchestrator.mailbox import OPERATOR_ADDR, send_message
from src.orchestrator.seats import bind_holder, ensure_seat

_STATIC = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
_NODE = shutil.which("node")


async def _agent(actions: Actions, canonical: str, project: str = "alpha") -> None:
    await actions.create_or_find_object("Agent", canonical, actor="test")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, cwd, agent_id, project, last_seen) "
        "VALUES ($1, '/x', $2, $3, now())", f"/x/{canonical}", canonical, project)


async def _to_me(actions: Actions, sender: str, body: str, **more: Any) -> int:
    got = await send_message(actions.pool, from_agent=sender, from_project="alpha",
                             to_project=OPERATOR_ADDR, body=body, **more)
    return int(got["id"])


async def _list(actions: Actions, which: str = "mine", **more: Any) -> dict[str, Any]:
    return await M.list_exchanges(actions.pool, M.Names(), which=which, **more)


async def test_each_exchange_is_in_exactly_one_list(actions: Actions) -> None:
    await _agent(actions, "agent:aaaa1111")
    await _agent(actions, "agent:bbbb2222")
    mine = await _to_me(actions, "agent:aaaa1111", "May I paint it green?", grade="ask")
    hands = await _to_me(actions, "cron:at_home", "Plug the drive in", grade="ask")
    auto = await _to_me(actions, "cron:retention_heartbeat", "removed 5 rows", grade="fyi")
    between = (await send_message(actions.pool, from_agent="agent:aaaa1111", from_project="alpha",
                                  to_agent="agent:bbbb2222", body="your turn"))["id"]

    got = {w: [i["id"] for i in (await _list(actions, w))["items"]] for w in M.LISTS}

    assert got == {"mine": [hands, mine], "agents": [between], "auto": [auto]}
    assert (await _list(actions))["waiting"] == 2   # a report never adds to the count


async def test_reading_settles_nothing_and_done_does(actions: Actions) -> None:
    await _agent(actions, "agent:aaaa1111")
    first = await _to_me(actions, "agent:aaaa1111", "One", grade="ask")
    await _to_me(actions, "agent:aaaa1111", "Two", grade="ask")

    read = await M.read_exchange(actions.pool, M.Names(), first)
    assert read is not None and read["waiting"] == 1 and read["can"] == ["reply"]
    assert (await _list(actions))["waiting"] == 2

    assert await M.done(actions.pool, [first]) == 1 and await M.done(actions.pool, [first]) == 0
    assert (await _list(actions))["waiting"] == 1


async def test_an_agent_goes_by_its_seats_name_in_every_generation(actions: Actions) -> None:
    await _agent(actions, "agent:aaaa1111")
    seat = (await ensure_seat(actions, handle="ada", house="alpha", source="test"))["seat_id"]
    await bind_holder(actions, seat_id=seat, agent_id="agent:aaaa1111", source="test")
    names = await M.Names().load(actions.pool)

    assert names.of("agent:aaaa1111") == names.of("agent:aaaa1111-iii") == names.of(seat) == "Ada"
    assert names.of("cron:obligation_hygiene_heartbeat") == "Obligation hygiene"
    assert names.of("agent:cccc3333") == "An agent without a name"
    assert names.of("alpha") == "Everyone in alpha"


async def test_writing_reaches_the_seat_and_an_answer_settles_the_question(
    actions: Actions,
) -> None:
    await _agent(actions, "agent:aaaa1111")
    seat = (await ensure_seat(actions, handle="ada", house="alpha", source="test"))["seat_id"]
    await bind_holder(actions, seat_id=seat, agent_id="agent:aaaa1111", source="test")
    asked = await _to_me(actions, "agent:aaaa1111", "Green?", grade="ask")

    assert (await M.write(actions.pool, "Start on the door", to=seat))[0]
    assert (await M.write(actions.pool, "Yes, green", exchange=asked))[0]

    sent = await actions.pool.fetch(
        "SELECT body, to_agent FROM fleet_messages WHERE from_agent = 'operator' ORDER BY id")
    assert [r["body"] for r in sent] == ["Start on the door", "Yes, green"]
    assert all(r["to_agent"] for r in sent)
    assert (await _list(actions))["waiting"] == 0


async def test_writing_says_why_it_cannot(actions: Actions) -> None:
    job = await _to_me(actions, "cron:at_home", "Plug the drive in", grade="ask")
    for given, why in (({"to": "seat:nobody"}, "no such agent"), ({}, "who it is for"),
                       ({"exchange": job}, "cannot read an answer"),
                       ({"exchange": 999_999}, "cannot read an answer")):
        ok, said = await M.write(actions.pool, "hello", **given)  # type: ignore[arg-type]
        assert not ok and why in said
    assert not (await M.write(actions.pool, "  ", exchange=job))[0]
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM fleet_messages WHERE from_agent='operator'") == 0


async def test_finding_takes_the_words_as_typed_and_pages_do_not_overlap(
    actions: Actions,
) -> None:
    await _agent(actions, "agent:aaaa1111")
    ids = [await _to_me(actions, "agent:aaaa1111", f"note {n} is 5{'%' if n == 3 else '0'} done")
           for n in range(5)]

    assert [i["id"] for i in (await _list(actions, q="5% done"))["items"]] == [ids[3]]
    one = await _list(actions, limit=3)
    two = await _list(actions, limit=3, before=one["older"])
    assert [i["id"] for i in one["items"] + two["items"]] == ids[::-1] and two["older"] is None


async def test_only_this_console_on_this_machine_may_read_or_write(actions: Actions) -> None:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = "http://127.0.0.1:8011"

    async def go(host: str, method: str, path: str, **more: Any) -> int:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=here) as c:
            return (await c.request(method, path, **more)).status_code

    writes = (("/messages/send", {"text": "hi", "to": "seat:x"}),
              ("/messages/done", {"exchanges": [1]}))
    for path in ("/messages", "/messages/people", "/messages/1"):
        assert await go("127.0.0.1", "GET", path) in (200, 404)
        assert await go("10.0.0.9", "GET", path) == 403
        assert await go("127.0.0.1", "GET", path,
                        headers={"sec-fetch-site": "cross-site"}) == 403
    for path, body in writes:
        assert await go("127.0.0.1", "POST", path, json=body) == 200
        assert await go("10.0.0.9", "POST", path, json=body) == 403
        assert await go("127.0.0.1", "POST", path, json=body,
                        headers={"origin": "https://evil.example"}) == 403


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_what_is_in_a_message_is_shown_and_never_run() -> None:
    bad = "<img src=x onerror=alert(1)>"
    row = {"id": 7, "people": [bad], "last_from": bad, "text": bad, "project": bad,
           "at": "2026-12-23T12:00:00Z", "count": 1, "waiting": 1, "asks": True}
    words = {"id": 7, "from": bad, "to": bad, "you": False, "at": row["at"], "text": bad,
             "asks": True, "waiting": True}
    about = {"people": [bad], "waiting": 1, "can": ["reply"], "items": [words], "older": None}
    script = (f"const m=require({json.dumps(str(_STATIC / 'mail.js'))});"
              f"globalThis.marked=require({json.dumps(str(_STATIC / 'vendor/marked.min.js'))});"
              f"const mail={{items:[{json.dumps(row)}],open:7,about:{json.dumps(about)},"
              f"drafts:{{7:{json.dumps('</textarea>' + bad)}}},writing:false}};"
              "process.stdout.write(m.mailListHtml(mail,0)+m.mailHeadHtml(mail)"
              "+m.mailBodyHtml(mail.about,0)+m.mailBoxHtml(mail))")
    assert _NODE is not None
    html = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=30,
                          check=True).stdout
    assert "Needs you" in html and "<img" not in html and html.count("</textarea>") == 1


@pytest.mark.skipif(_NODE is None, reason="node is not installed")
def test_the_first_line_of_a_long_message_is_whole_sentences_never_a_list_number() -> None:
    whole = ("Next two, both in your own folder from main: (1) the talk names, (2) the rail. "
             "More words follow.")
    fits = "Your reading was right. The rest is for Bo to check on the harbor side."
    long = "A long one " * 20
    texts = [whole, f"{fits} {long}ends here.", "From Ada to Bo: Short one. Second one here.",
             "Just one word", f"The first is short. {long}ends here. Choose one and say why."]
    script = (f"globalThis.lineTitle=require({json.dumps(str(_STATIC / 'titles.js'))}).lineTitle;"
              f"const m=require({json.dumps(str(_STATIC / 'messages.js'))});"
              f"const t={json.dumps(texts)};"
              "process.stdout.write(JSON.stringify(t.map(x=>m.msgsPiece(x,160))))")
    assert _NODE is not None
    got = json.loads(subprocess.run([_NODE, "-e", script], capture_output=True, text=True,
                                    timeout=30, check=True).stdout)
    # a sentence that does not fit ends it: none after it is joined on
    assert got == [whole, fits, "Short one. Second one here.", "Just one word",
                   "The first is short."]
