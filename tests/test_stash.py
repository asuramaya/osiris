"""The commits git makes for itself at `git stash` are nobody's change: not taken in, and the ones
taken in before are hidden, never deleted. A person's own commit with such a title stays."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from src.actions.core import Actions
from src.ingest import gitlog
from src.ingest.stash import hide_stashes, is_stash
from src.orchestrator import story, story_thing
from src.orchestrator.search_quick import quick_search


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.org",
           "GIT_COMMITTER_NAME": "Ada", "GIT_COMMITTER_EMAIL": "ada@example.org"}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env, timeout=30).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Two changes of a person, one of them titled like git's own, and work put aside in every
    way git knows: plain, with one's own words and new files, and away from a branch."""
    at = tmp_path / "made"
    at.mkdir()
    _git(at, "init", "-q", "-b", "main")
    (at / "a.txt").write_text("1")
    _git(at, "add", ".")
    _git(at, "commit", "-q", "-m", "The parser reads a line")
    (at / "a.txt").write_text("2")
    _git(at, "commit", "-q", "-am", "WIP on main: the parser reads two lines")
    (at / "a.txt").write_text("3")
    _git(at, "stash", "-q")
    (at / "a.txt").write_text("4")
    (at / "new.txt").write_text("n")
    _git(at, "stash", "push", "-q", "-u", "-m", "half a thought")
    _git(at, "checkout", "-q", "--detach")
    (at / "a.txt").write_text("5")
    _git(at, "stash", "-q")
    _git(at, "checkout", "-q", "main")
    return at


MINE = ["The parser reads a line", "WIP on main: the parser reads two lines"]


def test_the_reader_takes_only_what_a_person_made(repo: Path) -> None:
    assert [c.subject for c in gitlog.read_commits(str(repo))] == MINE
    # a branch somebody made from what was put aside reaches git's own commits without refs/stash
    _git(repo, "branch", "rescued", "stash@{1}")
    assert len(_git(repo, "log", "--branches", "--format=%h").split()) == 5
    assert [c.subject for c in gitlog.read_commits(str(repo))] == MINE


def test_a_title_alone_is_no_proof() -> None:
    here = "1a2b3c4d5e6f7a8b"
    index = "index on main: 1a2b3c4 A title"
    assert is_stash("WIP on main: 1a2b3c4 A title", [(here, "A title"), ("99", index)])
    assert is_stash(index, [(here, "A title")])
    assert is_stash("On main: words", [(here, "A title"), ("99", index)])
    assert is_stash("untracked files on main: 1a2b3c4 A title", [])
    assert not is_stash("WIP on main: 1a2b3c4 A title", [(here, "A title")])
    assert not is_stash("index on main: 1a2b3c4 A title", [("ffff", "Another")])
    assert not is_stash("On main: words", [(here, "A title"), ("99", "A second branch")])
    assert not is_stash("On call: page the right person", [(here, "A title")])
    assert not is_stash("untracked files on main: 1a2b3c4 A title", [(here, "A title")])


async def _taken_in_as_before(
    actions: Actions, repo: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def all_of_them(path: str, *, limit: int | None = None) -> list[gitlog.Commit]:
        return gitlog.parse_git_log(_git(
            repo, "log", "--branches", "--reflog", "--glob=refs/stash", "--reverse",
            f"--pretty=format:{gitlog._FMT}"))

    async def none(actions: Actions, actor: str) -> int:
        return 0

    with monkeypatch.context() as m:
        m.setattr(gitlog, "read_commits", all_of_them)
        m.setattr(gitlog, "hide_stashes", none)
        await gitlog.ingest_repo(actions, str(repo))


async def test_those_taken_in_before_are_hidden_everywhere_and_none_is_deleted(
    actions: Actions, repo: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator import global_map as gm
    from src.orchestrator import project_map as pm
    from src.orchestrator.compositions import run_spec

    await _taken_in_as_before(actions, repo, monkeypatch)
    pool = actions.pool
    count = "SELECT count(*) FROM objects WHERE type = 'Commit'"
    before = await pool.fetchval(count)
    assert before > len(MINE) + 4
    head = _git(repo, "rev-parse", "--short=12", "main").strip()
    mine = await pool.fetchval("SELECT id FROM objects WHERE canonical = $1", f"commit:{head}")
    assert len(await story._links_to(pool, mine, ["follows"])) >= 4      # it did show them

    aside = await pool.fetchval("SELECT object_id FROM current_assertions WHERE name = 'subject' "
                                "AND value #>> '{}' = 'On main: half a thought'")
    await actions.assert_property(aside, "summary", "a heron by the water", "git",
                                  datetime.now(UTC), 0.9)
    assert (await quick_search(pool, "heron", 20))["hits"]

    await gitlog.ingest_repo(actions, str(repo))

    assert await pool.fetchval(count) == before                          # nothing is gone
    assert await pool.fetchval(count + " AND status = 'active'") == len(MINE)
    assert await story._links_to(pool, mine, ["follows"]) == []
    groups = await story_thing.linked(pool, mine)
    assert [(g["direction"], g["type"], g["n"]) for g in groups if g["type"] == "follows"] == [
        ("out", "follows", 1)]
    assert (await story_thing.one_group(pool, mine, "follows", "in"))["n"] == 0
    listed = str(await run_spec(pool, {"op": "select", "scope": {
        "limit": 100, "project": ["made"], "lines": True}}, None, name="table"))
    drawn = str(await pm.inside(pool, await gm.count(pool), [], "made", 4000))
    found = str(await quick_search(pool, "heron", 20))
    for shown in (listed, drawn, found):
        assert not [w for w in ("index on", "untracked files", "half a thought", "(no branch)")
                    if w in shown]
    git_own = [r["canonical"] for r in await pool.fetch(
        "SELECT canonical FROM objects WHERE type = 'Commit' AND status = 'archived'")]
    assert len(git_own) == before - len(MINE)
    assert not [c for c in git_own if c in listed + drawn + found]
    assert f"commit:{head}" in listed and head in drawn and "heron by" not in found


async def test_one_shown_again_on_purpose_stays(
    actions: Actions, repo: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _taken_in_as_before(actions, repo, monkeypatch)
    hidden = await hide_stashes(actions, "git")
    assert hidden > 4 and await hide_stashes(actions, "git") == 0
    one = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type = 'Commit' AND status = 'archived' LIMIT 1")
    await actions.set_status(one, "active", "wanted", "agent:ada")
    await gitlog.ingest_repo(actions, str(repo))
    assert await actions.pool.fetchval("SELECT status FROM objects WHERE id = $1", one) == "active"
