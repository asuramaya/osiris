"""Words looked for in the text of the files an agent works in (file_words.py): what is found, what
is never found, and that it ends in time."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import file_words
from src.orchestrator import session_files as sf

from tests.test_session_files import World, w  # noqa: F401


def _found(world: World, words: str, **kw: Any) -> dict[str, list[tuple[int, str]]]:
    got = file_words.search(world.state, world.log, words, home=world.home, **kw)
    return {f["path"]: [(ln["line"], ln["text"]) for ln in f["lines"]] for f in got["files"]}


def test_lines_are_found_by_file_as_typed_in_large_and_small_letters(w: World) -> None:  # noqa: F811
    w.repo({"src/a.py": "one\n    Fence.paint(x)\nfence\n", "b.md": "no\n", ".gitignore": "out/\n"})
    w.put({"src/a.py": "one\n    Fence.paint(y)\nfence\n", "new one.txt": "a FENCE\r\n",
           "out/made.txt": "fence\n", "pic.bin": "fence\0\n"})
    # the text as it lies there now, with files git does not know yet, without what it leaves out
    assert _found(w, "fence") == {"new one.txt": [(1, "a FENCE")],
                                  "src/a.py": [(2, "Fence.paint(y)"), (3, "fence")]}
    # letter by letter, never a pattern, never an option
    assert _found(w, "Fence.paint(y)") == {"src/a.py": [(2, "Fence.paint(y)")]}
    assert _found(w, "f.nce") == {} == _found(w, "--all-match") == _found(w, "f") == _found(w, " ")
    assert _found(w, "one\nfence") == {} == _found(w, "x" * 300)


def test_a_file_that_is_never_shown_is_never_found(w: World) -> None:  # noqa: F811
    w.repo({"a.txt": "zebra\n", ".env": "KEY=zebra\n", "my_password.txt": "zebra\n",
            "keys/id_rsa": "zebra\n", "real/deep.txt": "zebra\n"})
    (w.outside / "far.txt").write_text("zebra\n")
    os.symlink(w.outside / "far.txt", w.yard / "link.txt")
    # a folder git knows, replaced by a link that leads out
    (w.yard / "real" / "deep.txt").unlink()
    (w.yard / "real").rmdir()
    (w.outside / "deep.txt").write_text("zebra\n")
    os.symlink(w.outside, w.yard / "real")
    w.git("add", "link.txt")
    got = file_words.search(w.state, w.log, "zebra", home=w.home)
    assert [f["path"] for f in got["files"]] == ["a.txt"]
    assert got["more"] == 0 and got["part"] is False      # and nothing says that there were more


def test_many_hits_are_counted_and_cut_and_a_long_line_is_shown_around_the_hit(
    w: World, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w.repo({"a.txt": "zebra\n" * 50, "b.txt": "x" * 900 + "zebra" + "y" * 900, "c.txt": "zebra\n"})
    got = file_words.search(w.state, w.log, "zebra", home=w.home)["files"]
    assert got[0]["hits"] == 50 and len(got[0]["lines"]) == file_words.LINES
    text = got[1]["lines"][0]["text"]
    assert "zebra" in text and len(text) == file_words.WIDE + 2 and text[0] == text[-1] == "\u2026"
    monkeypatch.setattr(file_words, "FILES", 1)
    cut = file_words.search(w.state, w.log, "zebra", home=w.home)
    assert [f["path"] for f in cut["files"]] == ["a.txt"] and cut["more"] == 2


def test_a_search_that_takes_too_long_gives_what_it_has_and_says_so(
    w: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    w.repo({"a.txt": "zebra\n"})
    place = sf.place_in(w.state, w.log, home=w.home)
    assert isinstance(place, sf.Place) and place.git is not None
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text(
        "#!/bin/sh\nprintf 'a.txt\\0001\\000zebra\\na.txt\\0002\\000zeb'\nexec sleep 30\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setattr(sf, "place_in", lambda *a, **k: place)
    place.git.env["PATH"] = f"{fake}:{os.environ['PATH']}"
    monkeypatch.setattr(sf, "GIT_SECS", 0.5)
    got = file_words.search(w.state, w.log, "zebra", home=w.home)
    assert got["part"] is True and got["files"][0]["hits"] == 1     # the half line is not shown


def test_another_worktree_and_a_folder_without_git(w: World, tmp_path: Path) -> None:  # noqa: F811
    w.repo({"a.txt": "zebra\n"})
    tree = w.yard.parent / "second"
    w.git("worktree", "add", "-q", "-b", "two", str(tree))
    (tree / "b.txt").write_text("zebra\n")
    place = sf.place_in(w.state, w.log, home=w.home)
    assert isinstance(place, sf.Place)
    assert list(_found(w, "zebra")) == ["a.txt"]
    assert list(_found(w, "zebra", tree=sf.tree_id(tree))) == ["a.txt", "b.txt"]
    assert _found(w, "zebra", tree="0" * 12) == {}
    plain = w.home / "code" / "plain"
    (plain / "node_modules").mkdir(parents=True)
    (plain / "a.txt").write_text("x\nA Zebra\n")
    (plain / ".env").write_text("zebra\n")
    (plain / "node_modules" / "b.txt").write_text("zebra\n")
    os.symlink(plain / ".env", plain / "c.txt")
    w.state["cwd"] = str(plain)
    assert _found(w, "zebra") == {"a.txt": [(2, "A Zebra")]}
