# ruff: noqa: E501
"""The story of one thing: what was asked, what was answered or decided, what changed, how long
it took and what the same agent did next to it, in one read-only answer, for every project."""
from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.orchestrator.mailbox import send_message
from src.orchestrator.story import read_story

# a commit made in a test has the same hash every run (fixed dates and names), and the two used
# below have a letter in them: a hash of digits only is passed over on purpose, so a random one
# failed these about once in forty
_FIXED_GIT = {**os.environ, "GIT_AUTHOR_DATE": "2026-12-20T12:00:00+00:00",
              "GIT_COMMITTER_DATE": "2026-12-20T12:00:00+00:00",
              "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
              "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test",
              "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}

T0 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


async def _obj(actions: Actions, type_: str, canonical: str, at: datetime) -> Any:
    oid = await actions.create_or_find_object(type_, canonical, "test")
    await actions.pool.execute("UPDATE objects SET created_at=$2 WHERE id=$1", oid, at)
    return oid


async def _say(actions: Actions, obj: Any, name: str, value: str, who: str,
               at: datetime = T0) -> None:
    await actions.assert_property(obj, name, value, who, at, 0.9)


async def _link(actions: Actions, a: Any, b: Any, kind: str, at: datetime = T0) -> None:
    await actions.create_link(a, b, kind, "test", at, 0.9)
    await actions.pool.execute(
        "UPDATE links SET created_at=$4 WHERE from_id=$1 AND to_id=$2 AND type=$3", a, b, kind, at)


async def _commit(actions: Actions, short: str, title: str, at: datetime, repo: str,
                  by: str | None = None) -> Any:
    c = await _obj(actions, "Commit", f"commit:{short}0000", at)
    await _say(actions, c, "subject", title, "git", at)
    await _say(actions, c, "authored_date", at.isoformat(), "git", at)
    await _link(actions, c, await _obj(actions, "SoftwareProject", f"repo:{repo}", T0),
                "in_repo", at)
    if by:
        await _link(actions, c, await _obj(actions, "Agent", by, T0), "committed_by", at)
    return c


async def _files(path: str | None, short: str) -> list[dict[str, str]] | None:
    return [{"status": "M", "path": "src/a.py"}, {"status": "A", "path": "tests/test_a.py"}]


async def _mail(actions: Actions, frm: str, to: str, body: str, at: datetime,
                reply_to: int | None = None, grade: str = "ask") -> int:
    sent = await send_message(actions.pool, from_agent=frm, from_project="shipyard",
                              to_agent=to, body=body, reply_to=reply_to, grade=grade)
    mid = int(sent["id"])
    await actions.pool.execute("UPDATE fleet_messages SET created_at=$2 WHERE id=$1", mid, at)
    return mid


async def test_a_mail_story_names_the_ask_the_answer_the_commit_and_the_time_between(
        actions: Actions) -> None:
    ask = await _mail(actions, "agent:boss1", "agent:worker1",
                      "Please make the lamp bright again.", T0)
    # the commit that came after the question, and an older one the answer only names as a base
    await _commit(actions, "aaaaaaaa", "Make the lamp bright", T0 + timedelta(minutes=30),
                  "shipyard", by="agent:worker1")
    await _commit(actions, "bbbbbbbb", "An older base commit", T0 - timedelta(hours=2), "shipyard")
    answer = await _mail(actions, "agent:worker1", "agent:boss1",
                         "Done in aaaaaaaa, on top of bbbbbbbb.", T0 + timedelta(minutes=40),
                         reply_to=ask)
    # what the answering agent did just before and just after
    before = await _mail(actions, "agent:worker1", "agent:boss2", "Starting on the lamp.",
                         T0 + timedelta(minutes=5), grade="fyi")
    after = await _mail(actions, "agent:worker1", "agent:boss2", "Next, the fan.",
                        T0 + timedelta(minutes=50), grade="fyi")

    story = await read_story(actions.pool, f"message:{answer}", files=_files)
    assert story is not None and story["kind"] == "mail" and story["project"] == "shipyard"
    assert story["asked"]["ref"] == f"message:{ask}" and story["asked"]["who"] == "agent:boss1"
    assert story["asked"]["to"] == "agent:worker1" and story["asked"]["text"].startswith("Please")
    assert story["answered"]["ref"] == f"message:{answer}"
    assert story["answered"]["who"] == "agent:worker1"
    # a hash in a report is a name, not a change: nothing links this mail to a commit; the base
    # the report names is not even a name
    assert story["changed"] == []
    assert [c["hash"] for c in story["names"]] == ["aaaaaaaa"]
    assert story["names"][0]["title"] == "Make the lamp bright"
    assert [f["path"] for f in story["names"][0]["files"]] == ["src/a.py", "tests/test_a.py"]
    assert story["took"] == {"ask_to_answer_s": 2400, "answer_to_change_s": None,
                             "ask_to_last_change_s": None}
    around = story["around"]
    assert around["agent"] == "agent:worker1"
    assert [e["ref"] for e in around["before"]] == [f"message:{before}"]
    assert [e["ref"] for e in around["after"]] == [f"message:{after}"]
    assert story["guesses_included"] is False and "guesses" not in story
    # the same story from the other end of the exchange
    again = await read_story(actions.pool, f"message:{ask}", files=_files)
    assert again is not None and again["answered"]["ref"] == f"message:{answer}"
    assert [e["ref"] for e in again["exchange"]] == [f"message:{ask}", f"message:{answer}"]
    assert story["asked"]["line"] and story["answered"]["line"]
    assert all(e["line"] for e in again["exchange"])
    assert all("name" in e and "to_name" in e for e in again["exchange"])           # the keys are there, a name where the agent has one
    assert [e["text"] for e in again["exchange"]] == [
        "Please make the lamp bright again.", "Done in aaaaaaaa, on top of bbbbbbbb."]


async def test_a_decision_story_goes_from_the_thread_it_answers_to_the_commit_it_was_made_in(
        actions: Actions) -> None:
    thread = await _obj(actions, "Thread", "thread:q1q1q1q1q1q1", T0)
    await _say(actions, thread, "summary", "Which lamp do we ship?", "agent:asker1", T0)
    await _link(actions, thread, await _obj(actions, "SoftwareProject", "repo:harbor", T0),
                "in_repo", T0)
    dec = await _obj(actions, "Decision", "decision:d1d1d1d1d1d1", T0 + timedelta(hours=1))
    await _say(actions, dec, "summary", "Ship the brass lamp.", "agent:decider1")
    await _say(actions, dec, "rationale", "It is the one that does not flicker.", "agent:decider1")
    await _link(actions, dec, thread, "answers", T0 + timedelta(hours=1))
    await _link(actions, dec, await _obj(actions, "Agent", "agent:decider1", T0), "recorded_by")
    await _link(actions, dec, await _obj(actions, "SoftwareProject", "repo:harbor", T0), "in_repo")
    commit = await _commit(actions, "cccccccc", "Ship the brass lamp", T0 + timedelta(hours=3),
                           "harbor")
    await _link(actions, dec, commit, "decided_in")

    story = await read_story(actions.pool, "decision:d1d1d1d1d1d1", files=_files)
    assert story is not None and story["kind"] == "decision" and story["project"] == "harbor"
    assert story["asked"]["text"] == "Which lamp do we ship?"
    assert story["asked"]["kind"] == "work item"
    assert story["asked"]["who"] == "agent:asker1"
    assert story["answered"]["text"] == "Ship the brass lamp."
    assert story["answered"]["why"] == "It is the one that does not flicker."
    assert story["answered"]["who"] == "agent:decider1"
    assert [c["hash"] for c in story["changed"]] == ["cccccccc"]
    assert story["took"]["ask_to_answer_s"] == 3600
    assert story["took"]["answer_to_change_s"] == 7200
    assert story["took"]["ask_to_last_change_s"] == 10800
    # the same thing found from its work item and from its commit
    from_thread = await read_story(actions.pool, "thread:q1q1q1q1q1q1", files=_files)
    assert from_thread["answered"]["text"] == "Ship the brass lamp."
    from_commit = await read_story(actions.pool, "cccccccc", files=_files)
    assert from_commit["kind"] == "commit"
    assert from_commit["asked"]["text"] == "Which lamp do we ship?"
    assert from_commit["answered"]["text"] == "Ship the brass lamp."


async def test_a_work_item_closed_by_an_agent_with_no_decision_still_tells_who_and_why(
        actions: Actions) -> None:
    thread = await _obj(actions, "Thread", "thread:w2w2w2w2w2w2", T0)
    await _say(actions, thread, "summary", "Sweep the deck.", "agent:asker2")
    await _say(actions, thread, "resolved_because", "Swept; nothing left.", "agent:closer2")
    await _link(actions, thread, await _obj(actions, "Agent", "agent:closer2", T0), "closed_by",
                T0 + timedelta(minutes=9))
    story = await read_story(actions.pool, "thread:w2w2w2w2w2w2", files=_files)
    assert story["answered"]["kind"] == "closed" and story["answered"]["who"] == "agent:closer2"
    assert story["answered"]["text"] == "Swept; nothing left."
    assert story["took"]["ask_to_answer_s"] == 540 and story["changed"] == []


async def test_what_a_thing_is_linked_with_is_counted_and_one_group_can_be_read_whole(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import story_thing

    monkeypatch.setattr(story_thing, "GROUP_MAX", 4)
    dec = await _obj(actions, "Decision", "decision:l1l1l1l1", T0)
    for i in range(6):
        t = await _obj(actions, "Thread", f"thread:l{i}l{i}l{i}l{i}", T0)
        await _say(actions, t, "summary", f"Item {i}", "agent:a")
        await _link(actions, dec, t, "answers", T0 + timedelta(minutes=i))
    other = await _obj(actions, "Decision", "decision:l2l2l2l2", T0)
    await _link(actions, dec, other, "possible_upstream")
    gone = await _obj(actions, "Thread", "thread:gonegone", T0)
    await _link(actions, dec, gone, "answers", T0 + timedelta(hours=1))
    await actions.invalidate_link(dec, gone, "answers", "test", T0 + timedelta(hours=2))
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://127.0.0.1:8011") as http:
        found = (await http.get("/story/links", params={"id": str(dec)})).json()
        whole = (await http.get("/story/links", params={
            "id": str(dec), "type": "answers", "dir": "out"})).json()
        guess = (await http.get("/story/links", params={
            "id": str(dec), "type": "possible_upstream", "dir": "out"})).json()
        none = await http.get("/story/links", params={"id": str(uuid.UUID(int=0))})
    assert [(g["type"], g["n"], len(g["examples"])) for g in found["links"]] == [("answers", 6, 3)]
    assert found["links_total"] == 6 and none.status_code == 404
    assert whole["n"] == 6 and [e["text"] for e in whole["examples"]] == [
        "Item 5", "Item 4", "Item 3", "Item 2"]                    # the newest, and how many
    assert guess["n"] == 0 and guess["examples"] == []             # a guess is not a link


async def test_a_finished_work_item_says_so_and_once_reopened_reads_as_open_again(
        actions: Actions) -> None:
    from src.orchestrator import work

    thread = await _obj(actions, "Thread", "thread:w3w3w3w3w3w3", T0)
    await _say(actions, thread, "summary", "Paint the mast.", "agent:asker3")
    assert (await work.act(actions.pool, [str(thread)], "close", text="Painted."))["done"]
    shut = await read_story(actions.pool, "thread:w3w3w3w3w3w3", files=_files)
    assert shut["id"] == str(thread) and shut["state"] not in ("open", "")
    assert shut["answered"]["kind"] == "closed" and "Painted." in shut["answered"]["text"]
    assert (await work.act(actions.pool, [str(thread)], "reopen"))["done"] == [str(thread)]
    again = await read_story(actions.pool, "thread:w3w3w3w3w3w3", files=_files)
    assert again["state"] == "open" and again["answered"] is None


async def test_the_graphs_guesses_are_never_read_unless_asked_for(actions: Actions) -> None:
    dec = await _obj(actions, "Decision", "decision:g3g3g3g3g3g3", T0)
    await _say(actions, dec, "summary", "A plain decision.", "agent:decider3")
    guess = await _obj(actions, "File", "file:notes.txt", T0)
    await _link(actions, dec, guess, "possible_upstream")
    plain = await read_story(actions.pool, "decision:g3g3g3g3g3g3", files=_files)
    assert "guesses" not in plain and "file:notes.txt" not in str(plain)
    asked_for = await read_story(actions.pool, "decision:g3g3g3g3g3g3", guesses=True,
                                 files=_files)
    assert asked_for["guesses"] == [{"ref": "file:notes.txt", "type": "File", "guess": True}]
    assert asked_for["guesses_included"] is True


async def test_nothing_called_that_is_none_and_a_short_name_finds_a_decision(
        actions: Actions) -> None:
    assert await read_story(actions.pool, "decision:nothere000000") is None
    assert await read_story(actions.pool, "") is None
    assert await read_story(actions.pool, "message:99999999") is None
    dec = await _obj(actions, "Decision", "decision:e4e4e4e4e4e4", T0)
    await _say(actions, dec, "summary", "Found by its first letters.", "agent:decider4")
    found = await read_story(actions.pool, "e4e4e4", files=_files)
    assert found["ref"] == "decision:e4e4e4e4e4e4"


async def test_the_story_route_is_private_and_says_what_is_missing(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    dec = await _obj(actions, "Decision", "decision:f5f5f5f5f5f5", T0)
    await _say(actions, dec, "summary", "Served over the page.", "agent:decider5")
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = httpx.ASGITransport(app=app, client=("127.0.0.1", 5))
    async with httpx.AsyncClient(transport=here, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        got = await c.get("/story", params={"ref": "decision:f5f5f5f5f5f5"})
        assert got.status_code == 200 and got.json()["answered"]["text"] == "Served over the page."
        assert (await c.get("/story")).status_code == 400
        assert (await c.get("/story", params={"ref": "decision:nothere000000"})).status_code == 404
    elsewhere = httpx.ASGITransport(app=app, client=("203.0.113.9", 5))
    async with httpx.AsyncClient(transport=elsewhere, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        assert (await c.get("/story", params={"ref": "decision:f5f5f5f5f5f5"})).status_code == 403
    await app.state.warm.close()


def test_a_hash_that_is_only_a_base_or_the_start_of_a_range_is_not_a_change() -> None:
    from src.orchestrator.story import _hashes

    words = ("Base: agents-page 51a4687e is through. Rebased onto Laurel's 98e8ff10, six commits "
             "on top: b7d4a406 (the question), 10210cb8. Main is 37a1df6e. "
             "Read 9140b8c0..c3e0115a. "
             "on top of bc49866b. Dated 20261227. Done in f3587246 on basil-real-model-3.")
    assert _hashes(words) == ["b7d4a406", "10210cb8", "c3e0115a", "f3587246"]


async def test_the_commits_a_mail_asks_about_count_only_where_a_report_was_answered(
        actions: Actions) -> None:
    await _commit(actions, "dddddddd", "The reported work", T0 - timedelta(minutes=5), "shipyard")
    report = await _mail(actions, "agent:worker2", "agent:boss3",
                         "The fan is done: dddddddd on the branch.", T0)
    # nobody answered: the commit it names is its subject, not a change made because of it
    unanswered = await read_story(actions.pool, f"message:{report}", files=_files)
    assert unanswered["answered"] is None and unanswered["names"] == []
    await _mail(actions, "agent:boss3", "agent:worker2", "Received, good.",
                T0 + timedelta(minutes=2), reply_to=report)
    answered = await read_story(actions.pool, f"message:{report}", files=_files)
    assert [c["hash"] for c in answered["names"]] == ["dddddddd"]


async def test_a_decision_tells_who_made_it_from_the_words_own_source(actions: Actions) -> None:
    dec = await _obj(actions, "Decision", "decision:a6a6a6a6a6a6", T0)
    await _say(actions, dec, "summary", "Words with no recorded_by link.", "agent:maker6-g3")
    story = await read_story(actions.pool, "decision:a6a6a6a6a6a6", files=_files)
    assert story["answered"]["who"] == "agent:maker6-g3"


async def test_a_commit_the_graph_does_not_hold_is_read_from_the_repository(
        actions: Actions, tmp_path: Any) -> None:
    import subprocess

    repo = tmp_path / "boat"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True,  # noqa: E731
                                    capture_output=True, text=True, timeout=30,
                                    env=_FIXED_GIT).stdout.strip()
    git("init", "-q")
    git("config", "user.email", "t@example.test")
    git("config", "user.name", "T")
    (repo / "sail.txt").write_text("blue")
    git("add", ".")
    git("commit", "-qm", "Paint the sail blue")
    short = git("rev-parse", "--short=8", "HEAD")
    assert re.search(r"[a-f]", short), short     # a hash of digits only is not read as a hash
    proj = await _obj(actions, "SoftwareProject", "repo:boat", T0)
    await _say(actions, proj, "on_disk_path", str(repo), "test")
    ask = await _mail(actions, "agent:boss4", "agent:worker4", "Paint the sail.",
                      T0 + timedelta(minutes=1))
    await _mail(actions, "agent:worker4", "agent:boss4", f"Done in {short}.",
                T0 + timedelta(minutes=11), reply_to=ask)
    story = await read_story(actions.pool, f"message:{ask}")
    assert [(c["hash"], c["title"], c["from_git"]) for c in story["names"]] == [
        (short, "Paint the sail blue", True)]
    assert story["names"][0]["files"] == [{"status": "A", "path": "sail.txt"}]


async def test_a_request_typed_by_a_person_is_taken_from_the_conversation_only_where_certain(
        actions: Actions, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from src.orchestrator import conversation, home

    jobs, projects = tmp_path / "jobs", tmp_path / "projects"
    monkeypatch.setattr(home, "JOBS", jobs)
    monkeypatch.setattr(conversation, "PROJECTS", projects)
    sid = "0123abcd-0000-4000-8000-000000000001"
    (jobs / "job0123").mkdir(parents=True)
    (jobs / "job0123" / "state.json").write_text(json.dumps({"sessionId": sid}))
    (projects / "folder").mkdir(parents=True)
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd) "
        "VALUES ($1, 'agent:maker7-g1', 'shipyard', '/w')", str(jobs / "job0123"))

    def line(kind: str, content: Any, at: datetime) -> str:
        return json.dumps({"type": kind, "timestamp": at.isoformat().replace("+00:00", "Z"),
                           "message": {"role": kind, "content": content}})

    done = T0 + timedelta(hours=2)
    lines = [
        line("user", "Please mend the leaking tap by the porch.", done - timedelta(minutes=30)),
        line("user", [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}],
             done - timedelta(minutes=20)),
        line("user", "┌─ osiris mail · DM #5 ──\n│ from : x", done - timedelta(minutes=10)),
        line("user", "Stop hook feedback: Osiris: 1 deliverable message",
             done - timedelta(minutes=5)),
        line("user", "<system-reminder>only a reminder</system-reminder>",
             done - timedelta(minutes=3)),
        line("user", "<artifact-content-authored-by-others/> The summarized conversation had a "
             "page by someone else.", done - timedelta(minutes=2)),
        line("user", "Nothing typed after the work.", done + timedelta(minutes=5))]
    (projects / "folder" / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")

    dec = await _obj(actions, "Decision", "decision:b7b7b7b7b7b7", done)
    await _say(actions, dec, "summary", "The tap is mended.", "agent:maker7-g1", done)
    story = await read_story(actions.pool, "decision:b7b7b7b7b7b7", files=_files)
    ask = story["asked"]
    assert ask["kind"] == "person" and ask["text"] == "Please mend the leaking tap by the porch."
    assert ask["before_the_work_s"] == 1800 and "conversation" in story["sources"]
    assert ask["who"] is None and "last words of a person" in ask["via"]
    # the same decision hours later: the person's words are too far back to be its request
    late = await _obj(actions, "Decision", "decision:c8c8c8c8c8c8", done + timedelta(hours=3))
    await _say(actions, late, "summary", "Another thing.", "agent:maker7-g1")
    assert (await read_story(actions.pool, "decision:c8c8c8c8c8c8", files=_files))["asked"] is None
    # an agent with no conversation on this machine: empty, never a guess
    stray = await _obj(actions, "Decision", "decision:d9d9d9d9d9d9", done)
    await _say(actions, stray, "summary", "By a stranger.", "agent:stranger8-g1")
    assert (await read_story(actions.pool, "decision:d9d9d9d9d9d9", files=_files))["asked"] is None


async def test_a_seat_is_told_in_words_with_its_links_grouped_counted_and_no_guesses(
        actions: Actions) -> None:
    seat = await _obj(actions, "Seat", "seat:11112222", T0)
    await _say(actions, seat, "handle", "Harbourmaster", "agent:maker9-g1")
    await _say(actions, seat, "house", "harbor", "agent:maker9-g1")
    for i in range(5):
        t = await _obj(actions, "Thread", f"thread:own{i}own{i}own{i}", T0 + timedelta(minutes=i))
        await _say(actions, t, "summary", f"Task number {i}", "agent:maker9-g1")
        await _link(actions, t, seat, "owned_by", T0 + timedelta(minutes=i))
    for i in range(2):
        a = await _obj(actions, "Agent", f"agent:holder{i}-g1", T0)
        await _link(actions, a, seat, "holds", T0)
    stray = await _obj(actions, "File", "file:guess.txt", T0)
    await _link(actions, seat, stray, "possible_upstream")

    story = await read_story(actions.pool, "seat:11112222")
    assert story["kind"] == "seat" and story["thing"]["title"] == "Harbourmaster"
    assert story["thing"]["made_by"] == "agent:maker9-g1"
    assert [f["label"] for f in story["thing"]["fields"]] == ["handle", "house"]
    words = {link["words"] for link in story["links"]}
    assert "owns: 5 threads" in words and "held by: 2 agents" in words
    assert story["links_total"] == 7
    owns = next(link for link in story["links"] if link["type"] == "owned_by")
    assert owns["n"] == 5 and len(owns["examples"]) == 3
    assert owns["examples"][0]["text"] == "Task number 4"          # the newest first
    assert story["asked"] is None and story["changed"] == [] and "guesses" not in story
    assert "file:guess.txt" not in str(story)
    guessed = await read_story(actions.pool, "seat:11112222", guesses=True)
    assert guessed["guesses"] == [{"ref": "file:guess.txt", "type": "File", "guess": True}]
    assert guessed["links_total"] == 7                              # a guess is never counted


async def test_a_proposal_reads_as_a_sentence_and_a_web_address_gives_its_address(
        actions: Actions) -> None:
    import json

    dec = await _obj(actions, "Decision", "decision:fafafafafafa", T0)
    repo = await _obj(actions, "SoftwareProject", "repo:harbor", T0)
    prop = await _obj(actions, "Proposal", "proposal:p-1", T0)
    await _say(actions, prop, "candidate", json.dumps({
        "kind": "link", "from_id": str(dec), "to_id": str(repo), "signal": "dominance",
        "link_type": "in_repo"}), "abstention")
    await _say(actions, prop, "status", "expired", "abstention")
    story = await read_story(actions.pool, "proposal:p-1")
    assert story["thing"]["text"] == (
        "Proposes the link 'in_repo' from decision:fafafafafafa to the project harbor; "
        "the signal was dominance")
    assert [f["value"] for f in story["thing"]["fields"]][1] == "expired"
    url = await _obj(actions, "URL", "https://example.test/page", T0)
    await _say(actions, url, "project", "harbor", "graph")
    seen = await read_story(actions.pool, "https://example.test/page")
    assert seen["kind"] == "web address" and seen["thing"]["fields"][0] == {
        "label": "address", "value": "https://example.test/page"}
    assert seen["project"] == "harbor"
    assert story["thing"]["made_by"] == "abstention"
    assert story["thing"]["made_by_name"] == "abstention"
    assert (await read_story(actions.pool, "decision:fafafafafafa"))["answered"]["name"] is None


async def test_the_names_a_chat_uses_are_known_in_one_read_and_only_real_ones(actions: Actions) -> None:
    from src.orchestrator.story_names import known

    await _obj(actions, "Decision", "decision:954bb8ee31df", T0)
    await _obj(actions, "Thread", "thread:aabbccdd1122", T0)
    await _commit(actions, "9c27176d", "A commit", T0, "shipyard")
    mid = await _mail(actions, "agent:boss1", "agent:worker1", "Hello", T0)
    got = await known(actions.pool, [
        "decision:954bb8ee31df", "954bb8ee", "thread:aabbccdd", "aabbccdd1122", "9c27176d",
        "9c27176d0000aaaaaaaaaaaaaaaaaaaaaaaaaaaa", str(mid), f"message:{mid}", "99999999",
        "decision:ffffffff", "deadbeef", "not a name", "954BB8EE"])
    assert got["decision:954bb8ee31df"] == "decision:954bb8ee31df" and got["954bb8ee"] == "decision:954bb8ee31df"
    assert got["thread:aabbccdd"] == "thread:aabbccdd1122"
    assert got["aabbccdd1122"] == "thread:aabbccdd1122" and got["9c27176d"] == "commit:9c27176d0000"
    assert got["9c27176d0000aaaaaaaaaaaaaaaaaaaaaaaaaaaa"] == "commit:9c27176d0000"
    assert got[str(mid)] == f"message:{mid}" and got[f"message:{mid}"] == f"message:{mid}"
    assert not {"99999999", "decision:ffffffff", "deadbeef", "not a name"} & set(got)         # a name nobody knows makes no link

def test_a_title_has_none_of_the_marks_of_the_page_it_came_from() -> None:
    from src.orchestrator.story_thing import plain_title

    assert plain_title("## **Tide tables** for the harbor") == "Tide tables for the harbor"
    assert plain_title("1. **STIX 2.1** as the seed `ontology`\n- more") == (
        "STIX 2.1 as the seed ontology")
    assert plain_title("src/tide_table.py") == "src/tide_table.py"     # a name keeps its _
    assert plain_title("\n\n> [a link](https://x.test) in a quote") == "a link in a quote"
    assert plain_title("") == ""


async def test_a_person_is_named_never_by_the_address(actions: Actions) -> None:
    both = await _obj(actions, "Person", "dev:harriet@example.test", T0)
    await _say(actions, both, "name", "harriet@example.test", "git")
    await _say(actions, both, "name", "Harriet Quay", "git")
    assert (await read_story(actions.pool, "dev:harriet@example.test"))["thing"]["title"] == (
        "Harriet Quay")
    only = await _obj(actions, "Person", "dev:zed.alder@example.test", T0)
    await _say(actions, only, "name", "zed.alder@example.test", "git")
    assert (await read_story(actions.pool, "dev:zed.alder@example.test"))["thing"]["title"] == (
        "zed alder")
    op = await _obj(actions, "Person", "principal:analyst:operator", T0)
    await _say(actions, op, "name", "analyst:operator", "git")
    assert (await read_story(actions.pool, "principal:analyst:operator"))["thing"]["title"] == (
        "the operator")


async def test_a_reference_is_titled_by_its_name_and_a_project_by_its_own_name(
        actions: Actions) -> None:
    ref = await _obj(actions, "Reference", "ref:tides", T0)
    await _say(actions, ref, "name", "Tide tables, **December**", "ref:harbor")
    await _say(actions, ref, "body", "- **Single machine** with the tide tables", "ref:harbor")
    story = await read_story(actions.pool, "ref:tides")
    assert story["thing"]["title"] == "Tide tables, December"
    proj = await _obj(actions, "SoftwareProject", "repo:/home/x/code/REPOS/harbor", T0)
    await _say(actions, proj, "name", "harbour-other-spelling", "git")
    assert (await read_story(actions.pool, "repo:/home/x/code/REPOS/harbor"))["thing"][
        "title"] == "harbor"


def test_short_hashes_count_and_the_address_of_a_mail_is_not_its_subject() -> None:
    from src.orchestrator.story import _hashes, _titled

    assert _hashes("Fixed in 577bcb4 + 200e8a9 on daw-beat-fixes; 1234567 is a number") == [
        "577bcb4", "200e8a9"]
    assert _titled("From Laurel, on mail 23759. BUILT: a seat") == "BUILT: a seat"
    assert _titled("From Willow, about mails 12 and 13: the lamp is set") == "the lamp is set"
    assert _titled("From the harbour: the lamp is set") == "From the harbour: the lamp is set"
    assert _titled("Rowan: main is live") == "Rowan: main is live"


async def test_a_things_own_id_opens_its_story_whole_or_by_its_first_letters(
    actions: Actions,
) -> None:
    """The console's lists carry the id of a thing, and agents write its first eight letters."""
    d = uuid.UUID("d1d2d3d4-0000-4000-8000-0000000000d1")     # begins with a letter, as it must
    await actions.pool.execute(
        "INSERT INTO objects (id, type, canonical, status, created_at) "
        "VALUES ($1, 'Decision', 'decision:1d0a1d0a1d0a', 'active', $2)", d, T0)
    await _say(actions, d, "summary", "Use felt.", "agent:maker", T0)
    for ref in (str(d), str(d)[:8]):
        story = await read_story(actions.pool, ref, files=_files)
        assert story is not None and story["ref"] == "decision:1d0a1d0a1d0a", ref
    assert await read_story(actions.pool, "00000000-0000-0000-0000-000000000000") is None


async def test_first_letters_that_are_all_digits_are_no_mail_number(actions: Actions) -> None:
    """One id in forty begins with eight digits: it opened nothing."""
    await actions.pool.execute(
        "INSERT INTO objects (id, type, canonical, created_at) VALUES "
        "('12345678-1111-4111-8111-111111111111', 'Decision', 'decision:1d0a1d0a1d0b', $1)", T0)
    story = await read_story(actions.pool, "12345678", files=_files)
    assert story is not None and story["ref"] == "decision:1d0a1d0a1d0b"
    assert await read_story(actions.pool, "87654321", files=_files) is None


async def test_every_folder_is_asked_by_one_program_and_an_unknown_hash_hides_no_other(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import subprocess

    from src.orchestrator import story as mod

    heads, paths = [], []
    for n in range(14):                       # more than one dozen, and one name with a space
        repo = tmp_path / (f"re po{n}" if n == 3 else f"repo{n}")
        repo.mkdir()
        def git(*a: str, repo: Any = repo) -> str:
            return subprocess.run(
                ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                check=True, capture_output=True, text=True, timeout=30,
                env=_FIXED_GIT).stdout.strip()
        git("init", "-q")
        git("commit", "-q", "--allow-empty", "-m", f"Work {n}")
        heads.append(git("rev-parse", "HEAD"))
        paths.append(str(repo))
    started = []
    real = asyncio.create_subprocess_exec

    async def counted(*a: Any, **k: Any) -> Any:
        started.append(a[0])
        return await real(*a, **k)
    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", counted)
    assert all(re.search(r"[a-f]", h[:10]) for h in (heads[3], heads[13]))
    got = await mod._git_has(
        [*paths, str(tmp_path / "gone")], [heads[3][:10], "deadbeef00", heads[13][:10]])
    assert len(started) == 1
    assert got[3][heads[3][:10]]["title"] == "Work 3" and got[3][heads[3][:10]]["full"] == heads[3]
    assert got[13][heads[13][:10]]["title"] == "Work 13" and got[14] == {}
    assert not any("deadbeef00" in g for g in got)


async def test_the_first_eight_letters_of_an_objects_own_id_are_known_as_agents_write_them(
        actions: Actions) -> None:
    from src.orchestrator.story_names import known

    # fixed ids, each beginning with a letter: an id that begins with eight digits is taken for a mail
    # number on purpose, so a random one made this test fail about once in forty
    first, work = "a1b2c3d4-0000-4000-8000-000000000001", "c3d4e5f6-0000-4000-8000-000000000002"
    for oid, kind, name in ((first, "Decision", "decision:0a0a0a0a0a0a"),
                            (work, "Thread", "thread:0c0c0c0c0c0c")):
        await actions.pool.execute(
            "INSERT INTO objects (id, type, canonical, status, created_at) "
            "VALUES ($1::uuid, $2, $3, 'active', $4)", oid, kind, name, T0)
    eight = str(first)[:8]
    # a second object whose id begins with the same eight letters: the earliest one is named
    await actions.pool.execute(
        "INSERT INTO objects (id, type, canonical, status, created_at) "
        "SELECT (substr($2, 1, 8) || '-ffff-4fff-8fff-ffffffffffff')::uuid, type, 'decision:0b0b0b0b0b0b', status, created_at + interval '1 hour' "
        "FROM objects WHERE id = $1::uuid", str(first), eight)
    got = await known(actions.pool, [eight, str(work)[:8], "decision " + eight, "00000000", str(first)[:7]])
    assert got[eight] == "decision:0a0a0a0a0a0a"                       # several under one prefix: the earliest
    assert got[str(work)[:8]] == "thread:0c0c0c0c0c0c"                 # a work item by its own id
    assert "00000000" not in got and "decision " + eight not in got    # a name nobody knows, and a phrase, are not names
    assert str(first)[:7] not in got                                   # seven letters are looked for as a hash only


async def test_the_names_are_asked_for_by_range_on_the_pattern_index(actions: Actions) -> None:
    # On a nearly empty table two indexes cost the same and the planner's choice is chance,
    # so it is asked over enough rows; they are taken back and the figures read again after.
    async with actions.pool.acquire() as conn:
        tr = conn.transaction()
        await tr.start()
        try:
            await conn.execute(
                "INSERT INTO objects (id, type, canonical) SELECT gen_random_uuid(), 'Decision', "
                "'decision:' || md5(n::text) FROM generate_series(1, 5000) n")
            await conn.execute("ANALYZE objects")
            plan = "\n".join(r[0] for r in await conn.fetch(
                "EXPLAIN SELECT canonical FROM objects o WHERE o.type = 'Decision' "
                "AND o.canonical ~>=~ ('decision:' || 'abcdef12') "
                "AND o.canonical ~<~ ('decision:' || 'abcdef12' || 'g') LIMIT 1"))
        finally:
            await tr.rollback()
            await conn.execute("ANALYZE objects")
    assert "objects_type_canonical_pattern_idx" in plan, plan


async def test_what_a_machine_wrote_is_not_what_the_agent_did_next_to_the_answer(
        actions: Actions) -> None:
    ask = await _mail(actions, "agent:boss5", "agent:worker5", "Please wire the lamp.", T0)
    answer = await _mail(actions, "agent:worker5", "agent:boss5", "Wired.",
                         T0 + timedelta(minutes=10), reply_to=ask)
    await _mail(actions, "agent:worker5", "agent:boss5", "worker just compaction, new generation 4",
                T0 + timedelta(minutes=9), grade="fyi")
    await _mail(actions, "agent:worker5", "agent:boss5", "stopping; assignment 12ab (wire it)",
                T0 + timedelta(minutes=11), grade="fyi")
    real_before = await _mail(actions, "agent:worker5", "agent:boss5", "Started on the wiring.",
                              T0 + timedelta(minutes=2), grade="fyi")
    real_after = await _mail(actions, "agent:worker5", "agent:boss5", "Next the fan.",
                             T0 + timedelta(minutes=30), grade="fyi")
    story = await read_story(actions.pool, f"message:{answer}", files=_files)
    around = story["around"]
    assert [e["ref"] for e in around["before"]] == [f"message:{real_before}"]
    assert [e["ref"] for e in around["after"]] == [f"message:{real_after}"]


async def test_a_hash_looked_for_in_the_repositories_is_not_looked_for_again(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.orchestrator import story as story_mod

    proj = await _obj(actions, "SoftwareProject", "repo:harbor", T0)
    await _say(actions, proj, "on_disk_path", "/nowhere/harbor", "test")
    asked: list[list[str]] = []

    async def none_here(paths: list[str], hashes: list[str]) -> list[dict[str, dict[str, str]]]:
        asked.append(list(hashes))
        return [{} for _ in paths]

    monkeypatch.setattr(story_mod, "_git_has", none_here)
    story_mod._GIT_SEEN.clear()
    assert await story_mod._commit_objects(actions.pool, ["abcdef12"], "harbor") == []
    looked = len(asked)                            # the story's own folder, then the others
    assert looked >= 1
    assert await story_mod._commit_objects(actions.pool, ["abcdef12"], "harbor") == []
    assert len(asked) == looked                    # the second look asked nobody
    story_mod._GIT_SEEN.clear()


async def test_an_agent_is_headed_as_the_map_names_it_by_its_seat_and_which_holder(
        actions: Actions) -> None:
    seat = await _obj(actions, "Seat", "seat:33334444", T0)
    await _say(actions, seat, "handle", "harbourmaster", "test")
    agent = await _obj(actions, "Agent", "agent:aa11bb22-iii", T0)
    await _say(actions, agent, "name", "claude-sonnet-5-5 in harbor", "fleet-observer")
    await _link(actions, agent, seat, "holds")
    story = await read_story(actions.pool, "agent:aa11bb22-iii")
    assert story["thing"]["title"] == "Harbourmaster, generation 3"           # a name with a capital, the holder in words
    assert {"label": "named", "value": "claude-sonnet-5-5 in harbor"} in story["thing"]["fields"]
    lone = await _obj(actions, "Agent", "agent:cc33dd44", T0)
    await _say(actions, lone, "name", "claude-sonnet-5-5 in harbor", "fleet-observer")
    await _say(actions, lone, "project", "harbor", "fleet-observer")
    assert (await read_story(actions.pool, "agent:cc33dd44"))["thing"]["title"] == (
        "an agent in harbor")


async def test_commits_a_decision_is_linked_to_are_its_changes_and_the_writer_is_not_the_holder(
        actions: Actions, tmp_path: Any) -> None:
    from src.ingest.commit_writers import Written
    from src.orchestrator import story as story_mod

    dec = await _obj(actions, "Decision", "decision:bcbcbcbcbcbc", T0)
    await _say(actions, dec, "summary", "Build the jetty.", "agent:maker-jetty")
    proj = await _obj(actions, "SoftwareProject", "repo:jetty", T0)
    c = await _obj(actions, "Commit", "commit:123456abcdef", T0)
    await _say(actions, c, "subject", "Jetty planks", "git", T0)
    await _link(actions, c, proj, "in_repo")
    holder = await _obj(actions, "Agent", "agent:holder-of-the-folder", T0)
    await _link(actions, c, holder, "committed_by")          # git's reader credits the holder
    await _link(actions, dec, c, "decided_in")
    story_mod._WRITERS.of["commit:123456abcdef"] = Written("agent:real-writer", True)
    try:
        story = await read_story(actions.pool, "decision:bcbcbcbcbcbc", files=_files)
        [change] = story["changed"]
        assert change["by"] == "agent:real-writer" and change["joined"] is True
        assert story["names"] == []
    finally:
        story_mod._WRITERS.of.clear()
    unknown = await read_story(actions.pool, "decision:bcbcbcbcbcbc", files=_files)
    assert unknown["changed"][0]["by"] is None        # not certain: not the holder either


async def test_the_mails_of_an_exchange_carry_plain_names_not_only_addresses(
        actions: Actions) -> None:
    seat = await _obj(actions, "Seat", "seat:5566aabb", T0)
    await _say(actions, seat, "handle", "Quartermaster", "test")
    ask = await _mail(actions, "agent:boss-q", "seat:5566aabb", "Please count the oars.", T0)
    notice = await _mail(actions, "cron:undelivered", "agent:boss-q",
                         "Not delivered yet: your mail has not been opened.",
                         T0 + timedelta(minutes=6), reply_to=ask, grade="fyi")
    story = await read_story(actions.pool, f"message:{notice}", files=_files)
    by_ref = {e["ref"]: e for e in story["exchange"]}
    first, second = by_ref[f"message:{ask}"], by_ref[f"message:{notice}"]
    assert first["to_name"] == "Quartermaster" and first["name"] is None   # an agent with no name
    assert second["name"] == "the system" and second["to_name"] is None


async def test_a_name_by_its_first_letters_opens_the_story_with_or_without_its_kind(
        actions: Actions) -> None:
    commit = await _obj(actions, "Commit", "commit:0a1b2c3d4e5f", T0)
    await _say(actions, commit, "subject", "A plank", "git", T0)
    dec = await _obj(actions, "Decision", "decision:9f8e7d6c5b4a", T0)
    await _say(actions, dec, "summary", "A rule.", "agent:maker-q", T0)
    for ref, want in (("commit:0a1b2c3d", "commit:0a1b2c3d4e5f"), ("0a1b2c3d", "commit:0a1b2c3d4e5f"),
                      ("decision:9f8e7d", "decision:9f8e7d6c5b4a"), ("commit:ffffffff", None)):
        story = await read_story(actions.pool, ref, files=_files)
        assert (story["ref"] if story else None) == want, ref
