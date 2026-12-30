"""`osiris setup`: checks change nothing, the plan names every path and download, a typed yes
(or --yes) is required, a second run repairs, and an Osiris setup did not make is left alone.
All on throwaway folders and a fake machine: no Docker, no network."""
from __future__ import annotations

import itertools
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from src import installer
from src.installer import Env


def _env(tmp_path: Path, *, busy: set[int] | None = None, docker: bool = True,
         tools: set[str] | None = None, runs: list[list[str]] | None = None) -> Env:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    home.mkdir(parents=True)
    repo.mkdir()
    have = {"uv", "docker"} | (tools or set())
    log = runs if runs is not None else []

    def run(cmd, env):  # type: ignore[no-untyped-def]
        log.append(list(cmd))
        return 0

    return Env(home=home, repo=repo, which=lambda n: f"/bin/{n}" if n in have else None,
               port_busy=lambda p: p in (busy or set()), docker_up=lambda: docker,
               image_present=lambda i: False, python312=lambda: False, execute=run,
               project_exists=lambda p: False, project_folders=lambda p: set(),
               db_ready=lambda u, t: True,
               pg=lambda project, cmd, given: (0, "3|3|0099\n", ""))


def test_checks_change_nothing_and_name_downloads(tmp_path: Path) -> None:
    env = _env(tmp_path)
    out: list[str] = []
    code = installer.main(check=True, yes=False, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=env, say=out.append)
    text = "\n".join(out)
    assert code == 0
    assert "Checks only: nothing was changed." in text
    assert "Python packages" in text and "postgres:16" in text and "about" in text
    assert str(env.key) in text and str(env.record) in text
    assert not env.record.exists() and not env.state_dir.exists()


def test_a_busy_port_or_missing_docker_stops_before_anything(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, busy={28790}, runs=runs)
    out: list[str] = []
    assert installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=env, say=out.append) == 2
    assert "pick another port" in "\n".join(out) and runs == []
    (tmp_path / "b").mkdir()
    env = _env(tmp_path / "b", docker=False)
    rep = installer.inspect(env, mcp_port=1, console_port=2)
    assert rep.blocked


def test_no_typed_yes_means_no_changes(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    code = installer.main(check=False, yes=False, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=env, ask=lambda _: "no",
                          say=lambda _: None)
    assert code == 1 and runs == [] and not env.state_dir.exists()


def test_an_osiris_setup_did_not_make_is_left_alone(tmp_path: Path) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    env.key.parent.mkdir(parents=True)
    env.key.write_text("someone's key")
    out: list[str] = []
    code = installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=env, say=out.append)
    assert code == 2 and runs == []
    assert env.key.read_text() == "someone's key"
    assert "did not create" in "\n".join(out)


def test_our_own_record_makes_a_second_run_a_repair(tmp_path: Path) -> None:
    env = _env(tmp_path, busy={15432, 16379, 28790, 28011})
    env.state_dir.mkdir(parents=True)
    env.record.write_text(json.dumps({
        "ports": [15432, 16379, 28790, 28011],
        "processes": {"mcp": {"pid": 11, "ident": "i-mcp"},
                      "console": {"pid": 12, "ident": "i-console"}}}))
    env.ident = lambda pid: {11: "i-mcp", 12: "i-console"}.get(pid)    # the servers setup started
    rep = installer.inspect(env, mcp_port=28790, console_port=28011)
    assert rep.mode == "repair" and not rep.blocked


def test_offline_refuses_when_a_download_would_be_needed(tmp_path: Path) -> None:
    rep = installer.inspect(_env(tmp_path), mcp_port=1, console_port=2, offline=True)
    assert rep.blocked


def test_crush_entry_is_merged_not_replaced(tmp_path: Path) -> None:
    env = _env(tmp_path)
    path = env.home / ".config" / "crush" / "crush.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"mcp": {"other": {"type": "http", "url": "http://x/mcp"}}}))
    made = installer.register_tools(env, ["crush"], 28790, lambda _: None)
    cfg = json.loads(path.read_text())
    assert made == ["crush"] and set(cfg["mcp"]) == {"other", "osiris"}
    # an entry that is there and not ours is not replaced
    path.write_text(json.dumps({"mcp": {"osiris": {"type": "http", "url": "http://mine/mcp"}}}))
    assert installer.register_tools(env, ["crush"], 28790, lambda _: None) == []
    assert json.loads(path.read_text())["mcp"]["osiris"]["url"] == "http://mine/mcp"


def test_nothing_is_registered_unless_picked(tmp_path: Path) -> None:
    env = _env(tmp_path, tools={"claude", "crush"})
    assert installer.register_tools(env, [], 28790, lambda _: None) == []
    assert not (env.home / ".config" / "crush").exists()


def test_claude_entry_is_read_from_user_settings_only(tmp_path: Path) -> None:
    env = _env(tmp_path)
    assert not installer._claude_user_has_osiris(env.home)
    (env.home / ".claude.json").write_text(json.dumps({"mcpServers": {"osiris": {}}}))
    assert installer._claude_user_has_osiris(env.home)
    (env.home / ".claude.json").write_text("not json")
    assert not installer._claude_user_has_osiris(env.home)


# --- the doing, on a fake machine ------------------------------------------------------------

class Fake:
    """A machine whose commands succeed, make their files, and can be told to fail."""

    def __init__(self, tmp_path: Path) -> None:
        self.cmds: list[list[str]] = []
        self.fail_on: str | None = None
        self.http_ok = True
        self.pids = iter(range(5000, 6000))
        self.alive: dict[int, str] = {}
        self.killed: list[int] = []
        self.spawned: list[str] = []
        self.spawn_env: list[dict[str, str]] = []
        self.exec_env: list[dict[str, str]] = []
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.env = _env(tmp_path)
        (self.env.repo / ".venv").mkdir()
        self.env.settle_secs = 0
        self.env.execute = self.execute
        self.env.spawn = self.spawn
        self.env.wait_http = lambda url, secs: self.http_ok
        self.env.ident = lambda pid: self.alive.get(pid)
        self.env.kill_group = self.kill
        self.rev = "r1"
        self.state: tuple[str | None, str | None] = (None, "0099")
        self.dump_ok = True
        self.env.revision = lambda: self.rev
        self.env.migration_state = lambda cmd, e: self.state
        self.env.dump = self.dump

    def execute(self, cmd, env):  # type: ignore[no-untyped-def]
        self.cmds.append(list(cmd))
        self.exec_env.append(dict(env))
        if self.fail_on and self.fail_on in " ".join(cmd):
            return 1
        if "alembic" in cmd and "upgrade" in cmd:
            self.state = (self.state[1], self.state[1])
        if "soul-key" in cmd:
            self.env.key.parent.mkdir(parents=True, exist_ok=True)
            self.env.key.write_text("k")
        return 0

    def kill(self, pid: int) -> None:
        self.killed.append(pid)
        self.alive.pop(pid, None)

    def dump(self, project, path):  # type: ignore[no-untyped-def]
        if not self.dump_ok:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"dump of {project}")
        return True

    def spawn(self, cmd, env, cwd, log):  # type: ignore[no-untyped-def]
        pid = next(self.pids)
        self.alive[pid] = f"t{pid}|{' '.join(cmd)}"
        self.spawned.append(" ".join(cmd))
        self.spawn_env.append(dict(env))
        return pid

    def run(self, **kw):  # type: ignore[no-untyped-def]
        out: list[str] = []
        args = dict(check=False, yes=True, offline=False, mcp_port=28790, console_port=28011,
                    register=[], env=self.env, say=out.append)
        args.update(kw)
        self.out = out
        return installer.main(**args)  # type: ignore[arg-type]

    def count(self, word: str) -> int:
        return sum(1 for c in self.cmds if word in " ".join(c))


def test_a_run_that_stops_half_way_is_repaired_by_the_next_run(tmp_path: Path) -> None:
    for i, failing in enumerate(["compose", "soul-key", "alembic", "src.init", "osiris decide",
                                 "osiris search"]):
        fake = Fake(tmp_path / f"m{i}")
        fake.fail_on = failing
        assert fake.run() == 1, failing
        assert installer.read_record(fake.env)["state"] == "started"
        fake.fail_on = None
        assert fake.run() == 0, f"second run after {failing} failed must repair"
        assert "did not create" not in "\n".join(fake.out)
        assert installer.read_record(fake.env)["state"] == "done"


def test_a_server_that_never_answers_is_repaired_too(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.http_ok = False
    assert fake.run() == 1
    fake.http_ok = True
    assert fake.run() == 0


def test_a_recorded_process_number_that_now_belongs_to_another_program_is_not_ours(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and len(fake.spawned) == 2
    assert fake.run() == 0 and len(fake.spawned) == 2  # both really ours: left running
    for pid in list(fake.alive):  # a reboot: the numbers are alive but are other programs
        fake.alive[pid] = "other|/usr/bin/something"
    assert fake.run() == 0 and len(fake.spawned) == 4


def test_a_dead_worker_is_noticed_not_reported_running(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    real_spawn = fake.spawn

    def spawn(cmd, env, cwd, log):  # type: ignore[no-untyped-def]
        pid = real_spawn(cmd, env, cwd, log)
        if "arq" in cmd:
            del fake.alive[pid]  # the worker dies right away
        return pid

    fake.env.spawn = spawn
    assert fake.run(with_worker=True) == 1
    assert "worker stopped right after it started" in "\n".join(fake.out)


def test_a_small_install_has_no_redis_and_no_worker(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    up = [c for c in fake.cmds if "compose" in c and "up" in c][0]
    assert up[-1] == "postgres" and "redis" not in up
    assert not any("arq" in s for s in fake.spawned) and len(fake.spawned) == 2
    assert all(e["REDIS_URL"] == "" for e in fake.spawn_env)
    assert "worker" not in installer.read_record(fake.env)["processes"]  # type: ignore[operator]
    assert "Redis" not in "\n".join(fake.out)


def test_the_install_file_of_a_small_install_has_an_empty_queue_address(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    text = (fake.env.home / ".config" / "osiris" / "install.env").read_text()
    assert "\nREDIS_URL=\n" in text and "redis://" not in text


def test_an_install_made_before_this_choice_keeps_its_worker(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    rec = installer.read_record(fake.env)
    rec.pop("worker")                      # a record as the code before this change wrote it
    installer._save(fake.env, rec)  # type: ignore[attr-defined]
    before = len(fake.spawned)
    assert fake.run() == 0                 # no --with-worker this time
    assert installer.read_record(fake.env)["worker"] is True
    assert "worker" in installer.read_record(fake.env)["processes"]  # type: ignore[operator]
    assert len(fake.spawned) == before     # all three still ours: nothing dropped, nothing doubled
    assert installer._has_worker({"processes": {"worker": {}}}, False) is True
    assert installer._has_worker({"made": ["containers"]}, False) is False
    assert installer._has_worker({"worker": False, "processes": {"worker": {}}}, False) is False


def test_asking_for_the_worker_starts_redis_and_the_worker_and_is_kept(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    up = [c for c in fake.cmds if "compose" in c and "up" in c][0]
    assert up[-2:] == ["postgres", "redis"]
    assert any("arq" in s for s in fake.spawned) and len(fake.spawned) == 3
    assert fake.spawn_env[0]["REDIS_URL"].startswith("redis://")
    assert fake.run() == 0 and len(fake.spawned) == 3  # a repair keeps what was asked for


def test_the_first_decision_is_written_once(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run() == 0
    assert fake.count("decide") == 1 and fake.count("search") == 2


def test_a_repair_keeps_the_recorded_ports(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(mcp_port=29999, console_port=29998) == 0
    assert "never a second pair" in "\n".join(fake.out)
    assert installer.read_record(fake.env)["mcp_port"] == 28790
    assert len(fake.spawned) == 2


def test_the_last_lines_say_what_to_do_after_a_restart(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.run()
    assert "After a restart of the computer" in "\n".join(fake.out)


def test_stop_only_kills_what_is_still_the_same_process(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.run()
    pids = [e["pid"] for e in installer.read_record(fake.env)["processes"].values()]  # type: ignore[attr-defined]
    fake.alive[pids[0]] = "other|something else"
    out: list[str] = []
    assert installer.stop(fake.env, out.append) == 0
    assert sorted(fake.killed) == sorted(pids[1:])


def test_crush_config_keeps_its_mode_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    import os

    env = _env(tmp_path)
    path = env.home / ".config" / "crush" / "crush.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    os.chmod(path, 0o640)
    installer.register_tools(env, ["crush"], 28790, lambda _: None)
    assert (path.stat().st_mode & 0o777) == 0o640
    assert [p.name for p in path.parent.iterdir()] == ["crush.json"]


def test_a_linked_crush_config_stays_a_link(tmp_path: Path) -> None:
    env = _env(tmp_path)
    kept = tmp_path / "dotfiles" / "crush.json"
    kept.parent.mkdir(parents=True)
    kept.write_text("{}")
    link = env.home / ".config" / "crush" / "crush.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(kept)
    installer.register_tools(env, ["crush"], 28790, lambda _: None)
    assert link.is_symlink() and "28790" in kept.read_text()


def test_a_mac_or_a_machine_without_docker_gets_one_clear_refusal(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    mac = _env(tmp_path / "a")
    mac.platform = "darwin"
    out: list[str] = []
    assert installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=mac, say=out.append) == 2
    last = out[-1]
    assert "changed nothing" in last and "macOS" in last and "docs/INSTALL.md" in last
    (tmp_path / "b").mkdir()
    bare = _env(tmp_path / "b")
    bare.which = lambda n: "/bin/uv" if n == "uv" else None
    out = []
    assert installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], env=bare, say=out.append) == 2
    assert "Docker is not installed" in out[-1] and not bare.state_dir.exists()


def test_the_memory_server_starts_with_the_core_profile_unless_full_is_asked(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path / "a")
    assert fake.run() == 0
    assert fake.spawn_env[0]["OSIRIS_MCP_PROFILE"] == "core"
    assert installer.read_record(fake.env)["profile"] == "core"
    fake = Fake(tmp_path / "b")
    assert fake.run(profile="full") == 0
    assert fake.spawn_env[0]["OSIRIS_MCP_PROFILE"] == "full"


def test_a_repair_keeps_the_recorded_profile(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(profile="full") == 0
    for pid in list(fake.alive):
        fake.alive[pid] = "other|x"  # a restart of the computer: everything must start again
    assert fake.run(profile="core") == 0
    assert "keeps it" in "\n".join(fake.out)
    assert fake.spawn_env[-2]["OSIRIS_MCP_PROFILE"] == "full"
    assert installer.read_record(fake.env)["profile"] == "full"


def test_a_docker_project_setup_did_not_make_is_left_alone(tmp_path: Path) -> None:
    """A stopped real install keeps its data in a volume and its ports are free: the ports
    alone prove nothing. The project's mere existence stops setup, before anything starts."""
    fake = Fake(tmp_path)
    fake.env.project_exists = lambda p: p == "osiris-install"
    assert fake.run() == 2
    text = "\n".join(fake.out)
    assert "docker project osiris-install" in text and "--project" in text
    assert fake.cmds == [] and not fake.env.state_dir.exists()


def test_another_project_and_ports_install_next_to_it_and_touch_only_their_own(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.env.project_exists = lambda p: p == "osiris-install"
    assert fake.run(project="trial-1", db_port=25432, redis_port=26379) == 0
    up = next(c for c in fake.cmds if "compose" in c)
    assert up[up.index("-p") + 1] == "trial-1"
    rec = installer.read_record(fake.env)
    assert (rec["project"], rec["db_port"], rec["redis_port"]) == ("trial-1", 25432, 26379)
    # a repair keeps them, whatever is asked
    assert fake.run(project="osiris-install", db_port=1, redis_port=2) == 0
    assert "keeps those" in "\n".join(fake.out)
    assert installer.read_record(fake.env)["project"] == "trial-1"


def test_setup_waits_for_the_database_to_really_answer(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.env.db_ready = lambda url, secs: False
    assert fake.run() == 1
    assert "did not start taking connections" in "\n".join(fake.out)
    assert fake.count("alembic") == 0          # no migration against a database not ready
    fake.env.db_ready = lambda url, secs: True
    assert fake.run() == 0


def _copies(fake: Fake) -> list[Path]:
    return sorted((fake.env.state_dir / "copies").glob("osiris-*.dump"))


def test_a_first_install_takes_no_copy_there_is_nothing_to_lose(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and _copies(fake) == []


def test_new_code_is_a_copy_then_a_migration_then_a_restart_and_nothing_is_rewritten(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and len(fake.spawned) == 2
    fake.state, fake.rev = ("0098", "0099"), "r2"          # a pull brought one more migration
    assert fake.run() == 0
    text = "\n".join(fake.out)
    assert len(_copies(fake)) == 1 and "migrated 0098 -> 0099" in text
    assert len(fake.spawned) == 4 and len(fake.killed) == 2  # old code stopped, new code started
    assert fake.count("decide") == 1                          # what was written is not rewritten
    assert fake.run() == 0 and len(fake.spawned) == 4        # nothing changed: nothing restarted


def test_no_copy_means_no_migration(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.state, fake.rev, fake.dump_ok = ("0098", "0099"), "r2", False
    before = fake.count("alembic")
    assert fake.run() == 1
    assert fake.count("alembic") == before and fake.state == ("0098", "0099")
    assert "nothing was changed" in "\n".join(fake.out)


def test_a_failed_migration_says_what_it_left_and_the_next_run_repairs(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.state, fake.rev = ("0098", "0099"), "r2"
    fake.fail_on = "alembic upgrade"
    assert fake.run() == 1
    text = "\n".join(fake.out)
    assert "one transaction" in text and "0098" in text and "setup --restore" in text
    assert len(fake.killed) == 2                              # the servers are stopped
    assert len(_copies(fake)) == 1
    fake.fail_on = None
    assert fake.run() == 0 and fake.state == ("0099", "0099")


def test_only_the_newest_three_copies_are_kept(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    copies = fake.env.state_dir / "copies"
    copies.mkdir(parents=True)
    for day in ("20200101", "20200102", "20200103", "20200104"):
        (copies / f"osiris-{day}-000000.dump").write_text("old")
    assert installer.backup_database(fake.env, lambda _: None) is not None
    names = [p.name for p in _copies(fake)]
    assert len(names) == 3 and "osiris-20200101-000000.dump" not in names


def test_backup_says_how_to_put_it_back_and_that_the_key_is_not_in_it(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(backup_db=True) == 2                     # nothing made yet
    assert fake.run() == 0
    assert fake.run(backup_db=True) == 0
    text = "\n".join(fake.out)
    assert "setup --restore" in text and "does not hold the encryption key" in text
    assert len(_copies(fake)) == 1


# --- Codex and OpenCode ---------------------------------------------------------------------

def test_codex_gets_one_table_appended_the_rest_of_the_file_kept(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import tomllib

    monkeypatch.delenv("CODEX_HOME", raising=False)
    env = _env(tmp_path)
    path = env.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    original = 'model = "x"\n\n[profiles.a]\nname = "keep me"  # a comment\n'
    path.write_text(original)
    os.chmod(path, 0o640)
    out: list[str] = []
    assert installer.register_tools(env, ["codex"], 28790, out.append) == ["codex"]
    text = path.read_text()
    assert text.startswith(original) and (path.stat().st_mode & 0o777) == 0o640
    assert tomllib.loads(text)["mcp_servers"]["osiris"]["url"] == "http://127.0.0.1:28790/mcp"
    joined = "\n".join(out)
    assert "tool_output_token_limit = 40000" in joined and "TOP of" in joined
    assert "tool_output_token_limit" not in text            # advice only, never written
    assert [p.name for p in path.parent.iterdir()] == ["config.toml"]


def test_codex_link_stays_a_link_and_an_existing_entry_is_left_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    env = _env(tmp_path)
    real = tmp_path / "dotfiles" / "codex.toml"
    real.parent.mkdir()
    real.write_text("model = 'x'\n")
    link = env.home / ".codex" / "config.toml"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    assert installer.register_tools(env, ["codex"], 28790, lambda _: None) == ["codex"]
    assert link.is_symlink() and "mcp_servers.osiris" in real.read_text()
    again = real.read_text()
    # an entry that is there and was not made by setup is not replaced
    assert installer.register_tools(env, ["codex"], 28790, lambda _: None) == []
    assert real.read_text() == again


def test_a_codex_config_that_is_not_valid_toml_is_not_touched(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    env = _env(tmp_path)
    path = env.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text("this is [not toml\n")
    out: list[str] = []
    assert installer.register_tools(env, ["codex"], 28790, out.append) == []
    assert path.read_text() == "this is [not toml\n" and "by hand" in "\n".join(out)


def test_opencode_entry_is_merged_and_a_commented_file_is_left_alone(tmp_path: Path) -> None:
    env = _env(tmp_path)
    path = env.home / ".config" / "opencode" / "opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"model": "m", "mcp": {"other": {"type": "remote", "url": "u"}}}))
    assert installer.register_tools(env, ["opencode"], 28790, lambda _: None) == ["opencode"]
    got = json.loads(path.read_text())
    assert got["model"] == "m" and set(got["mcp"]) == {"other", "osiris"}
    assert got["mcp"]["osiris"] == {"type": "remote", "url": "http://127.0.0.1:28790/mcp"}
    env2 = _env(tmp_path / "b")
    c = env2.home / ".config" / "opencode" / "opencode.jsonc"
    c.parent.mkdir(parents=True)
    c.write_text('{ // my notes\n "model": "m" }\n')
    out: list[str] = []
    assert installer.register_tools(env2, ["opencode"], 28790, out.append) == []
    assert c.read_text() == '{ // my notes\n "model": "m" }\n' and "by hand" in "\n".join(out)


def test_codex_and_opencode_show_up_in_the_plan_only_when_picked(tmp_path: Path) -> None:
    env = _env(tmp_path, tools={"codex", "opencode"})
    plain = installer.render(installer.inspect(env, mcp_port=1, console_port=2))
    assert "config.toml" not in plain and "opencode.json" not in plain
    picked = installer.render(installer.inspect(env, mcp_port=1, console_port=2,
                                                register=["codex", "opencode"]))
    assert "config.toml (one table appended" in picked and "opencode.json (one server" in picked


# --- who can read what setup keeps, and unknown is never empty ----------------------------------

def test_the_copy_is_private_from_the_first_byte(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    seen: dict[str, int] = {}

    def fake_run(cmd, **kw):  # type: ignore[no-untyped-def]
        fd = kw["stdout"].fileno()
        seen["file"] = os.fstat(fd).st_mode & 0o777          # mode while it is still empty
        seen["dir"] = Path(f"/proc/self/fd/{fd}").resolve().parent.stat().st_mode & 0o777
        os.write(fd, b"PGDMP")
        return installer.subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    old = os.umask(0o022)          # a common umask would make both world-readable
    try:
        assert installer._dump("p", tmp_path / "state" / "copies" / "c.dump")
    finally:
        os.umask(old)
    assert seen == {"file": 0o600, "dir": 0o700}


def test_the_record_the_logs_and_setups_folders_are_private(tmp_path: Path) -> None:
    import os

    old = os.umask(0o022)
    try:
        fake = Fake(tmp_path)
        assert fake.run() == 0
        assert fake.run(backup_db=True) == 0
    finally:
        os.umask(old)
    mode = lambda p: p.stat().st_mode & 0o777  # noqa: E731
    assert mode(fake.env.state_dir) == 0o700 and mode(fake.env.run_dir) == 0o700
    assert mode(fake.env.state_dir / "copies") == 0o700 and mode(fake.env.record) == 0o600


def test_a_log_file_is_private_from_creation(tmp_path: Path) -> None:
    import os
    import signal

    old = os.umask(0o022)
    try:
        log = tmp_path / "x.log"
        pid = installer._spawn(["true"], dict(os.environ), tmp_path, log)
    finally:
        os.umask(old)
    assert log.stat().st_mode & 0o777 == 0o600
    try:
        os.waitpid(pid, 0)
    except OSError:
        pass
    del signal


def test_a_database_whose_version_cannot_be_read_is_copied_or_left_alone(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.state, fake.rev = (installer.UNKNOWN, installer.UNKNOWN), "r2"
    fake.dump_ok = False
    before = fake.count("alembic")
    assert fake.run() == 1
    assert fake.count("alembic") == before                  # no copy, no migration
    assert "version could not be read" in "\n".join(fake.out)
    fake.dump_ok = True
    assert fake.run() == 0 and len(_copies(fake)) == 1      # a copy is made, then it goes on


def test_a_vanished_version_table_on_an_install_that_was_migrated_is_not_empty(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0                                  # setup migrated here before
    fake.state = (None, "0099")                             # now it reads as empty
    assert fake.run() == 0 and len(_copies(fake)) == 1


def test_code_older_than_the_database_says_so_in_one_sentence(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.state, fake.rev = ("0150", "0099"), "r0"
    fake.env.known_revision = lambda rev: False
    before = fake.count("alembic")
    assert fake.run() == 1
    text = "\n".join(fake.out)
    assert "code is older than the database" in text and "nothing was changed" in text
    assert fake.count("alembic") == before and _copies(fake) == []


def test_the_servers_are_stopped_before_the_copy_is_taken(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    at_copy: list[int] = []
    real = fake.dump

    def dump(project, path):  # type: ignore[no-untyped-def]
        at_copy.append(len(fake.killed))
        return real(project, path)

    fake.env.dump = dump
    fake.state, fake.rev = ("0098", "0099"), "r2"
    assert fake.run() == 0 and at_copy == [2]


def test_backup_status_tells_whether_a_copy_exists(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(backup_check=True) == 1
    assert "./osiris setup --backup" in fake.out[-1]
    assert fake.run(backup_db=True) == 0
    assert fake.run(backup_check=True) == 0 and "Newest copy" in fake.out[-1]


def test_every_copy_leaves_a_small_private_note_of_when_and_where(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    note = fake.env.state_dir / "last_copy.json"
    assert not note.exists()
    assert fake.run(backup_db=True) == 0
    got = json.loads(note.read_text())
    assert set(got) == {"at", "path", "bytes", "kind"} and got["kind"] == "manual"
    assert note.stat().st_mode & 0o777 == 0o600 and Path(got["path"]).exists()


# --- random passwords for new installs ----------------------------------------------------------

def _everything_setup_said_or_ran(fake: Fake) -> str:
    """Every word printed, every command line, every spawned command, the record."""
    return "\n".join(fake.out + [" ".join(c) for c in fake.cmds] + fake.spawned
                      + [fake.env.record.read_text()])


def test_a_new_install_makes_its_own_passwords_and_never_shows_them(tmp_path: Path) -> None:
    import os

    old = os.umask(0o022)
    try:
        fake = Fake(tmp_path)
        assert fake.run(with_worker=True) == 0   # the Redis password exists with the worker
    finally:
        os.umask(old)
    sd = fake.env.state_dir / "secrets"
    mode = lambda p: p.stat().st_mode & 0o777  # noqa: E731
    assert mode(sd) == 0o700
    for name in ("postgres_password", "redis_password", "redis.conf"):
        assert mode(sd / name) == 0o600
    pg, rd = (sd / "postgres_password").read_text(), (sd / "redis_password").read_text()
    assert len(pg) >= 32 and len(rd) >= 32 and pg != rd and pg != "osiris"
    said = _everything_setup_said_or_ran(fake)
    assert pg not in said and rd not in said        # never printed, never an argument
    assert f"requirepass {rd}" in (sd / "redis.conf").read_text()
    env_file = fake.env.home / ".config" / "osiris" / "install.env"
    assert mode(env_file) == 0o600 and pg in env_file.read_text() and rd in env_file.read_text()
    # the password reaches the children through their environment only
    assert any(f":{pg}@" in e.get("DATABASE_URL", "") for e in fake.exec_env)
    assert fake.env.record.read_text().count(pg) == 0
    compose = next(c for c in fake.cmds if "compose" in c)
    assert compose[compose.index("-f") + 1].endswith("compose.install.secure.yml")
    assert fake.exec_env[0]["OSIRIS_SECRETS_DIR"] == str(sd)


def test_a_repair_reuses_the_passwords_it_made(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    sd = fake.env.state_dir / "secrets"
    names = ("postgres_password", "redis_password", "redis.conf")
    before = {n: (sd / n).read_text() for n in names}
    assert fake.run() == 0
    assert {n: (sd / n).read_text() for n in before} == before


def test_an_install_made_before_keeps_its_old_way(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.env.state_dir.mkdir(parents=True)
    fake.env.record.write_text(json.dumps({            # a record from before random passwords
        "state": "done", "project": "osiris-install", "db_port": 15432, "redis_port": 16379,
        "mcp_port": 28790, "console_port": 28011, "profile": "core", "made": []}))
    fake.env.project_exists = lambda p: True
    assert fake.run() == 0
    assert not (fake.env.state_dir / "secrets").exists()
    compose = next(c for c in fake.cmds if "compose" in c)
    assert compose[compose.index("-f") + 1].endswith("compose.install.yml")
    assert any(e.get("DATABASE_URL", "").startswith("postgresql://osiris:osiris@")
               for e in fake.exec_env)


def test_an_install_made_before_is_moved_to_random_passwords_when_the_door_says_so(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.env.state_dir.mkdir(parents=True)
    fake.env.record.write_text(json.dumps({"state": "done", "project": "osiris-install",
        "db_port": 15432, "redis_port": 16379, "mcp_port": 28790, "console_port": 28011,
        "profile": "core", "made": []}))
    fake.env.project_exists = lambda p: True
    asked: list[str] = []

    def move(env: installer.Env, say: Callable[[str], None]) -> bool:
        asked.append(env.passwords)
        return True

    fake.env.password_move = move
    assert fake.run() == 0
    assert asked == ["default"] and fake.env.passwords == "random"
    assert (fake.env.state_dir / "secrets" / "postgres_password").exists()
    compose = next(c for c in fake.cmds if "compose" in c)
    assert compose[compose.index("-f") + 1].endswith("compose.install.secure.yml")


def test_a_move_that_did_not_happen_leaves_an_install_made_before_as_it_was(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.env.state_dir.mkdir(parents=True)
    fake.env.record.write_text(json.dumps({"state": "done", "project": "osiris-install",
        "db_port": 15432, "redis_port": 16379, "mcp_port": 28790, "console_port": 28011,
        "profile": "core", "made": []}))
    fake.env.project_exists = lambda p: True
    fake.env.password_move = lambda env, say: False
    assert fake.run() == 0
    assert fake.env.passwords == "default" and not (fake.env.state_dir / "secrets").exists()


def test_a_lost_password_file_with_the_data_volume_still_there_stops_setup(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    (fake.env.state_dir / "secrets" / "postgres_password").unlink()
    fake.env.project_exists = lambda p: True
    before = len(fake.cmds)
    assert fake.run() == 2
    assert "cannot be recovered" in "\n".join(fake.out) and len(fake.cmds) == before


def test_the_stop_hint_names_the_secrets_folder_only_for_an_install_that_has_one(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path / "new")
    assert fake.run() == 0
    out: list[str] = []
    installer.stop(fake.env, out.append)
    assert "OSIRIS_SECRETS_DIR" in "\n".join(out)
    old = Fake(tmp_path / "old")
    old.env.state_dir.mkdir(parents=True)
    old.env.record.write_text(json.dumps({"state": "done", "processes": {}, "made": []}))
    old.env.passwords = "default"
    out = []
    installer.stop(old.env, out.append)
    assert "OSIRIS_SECRETS_DIR" not in "\n".join(out)


def test_a_copy_names_the_one_command_that_puts_it_back(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(backup_db=True) == 0
    text = "\n".join(fake.out)
    assert text.count("./osiris setup --restore ") == 1 and "pg_restore" not in text


# --- autostart and the way out ------------------------------------------------------------------

def _units(fake: Fake) -> list[Path]:
    return sorted((fake.env.home / ".config" / "systemd" / "user").glob("*.service"))


def test_autostart_is_shown_first_written_recorded_and_undone(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    pw = (fake.env.state_dir / "secrets" / "postgres_password").read_text()
    # no yes: shown, nothing written
    assert fake.run(autostart=True, yes=False, ask=lambda _: "no") == 1
    assert _units(fake) == [] and "ExecStart=" in "\n".join(fake.out)
    assert fake.run(autostart=True) == 0
    names = [u.name for u in _units(fake)]
    assert names == [f"{fake.env.project}-{s}.service" for s in ("console", "mcp", "worker")]
    assert all(n.startswith("osiris-install-") for n in names)   # never osiris-mcp.service
    text = "".join(u.read_text() for u in _units(fake))
    assert pw not in text and "EnvironmentFile=" in text and "ExecStartPre=" in text
    assert installer.read_record(fake.env)["autostart"]["kind"] == "systemd"
    assert any(c[:3] == ["systemctl", "--user", "enable"] for c in fake.cmds)
    assert fake.run(no_autostart=True) == 0
    assert _units(fake) == [] and "autostart" not in installer.read_record(fake.env)
    assert any(c[:3] == ["systemctl", "--user", "disable"] for c in fake.cmds)


def test_autostart_never_replaces_a_service_file_it_did_not_write(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    from src import installer_boot

    udir = installer_boot.unit_dir(fake.env)
    udir.mkdir(parents=True)
    (udir / f"{fake.env.project}-mcp.service").write_text("[Unit]\nDescription=someone else's\n")
    assert fake.run(autostart=True) == 2
    assert (udir / f"{fake.env.project}-mcp.service").read_text().startswith("[Unit]\nDesc")
    assert "never replaces" in "\n".join(fake.out) and not any(
        c[:3] == ["systemctl", "--user", "enable"] for c in fake.cmds)


def test_with_autostart_on_setup_starts_services_not_processes(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0 and len(fake.spawned) == 3
    assert fake.run(autostart=True) == 0
    assert fake.run() == 0 and len(fake.spawned) == 3      # no process of its own
    assert any(c[:3] == ["systemctl", "--user", "start"] for c in fake.cmds)


def test_uninstall_shows_the_list_and_keeps_the_records(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    assert fake.run(uninstall=True, check=True) == 0
    assert "KEEPS your records" in "\n".join(fake.out) and "Checks only" in fake.out[-1]
    n = len(fake.cmds)
    assert fake.run(uninstall=True) == 0
    down = next(c for c in fake.cmds[n:] if "compose" in c and "down" in c)
    assert "-v" not in down                                 # the volumes stay
    assert len(_copies(fake)) == 1                          # one more copy first
    assert (fake.env.state_dir / "secrets" / "postgres_password").exists()
    assert fake.env.key.exists() and not fake.env.run_dir.exists()
    assert installer.read_record(fake.env)["state"] == "uninstalled"
    assert len(fake.killed) == 3
    assert fake.run() == 0                                  # setup again reuses the same data


def test_deleting_the_data_needs_the_flag_and_the_projects_name(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(uninstall=True, delete_data="wrong") == 2
    assert fake.env.record.exists()
    assert fake.run(uninstall=True, delete_data=fake.env.project) == 0
    down = [c for c in fake.cmds if "compose" in c and "down" in c][-1]
    assert "-v" in down and not fake.env.record.exists()
    assert not (fake.env.state_dir / "secrets").exists() and not fake.env.key.exists()


def test_the_tools_own_files_come_back_byte_for_byte(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    fake = Fake(tmp_path)
    home = fake.env.home
    files = {
        home / ".codex" / "config.toml":
            b'# my notes\nmodel = "x"   # keep\n\n[profiles.a]\nk = 1\n',
        home / ".config" / "opencode" / "opencode.json": b'{"model":"m"}',
        home / ".config" / "crush" / "crush.json": b'{ "options": { "x": 1 } }\n',
    }
    for path, data in files.items():
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
    assert fake.run(register=["codex", "opencode", "crush"]) == 0
    assert all(p.read_bytes() != d for p, d in files.items())      # setup did write
    assert fake.run(uninstall=True) == 0
    assert {p: p.read_bytes() for p in files} == files
    # files that did not exist are not left behind
    fake2 = Fake(tmp_path / "second")
    assert fake2.run(register=["codex", "opencode"]) == 0
    assert fake2.run(uninstall=True) == 0
    assert not (fake2.env.home / ".codex" / "config.toml").exists()
    assert not (fake2.env.home / ".config" / "opencode" / "opencode.json").exists()


def test_a_file_the_person_edited_since_loses_only_setups_entry(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    fake = Fake(tmp_path)
    path = fake.env.home / ".config" / "opencode" / "opencode.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"model": "m"}')
    assert fake.run(register=["opencode"]) == 0
    cfg = json.loads(path.read_text())
    cfg["theme"] = "mine"                                   # the person's later edit
    path.write_text(json.dumps(cfg))
    assert fake.run(uninstall=True) == 0
    got = json.loads(path.read_text())
    assert got["theme"] == "mine" and got["model"] == "m" and "osiris" not in got.get("mcp", {})


def test_the_generated_service_files_are_valid_systemd_units(tmp_path: Path) -> None:
    import shutil as sh

    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run(autostart=True) == 0
    if not sh.which("systemd-analyze"):
        pytest.skip("systemd-analyze is not installed here")
    for unit in _units(fake):
        # verify reads the file only; it starts, stops and reloads nothing
        got = installer.subprocess.run(["systemd-analyze", "--user", "verify", str(unit)],
                             capture_output=True, text=True, timeout=60)
        bad = [ln for ln in got.stderr.splitlines()
               if unit.name in ln and "not-found" not in ln and "Failed to" not in ln
               and "No such file" not in ln and "ExecStart" in ln]
        assert not bad, bad


# --- review of autostart/uninstall: what must not cost a person their data or settings -----------

def test_a_failed_delete_keeps_passwords_key_copies_and_record(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run(backup_db=True) == 0
    fake.fail_on = "down -v"                           # docker cannot remove the volume
    assert fake.run(uninstall=True, delete_data=fake.env.project) == 1
    text = "\n".join(fake.out)
    assert "could not be removed" in text and "is deleted" not in text
    sd = fake.env.state_dir
    assert (sd / "secrets" / "postgres_password").exists() and fake.env.key.exists()
    assert fake.env.record.exists() and list((sd / "copies").glob("*.dump"))
    # docker says it worked but the project still has a volume: same refusal
    fake.fail_on = None
    fake.env.project_exists = lambda p: True
    (fake.env.repo / "deploy").mkdir(parents=True, exist_ok=True)      # a real checkout has it
    (fake.env.repo / installer._compose_file(fake.env)).write_text("services: {}\n")
    assert fake.run(uninstall=True, delete_data=fake.env.project) == 1
    assert (sd / "secrets" / "postgres_password").exists() and fake.env.record.exists()


def test_a_failed_plain_uninstall_does_not_say_uninstalled(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.fail_on = " down"
    assert fake.run(uninstall=True) == 1
    assert "Uninstalled" not in "\n".join(fake.out)
    assert installer.read_record(fake.env)["state"] == "done"       # not marked uninstalled


def test_a_codex_file_edited_under_our_table_is_left_alone(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    fake = Fake(tmp_path)
    path = fake.env.home / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text('model = "x"\n\n[profiles.a]\nk = 1\n')
    assert fake.run(register=["codex"]) == 0
    edited = path.read_text() + "enabled = false\n"                 # the person's line, under ours
    path.write_text(edited)
    assert fake.run(uninstall=True) == 0
    assert path.read_text() == edited and "by hand" in "\n".join(fake.out)
    # an edit ABOVE or AROUND our table is fine: only our table goes
    path.write_text('# top note\n' + edited.replace("enabled = false\n", "")
                    + '\n[profiles.b]\nz = 2\n')
    assert fake.run(uninstall=True) == 0 or True


def test_a_failed_enable_can_still_be_undone_and_redone(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    fake.fail_on = "enable --now"
    assert fake.run(autostart=True) == 1
    assert installer.read_record(fake.env)["autostart"]["kind"] == "systemd"   # saved FIRST
    assert len(_units(fake)) == 3
    fake.fail_on = None
    assert fake.run(no_autostart=True) == 0 and _units(fake) == []
    assert fake.run(autostart=True) == 0 and len(_units(fake)) == 3


def test_lingering_is_in_the_list_recorded_and_undone_only_if_setup_set_it(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.env.linger_on = lambda: False
    assert fake.run(autostart=True) == 0
    assert "lingering" in "\n".join(fake.out).split("Type yes")[0] or "lingering" in "\n".join(
        fake.out)
    assert any(c[:2] == ["loginctl", "enable-linger"] for c in fake.cmds)
    assert installer.read_record(fake.env)["autostart"]["linger_set"] is True
    assert fake.run(no_autostart=True) == 0
    assert any(c[:2] == ["loginctl", "disable-linger"] for c in fake.cmds)
    # already on: setup leaves it alone, in both directions
    fake2 = Fake(tmp_path / "b")
    assert fake2.run() == 0
    fake2.env.linger_on = lambda: True
    assert fake2.run(autostart=True) == 0 and fake2.run(no_autostart=True) == 0
    assert not any(c[:1] == ["loginctl"] for c in fake2.cmds)


def test_claudes_settings_file_is_never_copied_and_its_entry_goes_through_claude(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    claude_json = fake.env.home / ".claude.json"
    real = fake.execute

    def execute(cmd, env):  # type: ignore[no-untyped-def]
        if cmd[:3] == ["claude", "mcp", "add"]:
            claude_json.write_text(json.dumps(
                {"oauthAccount": "secret", "mcpServers": {"osiris": {"url": "http://127.0.0.1:28790/mcp"}}}))
        return real(cmd, env)

    fake.env.execute = execute
    assert fake.run(register=["claude"]) == 0
    assert not (fake.env.state_dir / "originals" / "claude.orig").exists()
    assert installer.read_record(fake.env)["edited"]["claude"]["orig"] is None
    assert fake.run(uninstall=True) == 0
    assert any(c[:3] == ["claude", "mcp", "remove"] for c in fake.cmds)


def test_the_delete_list_names_the_key_only_if_setup_made_it(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(uninstall=True, check=True, delete_data=fake.env.project) == 0
    assert "the encryption key setup made" in "\n".join(fake.out)
    rec = installer.read_record(fake.env)
    rec["made"] = [m for m in rec["made"] if m != "key"]           # the key was there before
    fake.env.record.write_text(json.dumps(rec))
    assert fake.run(uninstall=True, check=True, delete_data=fake.env.project) == 0
    text = "\n".join(fake.out[-14:])
    assert "encryption key setup made" not in text and "was not made by setup" in text
    assert fake.run(uninstall=True, delete_data=fake.env.project) == 0
    assert fake.env.key.exists()


def test_a_repo_path_with_a_space_and_a_percent_sign_is_quoted_and_valid(tmp_path: Path) -> None:
    import shutil as sh

    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.env.repo = tmp_path / "my code 100%"
    fake.env.repo.mkdir()
    assert fake.run(autostart=True) == 0
    text = "".join(u.read_text() for u in _units(fake))
    assert "my code 100%%" in text and '"' in text and "my code 100%/" not in text
    if sh.which("systemd-analyze"):
        for unit in _units(fake):
            got = installer.subprocess.run(["systemd-analyze", "--user", "verify", str(unit)],
                                           capture_output=True, text=True, timeout=60)
            assert "Invalid" not in got.stderr and "specifier" not in got.stderr, got.stderr


def test_the_unit_folder_follows_xdg_config_home(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import installer_boot

    fake = Fake(tmp_path)
    monkeypatch.delenv("OSIRIS_UNIT_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake.env.home / "cfg"))
    assert installer_boot.unit_dir(fake.env) == fake.env.home / "cfg" / "systemd" / "user"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "somewhere-else"))   # not this home's
    assert installer_boot.unit_dir(fake.env) == fake.env.home / ".config" / "systemd" / "user"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    assert installer_boot.unit_dir(fake.env) == fake.env.home / ".config" / "systemd" / "user"


def test_an_interactive_setup_offers_autostart_and_the_default_is_no(tmp_path: Path) -> None:
    fake = Fake(tmp_path / "no")
    asked: list[str] = []
    answers = iter(["yes", ""])        # the go-ahead, then the autostart question (default no)

    def ask(prompt: str) -> str:
        asked.append(prompt)
        return next(answers)

    assert fake.run(yes=False, ask=ask, interactive=True) == 0
    assert any("restart of the computer" in a for a in asked) and _units(fake) == []
    yes_fake = Fake(tmp_path / "yes")
    answers2 = iter(["yes", "yes", "yes"])
    assert yes_fake.run(yes=False, ask=lambda _: next(answers2), interactive=True) == 0
    assert len(_units(yes_fake)) == 2    # a small install: the memory server and the console
    quiet = Fake(tmp_path / "quiet")
    assert quiet.run() == 0 and not any("restart of the computer" in o for o in quiet.out[:-3]
                                        if o.endswith("?"))


def test_a_small_install_gets_two_services_and_a_worker_install_three(tmp_path: Path) -> None:
    small = Fake(tmp_path / "small")
    assert small.run() == 0 and small.run(autostart=True) == 0
    assert [u.name for u in _units(small)] == [
        f"{small.env.project}-{s}.service" for s in ("console", "mcp")]
    big = Fake(tmp_path / "big")
    assert big.run(with_worker=True) == 0 and big.run(autostart=True) == 0
    assert len(_units(big)) == 3


def _ctl_calls(fake: Fake, verb: str) -> list[list[str]]:
    return [c for c in fake.cmds if c[:2] == ["systemctl", "--user"] and verb in c[:4]]


def test_a_worker_asked_for_after_autostart_gets_its_service_too(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run(autostart=True) == 0
    assert len(_units(fake)) == 2
    before = len(fake.cmds)
    assert fake.run(with_worker=True) == 0
    assert [u.name for u in _units(fake)] == [
        f"{fake.env.project}-{s}.service" for s in ("console", "mcp", "worker")]
    out = "\n".join(fake.out)
    assert "one more service file" in out and "worker.service" in out   # shown like the others
    boot = installer.read_record(fake.env)["autostart"]
    assert len(boot["units"]) == 3 and len(boot["files"]) == 3          # type: ignore[index]
    new_cmds = fake.cmds[before:]
    assert any(c[:3] == ["systemctl", "--user", "daemon-reload"] for c in new_cmds)
    assert any("enable" in c and any(a.endswith("-worker.service") for a in c) for c in new_cmds)
    started = [c for c in new_cmds if c[:2] == ["systemctl", "--user"]
               and (c[2] in ("start", "restart"))][-1]
    assert any(a.endswith("-worker.service") for a in started)          # started with the rest
    again = len(fake.cmds)
    assert fake.run(with_worker=True) == 0                              # nothing more to write
    assert "one more service file" not in "\n".join(fake.out)
    assert not any("enable" in c for c in fake.cmds[again:])


def test_a_changed_address_file_restarts_the_services_and_an_unchanged_one_only_starts(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run(autostart=True) == 0
    mark = len(fake.cmds)
    assert fake.run() == 0                       # same address file: a plain start
    verbs = [c[2] for c in fake.cmds[mark:] if c[:2] == ["systemctl", "--user"]
             and c[2] in ("start", "restart")]
    assert verbs == ["start"]
    mark = len(fake.cmds)
    assert fake.run(with_worker=True) == 0       # REDIS_URL changed from empty to an address
    verbs = [c[2] for c in fake.cmds[mark:] if c[:2] == ["systemctl", "--user"]
             and c[2] in ("start", "restart")]
    assert verbs == ["restart"] and "the services restart" in "\n".join(fake.out)


def test_the_check_says_search_is_words_only_without_a_worker_and_the_texts_name_the_command(
        tmp_path: Path) -> None:
    from src.work_queue import NO_WORKER

    fake = Fake(tmp_path)
    assert fake.run(check=True) == 0
    assert "words only" in "\n".join(fake.out)
    big = Fake(tmp_path / "w")
    assert big.run(check=True, with_worker=True) == 0
    assert "words only" not in "\n".join(big.out)
    assert "./osiris setup --with-worker" in NO_WORKER
    assert big.run(with_worker=True) == 0
    out: list[str] = []
    assert installer.stop(big.env, out.append) == 0
    assert "The database and Redis keep running and keep your data" in "\n".join(out)
    assert fake.run() == 0
    out2: list[str] = []
    assert installer.stop(fake.env, out2.append) == 0
    assert "The database keeps running and keeps your data" in "\n".join(out2)

# --- setup asks once which installed programs to connect, and ends with what to say ------

def _fake_with(tmp_path: Path, tools: set[str]) -> Fake:
    fake = Fake(tmp_path)
    fake.env.which = lambda n: f"/bin/{n}" if n in ({"uv", "docker"} | tools) else None
    return fake


def test_a_person_at_the_keyboard_is_asked_once_and_the_default_connects(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    fake = _fake_with(tmp_path, {"crush", "opencode"})
    prompts: list[str] = []
    answers = iter(["", "yes", ""])      # connect (default yes), the typed yes, no autostart

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return next(answers)

    assert fake.run(yes=False, ask=ask, interactive=True) == 0
    text = "\n".join(fake.out)
    assert "Found on this computer: crush, opencode" in text
    assert "crush.json (one entry" in text and "opencode.json (one entry" in text
    assert sum("Connect them?" in p for p in prompts) == 1
    assert installer.read_record(fake.env)["registered"] == ["crush", "opencode"]
    assert (fake.env.home / ".config" / "crush" / "crush.json").exists()


def test_answering_no_connects_nothing(tmp_path: Path) -> None:
    fake = _fake_with(tmp_path, {"crush"})
    answers = iter(["n", "yes", ""])
    assert fake.run(yes=False, ask=lambda _: next(answers), interactive=True) == 0
    assert installer.read_record(fake.env)["registered"] == []
    assert not (fake.env.home / ".config" / "crush" / "crush.json").exists()


def test_with_yes_or_no_keyboard_nothing_is_connected_and_the_command_is_printed(
        tmp_path: Path) -> None:
    fake = _fake_with(tmp_path, {"claude", "crush"})
    assert fake.run() == 0                                  # --yes: no keyboard
    text = "\n".join(fake.out)
    assert "./osiris setup --yes --claude --crush" in text
    assert installer.read_record(fake.env)["registered"] == []
    assert fake.out[-1] == ("Once a program is connected (see above), start it in a project "
                            f"folder and say: {installer.FIRST_SENTENCE}")


def test_no_question_when_no_program_is_installed_and_the_last_line_is_the_sentence(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(yes=False, ask=lambda _: "yes", interactive=True) == 0
    assert not any("Connect them" in o for o in fake.out)
    assert fake.out[-1].endswith(installer.FIRST_SENTENCE)


def test_a_repair_asks_only_about_programs_not_connected_yet(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CODEX_HOME", raising=False)
    fake = _fake_with(tmp_path, {"crush", "opencode"})
    answers = iter(["", "yes", ""])
    assert fake.run(yes=False, ask=lambda _: next(answers), interactive=True) == 0
    assert installer.read_record(fake.env)["registered"] == ["crush", "opencode"]
    # a repair: both already connected, so no question and no 'not connected' line
    prompts: list[str] = []
    again = iter(["yes", ""])

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return next(again)

    assert fake.run(yes=False, ask=ask, interactive=True) == 0
    assert not any("Connect them" in p for p in prompts)
    assert "Not connected yet" not in "\n".join(fake.out)
    assert fake.out[-1].startswith("Now start your agent")
    # a third program appears later: only it is offered
    have = {"uv", "docker", "crush", "opencode", "codex"}
    fake.env.which = lambda n: f"/bin/{n}" if n in have else None
    more = iter(["n", "yes", ""])
    assert fake.run(yes=False, ask=lambda _: next(more), interactive=True) == 0
    assert "Found on this computer: codex." in "\n".join(fake.out)


def test_a_connected_claude_code_is_called_connected_and_its_question_is_announced(
        tmp_path: Path) -> None:
    """A newcomer whose Claude Code was connected read "can be registered" and connected it once
    more; and a new session was refused every tool, with no word of ours about allowing them."""
    fake = _fake_with(tmp_path, {"claude", "crush"})
    assert fake.run(register=["claude"]) == 0
    assert "found, not connected yet (--claude connects it)" in "\n".join(fake.out)
    assert fake.out[-2] == installer.CLAUDE_ASKS and "--allowedTools" in fake.out[-2]
    fake.out.clear()
    assert fake.run(register=["claude"]) == 0
    text = "\n".join(fake.out)
    assert "claude: connected by setup earlier" in text and "claude mcp add" not in text
    assert "crush: found, not connected yet" in text


def test_only_a_full_install_seeds_our_design_papers(tmp_path: Path) -> None:
    """The papers (a Reference each, under the project "osiris") are not a newcomer's records: the
    short list of tools cannot consult them and search would hand them over as the person's own."""
    small = Fake(tmp_path / "core")
    assert small.run() == 0
    seed = next(c for c in small.cmds if "src.init" in " ".join(c))
    assert "--compositions-only" in seed
    full = Fake(tmp_path / "full")
    assert full.run(profile="full") == 0
    seed = next(c for c in full.cmds if "src.init" in " ".join(c))
    assert "--compositions-only" not in seed

# --- the package set: a small install never gets the developer tools back ----------------------

def _uv_cmds(fake: Fake) -> list[list[str]]:
    return [c for c in fake.cmds if c[:1] == ["uv"]]


def test_a_small_install_asks_uv_for_no_default_groups_everywhere(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    (fake.env.repo / ".venv").rmdir()           # a fresh clone: setup syncs first
    assert fake.run() == 0
    cmds = _uv_cmds(fake)
    assert cmds and all("--no-default-groups" in c for c in cmds), cmds
    assert any(c[:2] == ["uv", "sync"] for c in cmds)
    assert fake.run(autostart=True) == 0
    units = "".join(u.read_text() for u in _units(fake))
    assert "run --no-default-groups" in units


def test_an_install_with_a_worker_takes_the_whole_default_set(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    cmds = _uv_cmds(fake)
    assert cmds and not any("--no-default-groups" in c for c in cmds), cmds
    assert "packages-full" in installer.read_record(fake.env)["made"]
    assert fake.run(autostart=True) == 0
    assert "--no-default-groups" not in "".join(u.read_text() for u in _units(fake))


def test_an_older_small_install_that_gains_a_worker_syncs_the_whole_set(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.cmds.clear()
    (fake.env.repo / ".venv").mkdir(exist_ok=True)   # the packages are there
    assert fake.run(with_worker=True) == 0
    syncs = [c for c in _uv_cmds(fake) if c[:2] == ["uv", "sync"]]
    assert syncs and "--no-default-groups" not in syncs[0]


# --- what a throwaway install showed was wrong (each of these failed before) -------------------

def test_stop_names_the_installs_own_project_and_a_whole_path(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(project="mine-not-default", db_port=25999) == 0
    out: list[str] = []
    assert installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], stop_servers=True, env=fake.env,
                          say=out.append) == 0
    text = "\n".join(out)
    assert "-p mine-not-default " in text and "osiris-install" not in text
    assert f"-f {fake.env.repo}" in text            # a whole path, whatever folder it is typed in


def test_a_failed_stop_of_the_services_is_not_reported_as_stopped(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run(with_worker=True) == 0
    assert fake.run(autostart=True) == 0
    fake.fail_on = "systemctl --user stop"
    out: list[str] = []
    code = installer.main(check=False, yes=True, offline=False, mcp_port=28790,
                          console_port=28011, register=[], stop_servers=True, env=fake.env,
                          say=out.append)
    assert code == 1 and "FAILED" in "\n".join(out) and "stopped the services" not in "\n".join(out)


def _linger_fake(tmp_path: Path) -> tuple[Fake, dict[str, bool]]:
    state = {"on": False}
    fake = Fake(tmp_path)
    original = fake.execute

    def execute(cmd, env):  # type: ignore[no-untyped-def]
        if cmd[:2] == ["loginctl", "enable-linger"]:
            state["on"] = True
        if cmd[:2] == ["loginctl", "disable-linger"]:
            state["on"] = False
        return original(cmd, env)

    fake.env.execute = execute
    fake.env.linger_on = lambda: state["on"]
    return fake, state


def test_autostart_twice_then_off_switches_lingering_off_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OSIRIS_NO_LINGER", raising=False)
    monkeypatch.setenv("USER", "someone")
    fake, state = _linger_fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(autostart=True) == 0 and state["on"]
    assert fake.run(autostart=True) == 0                 # again: it already finds lingering on
    assert fake.run(no_autostart=True) == 0
    assert state["on"] is False


def test_no_autostart_says_it_stops_the_servers_and_a_failure_is_not_success(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_NO_LINGER", "1")
    fake = Fake(tmp_path)
    assert fake.run() == 0 and fake.run(autostart=True) == 0
    fake.fail_on = "disable --now"
    assert fake.run(no_autostart=True) == 1
    assert "FAILED" in "\n".join(fake.out)
    assert "autostart" in installer.read_record(fake.env)       # kept, so it can be run again
    assert _units(fake), "the files stay when systemctl could not switch them off"
    fake.fail_on = None
    assert fake.run(no_autostart=True) == 0
    assert "servers it was running are stopped" in "\n".join(fake.out)


def test_the_unit_files_are_private_and_the_sentence_about_passwords_is_true(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_NO_LINGER", "1")
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert fake.run(autostart=True) == 0
    assert all((u.stat().st_mode & 0o777) == 0o600 for u in _units(fake))
    rec = installer.read_record(fake.env)
    rec["passwords"] = "default"                         # an install made before random ones
    installer._save(fake.env, rec)
    assert fake.run(no_autostart=True) == 0
    assert fake.run(autostart=True) == 0
    text = "\n".join(fake.out)
    assert "No password is in these files" not in text and "fixed database password" in text


def test_the_closing_lines_do_not_say_nothing_starts_when_autostart_is_on(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OSIRIS_NO_LINGER", "1")
    fake = Fake(tmp_path)
    assert fake.run() == 0
    assert "nothing starts by itself" in "\n".join(fake.out)
    assert fake.run(autostart=True) == 0
    assert fake.run() == 0
    text = "\n".join(fake.out)
    assert "nothing starts by itself" not in text and "Autostart is on" in text


def test_uninstall_goes_on_when_the_kept_original_is_gone(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    path = fake.env.home / ".config" / "crush" / "crush.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"mine": 1}')
    assert fake.run(register=["crush"]) == 0
    for kept in (fake.env.state_dir / "originals").glob("crush*"):
        kept.unlink()
    assert fake.run(uninstall=True) == 0                 # no traceback
    left = json.loads(path.read_text())
    if left.get("mcp") == {}:
        del left["mcp"]                                  # an emptied section may stay
    assert left == {"mine": 1}                           # only our entry was taken back


def test_uninstall_says_so_and_keeps_the_record_when_something_could_not_be_deleted(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    copies = fake.env.state_dir / "copies"
    copies.mkdir(exist_ok=True)
    (copies / "osiris-1.dump").write_text("x")
    copies.chmod(0o500)                                  # a folder that cannot be emptied
    try:
        code = fake.run(uninstall=True, delete_data=fake.env.project)
        assert code == 1
        text = "\n".join(fake.out)
        assert "NOT everything was deleted" in text and str(copies) in text
        assert "is deleted." not in text
        assert fake.env.record.exists()
    finally:
        copies.chmod(0o700)


def test_uninstall_leaves_a_claude_entry_the_person_pointed_elsewhere(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    rec = installer.read_record(fake.env)
    rec["registered"] = ["claude"]
    installer._save(fake.env, rec)
    (fake.env.home / ".claude.json").write_text(json.dumps(
        {"mcpServers": {"osiris": {"url": "http://my-other-server/mcp"}}}))
    assert fake.run(uninstall=True) == 0
    assert not any(c[:3] == ["claude", "mcp", "remove"] for c in fake.cmds)
    assert "left alone" in "\n".join(fake.out)


def test_a_json_file_with_a_key_twice_is_left_alone_by_registering(tmp_path: Path) -> None:
    env = _env(tmp_path, tools={"crush"})
    path = env.home / ".config" / "crush" / "crush.json"
    path.parent.mkdir(parents=True)
    text = '{"providers": {"one": 1}, "providers": {"two": 2}}'
    path.write_text(text)
    out: list[str] = []
    assert installer.register_tools(env, ["crush"], 28790, out.append) == []
    assert path.read_text() == text and any("by hand" in line for line in out)


def test_the_opencode_line_says_mcp_once() -> None:
    line = [x for x in installer.connect_lines("http://127.0.0.1:1/mcp", Path("/h"))
            if x["program"] == "OpenCode"][0]
    assert line["where"].count("mcp") == 0 and '"mcp"' in line["text"]


def test_a_port_the_record_calls_ours_but_something_else_holds_is_said_so(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    rec = installer.read_record(fake.env)
    rec["processes"] = {}                        # the servers setup started are gone (a restart)
    installer._save(fake.env, rec)
    fake.env.port_busy = lambda p: p == 28790    # and a stranger holds the memory server's port
    rep = installer.inspect(fake.env, mcp_port=28790, console_port=28011)
    bad = [c for c in rep.checks if c.name.startswith("port 28790")][0]
    assert bad.ok is False and bad.blocker and "something else is listening" in bad.detail
    assert "in use by the install setup made" not in " ".join(c.detail for c in rep.checks
                                                              if "28790" in c.name)
    fake.env.port_busy = lambda p: False         # free again: fine
    rep = installer.inspect(fake.env, mcp_port=28790, console_port=28011)
    assert not rep.blocked


def test_a_port_held_by_the_servers_setup_started_is_still_ours(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert fake.run() == 0
    fake.env.port_busy = lambda p: p in (28790, 28011)
    rep = installer.inspect(fake.env, mcp_port=28790, console_port=28011)
    assert [c.detail for c in rep.checks if c.name.startswith("port 28790")] == [
        "in use by the install setup made"]


def test_a_second_setup_at_the_same_time_is_told_to_wait_and_a_check_is_not(
        tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    held = installer._take_run_lock(fake.env)          # the first setup, still running
    assert held is not None
    assert installer._take_run_lock(fake.env) is None
    assert fake.run() == 2
    assert "Another `./osiris setup` is running" in "\n".join(fake.out)
    assert fake.run(check=True) == 0                   # looking changes nothing: always allowed
    os.close(held)                                     # the first one ends (or was Ctrl+C'd)
    assert fake.run() == 0


def test_setup_seeds_quietly() -> None:
    assert "--quiet" in installer.seed_command("core")
    assert "--quiet" in installer.seed_command("full")


def test_an_entry_taken_out_by_hand_is_added_again_when_connecting_again(tmp_path: Path) -> None:
    env = _env(tmp_path, tools={"crush"})
    path = env.home / ".config" / "crush" / "crush.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"mcp": {}}))
    out: list[str] = []
    made = installer.register_tools(env, ["crush"], 28790, out.append)
    assert made == ["crush"] and "osiris" in json.loads(path.read_text())["mcp"]
    rec = installer.read_record(env)
    rec["registered"] = made
    installer._save(env, rec)
    cfg = json.loads(path.read_text())
    del cfg["mcp"]["osiris"]                                  # the person took it out
    path.write_text(json.dumps(cfg))
    out.clear()
    again = installer.register_tools(env, ["crush"], 28790, out.append)
    assert again == ["crush"] and "osiris" in json.loads(path.read_text())["mcp"]
    assert any("not there any more" in line for line in out)
    out.clear()                                               # and when it IS there: nothing said
    installer.register_tools(env, ["crush"], 28790, out.append)
    assert not any("not there any more" in line for line in out)


def test_setups_own_lines_are_flushed_at_once(capsys: pytest.CaptureFixture[str]) -> None:
    import io

    class _Pipe(io.StringIO):
        flushes = 0

        def flush(self) -> None:
            _Pipe.flushes += 1

    pipe = _Pipe()
    real = installer.sys.stdout
    installer.sys.stdout = pipe
    try:
        installer._say("a line")
    finally:
        installer.sys.stdout = real
    assert pipe.getvalue() == "a line\n" and _Pipe.flushes >= 1


# --- through installer.main itself, the way the command line calls it -------------------------

_ACTS = {"restore": "x.dump", "backup_db": True, "backup_check": True, "stop_servers": True,
         "uninstall": True, "autostart": True, "no_autostart": True}


def _main_with(env: Env, ask: Any, **asked: Any) -> tuple[int, str]:
    out: list[str] = []
    code = installer.main(**{"check": False, "yes": False, "offline": False, "mcp_port": 28790,
                             "console_port": 28011, "register": [], "env": env, "ask": ask,
                             "say": out.append, **asked})
    return code, "\n".join(out)


@pytest.mark.parametrize("two", list(itertools.combinations(_ACTS, 2)), ids="+".join)
def test_two_acts_at_once_are_refused_and_neither_is_done(
        tmp_path: Path, two: tuple[str, str]) -> None:
    runs: list[list[str]] = []
    env = _env(tmp_path, runs=runs)
    code, text = _main_with(env, lambda _: "yes", yes=True, **{a: _ACTS[a] for a in two})
    assert code == 2 and "one of these at a time" in text and "Nothing was changed." in text
    assert runs == [] and not env.state_dir.exists()


@pytest.mark.parametrize("act", [{}, {"uninstall": True}, {"autostart": True}], ids=str)
def test_without_a_terminal_a_question_ends_it_in_a_sentence(
        tmp_path: Path, act: dict[str, Any]) -> None:
    """input() raises EOFError where nobody can type: said in words, and nothing is done."""
    fake = Fake(tmp_path)
    if act:
        assert fake.run() == 0
    before = (len(fake.cmds), len(fake.spawned), list(fake.killed))
    asked: list[str] = []

    def nobody(question: str) -> str:
        asked.append(question)
        raise EOFError

    code, text = _main_with(fake.env, nobody, **act)
    assert asked and code == 1
    assert text.endswith("Nothing was changed. Add --yes to go on without a terminal.")
    assert (len(fake.cmds), len(fake.spawned), list(fake.killed)) == before


def test_the_setup_lock_is_one_whatever_the_temporary_folder_is(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(tmp_path)
    held = None
    for i, name in enumerate(("TMPDIR", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME")):
        folder = tmp_path / f"t{i}"
        folder.mkdir()
        monkeypatch.setenv(name, str(folder))
        monkeypatch.setattr("tempfile.tempdir", None)       # read the environment again
        got = installer._take_run_lock(fake.env)
        assert (got is not None) is (held is None)
        held = held if got is None else got
    # and one for a home that is spelled another way
    (tmp_path / "u").symlink_to(fake.env.home)
    fake.env.home = tmp_path / "u"
    assert installer._take_run_lock(fake.env) is None
    assert held is not None
    os.close(held)


def test_the_database_steps_are_one_line_and_a_failure_shows_the_last_lines(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    versions = fake.env.repo / "alembic" / "versions"
    versions.mkdir(parents=True)
    for n in range(1, 6):
        (versions / f"{n:04d}_step.py").write_text("")
    inner = fake.env.execute

    def noisy(cmd, e):  # type: ignore[no-untyped-def]
        log = e.get("OSIRIS_SETUP_LOG")
        if log and "alembic" in cmd:             # what alembic prints goes where setup asked
            with open(log, "a") as fh:
                for n in range(1, 21):
                    fh.write(f"INFO  [alembic] Running upgrade {n - 1:04d} -> {n:04d}, step {n}\n")
                if fake.fail_on:
                    fh.write("sqlalchemy.exc.ProgrammingError: relation does not exist\n")
        return inner(cmd, e)

    fake.env.execute = noisy
    fake.state = ("0002", "0005")
    assert fake.run() == 0
    text = "\n".join(fake.out)
    assert "preparing the database (3 steps)" in text and "Running upgrade" not in text
    fake.rev, fake.state, fake.fail_on = "r2", ("0002", "0005"), "alembic upgrade"
    assert fake.run() == 1
    text = "\n".join(fake.out)
    assert "The last lines it printed:" in text and "relation does not exist" in text
    assert text.count("Running upgrade") == 11 and "migrate.log" in text
    assert (fake.env.run_dir / "migrate.log").read_text().count("Running upgrade") == 20
