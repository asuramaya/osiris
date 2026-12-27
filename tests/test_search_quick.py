"""The search while somebody types: the last word may be unfinished, the answer is ready within the
time between two keys, and the full search comes after the typing rests and only adds."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.actions.core import Actions
from src.api.app import create_app
from src.orchestrator import messages, search_quick
from src.orchestrator.capture import record_decision

from tests.test_navigation_ui import (  # noqa: F401
    _console,
    _run,
    _type,
    _until,
    chromium_available,
)


@pytest_asyncio.fixture
async def client(actions: Actions) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(actions.pool)
    app.state.pool = actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
                                 base_url="http://127.0.0.1") as c:
        yield c


def test_only_the_last_word_may_be_unfinished_and_the_searchs_own_language_stays_as_it_is() -> None:
    assert search_quick.split("quokka rec") == ("quokka", "rec:*")
    assert search_quick.split("quo") == ("", "quo:*")
    for whole in ("qu", '"quokka rec"', "quokka OR rec", "quokka -rec", "quokka it's", ""):
        assert search_quick.split(whole) == (whole, None)


async def test_a_half_typed_word_is_found_and_nothing_is_written_into_the_log(
    actions: Actions, client: httpx.AsyncClient,
) -> None:
    did = await record_decision(actions, "We keep quokka records for a year", kind="ruling",
                                repo="p1")
    for q in ("quok", "quokka rec", "quokka records", '"quokka records"'):
        got = (await client.get("/search", params={"q": q, "quick": 1, "limit": 8})).json()
        assert [h["id"] for h in got["hits"]] == [str(did["id"] if isinstance(did, dict) else did)]
        hit = got["hits"][0]
        assert hit["type"] == "Decision" and hit["project"] == "p1" and hit["when"]
        assert hit["label"].startswith("We keep quokka records")
    for q in ("", "zzz", "the", "a:b & (c", "it's -"):
        got = await client.get("/search", params={"q": q, "quick": 1})
        assert got.status_code == 200 and got.json()["hits"] == [], q
    assert await actions.pool.fetchval("SELECT count(*) FROM search_log") == 0


async def test_only_so_many_matches_are_read_and_an_object_stands_once(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    for i in range(6):
        await record_decision(actions, f"Wombat burrow number {i}", kind="ruling", repo="p1",
                              rationale="A wombat digs.")
    got = await search_quick.quick_search(actions.pool, "wombat", 50)
    ids = [h["id"] for h in got["hits"]]
    assert len(ids) == len(set(ids)) >= 6
    monkeypatch.setattr(search_quick, "CONSIDERED", 2)
    assert 1 <= len((await search_quick.quick_search(actions.pool, "wombat", 50))["hits"]) <= 2


async def test_mail_is_found_new_or_old_as_the_three_lists_would_give_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    p, monkey = actions.pool, monkeypatch
    who = ["agent:aaaa0001", "agent:aaaa0002", "operator", "service:backup"]
    for i in range(60):
        root = await p.fetchval(
            "INSERT INTO fleet_messages (from_agent, from_project, to_agent, to_project, body, "
            "grade) VALUES ($1, 'p1', $2, $3, $4, 'fyi') RETURNING id", who[i % 4],
            None if i % 5 == 0 else who[(i + 1) % 2], "operator" if i % 5 == 0 else None,
            f"Message {i} about {'50% of ' if i % 7 == 0 else ''}{'zebra' if i % 9 == 0 else 'x'}")
        if i % 3 == 0:
            await p.execute(
                "INSERT INTO fleet_messages (from_agent, from_project, to_agent, body, thread_id, "
                "grade) VALUES ($1, 'p2', $2, 'An answer', $3, 'fyi')",
                who[(i + 1) % 2], who[i % 2], root)
    names = await messages.Names().load(p)
    for new, most in ((600, 40), (5, 40)):          # met among the newest, or looked up in all
        monkey.setattr(messages, "_FIND_NEW", new)
        monkey.setattr(messages, "_FIND_HITS", most)
        for q in ("zebra", "50% of", "answer", "nowhere"):
            seen = {}
            for which in messages.LISTS:
                for m in (await messages.list_exchanges(p, names, which=which, q=q))["items"]:
                    seen[m["id"]] = {k: m[k] for k in ("id", "text", "people", "project", "at")}
            want = sorted(seen.values(), key=lambda m: m["at"], reverse=True)[:6]
            assert await messages.find_exchanges(p, names, q, limit=6) == want, (new, q)
    assert await messages.find_exchanges(p, names, "  ") == []
    # a program's message to the operator without a grade stands in none of the lists: found too
    await p.execute("INSERT INTO fleet_messages (from_agent, to_project, body) "
                    "VALUES ('service:backup', 'operator', 'An ibex on the roof')")
    assert [m["text"] for m in await messages.find_exchanges(p, names, "ibex")] == [
        "An ibex on the roof"]


async def test_the_mails_words_stand_in_an_index_and_a_broken_one_is_made_again(
    actions: Actions, pg_dsn: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from alembic import command
    from alembic.config import Config

    p = actions.pool
    how = ("SELECT i.indisvalid AS good, pg_get_indexdef(i.indexrelid) AS made FROM pg_index i "
           "WHERE i.indexrelid = to_regclass('fleet_messages_words')")
    row = await p.fetchrow(how)
    assert row and row["good"] and "gin_trgm_ops" in row["made"]
    # what a build that was broken off leaves behind: the name is there, the index is not valid
    await p.execute("UPDATE pg_index SET indisvalid = false "
                    "WHERE indexrelid = 'fleet_messages_words'::regclass")
    await p.execute("UPDATE alembic_version SET version_num = '0090'")
    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    await asyncio.to_thread(command.upgrade, Config("alembic.ini"), "0091")
    row = await p.fetchrow(how)
    assert row and row["good"] and "gin_trgm_ops" in row["made"]


def test_each_answer_is_shown_when_it_comes_and_the_full_search_only_adds(
    chromium_available: bool,  # noqa: F811
) -> None:
    def hit(i: str, text: str) -> dict[str, Any]:
        return {"id": i, "type": "Commit", "canonical": f"commit:{i}", "label": text,
                "label_source": "summary", "snippet": text}

    async def go() -> dict[str, Any]:
        from playwright.async_api import async_playwright
        asked: list[str] = []
        typed = asyncio.Event()     # the full search of the misspelt word is held until then

        async def search(r: Any) -> None:
            url = r.request.url
            asked.append("quick" if "quick=1" in url else "full")
            quick = "quick=1" in url
            hits = [hit("a", "Logs one")] if quick else [hit("b", "Logs two"), hit("a", "Logs one")]
            if "lgos" in url:
                if not quick:
                    await typed.wait()
                hits = [] if quick else [hit("c", "Logs by a misspelt word")]
            await r.fulfill(status=200, content_type="application/json",
                            body=json.dumps({"hits": hits}))

        async def find(r: Any) -> None:
            asked.append("find")
            await asyncio.sleep(0.4)
            await r.fulfill(status=200, content_type="application/json", body=json.dumps(
                {"threads": [], "decisions": [], "messages": []}))
        async with async_playwright() as p:
            browser, page, errors = await _console(p, 1500, [])
            await page.route("**/search?**", search)
            await page.route("**/find?**", find)
            rows = "OMNI_ITEMS.map(i => i.label).filter(l => l.startsWith('Logs'))"
            out: dict[str, Any] = {}
            await page.evaluate("""() => { window.took = 0; const t0 = performance.now();
              const said = () => document.getElementById('omni-list').textContent;
              const see = () => { if (said().includes('Logs one'))
                window.took = performance.now() - t0; else requestAnimationFrame(see); };
              const i = document.getElementById('search'); i.focus(); i.value = 'log';
              handleOmniSearchInput('log'); i.value = 'logs';
              handleOmniSearchInput('logs'); see(); }""")
            await _until(page, "window.took > 0")
            out["first"] = [await page.evaluate(rows), await page.evaluate("OMNI_PENDING"),
                            await page.evaluate("Math.round(window.took)"), list(asked)]
            await _until(page, f"{rows}.length === 2 && !OMNI_PENDING")
            out["then"] = [await page.evaluate(rows), await page.evaluate("OMNI_PENDING"),
                           list(asked)]
            asked.clear()
            await _type(page, "lgos")
            for _ in range(400):
                if {"quick", "find", "full"} <= set(asked):
                    break
                await page.wait_for_timeout(25)
            await page.wait_for_timeout(500)    # the find has answered, with nothing
            out["waits"] = [await page.evaluate("OMNI_PENDING"), list(asked)]
            typed.set()
            await _until(page, f"{rows}.length === 1 && !OMNI_PENDING")
            out["typo"] = await page.evaluate(rows)
            asked.clear()
            await page.evaluate("(handleOmniSearchInput('logs'), handleOmniSearchInput(''))")
            await page.wait_for_timeout(700)
            out["closed"] = list(asked)
            out["errors"] = errors
            await browser.close()
            return out

    if not chromium_available:
        pytest.skip("no browser")
    got = _run(go())
    assert not got["errors"], got["errors"]
    # the quick answer stands while the other is still read, and nothing asked the full one yet
    assert got["first"][:2] == [["Logs one"], True] and "full" not in got["first"][3], got
    assert got["first"][2] < 1000, got
    # what only the full search found is added below; nothing above it moved
    assert got["then"][:2] == [["Logs one", "Logs two"], False], got
    assert got["then"][2].count("full") == 1
    assert got["waits"][0] is True and got["typo"] == ["Logs by a misspelt word"], got
    assert got["closed"] == []                # a search that was cleared asks nothing more
