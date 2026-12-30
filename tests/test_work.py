# ruff: noqa: E501
"""The Work page: every open thread in exactly one pile, by rules alone; and the acts, which
write as the operator, never touch what they were not asked to, and can be undone."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.orchestrator import work
from src.orchestrator.capture import open_thread, resolve_thread

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
NAMES = {"seat:aaaa1111": "ada", "ada": "ada", "seat:bbbb2222": "bo", "bo": "bo"}


def _row(**kw: Any) -> dict[str, Any]:
    return {"created_at": NOW - timedelta(days=5), "touched": NOW - timedelta(days=5),
            "summary": "Do a thing", "owner": "", "answered": False, "twin_closed": False,
            **kw}


@pytest.mark.parametrize("row,pile", [
    (_row(answered=True, owner="ada"), "finished"),
    (_row(answered=True, owner="operator"), "yours"),  # a linked decision never hides your work
    (_row(twin_closed=True), "finished"),
    (_row(retracted="true"), "finished"),
    (_row(owner="operator"), "yours"),
    (_row(owner="ada", summary="OPERATOR TESTS owed after the deploy"), "yours"),
    (_row(owner="ada", summary="Operator answers owed before the next key work"), "yours"),
    (_row(owner="seat:aaaa1111", touched=NOW - timedelta(hours=3)), "working"),
    (_row(owner="seat:aaaa1111", touched=NOW - timedelta(days=9)), "waiting"),
    (_row(owner="seat:bbbb2222"), "waiting"),
    (_row(owner="somebody"), "waiting"),
    (_row(owner="", touched=NOW - timedelta(days=3)), "waiting"),
    (_row(owner="", touched=NOW - timedelta(days=45)), "old"),
    (_row(owner="ada", deferred="2027-01-10"), "waiting"),
    (_row(owner="operator", touched=NOW - timedelta(days=70), kind="task"), "old"),
    (_row(owner="seat:bbbb2222", touched=NOW - timedelta(days=70), kind="task"), "old"),
    (_row(owner="seat:aaaa1111", touched=NOW - timedelta(days=70), kind="task"), "waiting"),
    (_row(owner="operator", touched=NOW - timedelta(days=70), kind="question"), "yours"),
    (_row(owner="seat:bbbb2222", touched=NOW - timedelta(days=70), kind="obligation"),
     "waiting"),
    (_row(owner="operator", summary="EPIC (deferred by the operator): auto mixing"), "waiting"),
    (_row(owner="operator", summary="PARKED, PERSONAL: move the passwords"), "waiting"),
    # what the operator asked for is a report, not a question to the operator
    (_row(owner="ada", summary="Operator 2026-12-26: a report of what was asked"), "waiting"),
    (_row(owner="ada", summary="Operator asked to measure first"), "waiting"),
    (_row(owner="ada", summary="Operator: choose the colour"), "yours"),
])
def test_each_thread_lands_in_one_pile(row: dict[str, Any], pile: str) -> None:
    got, why = work.pile_of(row, NAMES, {"ada"}, NOW)
    assert got == pile and why and "  " not in why


def test_a_word_about_the_operator_is_not_a_request() -> None:
    row = _row(owner="ada", summary="Fixed the operator console layout")
    assert work.pile_of(row, NAMES, set(), NOW)[0] == "waiting"


async def _open(actions: Actions, text: str, owner: str | None, repo: str = "p1") -> str:
    return str(await open_thread(actions, text, repo=repo, kind="task", owner=owner,
                                 source="agent:test"))


async def test_the_page_counts_piles_projects_and_pages(actions: Actions) -> None:
    mine = await _open(actions, "The operator must pick the paint colour for the shed", "operator")
    await _open(actions, "Somebody should sweep the dock this week", "ghost-owner", repo="p2")
    done = await _open(actions, "Settle the drain question for the yard", None)
    page = await work.read_work(actions.pool, now=datetime.now(UTC) + timedelta(days=40))
    keys = {i["id"]: i for i in page["items"]}
    assert keys[mine]["pile"] == "yours" and keys[mine]["who"] == "You"
    assert keys[mine]["can"][0] == "answer" and keys[mine]["project"] == "p1"
    assert sum(p["count"] for p in page["piles"]) == len(page["items"]) == len(keys)
    assert {p["name"] for p in page["projects"]} >= {"p1", "p2"}
    assert keys[done]["pile"] == "old"
    only = await work.read_work(actions.pool, project="p2", pile="waiting", limit=1)
    assert [i["project"] for i in only["items"]] == ["p2"] and only["older"] is None
    yours = await work.read_work(actions.pool, who="you")
    assert [i["id"] for i in yours["items"]] == [mine]
    assert sum(p["count"] for p in yours["piles"]) == 1
    two = await work.read_work(actions.pool, limit=1)
    assert len(two["items"]) == 1 and two["older"] == "1"
    assert (await work.read_work(actions.pool, limit=1, before=two["older"]))["items"] != two[
        "items"]


async def test_close_gives_a_reason_and_reopen_undoes_it(actions: Actions) -> None:
    tid = await _open(actions, "Water the tomatoes before the heatwave", "operator")
    out = await work.act(actions.pool, [tid, "not-an-id"], "close", text="Done by hand")
    assert out["done"] == [tid] and out["failed"][0]["why"] == "There is no such thread."
    gone = await work.read_work(actions.pool)
    assert tid not in {i["id"] for i in gone["items"]}
    saw = await actions.pool.fetchrow(
        "SELECT a.value #>> '{}' AS because, a.source_id FROM current_assertions a "
        "WHERE a.object_id=$1::uuid AND a.name='resolved_because'", tid)
    assert saw["because"] == "Closed by the operator. Done by hand"
    back = await work.act(actions.pool, [tid], "reopen", text="It came back")
    assert back["done"] == [tid]
    # nothing still says it was closed: no closing link, and the close's reason is blank
    assert not await actions.pool.fetchval(
        "SELECT count(*) FROM links WHERE from_id=$1::uuid AND type='closed_by' "
        "AND (valid_until IS NULL OR valid_until > now())", tid)
    assert not await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1::uuid "
        "AND a.name IN ('resolved_because','resolved_in') AND a.value #>> '{}' <> '' LIMIT 1",
        tid)
    from src.orchestrator.thread_closure import thread_closure_status
    row = (await thread_closure_status(actions.pool, thread_ids=[uuid.UUID(tid)]))[0]
    assert not row["closed_by_topology"] and row["property_status"] == "open"
    again = await work.read_work(actions.pool)
    assert tid in {i["id"] for i in again["items"]}


async def test_give_keep_and_answer(actions: Actions) -> None:
    tid = await _open(actions, "Pick the sprinkler schedule for the lawn", "operator")
    unnamed = await work.act(actions.pool, [tid], "give")
    assert unnamed["failed"][0]["why"] == "Say who it goes to."
    assert (await work.act(actions.pool, [tid], "give", to="p1"))["done"] == [tid]
    item = next(i for i in (await work.read_work(actions.pool))["items"] if i["id"] == tid)
    assert item["who"] == "P1" and item["pile"] != "yours"
    assert (await work.act(actions.pool, [tid], "keep"))["done"] == [tid]
    assert (await work.act(actions.pool, [tid], "answer"))["failed"][0]["why"].startswith("Write")
    told = await work.act(actions.pool, [tid], "answer", text="Yes, mornings")
    # nobody by that name can be mailed: the answer is kept on the thread and the page is told
    assert told["done"] == [tid] and told["notes"] == {tid: "Noted, but nobody could be told."}
    assert (await work.act(actions.pool, [tid], "wave"))["done"] == []
    # an answer on a thread the operator owns closes it
    mine = await _open(actions, "Choose a name for the new boat", "operator")
    assert (await work.act(actions.pool, [mine], "answer", text="Marigold"))["done"] == [mine]
    assert mine not in {i["id"] for i in (await work.read_work(actions.pool))["items"]}


async def test_a_closed_thread_stays_closed_until_reopened(actions: Actions) -> None:
    tid = await _open(actions, "Mend the fence by the gate", "operator")
    await resolve_thread(actions, tid, because="done", source="agent:test")
    assert tid not in {i["id"] for i in (await work.read_work(actions.pool))["items"]}


async def test_only_this_console_may_act_and_bad_piles_are_refused(
    actions: Actions,
) -> None:
    from src.api.app import create_app, get_pool

    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    tid = await _open(actions, "Order more compost for spring", "operator")
    here, typed = "http://127.0.0.1:8011", {"content-type": "application/json"}
    body = json.dumps({"ids": [tid], "act": "keep"})

    async def call(method: str, path: str, host: str = "127.0.0.1", **kw: Any) -> httpx.Response:
        async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(host, 5)), base_url=here) as c:
            return await c.request(method, path, **kw)

    assert (await call("POST", "/work/act", content=body, headers=typed)).json()["done"] == [tid]
    assert (await call("POST", "/work/act", content=body, headers=typed,
                       host="10.0.0.9")).status_code == 403
    assert (await call("POST", "/work/act", content=body, headers={
        **typed, "origin": "https://evil.example"})).status_code == 403
    assert (await call("GET", "/work?pile=nonsense")).status_code == 400
    assert (await call("GET", "/work?pile=yours&limit=5")).status_code == 200
    # what is on these pages is private: another host, origin or site is refused
    for path in ("/work", "/home"):
        assert (await call("GET", path, host="10.0.0.9")).status_code == 403
        assert (await call("GET", path, headers={"origin": "https://evil.example"})
                ).status_code == 403
        assert (await call("GET", path, headers={"sec-fetch-site": "cross-site"})
                ).status_code == 403


async def test_a_withdrawn_thread_is_read_as_finished(actions: Actions) -> None:
    tid = await _open(actions, "Sort out the old shed roof plan", "operator")
    await actions.assert_property(uuid.UUID(tid), "retracted", "true", "agent:test",
                                  datetime.now(UTC), 0.9, evidence_class="SELF_DECLARED")
    item = next(i for i in (await work.read_work(actions.pool))["items"] if i["id"] == tid)
    assert item["pile"] == "finished" and item["why"] == "It was withdrawn."


async def test_give_refuses_an_owner_that_does_not_exist(actions: Actions) -> None:
    tid = await _open(actions, "Paint the garden gate before May", "operator")
    for bad in ("ghost-nobody", "x" * 100, "two\nlines", "<script>"):
        out = await work.act(actions.pool, [tid], "give", to=bad)
        assert out["done"] == [] and out["failed"][0]["why"], bad
    assert "ghost-nobody" in (await work.act(
        actions.pool, [tid], "give", to="ghost-nobody"))["failed"][0]["why"]
    assert (await work.act(actions.pool, [tid], "give", to="p1"))["done"] == [tid]
    assert (await work.act(actions.pool, [tid], "give", to="operator"))["done"] == [tid]


async def test_one_thread_spelt_two_ways_is_acted_on_once(actions: Actions) -> None:
    tid = await _open(actions, "Book the van for the move", "operator")
    out = await work.act(actions.pool, [tid, tid.upper(), tid.replace("-", "")], "keep")
    assert out["done"] == [tid] and out["failed"] == []


async def test_an_automatic_writer_does_not_move_a_thread_in_work(actions: Actions) -> None:
    """The landing auditor writes to its audit threads on every pass, so they topped the newest
    activity. What a person or an agent did is activity; what an automatic writer wrote is not."""
    tid = await _open(actions, "LANDING AUDIT: branch x", "operator")
    quiet = await _open(actions, "A thread nobody touches", "operator")
    when = datetime.now(UTC)
    before = (await work.read_work(actions.pool, pile="yours", limit=50))["items"]
    first = {i["id"]: i["touched"] for i in before}
    for source in ("landing-auditor", "half-heal-detect", "cron:obligation_hygiene_heartbeat",
                   "migration:0060_classification_laws", "x-auditor"):
        await actions.assert_property(uuid.UUID(tid), "stale_after", "2030-01-01", source,
                                      when + timedelta(hours=1), 0.9)
    after = (await work.read_work(actions.pool, pile="yours", limit=50))["items"]
    now_touched = {i["id"]: i["touched"] for i in after}
    assert now_touched[tid] == first[tid]                  # the auditor moved nothing
    # a person or an agent writing does move it
    await actions.assert_property(uuid.UUID(quiet), "kind", "question", "agent:test",
                                  when + timedelta(hours=2), 0.9)
    moved = {i["id"]: i["touched"] for i in
             (await work.read_work(actions.pool, pile="yours", limit=50))["items"]}
    assert moved[quiet] > first[quiet]


# nine summaries as writers put them, names and projects made up: three report what was asked or approved by the operator,
# six call on the operator
_REPORTS = ["Operator 2026-12-26: 'faster loading between pages'. Pat owns it",
            "Operator (2026-12-22): a freeze watched in real time feels like a bug; it needs colour",
            "Operator approvals of 2026-12-16 to execute (decision 1a2b3c4d): (1) migration 0017 then 0018"]
_ASKS = ["Operator's pick on the word timer: pay for the paid model or go on with the free one",
         "OPERATOR owed: try the redesign on localhost (desktop and phone) and give the word to deploy it",
         "OPERATOR TESTS owed (now on PRODUCTION; deployed since 2026-11-25) for the work of 2026-11-19",
         "Operator answers owed before the next mixing work: (1) snap at settle or glide back",
         "OPERATOR TESTS owed (2026-11-10, after next deploy): quantize against a playing deck",
         "the design: operator answers needed on spec open questions before any dispatch"]


@pytest.mark.parametrize("summary", _REPORTS)
def test_a_report_of_what_the_operator_said_is_not_a_call_on_the_operator(summary: str) -> None:
    assert work.pile_of(_row(owner="ada", summary=summary), NAMES, set(), NOW)[0] == "waiting"
    assert work.calls_on_operator(summary, "ada") is False


@pytest.mark.parametrize("summary", _ASKS)
def test_a_call_on_the_operator_still_reaches_them_and_a_new_one_is_told_how_to_be_put(summary: str) -> None:
    assert work.pile_of(_row(owner="ada", summary=summary), NAMES, set(), NOW)[0] == "yours"
    assert work.calls_on_operator(summary, "ada") is True and work.calls_on_operator(summary, "operator") is False


def test_the_login_of_this_computer_counts_as_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    import getpass

    from src.orchestrator.work import calls_on_operator

    monkeypatch.setattr(getpass, "getuser", lambda: "pat")
    assert calls_on_operator("Pick the colour of the door", "pat") is False   # theirs already
    assert calls_on_operator("Pat: pick the colour of the door", "agent:ada") is True
    assert calls_on_operator("Pick the colour of the door", "agent:ada") is False
    assert calls_on_operator("Operator: pick the colour of the door", "agent:ada") is True
    monkeypatch.setattr(getpass, "getuser", lambda: "sam")
    assert calls_on_operator("Pat: pick the colour of the door", "agent:ada") is False
    for said in ("Operator approved on 29 December: a line whenever a door is painted", "Operator, 29 December: 'show the whole yard'",
                 "Operator on 29 December: no door is painted twice"):
        assert calls_on_operator(said, "agent:ada") is False, said      # a report, not a request
