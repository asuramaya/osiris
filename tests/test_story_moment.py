"""The moment of a story: the sure line in the agent's conversation where the thing was made,
beside the story where it is read in time, after it where it is not, and nothing where the way
back is not sure. The person's words before the work are read from that same conversation."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.actions.core import Actions
from src.api.app import create_app, get_pool
from src.ingest import agent_sessions
from src.orchestrator import story_moment
from src.orchestrator.story_moment import MomentShelf, second_call, story_with_moment


@pytest.fixture(autouse=True)
def no_hurry(monkeypatch: pytest.MonkeyPatch) -> None:
    """On a busy computer the 50 ms of a first answer run out by chance. A test that is about
    the wait sets its own."""
    monkeypatch.setattr(story_moment, "FIRST_ANSWER_S", 20.0)

WORK = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.UTC)
SID = "0123abcd-0000-4000-8000-000000000002"


def _story(kind: str = "decision") -> dict[str, Any]:
    return {"ref": "decision:aaaaaaaaaaaa", "kind": kind, "asked": None, "sources": ["answers"],
            "changed": [], "answered": {"kind": "decision", "ref": "decision:aaaaaaaaaaaa",
                                        "who": "agent:maker-g1", "at": WORK.isoformat(),
                                        "text": "Ship the brass lamp."}}


def _moment(path: str, offset: int) -> agent_sessions.Moment:
    return agent_sessions.Moment(SID, path, offset, "uuid-9", WORK, "exact")


def _conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch | None = None,
                  ) -> tuple[str, int]:
    """A conversation file: a person's words, a notice, then the line where the work was made.
    Given a monkeypatch, the job and the folder of conversations are made too, so that the
    conversation route could open it."""
    def line(kind: str, content: Any, at: dt.datetime) -> str:
        return json.dumps({"type": kind, "timestamp": at.isoformat().replace("+00:00", "Z"),
                           "uuid": "uuid-9" if kind == "assistant" else f"u-{kind}",
                           "message": {"role": kind, "content": content}},
                          separators=(",", ":"))

    rows = [
        line("user", "Please choose the lamp for the porch.", WORK - dt.timedelta(minutes=20)),
        line("user", "┌─ osiris mail · DM #9 ──\n│ from : x", WORK - dt.timedelta(minutes=5)),
        line("assistant", [{"type": "text", "text": "Ship the brass lamp."}], WORK),
        line("user", "typed after the work", WORK + dt.timedelta(minutes=3))]
    folder = tmp_path / "projects" / "folder"
    folder.mkdir(parents=True)
    path = folder / f"{SID}.jsonl"
    path.write_text("\n".join(rows) + "\n")
    if monkeypatch is not None:
        from src.orchestrator import conversation, home

        (tmp_path / "jobs" / SID[:8]).mkdir(parents=True)
        (tmp_path / "jobs" / SID[:8] / "state.json").write_text(json.dumps({"sessionId": SID}))
        monkeypatch.setattr(home, "JOBS", tmp_path / "jobs")
        monkeypatch.setattr(conversation, "PROJECTS", tmp_path / "projects")
    offset = len(("\n".join(rows[:3]) + "\n").encode())      # the work line ends here
    return str(path), offset - len(rows[2].encode()) - 1


async def test_a_moment_read_in_time_comes_with_the_story_and_the_persons_words(
        actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, offset = _conversation(tmp_path, monkeypatch)

    async def found(pool: Any, *, agent_id: str, text: str, at: dt.datetime) -> Any:
        assert (agent_id, text) == ("agent:maker-g1", "Ship the brass lamp.")
        return _moment(path, offset)

    monkeypatch.setattr(agent_sessions, "find_moment", found)
    out = await story_with_moment(actions.pool, _story(), MomentShelf())
    assert out["moment_pending"] is False
    assert out["moment"] == {"session": SID, "job": SID[:8], "at": WORK.isoformat(),
                             "line": offset, "line_uuid": "uuid-9", "sure": "exact",
                             "who": "agent:maker-g1"}
    # the line at that offset, in the file the conversation route of the job opens, is the work
    with open(path, "rb") as f:
        f.seek(out["moment"]["line"])
        assert b'"uuid":"uuid-9"' in f.readline()
    ask = out["asked"]
    assert ask["kind"] == "person" and ask["text"] == "Please choose the lamp for the porch."
    assert ask["before_the_work_s"] == 1200 and "conversation" in out["sources"]
    assert "_path" not in json.dumps(out)


async def test_a_moment_that_takes_longer_follows_by_its_own_address(
        actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, offset = _conversation(tmp_path, monkeypatch)

    async def slow(pool: Any, *, agent_id: str, text: str, at: dt.datetime) -> Any:
        await asyncio.sleep(0.3)
        return _moment(path, offset)

    monkeypatch.setattr(agent_sessions, "find_moment", slow)
    monkeypatch.setattr(story_moment, "FIRST_ANSWER_S", 0.05)
    shelf = MomentShelf()
    first = await story_with_moment(actions.pool, _story(), shelf)
    assert first["moment"] is None and first["moment_pending"] is True
    later = await second_call(actions.pool, _story(), shelf)
    assert later["moment_pending"] is False and later["moment"]["line_uuid"] == "uuid-9"
    assert later["asked"]["text"] == "Please choose the lamp for the porch."


async def test_where_the_way_back_is_not_sure_there_is_no_moment_and_no_guess(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(*a: Any, **k: Any) -> None:
        return None

    monkeypatch.setattr(agent_sessions, "find_moment", none)
    out = await story_with_moment(actions.pool, _story(), MomentShelf())
    assert out["moment"] is None and out["moment_pending"] is False and out["asked"] is None

    async def broken(*a: Any, **k: Any) -> None:
        raise OSError("transcript gone")

    monkeypatch.setattr(agent_sessions, "find_moment", broken)
    gone = await story_with_moment(actions.pool, _story(), MomentShelf())
    assert gone["moment"] is None and gone["moment_pending"] is False
    thing = {"ref": "seat:1", "kind": "seat", "asked": None}
    assert (await story_with_moment(actions.pool, thing, MomentShelf()))["moment"] is None


async def test_a_commit_leads_to_the_conversation_where_it_was_made(
        actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, offset = _conversation(tmp_path)

    async def commit_moment(pool: Any, *, subject: str, authored_at: dt.datetime) -> Any:
        assert subject == "Ship the brass lamp"
        return "agent:maker-g1", _moment(path, offset)

    monkeypatch.setattr(agent_sessions, "find_commit_moment", commit_moment)
    story = {"ref": "commit:bbbbbbbbbbbb", "kind": "commit", "asked": None, "answered": None,
             "sources": [], "changed": [{"title": "Ship the brass lamp", "at": WORK.isoformat()}]}
    out = await story_with_moment(actions.pool, story, MomentShelf())
    assert out["moment"]["who"] == "agent:maker-g1" and out["moment"]["session"] == SID
    assert out["asked"]["kind"] == "person"


async def test_the_moment_route_is_private_and_answers_after_the_story(
        actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    from datetime import UTC, datetime

    dec = await actions.create_or_find_object("Decision", "decision:e1e1e1e1e1e1", "test")
    await actions.assert_property(dec, "summary", "A decision with no way back.",
                                  "agent:maker-g1", datetime.now(UTC), 0.9)
    app = create_app()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    here = httpx.ASGITransport(app=app, client=("127.0.0.1", 5))
    async with httpx.AsyncClient(transport=here, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        story = (await c.get("/story", params={"ref": "decision:e1e1e1e1e1e1"})).json()
        assert story["moment"] is None and story["moment_pending"] is False
        again = await c.get("/story/moment", params={"ref": "decision:e1e1e1e1e1e1"})
        assert again.status_code == 200 and again.json()["moment"] is None
        assert (await c.get("/story/moment")).status_code == 404
    elsewhere = httpx.ASGITransport(app=app, client=("203.0.113.9", 5))
    async with httpx.AsyncClient(transport=elsewhere, base_url="http://127.0.0.1:8011",
                                 timeout=60) as c:
        assert (await c.get("/story/moment", params={"ref": "x"})).status_code == 403
    await app.state.warm.close()
    assert story_moment.KEEP > 0


def test_the_line_is_looked_for_in_the_file_the_route_opens_and_no_jump_where_it_is_not(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The same session can lie in two folders, a copy that is longer: the moment was found in
    one file, the route opens the other, and the line is the one with the same id there."""
    path, offset = _conversation(tmp_path, monkeypatch)
    other = tmp_path / "elsewhere" / f"{SID}.jsonl"
    other.parent.mkdir()
    other.write_text('{"uuid":"first-line-only-here"}\n' + Path(path).read_text())
    shift = len(b'{"uuid":"first-line-only-here"}\n')
    assert story_moment.route_offset(SID[:8], str(other), offset + shift, "uuid-9") == (
        SID[:8], offset)
    # the route's file is not the moment's file, and the line is not in it: no jump
    assert story_moment.route_offset(SID[:8], str(other), 5, "no-such-id") == (None, 5)
    assert story_moment.route_offset(None, path, 7, "uuid-9") == (None, 7)
    assert story_moment.route_offset("nojob000", path, 7, "uuid-9") == (None, 7)
    # a session that is not the one its job runs now has no job
    assert story_moment.job_of("ffffffff-0000-4000-8000-00000000000f") is None
