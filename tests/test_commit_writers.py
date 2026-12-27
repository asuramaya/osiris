"""A commit stands with who wrote it, where the transcripts prove it, and nowhere else."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.ingest import commit_writers as cw
from src.ingest.agent_sessions import record_agent_session
from src.orchestrator import global_map as gm
from src.orchestrator import project_map as pm

NOW = dt.datetime.now(dt.UTC).replace(microsecond=0)
T0 = NOW - dt.timedelta(hours=5)
ONE, TWO = cw._LINK + "one", cw._LINK + "two"
MINE, THEIRS = "The shed is painted in blue", "The door of the shed opens inwards"


def _git(repo: Path, *args: str, at: dt.datetime = T0) -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": at.isoformat(), "GIT_COMMITTER_DATE": at.isoformat(),
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@example.org", *args],
        check=True, capture_output=True, text=True, env=env, timeout=30).stdout.strip()


def _commit(repo: Path, title: str, link: str, minutes: int) -> str:
    words = title + (f"\n\nClaude-Session: {link}" if link else "")
    _git(repo, "commit", "--allow-empty", "-m", words, at=T0 + dt.timedelta(minutes=minutes))
    return "commit:" + _git(repo, "rev-parse", "--short=12", "HEAD")


def _wrote(minutes: int, words: str, kind: str = "tool_use") -> str:
    at = (T0 + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    return json.dumps({"type": "assistant", "timestamp": at, "message": {"content": [
        {"type": kind, "name": "Bash", "input": {"command": words}}]}}, separators=(",", ":"))


async def _session(a: Actions, folder: Path, agent: str, sid: str, *lines: str) -> None:
    file = folder / f"{sid}.jsonl"
    file.write_text("\n".join(lines) + "\n")
    await record_agent_session(a.pool, agent_id=agent, session_id=sid, source_path=str(file),
                               at=T0 - dt.timedelta(hours=1), to_at=NOW)


@pytest.fixture
async def shed(actions: Actions, tmp_path: Path) -> dict[str, Any]:
    """Two workers' commits read into the graph from the folder of a third, who joins them."""
    # not among the tables emptied between tests, and a transcript left over would fit as well
    await actions.pool.execute("DELETE FROM agent_sessions")
    repo = tmp_path / "shed"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    refs = {"mine": _commit(repo, MINE, ONE, 0), "later": _commit(repo, "Wip", ONE, 60)}
    _git(repo, "switch", "-qc", "side")
    refs["theirs"] = _commit(repo, THEIRS, TWO, 90)
    refs["plain"] = _commit(repo, "A commit that carries no link at all", "", 120)
    _git(repo, "switch", "-q", "main")
    a = actions
    project = await a.create_or_find_object("SoftwareProject", "repo:shed", "test")
    await a.assert_property(project, "on_disk_path", str(repo), "test", NOW, 0.9)
    for n in ("ada", "bo", "joiner"):
        agent = await a.create_or_find_object("Agent", f"agent:{n}", "test")
        seat = await a.create_or_find_object("Seat", f"seat:{n}", "test")
        await a.assert_property(seat, "handle", n, "test", NOW, 0.9)
        await a.create_link(agent, project, "works_in", "test", NOW, 0.9)
        await a.create_link(agent, seat, "holds", "test", NOW, 0.9)
    joiner = await a.create_or_find_object("Agent", "agent:joiner", "test")
    for ref in refs.values():
        o = await a.create_or_find_object("Commit", ref, "test")
        await a.assert_property(o, "subject", ref, "test", NOW, 0.9)
        await a.create_link(o, project, "in_repo", "test", NOW, 0.9)
        await a.create_link(o, joiner, "committed_by", "test", NOW, 0.9)
    return {"repo": repo, "refs": refs, "folder": tmp_path}


async def test_the_link_of_the_conversation_leads_to_the_writer(
    actions: Actions, shed: dict[str, Any],
) -> None:
    r, folder = shed["refs"], shed["folder"]
    # the words were written into a file first, so no `git commit` stands beside them
    await _session(actions, folder, "agent:ada", "ada-session",
                   _wrote(-3, f"cat > words <<'E'\n{MINE}\n\nClaude-Session: {ONE}\nE"))
    await _session(actions, folder, "agent:bo", "bo-session",
                   _wrote(89, f"git commit -m '{THEIRS}\n\nClaude-Session: {TWO}'"),
                   _wrote(119, "git commit -m 'A commit that carries no link at all'"))
    w = cw.Writers(folder)
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert w.of == {r["mine"]: cw.Written("agent:ada", True),
                    r["later"]: cw.Written("agent:ada", True),      # the same link, a short title
                    r["theirs"]: cw.Written("agent:bo", False),
                    r["plain"]: cw.Written("agent:bo", False)}
    assert w.learned == 1

    got = await gm.count(actions.pool)
    out = await pm.inside(actions.pool, got, [], "shed", 4, None, w)
    assert out is not None
    by = {t[0]: out["agents"][t[3]]["id"] for t in out["things"]}
    assert by == {r["mine"]: "seat:ada", r["later"]: "seat:ada", r["theirs"]: "seat:bo",
                  r["plain"]: "seat:bo"}
    # only what the project's own folder holds was joined by somebody
    assert {out["things"][i][0]: n for i, n in out["joined"]} == {
        r["mine"]: "Joiner", r["later"]: "Joiner"}

    _git(shed["repo"], "merge", "-q", "--ff-only", "side")
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert w.of[r["theirs"]] == cw.Written("agent:bo", True) and w.learned == 2
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert w.learned == 2


async def test_what_is_not_certain_stays_where_it_is(
    actions: Actions, shed: dict[str, Any],
) -> None:
    r, folder = shed["refs"], shed["folder"]
    said = f"{MINE}\n\nClaude-Session: {ONE}"
    # two transcripts fit; a third only read of the other commit, in words that are no call
    await _session(actions, folder, "agent:ada", "ada-session", _wrote(-3, said))
    await _session(actions, folder, "agent:bo", "bo-session", _wrote(-2, said),
                   _wrote(89, f"{THEIRS}\n\nClaude-Session: {TWO}", kind="text"))
    w = cw.Writers(folder)
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert {x.agent for x in w.of.values()} == {None} and len(w.of) == 4
    out = await pm.inside(actions.pool, await gm.count(actions.pool), [], "shed", 4, None, w)
    assert out is not None and out["joined"] == []
    # nobody is proved, so the line shows nobody, not the holder of the folder who joined them
    assert {out["agents"][t[3]]["id"] for t in out["things"]} == {"nobody"}
    assert set(r.values()) == {t[0] for t in out["things"]}


async def test_a_folder_that_is_gone_is_no_harm_and_each_commit_is_worked_out_once(
    actions: Actions, shed: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    real = cw._git

    async def git(path: str, *args: str, given: str = "") -> str | None:
        asked.append(args[0])
        return None if len(asked) in (1, 3) else await real(path, *args, given=given)

    monkeypatch.setattr(cw, "_git", git)
    w, since = cw.Writers(shed["folder"]), NOW - dt.timedelta(days=1)
    await w.learn(actions.pool, since)
    await w.learn(actions.pool, since)
    assert w.of == {} and w.learned == 0        # git did not answer: nothing is settled
    await w.learn(actions.pool, since)
    await w.learn(actions.pool, since)
    assert len(w.of) == 4 and asked == [
        "rev-list", "rev-list", "log", "rev-list", "log", "rev-list"]


async def test_a_kept_picture_is_old_once_a_writer_is_found(
    actions: Actions, shed: dict[str, Any],
) -> None:
    await _session(actions, shed["folder"], "agent:ada", "ada-session",
                   _wrote(-3, f"{MINE}\n\nClaude-Session: {ONE}"))
    kept, got = pm.Insides(), await gm.count(actions.pool)
    kept.writers = cw.Writers(shed["folder"])

    async def joined() -> int:
        text = await kept.get(actions.pool, got, [], "shed", 4)
        assert text is not None
        return len(json.loads(text)["joined"])

    await joined()
    assert kept.writers._task is not None
    await kept.writers._task
    await joined()                              # the kept one at once, a new one behind it
    for t in list(kept._reading.values()):
        await t
    assert await joined() == 2, (kept.writers.of, kept.writers.learned, kept._learned)


async def test_a_commit_made_by_a_program_in_the_background_is_found_by_the_link_of_the_session(
    actions: Actions, shed: dict[str, Any],
) -> None:
    """The words of such a commit came from a file, no tool call holds them: the one conversation
    that records this link as its own (the line the harness writes when it connects to the
    service) is the session, and who worked in it then wrote the commit."""
    repo, folder = shed["repo"], shed["folder"]
    link = cw._LINK + "three"
    ref = _commit(repo, "Joined in the background by a program", link, 150)
    o = await actions.create_or_find_object("Commit", ref, "test")
    project = await actions.create_or_find_object("SoftwareProject", "repo:shed", "test")
    await actions.create_link(o, project, "in_repo", "test", NOW, 0.9)
    stamp = T0.isoformat().replace("+00:00", "Z")
    connected = json.dumps({"type": "attachment", "timestamp": stamp, "attachment": {
        "type": "remote_session_change", "url": link}}, separators=(",", ":"))
    mention = _wrote(151, f"echo {link}")        # a word that mentions it is no connection
    await _session(actions, folder, "agent:cy", "cy-session", connected, _wrote(10, "ls"))
    await _session(actions, folder, "agent:di", "di-session", mention)
    w = cw.Writers(folder)
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert w.of[ref] == cw.Written("agent:cy", True)       # on the folder's own branch


async def test_a_link_that_two_conversations_record_names_nobody(
    actions: Actions, shed: dict[str, Any],
) -> None:
    repo, folder = shed["repo"], shed["folder"]
    link = cw._LINK + "four"
    ref = _commit(repo, "Joined in the background twice claimed", link, 160)
    o = await actions.create_or_find_object("Commit", ref, "test")
    project = await actions.create_or_find_object("SoftwareProject", "repo:shed", "test")
    await actions.create_link(o, project, "in_repo", "test", NOW, 0.9)
    stamp = T0.isoformat().replace("+00:00", "Z")
    connected = json.dumps({"type": "attachment", "timestamp": stamp, "attachment": {
        "type": "remote_session_change", "url": link}}, separators=(",", ":"))
    await _session(actions, folder, "agent:cy", "cy-session", connected)
    await _session(actions, folder, "agent:di", "di-session", connected)
    w = cw.Writers(folder)
    await w.learn(actions.pool, NOW - dt.timedelta(days=1))
    assert w.of[ref].agent is None


def _record(link: str) -> str:
    return json.dumps({"type": "attachment", "attachment": {
        "type": "remote_session_change", "url": link}}, separators=(",", ":"))


def test_a_conversation_is_searched_in_pieces_and_only_what_is_new_is_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One search over a whole file held every other thread of the server for as long as it took.
    A record that two pieces cut is still found, and a file that grew is read from its old end."""
    monkeypatch.setattr(cw, "PIECE", 64)
    file = tmp_path / "talk.jsonl"
    link, late = cw._LINK + "five", cw._LINK + "six"
    for pad in range(0, 130, 7):                    # the record at every place between pieces
        file.write_text("x" * pad + "\n" + _record(link) + "\n")
        assert cw._own_links(str(file), (0, frozenset()))[1] == {link}
    file.write_text("y" * 3000 + "\n" + _record(link) + "\n" + "z" * 3000 + "\n")
    seen = cw._own_links(str(file), (0, frozenset()))
    assert seen[0] > 5000
    with open(file, "a") as f:
        f.write(json.dumps({"said": _record(cw._LINK + "quoted")}) + "\n" + _record(late) + "\n")
    # what was read is not read again: the start is spoiled, and its link is still known
    with open(file, "r+b") as f:
        f.write(b"n" * 4000)
    assert cw._own_links(str(file), seen)[1] == {link, late}
    file.write_text(_record(late) + "\n")           # shorter than before: another file
    assert cw._own_links(str(file), seen)[1] == {late}
