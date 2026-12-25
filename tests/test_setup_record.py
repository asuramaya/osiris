"""setup.json is a note, never an authority: what it names (files, services, processes, tool
files, a Docker project) is acted on only if setup itself would have made it. One check reads the
record (installer.read_record), so stop, the way out and restore all get the same answer."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from src import installer as I  # noqa: N812
from src import installer_boot as B  # noqa: N812

from tests.test_installer import _env


def _put(env: I.Env, rec: object) -> None:
    I._private_dir(env.state_dir)
    env.record.write_text(json.dumps(rec))


def _ours(env: I.Env, units: Path) -> list[Path]:
    units.mkdir(parents=True, exist_ok=True)
    made = [units / f"{env.project}-{svc}.service" for svc in ("mcp", "console")]
    for p in made:
        p.write_text("[Unit]\n")
    return made


@pytest.fixture
def units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "units"
    monkeypatch.setenv("OSIRIS_UNIT_DIR", str(folder))
    return folder


def test_autostart_removes_only_the_service_files_setup_made(tmp_path: Path, units: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    made = _ours(env, units)
    mine = tmp_path / "home" / "notes.txt"
    mine.write_text("a person's own file")
    other = units / "somebody-elses.service"
    other.write_text("[Unit]\n")
    _put(env, {"project": env.project, "autostart": {
        "kind": "systemd", "units": [p.name for p in made],
        "files": [str(p) for p in made] + [str(mine), str(other), "../../etc/passwd"]}})
    said: list[str] = []
    assert B.disable_autostart(env, said.append) == 0
    assert not any(p.exists() for p in made)
    assert mine.exists() and other.exists()
    assert sum("was not acted on" in s for s in said) == 3 and any("notes.txt" in s for s in said)


@pytest.mark.parametrize("units_value", [5, "graphical-session.target", ["dbus.service", "--all"],
                                         [None, {"a": 1}], ["x" * 500]])
def test_stop_runs_only_services_with_setups_own_names(
        tmp_path: Path, units: Path, units_value: object) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    ok = f"{env.project}-mcp.service"
    _put(env, {"project": env.project, "autostart": {
        "kind": "systemd", "files": [], "units": [ok, *(units_value if isinstance(
            units_value, list) else [units_value])]}})
    said: list[str] = []
    assert I.stop(env, said.append) == 0        # never a traceback
    stops = [r for r in runs if r[:3] == ["systemctl", "--user", "stop"]]
    assert stops == [["systemctl", "--user", "stop", "--", ok]]


def test_a_record_that_names_nothing_of_setups_stops_nothing(tmp_path: Path, units: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    _put(env, {"autostart": {"kind": "systemd", "files": [], "units": ["dbus.service"]}})
    assert I.stop(env, lambda _: None) == 0
    assert not [r for r in runs if r and r[0] == "systemctl"]


def _edited(env: I.Env, tool: str, path: Path, **more: object) -> dict[str, object]:
    return {"path": str(path), "existed": False, "after": B.sha(path), "orig": None, **more}


def test_the_way_out_never_stops_half_way_and_touches_only_the_tools_own_files(
        tmp_path: Path, units: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    victim = tmp_path / "home" / "important.txt"
    victim.write_text("keep me")
    _put(env, {"project": "p", "registered": ["codex", "nonsense"], "made": [], "processes": {},
               "edited": {"codex": _edited(env, "codex", victim),     # not codex's own file
                          "crush": {},                                 # no path at all
                          "claude": {"path": ["x"]}}})
    said: list[str] = []
    # a record with entries that do not check out is read whole, said, and acted on only where it
    # holds: no KeyError after something was stopped
    assert B.uninstall(env, said.append, delete_data="p", yes=True) == 0
    assert victim.read_text() == "keep me"
    assert sum("was not acted on" in s for s in said) >= 3


def test_a_docker_project_of_another_folder_is_never_taken_away(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    _put(env, {"project": "someone-else", "registered": [], "made": []})
    elsewhere = tmp_path / "other" / "their-checkout" / "deploy"
    elsewhere.mkdir(parents=True)
    env.project_folders = lambda p: {str(elsewhere)}
    said: list[str] = []
    assert B.uninstall(env, said.append, delete_data="someone-else", yes=True) == 2
    assert not [r for r in runs if r[:2] == ["docker", "compose"]]
    assert any(str(elsewhere) in s and "not to this checkout" in s for s in said)
    # the same project made from this checkout goes
    env.project_folders = lambda p: {str(env.repo / "deploy")}
    assert B.uninstall(env, said.append, delete_data="someone-else", yes=True) == 0
    assert [r for r in runs if r[:2] == ["docker", "compose"]]


def test_docker_that_does_not_answer_changes_nothing(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    _put(env, {"project": "p", "registered": [], "made": []})
    env.project_folders = lambda p: None
    said: list[str] = []
    assert B.uninstall(env, said.append, yes=True) == 1 and not runs
    assert any("did not say which folder" in s for s in said)


def test_the_record_check_is_one_function_and_leaves_a_good_record_alone(tmp_path: Path,
                                                                          units: Path) -> None:
    env = _env(tmp_path)
    made = _ours(env, units)
    good = {"project": env.project, "db_port": 15432, "mcp_port": 8790, "state": "started",
            "processes": {"mcp": {"pid": 4242, "ident": "1|x"}}, "registered": ["claude"],
            "made": ["key"],
            "autostart": {"kind": "systemd", "units": [p.name for p in made],
                          "files": [str(p) for p in made], "linger_set": False}}
    _put(env, good)
    got = I.read_record(env)
    assert "_refused" not in got and got == good
    _put(env, {**good, "project": "../../x", "db_port": "abc", "processes": {
        "mcp": {"pid": 1, "ident": "x"}, "shell": {"pid": 5, "ident": "y"}}})
    bad = I.read_record(env)
    assert "project" not in bad and "db_port" not in bad and bad["processes"] == {}
    assert len(bad["_refused"]) >= 3                                  # type: ignore[arg-type]
    I._save(env, bad)                                                 # never written back
    assert "_refused" not in json.loads(env.record.read_text())


def test_a_folder_that_is_gone_is_said_and_one_that_is_there_refuses(tmp_path: Path) -> None:
    """A checkout that was moved: its containers name the old folder."""
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    _put(env, {"project": "p", "registered": [], "made": []})
    old = tmp_path / "old-place" / "deploy"
    env.project_folders = lambda p: {str(old)}
    said: list[str] = []
    assert B.uninstall(env, said.append, delete_data="p", yes=True) == 0    # the old one is gone
    assert any("which is not there any more" in s and "moved" in s for s in said)
    assert [r for r in runs if r[:2] == ["docker", "compose"]]
    runs.clear()
    old.mkdir(parents=True)                                                    # now it is there
    assert B.uninstall(env, said.append, delete_data="p", yes=True) == 2
    assert not [r for r in runs if r[:2] == ["docker", "compose"]]


def test_volumes_without_a_container_are_deleted_only_when_this_checkout_made_them(
        tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    env.project_folders = lambda p: set()
    # volumes of the project are there, no container, until `compose down -v` has been run
    env.project_exists = lambda p: not any(r[:2] == ["docker", "compose"] for r in runs)
    (env.repo / "deploy").mkdir(parents=True)
    (env.repo / I.COMPOSE_FILE).write_text("services: {}\n")
    _put(env, {"project": "p", "registered": [], "made": [], "passwords": "default"})
    said: list[str] = []
    # the record does not say it made them: refused, nothing changed
    assert B.uninstall(env, said.append, delete_data="p", yes=True) == 2
    assert any("does not record where the volumes" in s for s in said)
    assert not [r for r in runs if r[:2] == ["docker", "compose"]]
    # a plain uninstall goes on (it never takes volumes)
    runs.clear()
    B.uninstall(env, said.append, yes=True)       # goes on to the copy, which needs a database
    # the record names the project, its compose file and a port: it goes on
    _put(env, {"project": "p", "registered": [], "made": [], "passwords": "default",
               "compose": I.COMPOSE_FILE, "db_port": 15432})
    runs.clear()
    assert B.uninstall(env, said.append, delete_data="p", yes=True) == 0
    assert [r for r in runs if r[:2] == ["docker", "compose"]]


def test_a_home_reached_through_a_link_is_the_same_home(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSIRIS_UNIT_DIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    env = _env(tmp_path)
    real, alias = env.home, tmp_path / "u"
    alias.symlink_to(real)
    unit = _ours(env, B.unit_dir(env))[0]
    conf = real / ".claude.json"
    conf.write_text("{}")

    def via(p: Path) -> str:
        return str(alias / p.relative_to(real))

    kept = env.state_dir / "originals" / "claude.orig"
    _put(env, {"project": env.project, "edited": {"claude": {
        **_edited(env, "claude", conf), "path": via(conf), "orig": via(kept)}},
        "autostart": {"kind": "systemd", "units": [unit.name], "files": [via(unit)]}})
    got = I.read_record(env)
    assert "_refused" not in got                            # and in the spelling of today
    assert got["edited"]["claude"]["path"] == str(conf)     # type: ignore[index]
    assert got["edited"]["claude"]["orig"] == str(kept)     # type: ignore[index]
    assert B.disable_autostart(env, lambda _: None) == 0 and not unit.exists()


def test_a_link_with_a_strange_name_does_not_stand_for_a_file_of_ours(tmp_path: Path) -> None:
    env = _env(tmp_path)
    conf = env.home / ".claude.json"
    conf.write_text("{}")
    other = env.home / "other.json"
    other.symlink_to(conf)
    _put(env, {"project": env.project, "edited": {"claude": _edited(env, "claude", other)}})
    got = I.read_record(env)
    assert got["edited"] == {} and got["_refused"]
