"""./osiris: the one way the page tells a stranger to run a command. It must pick the package
set from setup's own record (a small install never gets the developer tools back by a plain
`uv run`), work in a folder with a space in its name, and every message of ours must name it."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from src.missing import MissingPackage, need

ROOT = Path(__file__).resolve().parent.parent
FAKE_UV = '#!/bin/sh\nprintf "%s\\n%s\\n" "$*" "$PWD" > "$UV_LOG"\n'


def _run(tmp_path: Path, record: dict[str, object] | None,
         args: list[str] | None = None) -> tuple[str, str, str]:
    """(what uv was asked, where uv ran, where the launcher lives)."""
    folder = tmp_path / "a folder with spaces"
    folder.mkdir()
    shutil.copy(ROOT / "osiris", folder / "osiris")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    home = tmp_path / "home"
    (home / ".local" / "state" / "osiris").mkdir(parents=True)
    if record is not None:
        (home / ".local" / "state" / "osiris" / "setup.json").write_text(json.dumps(record))
    log = tmp_path / "uv.log"
    caller = tmp_path / "someone's own project"
    caller.mkdir()
    words = args or ["decide", "a b", "--repo", "x"]
    got = subprocess.run(["sh", str(folder / "osiris"), *words], cwd=caller,
                         env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home),
                              "UV_LOG": str(log)}, capture_output=True, text=True, timeout=30)
    assert got.returncode == 0, got.stderr
    asked, where = log.read_text().strip().split("\n")
    return asked.replace(str(folder), "<here>"), where, str(caller)


@pytest.mark.parametrize("record, flags", [
    (None, "--no-default-groups"),                                    # nothing set up yet
    ({"worker": False, "profile": "core"}, "--no-default-groups"),    # a small install
    ({"worker": True, "profile": "core"}, "--group full"),            # with a worker: all
    ({"worker": False, "profile": "full"}, "--group full"),           # the full tool set: all
])
def test_the_launcher_asks_uv_for_the_set_this_install_has(
        tmp_path: Path, record: dict[str, object] | None, flags: str) -> None:
    asked, _, _ = _run(tmp_path, record)
    expect = ("run --project <here> " + (flags + " " if flags else "")
              + "osiris decide a b --repo x")
    assert asked == expect


def test_the_osiris_command_runs_where_the_caller_stands(tmp_path: Path) -> None:
    """A decision typed in someone's own project must be filed under that project, and a
    relative path must land where they stand: the launcher may not change folder for it."""
    _, where, caller = _run(tmp_path, {"worker": False})
    assert Path(where).resolve() == Path(caller).resolve()


def test_run_passes_any_other_program_through_from_the_project(tmp_path: Path) -> None:
    asked, where, _ = _run(tmp_path, {"worker": False}, ["run", "python", "x.py"])
    assert asked == "run --no-default-groups python x.py"
    assert Path(where).name == "a folder with spaces"


@pytest.mark.parametrize("record", [
    {"project": "p"},                                                   # nothing about a worker
    {"project": "p", "processes": {"mcp": 1, "console": 2}},
    {"project": "p", "processes": {"mcp": 1, "worker": 3}},             # a worker ran
    {"project": "p", "made": ["containers", "redis"]},                  # a Redis was made
    {"project": "p", "made": ["packages"]},
])
def test_an_old_record_is_read_the_same_way_by_the_launcher_and_by_setup(
        tmp_path: Path, record: dict[str, object]) -> None:
    from src.installer import _has_worker, group_flags
    asked, _, _ = _run(tmp_path, record)
    expect = group_flags(_has_worker(record, False), "core")
    assert ("--no-default-groups" in asked) == (expect == ["--no-default-groups"])


def test_the_launcher_is_executable() -> None:
    assert (ROOT / "osiris").stat().st_mode & 0o111


def test_the_missing_package_sentence_names_the_command_of_that_install(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".local" / "state" / "osiris"
    state.mkdir(parents=True)

    def said() -> str:
        with pytest.raises(MissingPackage) as exc:
            need("surely_not_installed_pkg", "Doing the thing")
        return str(exc.value)

    assert "`uv sync --group full`" in said()                  # no record: our own checkout
    (state / "setup.json").write_text(json.dumps({"worker": False, "profile": "core"}))
    assert "`./osiris setup --with-worker`" in said()          # a small install
    (state / "setup.json").write_text(json.dumps({"worker": True}))
    assert "`uv sync --group full`" in said()


def test_no_message_of_ours_tells_a_stranger_to_type_uv_run_osiris() -> None:
    bad = []
    for name in ("installer.py", "installer_boot.py", "work_queue.py", "missing.py"):
        for n, line in enumerate((ROOT / "src" / name).read_text().splitlines(), 1):
            if re.search(r"uv run osiris|uv sync --extra", line):
                bad.append(f"src/{name}:{n}")
    assert not bad, bad
