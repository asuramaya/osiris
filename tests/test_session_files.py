# ruff: noqa: E501
"""The files pane (session_files.py): what it names, what it never names, and that a repository
cannot make reading it run anything."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from src.orchestrator import conversation, step_view
from src.orchestrator import session_files as sf

SID = "0a1b2c3d-0000-4000-8000-00000000abcd"
JOB = "0a1b2c3d"


class World:
    """A home with one repository, a session in it, and its transcript."""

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

    def git(self, *args: str, at: Path | None = None) -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {
            "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"}
        return subprocess.run(
            ["git", "-c", "user.name=Ada", "-c", "user.email=ada@example.com", *args],
            cwd=at or self.yard, env=env, check=True, capture_output=True, text=True,
            timeout=30).stdout.strip()

    def repo(self, files: dict[str, str]) -> None:
        self.git("init", "-q", "-b", "main")
        self.put(files)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.git("switch", "-q", "-c", "gate")

    def put(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.yard / name).parent.mkdir(parents=True, exist_ok=True)
            (self.yard / name).write_text(text)

    def say(self, *entries: dict[str, Any]) -> None:
        with self.log.open("a") as fh:
            for e in entries:
                fh.write(json.dumps(e, separators=(",", ":")) + "\n")

    def wrote(self, path: Path, added: str = "x", **more: Any) -> None:
        self.say({"type": "user", "timestamp": "2026-12-25T10:00:00Z", "toolUseResult": {
            "filePath": str(path), "structuredPatch": [
                {"oldStart": 1, "newStart": 1, "lines": [f"+{added}"]}]}} | more)

    def changes(self, **kw: Any) -> dict[str, Any]:
        return sf.changes(self.state, self.log, home=self.home, wait=10, **kw)

    def named(self) -> dict[str, dict[str, Any]]:
        return {r["path"]: r for r in self.changes()["changed"]}

    def find(self, words: str) -> list[str]:
        return [f["path"] for f in sf.find(self.state, self.log, words, home=self.home)["found"]]

    def diff(self, path: str) -> dict[str, Any] | None:
        return sf.diff(self.state, self.log, path, home=self.home)


@pytest.fixture
def w(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    world = World(tmp_path)
    monkeypatch.setenv("HOME", str(world.home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return world


LONG = "".join(f"line {i}\n" for i in range(1, 41))


def test_committed_and_not_committed_changes_since_main(w: World) -> None:
    w.repo({"a.py": LONG, "old name.md": LONG, "gone.txt": "1\n2\n", "same.txt": "same\n"})
    w.put({"a.py": LONG.replace("line 5\n", "line five\nand more\n")})
    w.git("commit", "-qam", "a step")
    w.git("mv", "old name.md", "new name.md")
    os.unlink(w.yard / "gone.txt")
    w.put({"fresh/b.py": "one\ntwo", ".gitignore": "*.log\n", "x.log": "ignored\n"})
    w.wrote(w.yard / "a.py")
    os.utime(w.yard / "fresh" / "b.py", (time.time() + 60,) * 2)
    got = w.changes()
    rows = {r["path"]: r for r in got["changed"]}
    assert (got["folder"], got["name"], got["root"]) == (str(w.yard), "yard", str(w.yard))
    assert (got["git"], got["branch"], got["base"]) == (True, "gate", "main")
    assert set(rows) == {"a.py", "new name.md", "gone.txt", "fresh/b.py", ".gitignore"}
    a, moved, gone, fresh = (rows[k] for k in ("a.py", "new name.md", "gone.txt", "fresh/b.py"))
    assert (a["state"], a["added"], a["removed"], a["by_this_agent"]) == ("changed", 2, 1, True)
    assert (moved["state"], moved["from"], moved["added"]) == ("renamed", "old name.md", 0)
    assert (gone["state"], gone["removed"], gone["when"]) == ("removed", 2, None)
    assert (fresh["state"], fresh["added"], fresh["by_this_agent"]) == ("new", 2, False)
    assert got["changed"][0]["path"] == "fresh/b.py" and got["changed"][-1]["path"] == "gone.txt"
    assert not any(k.startswith("_") or k == "untracked" for r in got["changed"] for k in r)


def test_the_change_of_one_file_is_drawn_as_a_step(w: World) -> None:
    w.repo({"a.py": LONG, "b.md": LONG, "tricky": "-- old\nx\n", "pic": "a\0b"})
    w.put({"a.py": LONG.replace("line 5\n", "line five\n"), "new.txt": "one\ntwo\n",
           "tricky": "++ new\nx\n@@ -1 +1 @@\n", "pic": "c\0d"})
    w.git("mv", "b.md", "c.md")
    got = w.diff("a.py")
    assert got and (got["kind"], got["state"]) == ("edit", "changed")
    one = got["diffs"][0]
    assert (one["added"], one["removed"]) == (1, 1)
    hunk = one["hunks"][0]
    assert (hunk["old"], hunk["new"]) == (2, 2)
    assert "-line 5" in hunk["lines"] and "+line five" in hunk["lines"]
    new = w.diff("new.txt")
    assert new and new["diffs"][0]["new_file"] and new["diffs"][0]["hunks"][0]["lines"] == [
        "+one", "+two"]
    # lines that look like a patch's own headings are lines
    odd = w.diff("tricky")
    assert odd and odd["diffs"][0]["hunks"][0]["lines"] == [
        "--- old", "+++ new", " x", "+@@ -1 +1 @@"]
    for path, why in (("c.md", "Only its name"), ("pic", "not a text file")):
        told = w.diff(path)
        assert told and why in told["diffs"][0]["why"] and not told["diffs"][0]["hunks"]
    assert w.diff("nothing.py") is None and w.diff("tricky/x") is None


def test_a_long_change_is_cut_and_says_how_much_is_left(w: World) -> None:
    w.repo({"a": "x\n"})
    w.put({"long.txt": "y\n" * 5000})
    got = w.diff("long.txt")
    assert got and got["diffs"][0]["more"] == 3000 and got["diffs"][0]["added"] == 5000
    # a step of a conversation keeps its own, smaller room
    step = step_view._diffs([{"path": "a", "hunks": step_view._whole("y\n" * 5000)}])
    assert step[0]["more"] == 5000 - step_view.DIFF_LINES


def test_files_with_secret_names_are_counted_and_never_named(w: World) -> None:
    w.repo({"a": "x\n", "old.env": "K=1\nL=2\nM=3\n"})
    w.put({".env": "K=1\n", "conf/api_token.txt": "t\n", "ok.txt": "fine\n"})
    (w.outside / "id_rsa").write_text("k\n")
    (w.yard / "harmless").symlink_to(w.outside / "id_rsa")
    got = w.changes()
    assert [r["path"] for r in got["changed"]] == ["ok.txt"] and got["hidden"] == 3
    assert w.find("env") == [] and w.find("token") == [] and w.find("harmless") == []
    told = w.diff(".env")
    assert told and told["diffs"][0]["why"] and "K=1" not in json.dumps(told)
    w.git("mv", "old.env", "plain.txt")
    assert "plain.txt" not in w.named() and "K=1" not in json.dumps(w.diff("plain.txt"))


def test_a_link_out_of_the_folder_opens_nothing(w: World) -> None:
    w.repo({"a": "x\n"})
    (w.outside / "far.txt").write_text("far away\n")
    (w.yard / "one").symlink_to(w.outside / "far.txt")
    (w.yard / "dir").symlink_to(w.outside)
    assert "far away" not in json.dumps([w.changes(), w.diff("one"), w.diff("dir/far.txt")])
    assert w.diff("dir/far.txt") is None and w.named()["one"]["added"] is None
    for path in ("../elsewhere/far.txt", str(w.outside / "far.txt"), "", ".", "a/../a", "a\0b",
                 "x" * 5000):
        assert w.diff(path) is None


@pytest.mark.parametrize("name", ["--output=evil", "-p", "new\nline.txt", ":(top)a", "*.txt",
                                  "tab\there", '"quoted".py', "é ü.txt", "a b#c?.txt"])
def test_strange_names_are_only_names(w: World, name: str) -> None:
    w.repo({"a": "x\n", "b.txt": "b\n", f"kept/{name}": "1\n"})
    w.put({name: "strange\n", "b.txt": "changed\n", f"kept/{name}": "2\n"})
    assert {name, f"kept/{name}", "b.txt"} == set(w.named())
    fresh, kept = w.diff(name), w.diff(f"kept/{name}")
    assert fresh and fresh["diffs"][0]["hunks"][0]["lines"] == ["+strange"]
    assert kept and kept["diffs"][0]["hunks"][0]["lines"] == ["-1", "+2"]
    assert not (w.yard / "evil").exists() and name in w.find(name.split()[0])


def test_a_name_that_is_no_text_still_makes_an_answer(w: World) -> None:
    w.repo({"a": "x\n"})
    with open(os.path.join(os.fsencode(w.yard), b"bad\xff.txt"), "w") as fh:
        fh.write("x\n")
    json.dumps([w.changes(), sf.find(w.state, w.log, "bad", home=w.home)],
               ensure_ascii=False).encode()
    assert [r["path"] for r in w.changes()["changed"]] == ["bad\ufffd.txt"]


def test_reading_a_repository_runs_nothing_of_its_own_and_writes_nothing(w: World) -> None:
    w.repo({"a.txt": "x\n", "b.big": "x\n", "c.odd": "x\n", ".gitattributes":
            "*.txt filter=evil diff=evil\n*.big filter=long\n*.odd filter=we=ird.x\n"})
    mark = w.outside / "ran"
    trap = w.outside / "trap.sh"
    trap.write_text(f"#!/bin/sh\necho \"$0 $*\" >> {mark}\ncat\n")
    trap.chmod(0o755)
    for key in ("core.fsmonitor", "core.pager", "diff.external", "diff.evil.textconv",
                "diff.evil.command", "filter.evil.clean", "filter.evil.smudge",
                "filter.long.process", "filter.we=ird.x.clean", "core.sshCommand", "pager.diff"):
        w.git("config", key, str(trap))
    w.git("config", "filter.long.required", "true")
    hooks = w.yard / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    for hook in ("post-index-change", "fsmonitor-watchman", "pre-auto-gc"):
        (hooks / hook).write_text(trap.read_text())
        (hooks / hook).chmod(0o755)
    w.put({"a.txt": "y\n", "b.big": "y\n", "c.odd": "y\n"})
    index = w.yard / ".git" / "index"
    before = (index.stat().st_mtime_ns, sorted(p.name for p in (w.yard / ".git").iterdir()))
    mark.unlink(missing_ok=True)
    assert {"a.txt", "b.big", "c.odd"} <= set(w.named())
    for name in ("a.txt", "b.big", "c.odd"):
        got = w.diff(name)
        assert got and got["diffs"][0]["hunks"][0]["lines"] == ["-x", "+y"]
    assert w.find("a.txt") == ["a.txt"]
    assert not mark.exists(), mark.read_text()
    assert before == (index.stat().st_mtime_ns,
                      sorted(p.name for p in (w.yard / ".git").iterdir()))


def test_the_environment_cannot_point_git_elsewhere(
    w: World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w.repo({"a": "x\n"})
    w.put({"b": "new\n"})
    monkeypatch.setenv("GIT_DIR", str(w.outside))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "/bin/false")
    assert set(w.named()) == {"b"}


def test_a_repository_that_says_its_files_lie_elsewhere_is_not_followed(w: World) -> None:
    w.repo({"a": "x\n"})
    (w.outside / "far.txt").write_text("far\n")
    w.git("config", "core.worktree", str(w.outside))
    got = w.changes()
    assert got["folder"] == str(w.yard) and not got["git"] and "far.txt" not in json.dumps(got)


def test_it_follows_the_agent_into_a_worktree_and_back(w: World) -> None:
    w.repo({"a": "x\n"})
    tree = w.yard / ".trees" / "gate2"
    w.git("worktree", "add", "-q", "-b", "gate2", str(tree))
    (tree / "sub").mkdir()
    (tree / "b").write_text("b\n")
    w.say({"type": "user", "cwd": str(w.yard)}, {"type": "user", "cwd": str(tree / "sub")},
          {"type": "assistant", "cwd": str(w.outside), "isSidechain": True})
    w.wrote(tree / "b")
    w.wrote(w.yard / "a")
    got = w.changes()
    assert (got["folder"], got["root"], got["branch"]) == (str(tree), str(w.yard), "gate2")
    assert [(r["path"], r["by_this_agent"]) for r in got["changed"]] == [("b", True)]
    w.git("worktree", "remove", "--force", str(tree))
    assert w.changes()["folder"] == str(w.yard)


def test_no_folder_is_said_in_words(w: World) -> None:
    w.state["cwd"] = str(w.yard / "never")
    assert w.changes() == {"folder": None, "why": sf.GONE, "reading": False}
    assert w.find("a") == [] and w.diff("a") is None
    for wide in (w.home, w.home.parent, Path("/")):
        w.state["cwd"] = str(wide)
        assert w.changes() == {"folder": None, "why": sf.WIDE, "reading": False}
    (w.home / ".ssh").mkdir()
    w.state["cwd"] = str(w.home / ".ssh")
    assert w.changes()["folder"] is None


def test_an_agent_in_its_seats_folder_is_shown_where_it_wrote_last(
    w: World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seat, notes = w.home / ".osiris" / "seats" / "ada", w.home / "notes"
    for d in (seat, notes):
        d.mkdir(parents=True)
    w.repo({"a": "x\n"})
    w.put({"src/b": "b\n"})
    w.state["cwd"] = str(seat)
    w.say({"type": "user", "cwd": str(seat)})
    assert w.changes()["folder"] is None and w.changes()["why"] == sf.UNSEEN
    for n, path in enumerate((w.yard / "src" / "b", notes / "n.txt", seat / "charter.md",
                              w.outside / "gone" / "x")):
        w.wrote(path, timestamp=f"2026-12-25T1{n}:00:00Z")
    got = w.changes()
    assert got["folder"] == str(w.yard) and got["changed"][0]["by_this_agent"]
    assert w.find("b") == ["src/b"] and w.diff("src/b")
    slow = sf._Edits.read_on
    monkeypatch.setattr(sf._Edits, "read_on", lambda self: (time.sleep(0.4), slow(self))[1])
    assert sf.changes(w.state, w.log, home=w.home, wait=0.01) == {
        "folder": None, "why": sf.LOOKING, "reading": True}


def test_a_home_that_is_a_repository_does_not_open_the_home(w: World) -> None:
    w.git("init", "-q", at=w.home)
    (w.home / "diary.txt").write_text("private\n")
    got = w.changes()
    assert got["folder"] == str(w.yard) and not got["git"] and got["changed"] == []


def test_a_branch_without_main_and_one_without_a_commit(w: World) -> None:
    w.git("init", "-q", "-b", "trunk")
    w.put({"a": "1\n"})
    w.git("add", "a")
    got = w.changes()
    assert got["base"] is None and [(r["path"], r["state"], r["added"]) for r in got["changed"]
                                    ] == [("a", "new", 1)]
    first = w.diff("a")
    assert first and first["diffs"][0]["hunks"][0]["lines"] == ["+1"]
    w.git("commit", "-qm", "one")
    assert w.changes()["changed"] == []
    w.put({"a": "2\n"})
    assert w.named()["a"]["state"] == "changed"


def test_without_git_only_what_its_edit_steps_wrote(w: World) -> None:
    w.put({"mine.txt": "x\n", "not mine.txt": "y\n"})
    w.say({"type": "user", "timestamp": "2026-12-25T10:00:00Z", "toolUseResult": {
        "type": "create", "filePath": str(w.yard / "mine.txt"), "content": "one\ntwo\n",
        "structuredPatch": []}})
    w.wrote(w.yard / "mine.txt", "three")
    w.wrote(w.yard / "gone.txt")
    w.wrote(w.outside / "far.txt")
    w.wrote(w.yard / "rebased.txt")
    text = w.log.read_text().splitlines()
    e = json.loads(text[-1])
    e["toolUseResult"]["gitOperation"] = {"branch": {}}
    w.log.write_text("\n".join([*text[:-1], json.dumps(e, separators=(",", ":"))]) + "\n")
    got = w.changes()
    assert not got["git"] and {r["path"]: (r["state"], r["added"]) for r in got["changed"]} == {
        "mine.txt": ("new", 3), "gone.txt": ("removed", 1)}
    mine = w.diff("mine.txt")
    assert mine and [h["lines"] for h in mine["diffs"][0]["hunks"]] == [
        ["+one", "+two"], ["+three"]]
    assert w.diff("not mine.txt") is None and w.find("mine") == ["mine.txt", "not mine.txt"]


def test_edit_steps_are_read_on_in_pieces_and_a_half_line_waits(
    w: World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(conversation, "MAX_LINE", 3000)
    real_open = Path.open

    class Small:
        """A file that gives 700 bytes at a time, so that lines fall across the pieces."""

        def __init__(self, fh: Any) -> None:
            self.fh = fh

        def __enter__(self) -> Small:
            return self

        def __exit__(self, *a: Any) -> None:
            self.fh.close()

        def read(self, n: int = -1) -> bytes:
            return bytes(self.fh.read(n if n < 0 else min(n, 700)))

        def __getattr__(self, name: str) -> Any:
            return getattr(self.fh, name)

    monkeypatch.setattr(Path, "open", lambda self, *a, **k: Small(real_open(self, *a, **k)))
    for n in range(5):
        w.wrote(w.yard / f"f{n}", "z" * 900)
        w.say({"type": "user", "text": '"structuredPatch": said, not done'})
    w.say({"type": "user", "text": "q" * 9000})
    w.wrote(w.yard / "after")
    edits = sf._Edits(w.log)
    edits.read_on()
    assert {Path(p).name for p in edits.files} == {"f0", "f1", "f2", "f3", "f4", "after"}
    raw = w.log.read_bytes()
    for path, did in edits.files.items():
        assert Path(path).name.encode() in raw[did["steps"][0]:].split(b"\n", 1)[0]
    with open(w.log, "a") as fh:
        fh.write('{"toolUseResult":{"filePath":"/x/late","structuredPatch":[')
    edits.read_on()
    assert "/x/late" not in edits.files
    with open(w.log, "a") as fh:
        fh.write("]}}\n")
    edits.read_on()
    assert "/x/late" in edits.files and edits.files[str(w.yard / "f0")]["added"] == 1


def test_an_answer_does_not_wait_for_a_long_conversation(
    w: World, monkeypatch: pytest.MonkeyPatch,
) -> None:
    w.repo({"a": "x\n"})
    w.put({"b": "b\n"})
    slow = sf._Edits.read_on
    monkeypatch.setattr(sf._Edits, "read_on", lambda self: (time.sleep(0.5), slow(self))[1])
    began = time.monotonic()
    got = sf.changes(w.state, w.log, home=w.home, wait=0.05)
    assert time.monotonic() - began < 0.45
    assert got["reading"] and got["changed"][0]["by_this_agent"] is None


def test_a_git_that_hangs_or_floods_is_ended(w: World, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nexec sleep 30\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    monkeypatch.setattr(sf, "GIT_SECS", 0.2)
    began = time.monotonic()
    assert w.changes()["git"] is False and time.monotonic() - began < 2
    (fake / "git").write_text("#!/bin/sh\nexec yes\n")
    monkeypatch.setattr(sf, "GIT_SECS", 3.0)
    monkeypatch.setattr(sf, "GIT_BYTES", 1 << 20)
    git = sf._Git(w.yard)
    said = git.output("anything")
    assert said is not None and len(said) < (1 << 20) + (1 << 17)


def test_a_huge_list_is_cut_and_counted(w: World) -> None:
    w.repo({"a": "x\n"})
    w.put({f"many/f{i}.txt": "x\n" for i in range(3000)})
    began = time.monotonic()
    got = w.changes()
    assert len(got["changed"]) == sf.SHOWN and got["more"] == 3000 - sf.SHOWN
    found = sf.find(w.state, w.log, "txt many", home=w.home)
    assert len(found["found"]) == sf.FOUND and found["more"] == 3000 - sf.FOUND
    assert time.monotonic() - began < 5


def test_the_best_name_comes_first() -> None:
    names = ["docs/gate/readme.md", "src/gate_old.py", "src/gate.py", "src/the_gate.py", "x.py"]
    assert sf.rank(names, "gate") == ["src/gate.py", "src/gate_old.py", "src/the_gate.py",
                                      "docs/gate/readme.md"]
    assert sf.rank(names, "PY gate")[0] == "src/gate.py" and sf.rank(names, "gate zebra") == []
    assert sf.rank(names, "  ") == []


def test_the_part_not_committed_the_commits_and_what_each_did(w: World) -> None:
    w.repo({"a.txt": "one\n", "b.txt": "b\n"})
    w.put({"a.txt": "two\n", ".env": "KEY=1\n"})
    w.git("add", "-A")
    w.git("commit", "-q", "-m", "second <b>\n\nlong words")
    w.put({"b.txt": "b\nc\n", "new.txt": "n\n"})
    got = w.changes()
    assert {r["path"] for r in got["changed"]} == {"a.txt", "b.txt", "new.txt"}
    assert {r["path"]: r["state"] for r in got["open"]} == {"b.txt": "changed", "new.txt": "new"}
    log = sf.commits(w.state, w.log, home=w.home)
    assert [(c["title"], c["who"]) for c in log["commits"]] == [("second <b>", "Ada"),
                                                              ("start", "Ada")]
    assert log["more"] is False and "example.com" not in json.dumps(log)
    second, first = (c["id"] for c in log["commits"])
    # a name is whole or not there
    for name in ("architect of " + "infinity " * 12 + "x", "n" * 300):
        w.git("-c", f"user.name={name}", "commit", "-q", "--allow-empty", "-m", "named")
        who = sf.commits(w.state, w.log, home=w.home)["commits"][0]["who"]
        assert who == (name if len(name) < 200 else "")
        w.git("reset", "-q", "--soft", "HEAD~1")
    files = sf.commit_files(w.state, w.log, second, home=w.home)
    assert files is not None and [r["path"] for r in files["changed"]] == ["a.txt"]
    assert files["hidden"] == 1 and ".env" not in json.dumps(files)

    def lines(path: str, commit: str) -> list[str] | None:
        did = sf.diff(w.state, w.log, path, commit, home=w.home)
        return None if did is None else [
            ln for h in did["diffs"][0]["hunks"] for ln in h["lines"]]

    assert lines("a.txt", second) == ["-one", "+two"] and lines("a.txt", first) == ["+one"]
    assert lines("b.txt", "now") == [" b", "+c"] and lines("a.txt", "now") is None
    assert lines("a.txt", "") == ["-one", "+two"] and lines(".env", second) == []
    # only a hash this work stands on: no name, no option, no range, no other branch
    w.git("branch", "side", first)
    w.git("switch", "-q", "-c", "elsewhere", "main")
    w.git("commit", "-q", "--allow-empty", "-m", "apart")
    apart = w.git("rev-parse", "HEAD")
    w.git("switch", "-q", "gate")
    for bad in ("side", "HEAD", "--output=x", f"{first}..{second}", "0" * 40, apart, "now"):
        assert sf.commit_files(w.state, w.log, bad, home=w.home) is None, bad
        assert bad == "now" or lines("a.txt", bad) is None, bad


def _two_trees(w: World) -> tuple[Path, Path]:
    """The repository with a second worktree, where another agent works."""
    w.repo({"a.txt": "a\n", "shared.txt": "s\n"})
    second = w.home / "code" / "yard-two"
    w.git("worktree", "add", "-q", "-b", "two", str(second), "main")
    (second / "only here.txt").write_text("here\n")
    (second / "a.txt").write_text("changed\n")
    (second / ".env").write_text("KEY=1\n")
    log = w.log.with_name("0b1b2c3d-0000-4000-8000-00000000abcd.jsonl")
    log.write_text(json.dumps({"type": "user", "cwd": str(second)}) + "\n")
    return second, log


def test_the_worktrees_git_lists_with_who_works_there_and_what_is_not_committed(w: World) -> None:
    second, log = _two_trees(w)
    w.put({"new.txt": "n\n"})
    got = sf.worktrees([(JOB, "Ada", w.state, w.log)], home=w.home, wait=10, others=[
        ("0b1b2c3d", "Bo", {"cwd": str(second)}, log), (JOB, "Ada", w.state, w.log),
        ("0c1b2c3d", "Cy", {"cwd": str(w.outside)}, None)])
    assert got["reading"] is False and got["why"] is None and len(got["repos"]) == 1
    yard, two = got["repos"][0]["trees"]
    assert (yard["name"], yard["branch"], yard["main"], yard["changes"]) == (
        "yard", "gate", True, 1)
    assert yard["agents"] == [{"id": JOB, "name": "Ada"}]
    # a file that may hold a key is not even counted
    assert (two["name"], two["branch"], two["main"], two["changes"]) == (
        "yard-two", "two", False, 2)
    assert two["agents"] == [{"id": "0b1b2c3d", "name": "Bo"}] and two["job"] == "0b1b2c3d"
    assert yard["id"] == w.changes()["tree"] != two["id"] and "/" not in two["id"]
    # at a project level the same list comes from any of its sessions; without one there is a reason
    none = sf.worktrees([(JOB, "Ada", {"cwd": "/not/there"}, None)], home=w.home)
    assert none["repos"] == [] and none["why"] == sf.GONE


def test_another_worktree_is_read_with_every_rule_of_the_first(w: World) -> None:
    second, _ = _two_trees(w)
    tree = sf.tree_id(second)
    more: dict[str, Any] = {"home": w.home, "tree": tree}
    got = w.changes(tree=tree)
    assert got["name"] == "yard-two" and got["tree"] == tree and got["open_hidden"] == 1
    assert {r["path"] for r in got["open"]} == {"a.txt", "only here.txt"}
    found = sf.find(w.state, w.log, "only", **more)["found"]
    assert [f["path"] for f in found] == ["only here.txt"] and w.find("only") == []
    did = sf.diff(w.state, w.log, "a.txt", "now", **more)
    assert did and did["diffs"][0]["hunks"][0]["lines"] == ["-a", "+changed"]
    assert w.diff("a.txt") is None
    secret = sf.diff(w.state, w.log, ".env", "now", **more)
    assert secret and secret["diffs"][0]["why"] and "KEY" not in json.dumps(secret)
    log = sf.commits(w.state, w.log, **more)["commits"]
    assert [c["title"] for c in log] == ["start"]
    assert sf.commit_files(w.state, w.log, log[0]["id"], **more) is not None
    for bad in ("../yard/a.txt", str(w.yard / "a.txt")):
        assert sf.diff(w.state, w.log, bad, "now", **more) is None


def test_only_a_worktree_of_this_repository_can_be_asked_for(w: World) -> None:
    second, _ = _two_trees(w)
    other = w.home / "code" / "other"
    other.mkdir()
    w.git("init", "-q", at=other)

    def said(folder: Path | str) -> sf.Place | str:
        ask = folder if isinstance(folder, str) else sf.tree_id(folder)
        return sf.place_in(w.state, w.log, ask, w.home)

    assert isinstance(said(second), sf.Place) and isinstance(said(""), sf.Place)
    for no in (other, w.outside, w.home, str(second), "../yard-two", "0" * 12):
        assert said(no) == sf.NO_TREE, no
    # the list is a file in the repository: naming a folder there does not open it
    fake = w.yard / ".git" / "worktrees" / "fake"
    fake.mkdir()
    for name, text in (("HEAD", "ref: refs/heads/two\n"), ("commondir", "../..\n")):
        (fake / name).write_text(text)
    for folder in (other, w.outside):
        (fake / "gitdir").write_text(f"{folder}/.git\n")
        assert str(folder) in w.git("worktree", "list")
        assert said(folder) == sf.NO_TREE
        listed = sf.worktrees([(JOB, "Ada", w.state, w.log)], home=w.home, wait=10)
        assert [t["name"] for t in listed["repos"][0]["trees"]] == ["yard", "yard-two"]
    # and one that lies where nothing is ever shown is neither listed nor opened
    hidden = w.home / ".ssh" / "tree"
    w.git("worktree", "add", "-q", "-b", "three", str(hidden), "main")
    assert said(hidden) == sf.NO_TREE
    listed = sf.worktrees([(JOB, "Ada", w.state, w.log)], home=w.home, wait=10)
    assert ".ssh" not in json.dumps(listed)


def test_what_git_leaves_out_is_marked_in_a_folders_listing(w: World) -> None:
    w.repo({"src/a.py": "a\n", ".gitignore": "out/\n*.log\n", "x[1].txt": "x\n"})
    w.put({"out/deep/b.js": "b\n", "src/c.log": "c\n", "new.txt": "n\n", "a.log/in.txt": "i\n"})
    place = sf.place_in(w.state, w.log, "", w.home)
    assert isinstance(place, sf.Place)

    def marked(path: str, *names: str) -> list[str]:
        got = sf.mark_ignored(place, path, {"entries": [{"name": n} for n in names]})
        return [e["name"] for e in got["entries"] if e.get("ignored")]

    assert marked(".", "src", "out", "new.txt", "x[1].txt", "a.log") == ["out", "a.log"]
    assert marked("src", "a.py", "c.log") == marked("src/", "a.py", "c.log") == ["c.log"]
    assert marked("out", "deep") == ["deep"] and marked("out/deep", "b.js") == ["b.js"]
    assert marked("..", "out") == [] and marked("/", "out") == [] and marked("--x", "out") == []


async def test_the_routes(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.api.app import create_app

    monkeypatch.delenv("OSIRIS_TEST_ANY_HOST", raising=False)
    monkeypatch.setattr(conversation, "PROJECTS", w.log.parent.parent)
    monkeypatch.setattr(conversation, "find_job", lambda job: w.state if job == JOB else None)
    w.repo({"a.txt": "x\n", "sub/deep.txt": "deep\n"})
    w.put({"a.txt": "y\n"})
    (w.outside / "far.txt").write_text("far\n")
    tree = w.yard / "tree"
    w.git("worktree", "add", "-q", "-b", "two", str(tree))
    (tree / "only here.txt").write_text("here\n")
    w.say({"type": "user", "cwd": str(tree), "text": f"see {w.outside}/far.txt"})
    app = create_app()

    async def get(at: str, host: str = "127.0.0.1", **params: str) -> httpx.Response:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(host, 5)),
                                     base_url="http://127.0.0.1:8011") as c:
            return await c.get(f"/sessions/{at}", params=params)

    got = (await get(f"{JOB}/files")).json()
    assert got["folder"] == str(tree) and [r["path"] for r in got["changed"]] == ["only here.txt"]
    assert (await get(f"{JOB}/files/find", q="deep")).json()["found"][0]["path"] == "sub/deep.txt"
    one = await get(f"{JOB}/files/diff", path="only here.txt")
    assert one.json()["diffs"][0]["hunks"][0]["lines"] == ["+here"]
    assert (await get(f"{JOB}/files/diff", path="sub/deep.txt")).status_code == 404
    assert (await get(f"{JOB}/files/diff", path="only here.txt", commit="now")).json()[
        "state"] == "new"
    top = (await get(f"{JOB}/files/commits")).json()["commits"]
    assert [c["title"] for c in top] == ["start"]
    did = await get(f"{JOB}/files/commits/{top[0]['id']}")
    assert [r["path"] for r in did.json()["changed"]] == ["a.txt", "sub/deep.txt"]
    assert (await get(f"{JOB}/files/commits/main")).status_code == 404
    opened = (await get(f"{JOB}/file", path="only here.txt", files="1")).json()
    assert opened["kind"] == "text" and opened["text"] == "here\n"
    listed = (await get(f"{JOB}/file", path=".", files="1")).json()
    assert {"only here.txt", "sub"} <= {e["name"] for e in listed["entries"]}
    assert not any(e.get("ignored") for e in listed["entries"])
    # the other worktrees, and each reading in one of them
    trees = (await get(f"{JOB}/files/worktrees")).json()["repos"][0]["trees"]
    assert [t["name"] for t in trees] == ["yard", "tree"] and trees[1]["id"] == got["tree"]
    main = trees[0]["id"]
    assert (await get(f"{JOB}/files", tree=main)).json()["folder"] == str(w.yard)
    said = await get(f"{JOB}/files/diff", path="a.txt", commit="now", tree=main)
    assert said.json()["diffs"][0]["hunks"][0]["lines"] == ["-x", "+y"]
    text = (await get(f"{JOB}/file", path="a.txt", files="1", tree=main)).json()["text"]
    assert text == "y\n" and (await get(f"{JOB}/file", path="a.txt", files="1")).json()[
        "text"] == "x\n"
    lost = await get(f"{JOB}/file", path="a.txt", files="1", tree="0" * 12)
    assert lost.status_code == 404 and lost.json()["detail"] == sf.NO_TREE
    assert (await get(f"{JOB}/files", tree="0" * 12)).json() == {
        "folder": None, "why": sf.NO_TREE, "reading": False}
    # a place the conversation names is opened from the conversation, never through this pane
    far = str(w.outside / "far.txt")
    assert (await get(f"{JOB}/file", path=far)).json()["kind"] == "text"
    assert (await get(f"{JOB}/file", path=far, files="1")).json()["kind"] == "not_shown"
    words = (await get(f"{JOB}/files/words", q="HER")).json()
    assert words == {"files": [{"path": "only here.txt", "name": "only here.txt", "hits": 1,
                                "lines": [{"line": 1, "text": "here"}]}], "more": 0, "part": False}
    for path in ("files", "files/find", "files/words", "files/diff", "files/commits",
                 "files/commits/abcdef1", "files/worktrees"):
        assert (await get(f"{JOB}/{path}", host="10.0.0.9", path="a", q="a")).status_code == 403
        assert (await get(f"nobody/{path}", path="a", q="a")).status_code == 404


def test_an_agent_that_works_in_a_worktree_by_shell_commands_alone_is_shown_that_worktree(w: World) -> None:
    w.repo({"a.py": "one\n"})
    tree = w.home / "code" / "yard-wt"
    w.git("worktree", "add", "-q", "-b", "side", str(tree))
    w.state["cwd"] = str(w.home / "seat-gone")       # it starts in a folder that cannot be shown
    w.say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
        "command": f"cd {tree} && sed -n 1,5p a.py"}}]}})
    place = sf.place_of(w.state, w.log, home=w.home, wait=10)
    assert not isinstance(place, str) and place.folder == tree.resolve()


def test_where_nothing_names_a_folder_of_a_repository_the_reason_is_still_said(w: World) -> None:
    w.state["cwd"] = str(w.home / "gone")
    w.say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls /nowhere; cd /also/nowhere"}}]}})
    assert sf.place_of(w.state, w.log, home=w.home, wait=10) == sf.GONE
