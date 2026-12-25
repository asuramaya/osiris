# ruff: noqa: E501
"""orient with the request in `about`: older records that speak to it, a few, and never a replaced one."""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from src.actions.core import Actions
from src.mcp_profile import BEFORE_THE_FULL_TEXT, INSTRUCTIONS
from src.orchestrator import about

from tests.test_two_calls import say  # noqa: F401  (the fixture)

Say = Callable[..., Awaitable[dict[str, Any]]]


async def _tell(say: Say, folder: Path, *decisions: dict[str, Any]) -> list[str]:  # noqa: F811
    folder.mkdir(exist_ok=True)
    who = f"w-{folder.name}"
    await say(who, "orient", cwd=str(folder))
    got = await say(who, "settle", decisions=list(decisions))
    return [d["id"][:8] for d in got["accepted"]["decisions"]]


def _routine(n: int) -> list[dict[str, Any]]:
    return [{"kind": "choice", "summary": f"The list command got change number {i}"} for i in range(n)]


async def test_an_old_fact_stands_in_the_first_answer_when_the_request_needs_it(
    say: Say, tmp_path: Path,  # noqa: F811
) -> None:
    folder = tmp_path / "widget"
    (old,) = await _tell(say, folder, {"kind": "finding", "summary": "The backup folder is shelf7"})
    await _tell(say, folder, *_routine(12))
    plain = await say("new", "orient", cwd=str(folder))
    assert "shelf7" not in json.dumps(plain) and plain["left_out"]["older decisions"] == 7
    asked = await say("new", "orient", about="Please copy my notes into my backup folder")
    first = asked["about_your_request"][0]
    assert (first["id"], first["summary"]) == (old, "The backup folder is shelf7")
    assert first["project"] == "widget" and len(first["at"]) == 10
    # and the rest of the answer is what it is without it
    assert {k: v for k, v in asked.items() if k != "about_your_request"} == plain
    for odd in ("", "   ", "?!...", "the of and", "zzqqxx", '"', "-", "🙂", "x" * 5000):
        assert await say("new", "orient", about=odd) == plain, odd


async def test_of_a_replaced_fact_only_the_later_word_is_shown_even_when_only_the_old_one_matches(
    say: Say, tmp_path: Path,  # noqa: F811
) -> None:
    folder = tmp_path / "widget"
    (one,) = await _tell(say, folder, {"kind": "finding", "summary": "The notes are printed on attic"})
    (two,) = await _tell(say, folder, {
        "kind": "finding", "summary": "Use the machine called loft", "supersedes": one})
    (three,) = await _tell(say, folder, {
        "kind": "finding", "summary": "Use the machine called cellar", "supersedes": two})
    await _tell(say, folder, *_routine(12))
    got = await say("new", "orient", cwd=str(folder), about="Which printer are notes printed on")
    top = got["about_your_request"][0]
    assert (top["id"], top["replaces"]) == (three, one)
    assert "attic" not in json.dumps(got) and "loft" not in json.dumps(got)


async def test_another_projects_records_stay_out(say: Say, tmp_path: Path) -> None:  # noqa: F811
    await _tell(say, tmp_path / "other", *[
        {"kind": "finding", "summary": f"The backup folder number {i} is a backup folder"}
        for i in range(8)])
    folder = tmp_path / "widget"
    (mine,) = await _tell(say, folder, {"kind": "finding", "summary": "The backup folder is shelf7"})
    await _tell(say, folder, *_routine(12))
    got = await say("new", "orient", cwd=str(folder), about="a backup into my backup folder")
    assert {m["project"] for m in got["about_your_request"]} == {"widget"}
    assert got["about_your_request"][0]["id"] == mine


async def test_it_is_never_longer_than_the_rest(actions: Actions, say: Say, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "widget"
    await _tell(say, folder, *[
        {"kind": "choice", "summary": f"Backup rule {i}: " + "backup folder " * 40,
         "rationale": "because " * 200} for i in range(12)])
    found = await about.speaking(actions.pool, "the backup folder", "widget")
    assert len(found) == 12
    for room in (0, 500, 1500, 9000):
        got = about.matches(found, "widget", room=room)
        assert len(got) <= about.SHOWN
        assert not got or len(json.dumps(got, ensure_ascii=False)) <= room
    assert len(got) == about.SHOWN


def test_the_reason_shows_the_passage_that_matched() -> None:
    far = "word " * 100 + "it is a network drive that refuses it"
    seen = about._reason(far, "a <b>network</b> drive that")
    assert "network drive" in seen and len(seen) < about.WHY_CHARS + 20
    assert about._reason(far, "").startswith("word word") and about._reason("short", "") == "short"


# --- the person's standing words ---------------------------------------------------------------

def _words(got: dict[str, Any]) -> list[str]:
    return [w.split("]: ", 1)[1] for w in (got.get("the_person_said") or {}).get("words") or []]


async def test_the_persons_words_stand_until_the_person_replaces_them(say: Say, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "widget"
    (one,) = await _tell(say, folder, {"kind": "ruling", "summary": "Reminders go out at 7"})
    await _tell(say, folder, *_routine(30))                                # age alone takes nothing away
    got = await say("new", "orient", cwd=str(folder))
    said = got["the_person_said"]
    (word,) = said["words"]
    assert re.fullmatch(rf"\d{{4}}-\d\d-\d\d some-agent \[{one}\]: Reminders go out at 7", word)
    assert "as agents wrote them down" in said["note"] and "no permission" in said["note"]
    assert "Reminders" not in json.dumps(got["recent_decisions"]) and got["left_out"]["older decisions"] == 24
    # an agent's own choice does not push a word of the person's out; the person's later word does
    await _tell(say, folder, {"kind": "choice", "summary": "Send them at noon", "supersedes": one})
    assert _words(await say("new", "orient")) == ["Reminders go out at 7"]
    await _tell(say, folder, {"kind": "ruling", "summary": "Reminders go out at 9 now", "supersedes": one})
    assert _words(await say("new", "orient")) == ["Reminders go out at 9 now"]


async def test_only_what_was_filed_as_the_persons_word_is_shown_as_it(
    actions: Actions, say: Say, tmp_path: Path, monkeypatch: Any,  # noqa: F811
) -> None:
    """In the full server a decision without a kind is a ruling, and a file can claim anything."""
    from src.orchestrator import capture, open_format

    folder = tmp_path / "widget"
    await _tell(say, folder, {"kind": "choice", "summary": "My own idea"}, {"summary": "No kind given"})
    await capture.record_decision(actions, "Written through the full server", repo="widget", source="agent:full")
    # from a file: the mark is not carried, no link says who ruled, and it would arrive only as a claim
    assert not open_format.name_allowed(about.SAID) and "ruled_by" not in open_format.LINK_TYPES
    assert open_format.stored_name(about.SAID) != about.SAID
    assert "the_person_said" not in await say("new", "orient", cwd=str(folder))
    await capture.record_decision(actions, "The operator ruled this", repo="widget", source="agent:full", operator_authorized=True)
    assert _words(await say("new", "orient")) == ["The operator ruled this"]


async def test_the_list_is_bounded_says_what_it_leaves_out_and_puts_what_fits_the_request_first(
    say: Say, tmp_path: Path,  # noqa: F811
) -> None:
    folder = tmp_path / "widget"
    await _tell(say, folder, {"kind": "ruling", "summary": "The backup folder is shelf7"})
    await _tell(say, folder, *[{"kind": "ruling", "summary": f"Wish number {i}: " + "quiet colours in the list " * 6} for i in range(40)])
    plain = await say("new", "orient", cwd=str(folder))
    size = len(json.dumps(plain["the_person_said"], ensure_ascii=False))
    assert size <= about.WORDS_ROOM + 200 and "The backup folder is shelf7" not in _words(plain)
    assert plain["the_person_said"]["more"].startswith(f"{41 - len(_words(plain))} more")
    asked = await say("new", "orient", about="copy my notes into my backup folder")
    assert _words(asked)[0] == "The backup folder is shelf7" and "about_your_request" not in asked


async def test_a_word_that_may_contradict_a_standing_one_names_it_and_changes_nothing(say: Say, tmp_path: Path) -> None:  # noqa: F811
    folder = tmp_path / "widget"
    old, _ = await _tell(say, folder, {"kind": "ruling", "summary": "Reminders go out at 7 in the morning"},
                         {"kind": "ruling", "summary": "Colours show up as rubbish on my terminal"})
    later = {"kind": "ruling", "summary": "Reminders go out at 9 in the morning now, not at 7"}
    got = await say("two", "orient", cwd=str(folder)) and await say("two", "settle", decisions=[later, {"kind": "choice", "summary": "Reminders are sent each morning by a timer"}])
    row, own = got["accepted"]["decisions"]
    assert [h["id"] for h in row["may_replace"]] == [old] and "supersedes" in got["about_may_replace"]
    assert "may_replace" not in own
    assert len(_words(await say("new", "orient", cwd=str(folder)))) == 3    # a hint, nothing more
    alone = await say("two", "record_decision", kind="ruling", summary="Reminders go out at 8 in the morning, not at 7")
    assert "id" in alone and "may_replace" not in alone and "about_may_replace" not in alone    # only settle hints
    assert len(_words(await say("new", "orient"))) == 4                                         # and it is still kept as a word
    again = await say("two", "record_decision", **later, supersedes=old)
    assert again["id"][:8] == row["id"] and "may_replace" not in again
    left = _words(await say("new", "orient"))
    assert [w for w in left if "at 8 in" not in w] == [later["summary"], "Colours show up as rubbish on my terminal"]


def test_a_change_of_mind_is_done_and_filed_and_only_a_word_broken_unawares_is_asked_about() -> None:
    for text in (INSTRUCTIONS, BEFORE_THE_FULL_TEXT):
        done, linked, asked = text.index("do it at once"), text.index("supersedes set to"), text.index("Ask only if")
        assert done < linked < asked < text.index("name that word")
        assert "ask before you do it" not in text
    assert "do it at once" in about.WORDS_NOTE and "supersedes" in about.WORDS_NOTE
    assert "no permission" in about.WORDS_NOTE and "ask first" not in about.WORDS_NOTE
