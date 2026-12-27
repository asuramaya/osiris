"""Which database does a bare `osiris` command use? Four rules, first match wins:
an exported address; this home's own install file; the dev values ONLY where this box's
deployed copy lives; otherwise stop with one sentence. Found the hard way: in a throwaway home
an install's own file lost to the fallback and `osiris decide` wrote to the box's live graph."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from src.config import dev_env

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    return tmp_path


def _install(home: Path) -> None:
    (home / ".config" / "osiris").mkdir(parents=True)
    (home / ".config" / "osiris" / "install.env").write_text(
        "DATABASE_URL=postgresql://osiris:pw@127.0.0.1:41000/osiris\nREDIS_URL=redis://x\n")


def _deployed(home: Path) -> None:
    (home / ".local" / "share" / "osiris" / "deployed").mkdir(parents=True)


def test_rule_1_an_exported_address_wins(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://mine")
    _install(home)
    _deployed(home)
    dev_env.apply_dev_fallback()
    assert os.environ["DATABASE_URL"] == "postgresql://mine"
    assert "REDIS_URL" not in os.environ      # another database never gets this box's live queue
    assert dev_env.resolve_database_url() == "postgresql://mine"


def test_rule_2_this_homes_install_file_beats_the_dev_values(home: Path) -> None:
    _install(home)
    _deployed(home)              # even on the operator's box, a home with an install is its own
    dev_env.apply_dev_fallback()
    assert "DATABASE_URL" not in os.environ and "REDIS_URL" not in os.environ
    assert dev_env.resolve_database_url().endswith(":41000/osiris")
    assert dev_env.refuse_silent_live_db("t") is None


def test_rule_3_the_dev_values_only_where_the_deployed_copy_lives(home: Path) -> None:
    _deployed(home)
    dev_env.apply_dev_fallback()
    assert os.environ["DATABASE_URL"] == dev_env.DEV_DATABASE_URL
    assert os.environ["REDIS_URL"] == dev_env.DEV_REDIS_URL
    os.environ.pop("DATABASE_URL")
    assert dev_env.resolve_database_url() == dev_env.DEV_DATABASE_URL
    assert "refusing" in (dev_env.refuse_silent_live_db("t") or "")   # the old guard stays


def test_rule_4_anywhere_else_it_stops_with_one_sentence(home: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        dev_env.apply_dev_fallback()
    assert "osiris setup" in str(exc.value) and "\n" not in str(exc.value)
    # a script gets an address that can never connect, so its --help and imports still work
    assert dev_env.resolve_database_url() == dev_env.NO_OSIRIS_URL
    assert ".invalid" in dev_env.NO_OSIRIS_URL
    assert "osiris setup" in (dev_env.refuse_silent_live_db("t") or "")
    assert "DATABASE_URL" not in os.environ


def test_osiris_decide_in_a_throwaway_home_refuses_and_writes_nothing(tmp_path: Path) -> None:
    clean = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
             "LANG": "C.UTF-8"}                      # no DATABASE_URL, no install, no deployed copy
    code = "from src.cli import main; raise SystemExit(main(['decide', 'must not be written']))"
    got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=clean,
                         capture_output=True, text=True, timeout=120)
    assert got.returncode != 0
    assert "osiris setup" in got.stderr + got.stdout
    assert "5601" not in got.stderr + got.stdout      # it never even tried the live address


@pytest.mark.scans_whole_source
def test_no_script_or_module_carries_the_live_address_as_a_default() -> None:
    """The address of the box's own database may be written down in exactly the places that are
    about that box (this module, the liveness probes, the read-only preview). Any other file
    that falls back to it would reach the live graph from a throwaway home."""
    allowed = {"src/config/dev_env.py", "src/cli.py", "src/orchestrator/time_machine.py",
               "scripts/preview_readonly.py", "scripts/osiris_hook.py",
               "scripts/open_format_roundtrip.py", "src/orchestrator/compositions.py"}
    bad = []
    for base in ("src", "scripts"):
        for path in (ROOT / base).rglob("*.py"):
            rel = str(path.relative_to(ROOT))
            if rel in allowed:
                continue
            if "127.0.0.1:5601" in path.read_text():
                bad.append(rel)
    assert not bad, f"these fall back to the live database address: {bad}"
