"""`osiris --help` on a small install shows the dozen commands a newcomer uses; nothing is
removed (`--help --all`, `help all`, every command still runs); a full install, and a checkout
setup never touched, keep the complete help exactly as it was."""
from __future__ import annotations

import argparse
import json
import re
import shlex
from pathlib import Path

import pytest
from src import cli
from src.cli import _build_parser, _top_level_help

Cap = pytest.CaptureFixture[str]
# the commands that really work from a terminal on a small install (checked against a live one:
# the others, status, settle, threads, composition, desk, need tools the small profile lacks)
SMALL = {"setup", "decide", "search", "show", "thread", "export-records", "import-records"}


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rec: dict[str, object] | None) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    if rec is not None:
        d = tmp_path / ".local" / "state" / "osiris"
        d.mkdir(parents=True)
        (d / "setup.json").write_text(json.dumps(rec))


def _help(argv: list[str], capsys: Cap) -> tuple[int | None, str]:
    code = _top_level_help(argv)
    return code, capsys.readouterr().out


def test_a_small_install_sees_the_short_list(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, {"worker": False, "profile": "core"})
    for argv in (["--help"], ["-h"], ["help"]):
        code, out = _help(argv, capsys)
        assert code == 0 and "--help --all" in out
        listed = set(re.findall(r"^  ([a-z-]+) {2,}", out, re.M))
        assert listed == SMALL
        assert "mint-seat" not in out and "launch" not in out
    code, out = _help([], capsys)
    assert code == 2 and "--help --all" in out           # bare command: still the usage code


def test_every_command_in_the_short_list_is_real_and_its_example_parses(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, {"worker": False})
    _, out = _help(["--help"], capsys)
    examples = re.findall(r"^ {19}\./osiris (.+)$", out, re.M)
    assert len(examples) == len(SMALL)                    # one worked example per command
    for line in examples:
        args = _build_parser().parse_args(shlex.split(line))
        assert args.command in SMALL


def test_the_short_list_uses_plain_words(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, {"worker": False})
    _, out = _help(["--help"], capsys)
    assert "\u2014" not in out and not re.search(r"\b[0-9a-f]{8}\b", out)
    for word in ("seat", "fleet", "house", "office", "swarm", "hub"):
        assert word not in out.lower()


@pytest.mark.parametrize("argv", [["--help", "--all"], ["help", "all"], ["--all"]])
def test_all_shows_every_command(
        argv: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, {"worker": False})
    code, out = _help(argv, capsys)
    assert code == 0
    sub = [a for a in _build_parser()._actions if isinstance(a, argparse._SubParsersAction)]
    for name in sub[0].choices:
        assert name in out


@pytest.mark.parametrize("rec", [None, {"worker": True}, {"worker": False, "profile": "full"},
                                 {"processes": {"worker": 1}}])
def test_a_full_install_and_an_untouched_checkout_keep_the_complete_help(
        rec: dict[str, object] | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, rec)
    code, out = _help(["--help"], capsys)
    _build_parser().print_help()
    assert code == 0 and out == capsys.readouterr().out
    assert _help([], capsys) == (None, "")               # bare: the old path, unchanged
    assert "mint-seat" in out and cli._TOP_LEVEL_HELP.splitlines()[0] in out


def test_a_command_outside_the_short_list_still_parses() -> None:
    assert _build_parser().parse_args(["mint-seat", "x"]).command == "mint-seat"
    assert _top_level_help(["mint-seat", "--help"]) is None


# --- what setup says and the small install's backup answer ---------------------------------------

def test_setup_makes_the_key_quietly_and_names_no_service_advice() -> None:
    from src import installer
    src_text = Path(installer.__file__).read_text()
    assert '"soul-key", "init", "--backend", "file", "--quiet"' in src_text
    # no line of setup tells anyone to restart a service by hand
    for n, line in enumerate(src_text.splitlines(), 1):
        assert not ("systemctl" in line and "restart" in line), f"installer.py:{n}"


def test_soul_key_init_quiet_prints_one_line(
        tmp_path: Path, capsys: Cap, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    monkeypatch.setenv("HOME", str(tmp_path))
    key = tmp_path / "soul.key"
    code = asyncio.run(cli.cmd_soul_key("init", path=str(key), backend="file", quiet=True))
    out = capsys.readouterr().out
    assert code == 0 and key.exists()
    assert out.strip().count("\n") == 0 and "systemctl" not in out and "restart" not in out


def test_backup_status_on_a_small_install_answers_what_setup_answers(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Cap) -> None:
    _home(tmp_path, monkeypatch, {"worker": False, "profile": "core"})
    seen: dict[str, object] = {}
    monkeypatch.setattr(cli, "cmd_setup", lambda **kw: seen.update(kw) or 0)
    assert cli._main(["backup-status"]) == 0
    assert seen["backup_check"] is True and seen["check"] is False
    capsys.readouterr()


@pytest.mark.parametrize(("small", "terminal", "said", "kind"), [
    (True, True, None, "ruling"), (True, False, None, None),
    (False, True, None, "ruling"), (False, False, None, None),
    (True, False, "ruling", "ruling"), (True, True, "choice", "choice")])
def test_a_decision_without_a_kind_is_a_ruling_only_when_a_person_types_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, small: bool, terminal: bool,
        said: str | None, kind: str | None) -> None:
    """An agent's own choice must not be recorded as the person's word, on any install: without a
    person at the terminal the kind stays open, and record_decision files a choice. A kind that
    was named always stands."""
    _home(tmp_path, monkeypatch, {"worker": False} if small else None)
    monkeypatch.setattr("sys.stdin.isatty", lambda: terminal, raising=False)
    got: dict[str, object] = {}

    async def fake(summary: str, **kw: object) -> int:
        got.update(kw)
        return 0

    monkeypatch.setattr(cli, "cmd_decide", fake)
    argv = ["decide", "keep it short", *(["--kind", said] if said else [])]
    assert cli.main(argv) == 0
    assert got["kind"] == kind
