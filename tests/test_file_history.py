"""The commits of one file (file_history.py): newest first, through its earlier names, in another
worktree, and never by a name that is not shown."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from src.api.app import create_app
from src.orchestrator import conversation, file_history
from src.orchestrator import session_files as sf

from tests.test_session_files import JOB, LONG, World, w  # noqa: F401


def _of(w: World, path: str, skip: int = 0, tree: str = "") -> dict[str, Any]:  # noqa: F811
    got = file_history.history(w.state, w.log, path, skip, tree=tree, home=w.home)
    assert got is not None
    return got


def _titles(got: dict[str, Any]) -> list[str]:
    return [c["title"] for c in got["commits"]]


def test_only_the_commits_that_touched_it_newest_first_and_by_its_earlier_name(
    w: World,  # noqa: F811
) -> None:
    w.repo({"old name.txt": LONG, "b.txt": "b\n"})
    w.put({"b.txt": "c\n"})
    w.git("commit", "-qam", "only the other")
    w.git("mv", "old name.txt", "sub-new.txt")
    w.git("commit", "-qam", "another <b>name</b>")
    w.put({"sub-new.txt": LONG + "more\n"})
    w.git("commit", "-qam", "a line")
    w.put({"sub-new.txt": LONG + "more\nnot committed\n"})
    got = _of(w, "sub-new.txt")
    assert _titles(got) == ["a line", "another <b>name</b>", "start"]
    assert [c.get("path") for c in got["commits"]] == [None, None, "old name.txt"]
    assert {c["who"] for c in got["commits"]} == {"Ada"} and "example.com" not in json.dumps(got)
    assert (got["more"], got["next"], got["hidden"], got["part"]) == (False, 3, 0, False)
    # each one's change is asked for by the name it has there
    last, moved, first = got["commits"]
    did = [sf.diff(w.state, w.log, c.get("path", "sub-new.txt"), c["id"], home=w.home)
           for c in (last, moved, first)]
    assert [d and d["state"] for d in did] == ["changed", "renamed", "new"]
    assert did[0] and did[0]["diffs"][0]["added"] == 1
    # a file that was taken away still has its history; one no commit knows has none
    w.git("rm", "-qf", "b.txt")
    w.put({"fresh.txt": "x\n"})
    assert _titles(_of(w, "b.txt")) == ["only the other", "start"]
    assert _of(w, "fresh.txt")["commits"] == []


def test_the_earlier_ones_come_by_the_page(w: World) -> None:  # noqa: F811
    w.repo({"a.txt": "0\n"})
    for n in range(1, 24):
        w.put({"a.txt": f"{n}\n"})
        w.git("commit", "-qam", f"step {n}")
    one = _of(w, "a.txt")
    two = _of(w, "a.txt", one["next"])
    assert len(one["commits"]) == 20 and one["more"] is True and one["next"] == 20
    assert _titles(one) + _titles(two) == [f"step {n}" for n in range(23, 0, -1)] + ["start"]
    assert two["more"] is False


def test_what_is_never_shown_has_no_history_here_either(
    w: World, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w.repo({".env": LONG, "a.txt": "a\n"})
    w.git("mv", ".env", "settings.txt")
    w.git("commit", "-qam", "a harmless name")
    assert _of(w, ".env") == {"commits": [], "more": False, "next": 0, "hidden": 0,
                              "part": False, "why": _of(w, ".env")["why"]}
    got = _of(w, "settings.txt")
    assert _titles(got) == ["a harmless name"] and got["hidden"] == 1
    assert ".env" not in json.dumps(got)
    for path in ("../yard/a.txt", "/etc/hostname", "", "a.txt\0", "./a.txt", "--all"):
        said = file_history.history(w.state, w.log, path, home=w.home)
        assert said is None or said["commits"] == []
    # out of time: what was said whole is given, and that it is not all
    whole = sf._Git.partly

    def late(self: Any, *args: str) -> tuple[bytes, str]:
        said, end = whole(self, *args)
        return (said[:-4], "late") if args[0] == "log" else (said, end)
    monkeypatch.setattr(sf._Git, "partly", late)
    assert _of(w, "a.txt") | {"next": 0} == {
        "commits": [], "more": False, "next": 0, "hidden": 0, "part": True}


def test_a_folder_without_git_says_so(w: World) -> None:  # noqa: F811
    w.put({"a.txt": "a\n"})
    assert _of(w, "a.txt")["why"] == file_history.NO_GIT


async def test_the_route_reads_another_worktree_and_only_from_this_machine(
    w: World, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w.repo({"a.txt": "a\n"})
    tree = w.home / "code" / "second"
    w.git("worktree", "add", "-q", "-b", "two", str(tree))
    (tree / "a.txt").write_text("b\n")
    w.git("commit", "-qam", "in the second", at=tree)
    monkeypatch.setattr(conversation, "find_job", lambda job: w.state if job == JOB else None)
    monkeypatch.setattr(conversation, "find_transcript", lambda state: w.log)
    app = create_app()

    async def get(job: str = JOB, host: str = "127.0.0.1", **params: str) -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.get(f"/sessions/{job}/files/history", params=params)

    assert _titles((await get(path="a.txt")).json()) == ["start"]
    there = await get(path="a.txt", tree=sf.tree_id(tree))
    assert _titles(there.json()) == ["in the second", "start"]
    assert (await get(path="../x")).status_code == 404
    assert (await get(job="nobody", path="a.txt")).status_code == 404
    assert (await get(host="10.0.0.9", path="a.txt")).status_code == 403
