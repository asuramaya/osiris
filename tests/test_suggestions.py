"""Filing suggestions and possible duplicates as two folded rows of Needs you: one each, listed
but not in the count, children opening in place, Later per child, and nothing ever
judged by reading."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator import later, needs, suggestions

from tests.test_proposal_queue import _mint, _propose


async def _none(_pool: Any, **_: Any) -> dict[str, Any]:
    return {"items": [], "needs_you": []}


def test_a_note_says_what_is_filed_where_and_why_in_one_plain_sentence() -> None:
    base = {"type": "Practice", "title": "Always run the tests", "target": "osiris",
            "link": "in_repo", "signal": "It was written in nine osiris threads"}
    assert suggestions.note_sentence(base) == (
        "File practice “Always run the tests” under the project osiris, because it was written "
        "in nine osiris threads.")
    assert suggestions.note_sentence({**base, "signal": ""}).endswith("osiris.")
    new = suggestions.note_sentence({**base, "target": "(new)", "link": "create"})
    assert new.startswith("Add practice “Always run the tests” as a new record")
    other = suggestions.note_sentence({**base, "link": "part_of_thing"})
    assert "part of thing osiris" in other and "in_repo" not in suggestions.note_sentence(base)
    assert suggestions.stands_words(0) == "It stands until the end of today."
    assert suggestions.stands_words(1) == "It stands for 1 more day."
    assert suggestions.stands_words(6) == "It stands for 6 more days."


def test_one_folded_row_per_kind_and_none_when_nothing_waits() -> None:
    assert suggestions.folded("note", []) is None
    one = suggestions.folded("note", [{"id": "a"}])
    assert one and one["title"] == "1 note to file" and one["source"] == "notes"
    many = suggestions.folded("duplicate", [{"id": "a"}, {"id": "b"}, {"id": "c"}])
    assert many and many["title"] == "3 possible duplicates" and many["folded"] is True
    assert many["default_owner"] is False and len(many["children"]) == 3


async def _seed(actions: Actions) -> tuple[int, int]:
    await _propose(actions, "Always run the tests", "osiris")
    await _propose(actions, "Keep the commit small", "monsterhouse")
    a = await _mint(actions, "Practice", "practice:twin-a", "Run tests")
    b = await _mint(actions, "Practice", "practice:twin-b", "Run the tests")
    pa = await _mint(actions, "Person", "person:ada-one", "Ada Lovelace")
    pb = await _mint(actions, "Person", "person:ada-two", "A. Lovelace")
    ids = []
    for x, y in ((a, b), (pa, pb)):
        x, y = sorted((x, y), key=str)                # the table wants the smaller id first
        ids.append(await actions.pool.fetchval(
            "INSERT INTO merge_candidates (a_id, b_id, score, reasons) "
            "VALUES ($1,$2,0.9,'{}'::jsonb) RETURNING id", x, y))
    return int(ids[0]), int(ids[1])


async def test_the_two_rows_are_listed_not_counted_open_into_children_and_judge_nothing(
        actions: Actions) -> None:
    await _seed(actions)
    out = await needs.read_needs(actions.pool, home=_none, work=_none)
    rows = {e["source"]: e for e in out["items"] if e.get("folded")}
    assert rows["notes"]["title"] == "2 notes to file"
    assert rows["duplicates"]["title"] == "2 possible duplicates"
    assert out["made_of"]["notes to file"] == 1 and out["made_of"]["possible duplicates"] == 1
    assert out["needs_you"] == 0                 # a program found these, so they are not counted
    assert all(e["automatic"] is True and e["headline"] is None for e in rows.values())
    assert out["count"] == 2
    assert [e["source"] for e in out["items"]][-2:] == ["notes", "duplicates"]
    n0 = rows["notes"]["children"][0]
    assert n0["title"].startswith("File practice") and n0["stands"].startswith("It stands")
    assert {c["a"]["kind"] for c in rows["duplicates"]["children"]} == {"practice", "person"}
    person = next(c for c in rows["duplicates"]["children"] if c["person"])
    assert person["a"]["type"] == "Person"
    # reading judged nothing: every note is still proposed, every pair still unresolved
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM merge_candidates WHERE resolved IS NOT NULL") == 0
    assert len(suggestions_pending := await suggestions.read_notes(actions.pool)) == 2
    assert suggestions_pending[0]["id"].startswith("proposal:")
    assert len(needs.flat(out)) == 2 + 2 + 2


async def test_a_child_put_off_leaves_its_row_and_comes_back_and_the_last_one_takes_the_row(
        actions: Actions) -> None:
    await _seed(actions)
    first = await needs.read_needs(actions.pool, home=_none, work=_none)
    kids = next(e for e in first["items"] if e.get("source") == "notes")["children"]
    got = await later.put_off(actions.pool, [kids[0]], kind="change", tz_name="UTC")
    assert got["done"] == [f"note:{kids[0]['id']}"]
    one = await needs.read_needs(actions.pool, home=_none, work=_none)
    row = next(e for e in one["items"] if e.get("source") == "notes")
    assert row["title"] == "1 note to file" and one["needs_you"] == 0
    assert one["put_off_count"] == 1 and one["put_off"][0]["source"] == "note"
    await later.put_off(actions.pool, [row["children"][0]], kind="change", tz_name="UTC")
    none = await needs.read_needs(actions.pool, home=_none, work=_none)
    assert all(e.get("source") != "notes" for e in none["items"])
    assert [e["source"] for e in none["items"]] == ["duplicates"]         # the duplicates remain
    assert none["needs_you"] == 0 and none["put_off_count"] == 2
    await later.bring_back(actions.pool, [f"note:{k['id']}" for k in kids])
    back = await needs.read_needs(actions.pool, home=_none, work=_none)
    again = next(e for e in back["items"] if e.get("source") == "notes")
    assert again["title"] == "2 notes to file"
    assert back["needs_you"] == 0 and back["count"] == 2


async def test_the_later_route_finds_a_note_among_the_children(actions: Actions) -> None:
    await _seed(actions)
    kid = next(c for e in (await needs.read_needs(actions.pool, home=_none, work=_none))["items"]
               if e.get("source") == "notes" for c in e["children"])
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011", timeout=60) as c:
        body = {"items": [{"source": "note", "id": kid["id"]}], "when": "tomorrow", "tz": "UTC"}
        ok = await c.post("/needs/later", json=body, headers={"host": "127.0.0.1:8011"})
        gone = await c.post("/needs/later", json={**body, "items": [
            {"source": "note", "id": "proposal:nope"}]}, headers={"host": "127.0.0.1:8011"})
    assert ok.json()["done"] == [f"note:{kid['id']}"]
    assert ok.json()["words"] == "until tomorrow 9:00"
    assert gone.json()["failed"][0]["why"] == "That is not on the list any more."


async def test_one_kind_that_cannot_be_read_leaves_the_other_and_the_rest(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    await _seed(actions)

    async def broken(_pool: Any) -> list[dict[str, Any]]:
        raise RuntimeError("the queue is unreadable")

    monkeypatch.setattr(suggestions, "read_notes", broken)
    out = await needs.read_needs(actions.pool, home=_none, work=_none)
    assert [e["source"] for e in out["items"]] == ["duplicates"] and out["needs_you"] == 0


async def test_folded_rows_offer_no_you_decide_and_stand_after_the_questions(
        actions: Actions) -> None:
    await _seed(actions)

    async def home(_pool: Any, **_: Any) -> dict[str, Any]:
        return {"older_requests": 0, "needs_you": [
            {"kind": "request", "label": "Decide", "id": 5, "from": "a sender", "title": "Which?",
             "text": "Blue or green", "project": "p", "at": datetime.now(UTC).isoformat(),
             "can": ["answer"]}]}

    out = await needs.read_needs(actions.pool, home=home, work=_none)
    assert [e["source"] for e in out["items"]] == ["request", "notes", "duplicates"]
    assert out["needs_you"] == 1                 # the question alone
    assert all(e["decide"]["ok"] is False for e in out["items"] if e.get("folded"))


async def test_a_request_handed_back_is_listed_once_however_many_rows_are_folded(
        actions: Actions) -> None:
    await _seed(actions)
    oid = await actions.create_or_find_object("Postponement", "postponement:request:99", "k")
    for name, value in (("act", "you_decide"), ("state", "handed"), ("title", "Which colour?"),
                        ("handed_at", datetime.now(UTC).isoformat())):
        await actions.assert_property(oid, name, value, "analyst:operator", datetime.now(UTC),
                                      1.0, evidence_class="self_declared")
    out = await needs.read_needs(actions.pool, home=_none, work=_none)
    assert [e["id"] for e in out["put_off"] if e["source"] == "request"] == ["99"]
    assert out["put_off_count"] == 1


def test_the_reason_is_said_in_words_never_as_the_miners_code() -> None:
    base = {"title": "Keep it small", "type": "Decision", "target": "osiris", "link": "in_repo"}
    said = suggestions.note_sentence({**base, "signal": "dominance"})
    assert said.endswith("osiris, because it names that project far more often than any other.")
    by_author = suggestions.note_sentence({**base, "signal": "author_tiebreak"})
    assert "works on that project" in by_author
    assert suggestions.note_sentence({**base, "signal": "some_code"}).endswith("osiris.")


async def _agent(actions: Actions, canonical: str, *, handle: str | None = None,
                 project: str = "monsterhouse", model: str = "claude-opus-5",
                 seat: str | None = None, wrote: int = 0) -> Any:
    now = datetime.now(UTC)
    oid = await actions.create_or_find_object("Agent", canonical, canonical)
    for name, value in (("project", project), ("source_model", model),
                        ("cwd", "/home/u/code/dustin")) + ((("handle", handle),) if handle else ()):
        await actions.assert_property(oid, name, value, canonical, now, 0.9,
                                      evidence_class="self_declared")
    if seat:
        s = await actions.create_or_find_object("Seat", seat, seat)
        await actions.assert_property(s, "handle", seat.split(":")[1].title(), "test", now, 0.9,
                                      evidence_class="self_declared")
        await actions.create_link(oid, s, "holds", "test", now, 0.9, evidence_class="self_declared")
    other = await actions.create_or_find_object("Thread", f"thread:{canonical}-w", "w")
    for i in range(wrote):
        await actions.assert_property(other, f"note{i}", "x", canonical, now, 0.9,
                                      evidence_class="self_declared")
    return oid


async def _pair(actions: Actions, a: Any, b: Any, reasons: dict[str, Any], score: float) -> int:
    import json

    x, y = sorted((a, b), key=str)
    return int(await actions.pool.fetchval(
        "INSERT INTO merge_candidates (a_id, b_id, score, reasons) VALUES ($1,$2,$3,$4::jsonb) "
        "RETURNING id", x, y, score, json.dumps(reasons)))


async def test_each_side_says_whose_session_where_when_and_how_much_and_never_an_id(
        actions: Actions) -> None:
    seat = await _agent(actions, "agent:667ed448-ii", seat="seat:nebbercracker", wrote=3)
    anon = await _agent(actions, "agent:2618cd42-ii", model="claude-sonnet-5", wrote=0)
    await _pair(actions, seat, anon, {"kind": "agent-fold", "class": "view-alias",
                                      "dupe": "agent:2618cd42-ii", "into": "agent:667ed448-ii",
                                      "signals": ["no transcript for sid 2618cd42 anywhere"]}, 0.9)
    (dup,) = await suggestions.read_duplicates(actions.pool)
    sides = {s["facts"]["who"]: s for s in (dup["a"], dup["b"])}
    named = sides["Nebbercracker"]
    assert named["lines"][0] == "The seat Nebbercracker, project monsterhouse"
    assert named["lines"][1].startswith("Began ") and ", last active " in named["lines"][1]
    assert named["lines"][2] == "Wrote 3 things, on claude-opus-5"
    unnamed = next(s for s in (dup["a"], dup["b"]) if s is not named)
    assert unnamed["lines"][0] == "an unnamed claude-sonnet-5 session, project monsterhouse"
    assert unnamed["lines"][2] == "Wrote nothing of its own, on claude-sonnet-5"
    everything = str(dup)
    assert "agent:" not in everything and "2618cd42" not in everything.replace("signals", "")
    assert dup["title"] == "Nebbercracker and an unnamed claude-sonnet-5 session" or \
        dup["title"] == "an unnamed claude-sonnet-5 session and Nebbercracker"
    assert dup["group"] == "view" and dup["differs"] == ""       # they do not read the same


async def test_when_both_sides_read_the_same_it_says_what_differs(actions: Actions) -> None:
    one = await _agent(actions, "agent:aaaa0001-ii", model="claude-opus-5", wrote=1)
    two = await _agent(actions, "agent:aaaa0002-ii", model="claude-fable-5", wrote=9)
    await _pair(actions, one, two, {"kind": "agent-fold", "class": "view-alias",
                                    "dupe": "agent:aaaa0002-ii", "into": "agent:aaaa0001-ii",
                                    "signals": []}, 0.9)
    (dup,) = await suggestions.read_duplicates(actions.pool)
    assert dup["differs"].startswith("They read the same by name and project. They differ in ")
    assert "the model (claude-opus-5 and claude-fable-5)" in dup["differs"] or \
        "the model (claude-fable-5 and claude-opus-5)" in dup["differs"]
    assert "how much it wrote" in dup["differs"]
    assert "agent:" not in dup["differs"]


async def test_the_pairs_come_in_groups_by_their_reason_and_check_by_hand_says_what_to_check(
        actions: Actions) -> None:
    view1 = await _agent(actions, "agent:11110001-ii")
    view2 = await _agent(actions, "agent:11110002-ii")
    c1 = await _agent(actions, "agent:77afe60a")
    c2 = await _agent(actions, "agent:8ca6f89a-vii", handle="Nebbercracker",
                      seat="seat:nebbercracker")
    await _agent(actions, "agent:7806f810-iii", handle="Chowder")
    p1 = await _agent(actions, "agent:22220001-ii")
    p2 = await _agent(actions, "agent:22220002-xx", seat="seat:atlas")
    await _pair(actions, view1, view2, {"kind": "agent-fold", "class": "view-alias",
                "dupe": "agent:11110001-ii", "into": "agent:11110002-ii", "signals": []}, 0.9)
    await _pair(actions, c1, c2, {"kind": "agent-fold", "class": "charter-match",
                "dupe": "agent:77afe60a", "into": "agent:8ca6f89a-vii", "signals": [
                    "anonymous mount in room 'monsterhouse' — the charter names 2 souls for this "
                    "room [agent:7806f810 (governs), agent:8ca6f89a (governs)], presumed "
                    "agent:8ca6f89a-vii"]}, 0.6)
    await _pair(actions, p1, p2, {"kind": "agent-fold", "class": "charter-match",
                "dupe": "agent:22220001-ii", "into": "agent:22220002-xx", "signals": []}, 0.8)
    out = await suggestions.read_duplicates(actions.pool)
    assert [d["group"] for d in out] == ["view", "check", "probably"]
    check = out[1]["check"]
    assert "where these agents work: Chowder." in check or "Chowder, " in check
    assert check.startswith("It started in the folder code/dustin of the project monsterhouse")
    assert check.endswith("Check which of them it was; if none, it is not the same one.")
    assert "agent:" not in check and "7806f810" not in check
    assert out[0]["check"] == "" and out[2]["check"] == ""


async def test_the_names_of_all_agents_to_check_are_one_read_however_many_pairs_there_are(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each agent a pair listed was once read by itself, with a count of all it ever wrote."""
    from src.orchestrator import duplicate_words as dw

    for i, handle in enumerate(("Chowder", "Atlas", None)):
        await _agent(actions, f"agent:7806f81{i}", handle="An older name")
        await _agent(actions, f"agent:7806f81{i}-ii", handle=handle)
    # the root and one of its generations lead to the same agent: both are called by its name
    assert await dw.names_of(actions.pool, ["agent:7806f810", "agent:7806f810-ii"]) == {
        "agent:7806f810": "Chowder", "agent:7806f810-ii": "Chowder"}
    roster = "[agent:7806f810 (governs), agent:7806f811 (governs), agent:7806f812 (governs)]"
    for i in range(4):
        a = await _agent(actions, f"agent:3333000{i}")
        b = await _agent(actions, f"agent:4444000{i}")
        await _pair(actions, a, b, {
            "kind": "agent-fold", "class": "charter-match", "dupe": f"agent:3333000{i}",
            "into": f"agent:4444000{i}", "signals": [f"the charter names {roster}"]}, 0.6)
    asked = {"names": 0, "facts": 0}
    names, facts = dw.names_of, dw.agents

    async def count_names(*a: Any) -> dict[str, str]:
        asked["names"] += 1
        return await names(*a)

    async def count_facts(*a: Any) -> dict[str, dict[str, Any]]:
        asked["facts"] += 1
        return await facts(*a)

    monkeypatch.setattr(dw, "names_of", count_names)
    monkeypatch.setattr(dw, "agents", count_facts)
    out = await suggestions.read_duplicates(actions.pool)
    assert asked == {"names": 1, "facts": 1}
    assert len(out) == 4 and all(
        "work: Chowder, Atlas, an agent with no name." in d["check"] for d in out)


async def test_opening_one_row_never_reads_the_other(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    await _seed(actions)

    async def other(_pool: Any) -> list[dict[str, Any]]:
        raise AssertionError("the other row was read")

    with monkeypatch.context() as m:
        m.setattr(suggestions, "read_duplicates", other)
        assert len((await needs.read_folded(actions.pool, "notes"))["row"]["children"]) == 2
    monkeypatch.setattr(suggestions, "read_notes", other)
    assert len((await needs.read_folded(actions.pool, "duplicates"))["row"]["children"]) == 2


def test_an_internal_name_is_never_taken_for_a_plain_one() -> None:
    from src.orchestrator import duplicate_words as dw

    for text in ("agent:667ed448-ii", "seat:34f4e5fa", "claude in 667ed448", "repo:osiris",
                 "thread:abc123456789"):
        assert dw.is_internal(text), text
    for text in ("Nebbercracker", "an unnamed claude-sonnet-5 session", "imhotep",
                 "claude in imhotep"):
        assert not dw.is_internal(text), text
    side = dw.plain_side("x", "person", "dev:someone@example.com", "Person", None)
    assert side["label"] == "someone@example.com"
    assert dw.plain_side("x", "agent", "agent:667ed448-ii", "Agent", None)["label"] == \
        "an unnamed agent"


async def test_the_first_answer_has_the_two_rows_as_counts_and_the_words_come_when_opened(
        actions: Actions) -> None:
    """Cold, Needs you read 14 notes and 97 pairs with everybody's words (11.6 s in the operator's
    Chrome). The first answer carries the questions and the two rows with their COUNT only; the
    number is the same one the full read gives, and the words are read when a row opens."""
    await _seed(actions)
    full = await needs.read_needs(actions.pool, home=_none, work=_none)
    quick = await needs.read_needs(actions.pool, home=_none, work=_none, children=False)
    rows = {e["source"]: e for e in quick["items"] if e.get("folded")}
    assert rows["notes"]["children"] == [] and rows["notes"]["children_pending"] is True
    assert rows["notes"]["count"] == 2 and rows["notes"]["title"] == "2 notes to file"
    assert rows["duplicates"]["count"] == 2 and rows["duplicates"]["title"] == (
        "2 possible duplicates")
    for key in ("needs_you", "count", "made_of"):
        assert quick[key] == full[key]                       # the same numbers, only sooner
    opened = await needs.read_folded(actions.pool, "duplicates")
    kids = opened["row"]["children"]
    assert len(kids) == 2 and {c["a"]["kind"] for c in kids} == {"practice", "person"}
    notes = (await needs.read_folded(actions.pool, "notes"))["row"]["children"]
    assert notes[0]["title"].startswith("File practice")


async def test_a_count_is_never_guessed_when_a_child_has_been_put_off(actions: Actions) -> None:
    """A child put off or handed back must be compared with its own words, so the count cannot be
    known without reading: the first answer then reads them (a smaller number that looks true is
    worse than a slower exact one)."""
    from src.orchestrator import suggestions as sug

    await _seed(actions)
    ref = (await sug.read_notes(actions.pool))[0]["ref"]
    assert await sug.count_waiting(actions.pool, "note", {}) == 2
    off = {f"note:{ref}": {"state": "put_off"}}
    assert await sug.count_waiting(actions.pool, "note", off) is None


def test_the_page_reads_a_rows_words_when_it_opens_and_keeps_them_a_minute() -> None:
    import json
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if node is None:
        return
    static = Path(__file__).resolve().parents[1] / "src" / "ui" / "static"
    script = """
global.homeText=(s)=>String(s); const asked=[];
global.netJson=(p)=>{ asked.push(p); return Promise.resolve({}); };
const s=require('./suggestions.js');
const row={source:'notes',folded:true,title:'2 notes to file',children:[],
  children_pending:true,count:2};
const before=s.sugFill(row);
const arrive=s.sugScoped([row],{kind:'project',id:'osiris'}).length, early=asked.length;
s.sugLowerHtml({raw:row}); const opened=asked.slice(); delete s.SUGKIDS.notes;
s.SUGKIDS.notes={at:Date.now(), row:{title:'2 notes to file',
  children:[{id:'a',project:'osiris'},{id:'b',project:null}]}};
const after=s.sugFill(row);
const project=s.sugScoped([row],{kind:'project',id:'osiris'});
const agent=s.sugScoped([row],{kind:'agent',id:'x'});
s.SUGKIDS.notes.at=Date.now()-61000; const stale=s.sugFill(row);
process.stdout.write(JSON.stringify({before:before.children_pending,
  after:after.children.length, afterPending:after.children_pending,
  project:project.map(n=>n.children.length), agent:agent.length,
  stale:stale.children_pending, arrive:arrive, early:early, opened:opened}));
"""
    done = subprocess.run([node, "-e", script], cwd=static, capture_output=True, text=True,
                          timeout=30)
    assert done.returncode == 0, done.stderr[-400:]
    out = json.loads(done.stdout)
    assert out == {"before": True, "after": 2, "afterPending": False, "project": [1], "agent": 0,
                   "stale": True, "arrive": 0, "early": 0,
                   "opened": ["/needs/children?kind=notes"]}
