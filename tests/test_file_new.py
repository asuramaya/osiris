# ruff: noqa: E501
"""New files and folders and other names for them (orchestrator/file_new.py): what is refused, and that nothing that
exists is ever written over."""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.orchestrator import file_new, session_files

from tests.test_file_save import World, client, w  # noqa: F401


def _make(w: World, path: str, kind: str = "file", **kw: Any) -> dict[str, Any]:  # noqa: F811
    return file_new.make(w.state, w.log, path, kind, home=w.home, **kw)


def _rename(w: World, path: str, name: str, **kw: Any) -> dict[str, Any]:  # noqa: F811
    return file_new.rename(w.state, w.log, path, name, home=w.home, **kw)


def _all(w: World) -> dict[str, str]:  # noqa: F811
    return {p.relative_to(w.yard).as_posix(): p.read_text() if p.is_file() else "/" for p in sorted(w.yard.rglob("*")) if ".git" not in p.parts}


def test_a_file_and_a_folder_are_made_only_where_nothing_is(w: World) -> None:  # noqa: F811
    assert _make(w, "docs", "folder") == {"ok": True, "path": "docs", "kind": "folder"}
    assert _make(w, "docs/new page.md") == {"ok": True, "path": "docs/new page.md", "kind": "file"}
    assert not stat.S_IMODE((w.yard / "docs/new page.md").stat().st_mode) & 0o111
    before = _all(w)
    for path, kind in (("a.py", "file"), ("a.py", "folder"), ("docs", "folder"), ("docs", "file")):
        got = _make(w, path, kind)
        assert got["ok"] is False and got["taken"] and "already" in got["detail"]
    # a link that leads nowhere is something too: it is not followed
    os.symlink(w.outside / "far.txt", w.yard / "link")
    assert _make(w, "link")["taken"] and not (w.outside / "far.txt").exists()
    (w.yard / "link").unlink()
    assert _all(w) == before


def test_places_and_names_that_are_refused(w: World) -> None:  # noqa: F811
    os.symlink(w.outside, w.yard / "way_out")
    for path, words in (("../x.txt", "not in the folder"), ("/etc/x", "not a path"), ("way_out/x.txt", "link"), (".git/x", ".git"),
                        ("sub/.GIT/x", ".git"), (".git", ".git"), ("nowhere/x.txt", "not there"), ("a.py/x", "not there"), ("", "a name"),
                        ("docs/", "a name"), ("..", "a name"), (" x", "a name"), ("a\nb", "not a name"), ("a\\b", "slash"), ("x" * 256, "too long"),
                        (".env", "secrets"), ("my_password.txt", "secrets")):
        got = _make(w, path)
        assert got["ok"] is False and words in got["detail"], (path, got)
    for path, name, words in (("a.py", "../b.py", "slash"), ("a.py", "", "a name"), ("a.py", ".env", "secrets"), ("a.py", ".git", ".git"), ("a.py", "a.py", "already"),
                              (".", "b", "itself"), ("", "b", "itself"), ("../elsewhere", "b", "not in the folder"), (".git/config", "b", ".git"),
                              ("way_out", "b", "link"), ("gone.py", "b", "not there")):
        got = _rename(w, path, name)
        assert got["ok"] is False and words in got["detail"], (path, name, got)
    (w.yard / ".env").write_text("KEY=1\n")
    assert "secrets" in _rename(w, ".env", "plain.txt")["detail"]
    assert _all(w) == {"a.py": "one\ntwo\n", ".env": "KEY=1\n", "way_out": "/"} and os.listdir(w.outside) == []


@pytest.mark.parametrize("old_system", [False, True])
def test_a_rename_never_writes_over_what_is_there(w: World, monkeypatch: pytest.MonkeyPatch, old_system: bool) -> None:  # noqa: F811
    if old_system:                                  # a system that cannot refuse a taken name by itself
        monkeypatch.setattr(file_new.ctypes, "CDLL", lambda *a, **k: object())
    (w.yard / "b.py").write_text("mine\n")
    for name in ("full", "empty"):
        (w.yard / name).mkdir()
    (w.yard / "full" / "x.txt").write_text("x\n")
    before = _all(w)
    for path, name in (("a.py", "b.py"), ("a.py", "empty"), ("full", "empty"), ("full", "b.py")):
        assert _rename(w, path, name)["taken"], (path, name)
    assert _all(w) == before
    assert _rename(w, "a.py", "c.py") == {"ok": True, "path": "c.py", "kind": "file"}
    assert _rename(w, "full", "kept") == {"ok": True, "path": "kept", "kind": "folder"}
    assert _rename(w, "kept/x.txt", "y.txt")["path"] == "kept/y.txt"
    assert _all(w) == {"b.py": "mine\n", "c.py": "one\ntwo\n", "empty": "/", "kept": "/", "kept/y.txt": "x\n"}


def test_a_folder_that_git_or_the_agent_stands_in_keeps_its_name(w: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    w.git("worktree", "add", "-q", "-b", "two", str(w.yard / "trees" / "two"))
    assert "git would lose it" in _rename(w, "trees", "woods")["detail"]
    (w.yard / "src" / "deep").mkdir(parents=True)
    place = session_files.place_in(w.state, w.log, home=w.home)
    monkeypatch.setattr(session_files, "place_in", lambda *a, **k: place)
    monkeypatch.setattr(session_files, "newest_cwd", lambda t: str(w.yard / "src" / "deep"))
    assert "works in that folder" in _rename(w, "src", "source")["detail"]
    monkeypatch.setattr(session_files, "newest_cwd", lambda t: str(w.yard))
    monkeypatch.setattr(file_new, "LOOKED", 0)
    assert "too much" in _rename(w, "src", "source")["detail"] and (w.yard / "src").is_dir()


def test_another_worktree_and_what_the_log_says(w: World, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    import logging

    tree = w.yard.parent / "second"
    w.git("worktree", "add", "-q", "-b", "two", str(tree))
    with caplog.at_level(logging.INFO, logger="osiris.file_save"):
        assert _make(w, "x.txt", tree=session_files.tree_id(tree))["ok"]
        assert _rename(w, "x.txt", "y.txt", tree=session_files.tree_id(tree))["ok"]
    assert (tree / "y.txt").exists() and not (w.yard / "x.txt").exists()
    said = [r.getMessage() for r in caplog.records]
    assert len(said) == 2 and all("the operator" in s and "x.txt" in s for s in said)
    assert _make(w, "x.txt", tree="0" * 12)["detail"] == session_files.NO_TREE


@pytest.mark.asyncio
async def test_the_routes_work_for_the_console_only(client: httpx.AsyncClient, w: World) -> None:  # noqa: F811
    new, name = "/sessions/sess1/files/new", "/sessions/sess1/files/rename"
    ok = await client.post(new, json={"path": "n.txt", "kind": "file"})
    assert ok.status_code == 200 and ok.json() == {"ok": True, "path": "n.txt", "kind": "file"}
    assert (await client.post(new, json={"path": "n.txt", "kind": "file"})).status_code == 409
    assert (await client.post(name, json={"path": "n.txt", "name": "m.txt"})).json()["path"] == "m.txt"
    assert (await client.post(name, json={"path": "m.txt", "name": "a.py"})).status_code == 409
    assert (await client.post(name, json={"path": "m.txt", "name": ".git"})).status_code == 422
    assert (await client.post(new, json={"path": "x"})).status_code == 400 and (await client.post(new, content=b"no")).status_code == 400
    assert (await client.post("/sessions/nope/files/new", json={"path": "x", "kind": "file"})).status_code == 404
    other = {"origin": "http://evil.example", "sec-fetch-site": "cross-site", "content-type": "application/json"}
    for at, body in ((new, {"path": "z", "kind": "file"}), (name, {"path": "m.txt", "name": "z"})):
        assert (await client.post(at, headers=other, json=body)).status_code == 403
        assert (await client.post(at, headers={"content-type": "text/plain"}, content=b"{}")).status_code == 403
    assert sorted(p.name for p in Path(w.yard).iterdir() if p.name != ".git") == ["a.py", "m.txt"]
