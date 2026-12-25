"""`osiris setup`: checks change nothing, the plan names every path and download, a typed yes
(or --yes) is required, a second run repairs, and an Osiris setup did not make is left alone.
All on throwaway folders and a fake machine: no Docker, no network."""
from __future__ import annotations

import json
from pathlib import Path

from src import installer
from src.installer import Env


def _env(tmp_path: Path, *, busy: set[int] | None = None, docker: bool = True,
         tools: set[str] | None = None, runs: list[list[str]] | None = None) -> Env:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    home.mkdir()
    repo.mkdir()
    have = {"uv", "docker"} | (tools or set())
    log = runs if runs is not None else []

    def run(cmd, env):  # type: ignore[no-untyped-def]
        log.append(list(cmd))
        return 0

    return Env(home=home, repo=repo, which=lambda n: f"/bin/{n}" if n in have else None,
               port_busy=lambda p: p in (busy or set()), docker_up=lambda: docker,
               image_present=lambda i: False, python312=lambda: False, execute=run,
               project_exists=lambda p: False, db_ready=lambda u, t: True)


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
    env.record.write_text(json.dumps({"ports": [15432, 16379, 28790, 28011]}))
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
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.env = _env(tmp_path)
        (self.env.repo / ".venv").mkdir()
        self.env.settle_secs = 0
        self.env.execute = self.execute
        self.env.spawn = self.spawn
        self.env.wait_http = lambda url, secs: self.http_ok
        self.env.ident = lambda pid: self.alive.get(pid)
        self.env.kill_group = self.killed.append

    def execute(self, cmd, env):  # type: ignore[no-untyped-def]
        self.cmds.append(list(cmd))
        if self.fail_on and self.fail_on in " ".join(cmd):
            return 1
        if "soul-key" in cmd:
            self.env.key.parent.mkdir(parents=True, exist_ok=True)
            self.env.key.write_text("k")
        return 0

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
    assert fake.run() == 0 and len(fake.spawned) == 3
    assert fake.run() == 0 and len(fake.spawned) == 3  # all three really ours: left running
    for pid in list(fake.alive):  # a reboot: the numbers are alive but are other programs
        fake.alive[pid] = "other|/usr/bin/something"
    assert fake.run() == 0 and len(fake.spawned) == 6


def test_a_dead_worker_is_noticed_not_reported_running(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    real_spawn = fake.spawn

    def spawn(cmd, env, cwd, log):  # type: ignore[no-untyped-def]
        pid = real_spawn(cmd, env, cwd, log)
        if "arq" in cmd:
            del fake.alive[pid]  # the worker dies right away
        return pid

    fake.env.spawn = spawn
    assert fake.run() == 1
    assert "worker stopped right after it started" in "\n".join(fake.out)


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
    assert len(fake.spawned) == 3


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
    assert fake.spawn_env[-3]["OSIRIS_MCP_PROFILE"] == "full"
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
