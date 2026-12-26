# ruff: noqa: E501
"""Opening one file of an agent's folder for editing, and saving it (orchestrator/file_save.py, api/file_save.py):
what is refused, that a file changed meanwhile is never overwritten, and that a save is whole or not at all."""
from __future__ import annotations

import os
import stat
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from src.api.app import create_app
from src.orchestrator import conversation, file_save, session_files

SID = "0a1b2c3d-0000-4000-8000-00000000abcd"
SAME = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin", "content-type": "application/json"}


class World:
    def __init__(self, tmp: Path) -> None:
        self.home = tmp / "home"
        self.yard = self.home / "code" / "yard"
        self.yard.mkdir(parents=True)
        self.outside = tmp / "elsewhere"
        self.outside.mkdir()
        self.log = tmp / "projects" / "yard" / f"{SID}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.write_text("")
        self.state: dict[str, Any] = {"sessionId": SID, "cwd": str(self.yard)}
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"}
        self.env = env
        self.git("init", "-q", "-b", "main")
        (self.yard / "a.py").write_text("one\ntwo\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")

    def git(self, *args: str, at: Path | None = None) -> str:
        return subprocess.run(["git", "-c", "user.name=Ada", "-c", "user.email=ada@example.com", *args], cwd=at or self.yard, env=self.env,
                              check=True, capture_output=True, text=True, timeout=30).stdout.strip()

    def open(self, path: str, **kw: Any) -> dict[str, Any]:
        return file_save.open_file(self.state, self.log, path, home=self.home, **kw)

    def save(self, path: str, text: str, base: str, **kw: Any) -> dict[str, Any]:
        return file_save.save_file(self.state, self.log, path, text, base, home=self.home, **kw)


@pytest.fixture
def w(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp_path)
    monkeypatch.setenv("HOME", str(world.home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return world


def test_a_file_opens_with_its_whole_text_hash_and_line_ends(w: World) -> None:
    got = w.open("a.py")
    assert got["ok"] and got["text"] == "one\ntwo\n" and got["eol"] == "\n" and got["name"] == "a.py"
    assert got["hash"] == file_save.hash_of(b"one\ntwo\n")
    (w.yard / "dos.txt").write_bytes(b"x\r\ny\r\n")
    dos = w.open("dos.txt")
    assert dos["text"] == "x\ny\n" and dos["eol"] == "\r\n"             # the page works with plain line ends


def test_a_save_writes_whole_keeps_mode_and_line_ends_and_gives_the_new_hash(w: World) -> None:
    (w.yard / "dos.txt").write_bytes(b"x\r\ny\r\n")
    os.chmod(w.yard / "dos.txt", 0o750)
    first = w.open("dos.txt")
    done = w.save("dos.txt", "x\ny\nz\n", first["hash"])
    assert done["ok"] and (w.yard / "dos.txt").read_bytes() == b"x\r\ny\r\nz\r\n"                  # the file's own line ends
    assert stat.S_IMODE(os.stat(w.yard / "dos.txt").st_mode) == 0o750                              # and mode
    assert done["hash"] == file_save.hash_of(b"x\r\ny\r\nz\r\n") == w.open("dos.txt")["hash"]
    assert not [p for p in os.listdir(w.yard) if p.startswith(".osiris-save-")]                    # no half-written file is left
    assert w.save("a.py", "one\n", w.open("a.py")["hash"])["ok"] and (w.yard / "a.py").read_text() == "one\n"


def test_a_file_changed_meanwhile_is_refused_with_the_newer_text_and_never_overwritten(w: World) -> None:
    base = w.open("a.py")["hash"]
    (w.yard / "a.py").write_text("one\ntwo\nthree by the agent\n")
    got = w.save("a.py", "my words\n", base)
    assert got["ok"] is False and got["conflict"] is True and got["text"] == "one\ntwo\nthree by the agent\n"
    assert got["hash"] == file_save.hash_of(b"one\ntwo\nthree by the agent\n")
    assert (w.yard / "a.py").read_text() == "one\ntwo\nthree by the agent\n"                       # not a letter of it was touched
    assert w.save("a.py", "my words\n", got["hash"])["ok"]                                         # on the newer text it goes through


def test_what_lies_outside_the_folder_or_in_git_or_behind_a_link_or_is_a_secret_is_never_written(w: World) -> None:
    (w.outside / "x.txt").write_text("out\n")
    os.symlink(w.outside / "x.txt", w.yard / "link.txt")
    os.symlink(w.outside, w.yard / "dir_link")
    (w.yard / ".env").write_text("KEY=1\n")
    (w.yard / "api_token.txt").write_text("t\n")
    for path, words in (("../../../../elsewhere/x.txt", "not in the folder"), (str(w.outside / "x.txt"), "not in the folder"),
                        (".git/config", ".git"), ("link.txt", "link"), ("dir_link/x.txt", "link"),
                        (".env", "secrets"), ("api_token.txt", "secrets"), ("nothing_here.py", "new files"), ("", "not a path")):
        got = w.save(path, "x\n", "0" * 64)
        assert got["ok"] is False and words in got["detail"], (path, got)
    assert (w.outside / "x.txt").read_text() == "out\n" and (w.yard / ".env").read_text() == "KEY=1\n"
    assert not w.open("link.txt")["ok"] and not w.open(".git/HEAD")["ok"]


def test_only_text_within_the_limit_with_plain_line_ends_is_edited(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    (w.yard / "bin.dat").write_bytes(b"ab\x00cd")
    (w.yard / "latin.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    (w.yard / "mixed.txt").write_bytes(b"a\r\nb\nc\r\n")
    assert w.open("bin.dat")["detail"] == "It is not a text file."
    assert "UTF-8" in w.open("latin.txt")["detail"] and "mixed" in w.open("mixed.txt")["detail"]
    monkeypatch.setattr(file_save, "SAVE_MAX", 50)
    (w.yard / "big.txt").write_text("y" * 80)
    assert "too big" in w.open("big.txt")["detail"]
    base = w.open("a.py")["hash"]
    assert "too big" in w.save("a.py", "z" * 80, base)["detail"] and (w.yard / "a.py").read_text() == "one\ntwo\n"
    assert w.save("a.py", "bad\x00text", base)["ok"] is False and w.save("a.py", "carriage\rreturn", base)["ok"] is False


def test_a_failing_write_leaves_the_file_as_it_was(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    base = w.open("a.py")["hash"]

    def broken(src: Any, dst: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", broken)
    got = w.save("a.py", "new\n", base)
    assert got["ok"] is False and "as it was" in got["detail"] and (w.yard / "a.py").read_text() == "one\ntwo\n"
    assert not [p for p in os.listdir(w.yard) if p.startswith(".osiris-save-")]


def test_another_worktree_of_the_repository_is_allowed_and_no_other_folder(w: World) -> None:
    tree = w.home / "code" / "yard-two"
    w.git("worktree", "add", "-q", "-b", "two", str(tree))
    (tree / "a.py").write_text("one\nTWO\n")
    got = w.open("a.py", tree=session_files.tree_id(tree))
    assert got["ok"] and got["text"] == "one\nTWO\n" and got["folder"] == str(tree)
    assert w.save("a.py", "one\nTWO\nthree\n", got["hash"], tree=session_files.tree_id(tree))["ok"] and (tree / "a.py").read_text() == "one\nTWO\nthree\n"
    assert (w.yard / "a.py").read_text() == "one\ntwo\n"
    assert session_files.NO_TREE == w.open("x.txt", tree=session_files.tree_id(w.outside))["detail"]
    assert session_files.NO_TREE == w.save("a.py", "x\n", "0", tree=session_files.tree_id(w.home))["detail"]


def test_each_save_is_noted_with_who_and_which_file_and_never_the_words(w: World, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    base = w.open("a.py")["hash"]
    with caplog.at_level(logging.INFO, logger="osiris.file_save"):
        assert w.save("a.py", "a secret sentence nobody may log\n", base)["ok"]
    line = " ".join(r.getMessage() for r in caplog.records)
    assert "a.py" in line and "the operator" in line and SID in line and "secret sentence" not in line


@pytest_asyncio.fixture
async def client(w: World, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    monkeypatch.setattr(conversation, "find_job", lambda job: {**w.state, "id": job} if job == "sess1" else None)
    monkeypatch.setattr(conversation, "find_transcript", lambda state: w.log)
    real = session_files.place_in
    monkeypatch.setattr(session_files, "place_in", lambda state, t, tree="", home=None, wait=3.0: real(state, t, tree, w.home, wait))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)), base_url="http://127.0.0.1", headers=SAME) as c:
        yield c


@pytest.mark.asyncio
async def test_the_routes_work_for_the_console_only_and_a_stale_save_is_a_409(client: httpx.AsyncClient, w: World) -> None:
    got = (await client.get("/sessions/sess1/files/edit", params={"path": "a.py"})).json()
    assert got["ok"] and got["text"] == "one\ntwo\n"
    ok = await client.post("/sessions/sess1/files/save", json={"path": "a.py", "text": "one\n", "base": got["hash"]})
    assert ok.status_code == 200 and ok.json()["ok"] and (w.yard / "a.py").read_text() == "one\n"
    stale = await client.post("/sessions/sess1/files/save", json={"path": "a.py", "text": "mine\n", "base": got["hash"]})
    assert stale.status_code == 409 and stale.json()["text"] == "one\n" and (w.yard / "a.py").read_text() == "one\n"
    refused = await client.post("/sessions/sess1/files/save", json={"path": ".git/config", "text": "x\n", "base": "0"})
    assert refused.status_code == 422
    assert (await client.post("/sessions/sess1/files/save", json={"path": "a.py"})).status_code == 400
    assert (await client.post("/sessions/nope/files/save", json={"path": "a.py", "text": "x", "base": "0"})).status_code == 404
    # another site in the same browser, or a post that is not JSON, writes nothing
    other = {"origin": "http://evil.example", "sec-fetch-site": "cross-site", "content-type": "application/json"}
    assert (await client.post("/sessions/sess1/files/save", headers=other, json={"path": "a.py", "text": "x\n", "base": "0"})).status_code == 403
    plain = {"origin": "http://127.0.0.1", "sec-fetch-site": "same-origin", "content-type": "text/plain"}
    assert (await client.post("/sessions/sess1/files/save", headers=plain, content=b"{}")).status_code == 403
    assert (w.yard / "a.py").read_text() == "one\n"
