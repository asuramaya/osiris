"""What stands above a fact the person told: a hand-off somebody already took on is history and
stands last; records that say nearly the same count once, the newest standing; and one common word
cannot lift a record into the first five when the question has five or more telling words."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.actions.core import Actions
from src.orchestrator import compositions as comp
from src.orchestrator import semantics

NOW = datetime.now(UTC)


async def _d(a: Actions, key: str, summary: str, *, handoff: str | None = None,
             age: int = 0) -> str:
    oid = await a.create_or_find_object("Decision", f"decision:{key}", "t")
    at = NOW - timedelta(days=age)
    await a.assert_property(oid, "summary", summary, "agent:t", at, 0.9,
                            evidence_class="self_declared")
    if handoff is not None:
        await a.assert_property(oid, "is_handoff", handoff, "agent:t", at, 0.9,
                                evidence_class="self_declared")
    return str(oid)


async def _answer(a: Actions, q: str, limit: int = 10) -> list[dict[str, Any]]:
    semantics.set_embedder_for_tests(None)
    res = await comp.run_spec(
        a.pool, {"op": "function", "name": "search",
                 "args": {"q": q, "limit": limit, "collapse": True}}, None, name="search")
    return list(res["items"]["hits"])


async def test_a_handoff_already_taken_on_stands_below_everything_else(actions: Actions) -> None:
    told = await _d(actions, "told", "The nightly backup runs at three and keeps a week")
    taken = await _d(actions, "taken", "The nightly backup is done and its tests were read",
                     handoff="false")
    live = await _d(actions, "live", "The nightly backup waits for the new disk first",
                    handoff="true")
    ids = [h["id"] for h in await _answer(actions, "nightly backup")]
    assert set(ids) == {told, taken, live}
    assert ids[-1] == taken                    # strict route: the taken one goes last
    more = [h["id"] for h in await _answer(actions, "nightly backup runs tests please done")]
    assert more.index(taken) > more.index(told) and more.index(taken) > more.index(live)


async def test_thirty_handoffs_of_one_shape_taken_on_count_once(actions: Actions) -> None:
    keep = await _d(actions, "keep", "The sum command prints the total in euros, never in cents")
    names = ["list", "stats", "import", "merge", "archive", "undo", "count", "add", "show", "find"]
    for i in range(30):
        await _d(actions, f"h{i}", f"{names[i % 10]} command is done; its tests were read",
                 handoff="false", age=30 + i)
    newest = await _d(actions, "hnew", "export command is done; its tests were read",
                      handoff="false", age=1)
    hits = await _answer(actions, "please add a total command that prints the sum in euros")
    ids = [h["id"] for h in hits]
    assert keep in ids
    like = [h for h in hits if "more_like_it" in h]
    assert len(like) == 1 and like[0]["id"] == newest
    # of the records the answer read (twice its limit), not of every one there is
    note = like[0]["more_like_it"]
    assert note.startswith("and 1") and " more like it: " in note
    named = like[0]["more_like_it"].split(": ")[1].removesuffix(" ...").split(", ")
    assert len(named) == 5 and all(len(n) == 8 for n in named)
    assert sum("is done" in (h.get("snippet") or "") for h in hits) <= 1


async def test_rules_that_differ_by_a_word_are_both_shown(actions: Actions) -> None:
    pairs = [
        ("The stats command prints money in cents", "The list command prints money in cents"),
        ("Never delete the export files after a run", "Always delete the export files after a run"),
        ("The database listens on port 5601", "The database listens on port 8011"),
        ("Backups on the NAS are kept for thirty days",
         "Backups on the laptop are kept for thirty days"),
        ("Keep the export files by the local day", "Keep the export files by the UTC day"),
        ("Tests run before every commit", "Tests run before every deploy"),
    ]
    for n, (one, two) in enumerate(pairs):
        a, b = await _d(actions, f"p{n}a", one), await _d(actions, f"p{n}b", two)
        # a short query: the strict route; the whole sentence as the query: the any-word route
        for q in (" ".join(one.split()[:4]), one):
            ids = [h["id"] for h in await _answer(actions, q)]
            assert a in ids and b in ids, (one, two, q)


async def test_the_same_decision_in_two_projects_is_two_decisions(actions: Actions) -> None:
    text = "Keep the heron ledger as a spreadsheet"
    one = await _d(actions, "proj1", text)
    two = await _d(actions, "proj2", text)
    await _file(actions, "proj1", "repo:alpha")
    await _file(actions, "proj2", "repo:beta")
    ids = [h["id"] for h in await _answer(actions, "heron ledger spreadsheet")]
    assert one in ids and two in ids
    # the same words in the same project count once
    three = await _d(actions, "proj3", text, age=3)
    await _file(actions, "proj3", "repo:alpha")
    hits = await _answer(actions, "heron ledger spreadsheet")
    ids = [h["id"] for h in hits]
    assert two in ids and len([i for i in (one, three) if i in ids]) == 1
    assert any("more_like_it" in h for h in hits)


async def _file(a: Actions, key: str, repo: str) -> None:
    """File the decision under the project."""
    d = await a.create_or_find_object("Decision", f"decision:{key}", "t")
    p = await a.create_or_find_object("SoftwareProject", repo, "t")
    await a.create_link(d, p, "in_repo", "agent:t", NOW, 0.9)


async def test_one_common_word_does_not_lift_a_record_into_the_first_five(
        actions: Actions) -> None:
    # "list" stands in more than 2 percent of the records and is fresh; the told fact is old and
    # matches three rarer words of the question
    for i in range(50):
        await _d(actions, f"f{i}", f"Filler record {i} about something else entirely")
    for i in range(10):
        tag = "".join(chr(97 + (i // 26 ** k) % 26) for k in range(3))
        await _d(actions, f"c{i}", f"Item qz{tag} and vx{tag[::-1]} for the weekly list")
    told = await _d(actions, "told2", "A mark for finished work is kept", age=700)
    q = "let me mark finished work in the notes list"
    ids = [h["id"] for h in await _answer(actions, q, limit=15)]
    assert told in ids[:5]
    # a short question is left as it was: no tiers for one common word
    short = [h["id"] for h in await _answer(actions, "weekly list", limit=15)]
    assert told not in short and len(short) == 10


async def test_a_rule_only_in_a_retired_handoff_still_makes_the_cut(actions: Actions) -> None:
    # sixteen older records match every word; the rule below lives only in a hand-off that a
    # later one replaced. The tier decides the order, never whether it is shown.
    for i in range(16):
        await _d(actions, f"o{i}", f"Never delete the export files after a run, note {i}",
                 age=20 + i)
    rule = await _d(actions, "rule", "Never delete the export files after a run", handoff="false")
    for q in ("never delete export files run", "Never delete the export files after a run",
              "never delete the export files after a run, and what else do we keep about it"):
        ids = [h["id"] for h in await _answer(actions, q, limit=15)]
        assert rule in ids, q
        assert ids[-1] == rule, q               # shown, and below everything else
