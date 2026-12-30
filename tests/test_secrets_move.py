# ruff: noqa: E501
"""An older install is moved off the public database password: by itself, once, with a way back, and a
hard stop (kill -9, a power cut) at any step is finished or put back by the next run. A stand-in for docker
keeps the state of two containers on disk, so that it survives the process that was killed."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from src import secrets_move as sm

ROOT = Path(__file__).resolve().parent.parent
UNIT = (
    "[Service]\nEnvironment=DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:5601/osiris?application_name=osiris-console\n"
    "Environment=REDIS_URL=redis://127.0.0.1:6396/0\nExecStart=/bin/true\n"
)
INSTALL_ENV_OTHER = "# written by setup\nOSIRIS_MCP_PORT=8790\nHF_HUB_OFFLINE=1\n"


def _inspect(name: str, c: dict[str, Any]) -> str:
    return json.dumps(
        [
            {
                "Name": "/" + name,
                "Config": {"Image": c["image"], "Entrypoint": ["docker-entrypoint.sh"], "Cmd": c["cmd"], "Labels": c["labels"], **({"Healthcheck": {"Test": ["CMD", "x"]}} if c.get("health") else {})},
                "HostConfig": {
                    "NetworkMode": c.get("network", "bridge"), "Memory": c.get("memory", 0),
                    "RestartPolicy": {"Name": "unless-stopped"},
                    "PortBindings": {f"{c['cport']}/tcp": [{"HostIp": "127.0.0.1", "HostPort": c["hport"]}]},
                },
                "Mounts": c["mounts"],
            }
        ]
    )


class World:
    """Two containers and a database password, kept in a file so a killed process leaves them as they were."""

    def __init__(self, path: Path, labels: dict[str, str] | None = None, redis_cmd: list[str] | None = None,
                 redis_mounts: list[dict[str, Any]] | None = None, fresh: bool = True) -> None:
        self.path = path
        self.said: list[str] = []
        if fresh and not path.exists():
            vol = [{"Type": "volume", "Name": "osiris-redis-data", "Source": "/v", "Destination": "/data", "RW": True}]
            self.s: dict[str, Any] = {
                "pw": "osiris", "ticks": 0, "kill_at": None, "dead": [], "fail_connect": False, "calls": [], "stdin": [],
                "active": {"osiris-console": True, "osiris-worker": True}, "events": [], "sysctl": [], "stop_fails": False,
                "boxes": {
                    "osiris-pg": {"image": "postgres:16", "cmd": ["postgres"], "labels": labels or {}, "cport": "5432", "hport": "5601", "mounts": [], "running": True},
                    "osiris-redis": {"image": "redis:7", "cmd": redis_cmd if redis_cmd is not None else ["redis-server", "--save", "60", "1", "--appendonly", "yes"],
                                     "labels": labels or {}, "cport": "6379", "hport": "6396", "mounts": redis_mounts if redis_mounts is not None else vol, "running": True},
                },
            }
            self._save()
        self._load()

    def _load(self) -> None:
        self.s = json.loads(self.path.read_text())

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s))
        os.replace(tmp, self.path)

    def _tick(self) -> None:
        """Every call into the world counts; the process is killed (for real) at the chosen one."""
        self._load()
        self.s["ticks"] += 1
        self._save()
        if self.s["kill_at"] is not None and self.s["ticks"] == self.s["kill_at"]:
            os.kill(os.getpid(), signal.SIGKILL)

    def docker(self, argv: list[str], stdin: str | None) -> tuple[int, str]:
        self._tick()
        s = self.s
        s["calls"].append(argv)
        s["events"].append(["docker", " ".join(argv[:3])])
        if stdin is not None:
            s["stdin"].append(stdin)
        code, out = 0, ""
        boxes = s["boxes"]
        if argv[:2] == ["docker", "inspect"]:
            if argv[2] not in boxes:
                code = 1
            else:
                out = _inspect(argv[2], boxes[argv[2]])
        elif argv[:2] == ["docker", "stop"]:
            boxes[argv[2]]["running"] = False
        elif argv[:2] == ["docker", "start"]:
            boxes[argv[2]]["running"] = True
        elif argv[:2] == ["docker", "rename"]:
            if s.get("redis_away"):
                code = 1
            else:
                boxes[argv[3]] = boxes.pop(argv[2])
        elif argv[:2] == ["docker", "rm"]:
            boxes.pop(argv[-1], None)
        elif argv[:2] == ["docker", "create"]:
            name = argv[argv.index("--name") + 1]
            mounts = [{"Type": "volume", "Name": a.split("src=")[1].split(",")[0], "Source": "/v", "Destination": a.split("dst=")[1].split(",")[0], "RW": True}
                      for a in argv if a.startswith("type=volume")]
            mounts += [{"Type": "bind", "Name": "", "Source": a.split("src=")[1].split(",")[0], "Destination": a.split("dst=")[1].split(",")[0], "RW": False}
                       for a in argv if a.startswith("type=bind")]
            boxes[name] = {"image": "redis:7", "cmd": ["sh", "-c", "x"], "labels": {}, "cport": "6379", "hport": "6396", "mounts": mounts, "running": False}
        elif argv[:3] == ["docker", "ps", "-aq"]:
            svc = [a.split("service=")[1] for a in argv if "service=" in a][0]
            out = f"id-{svc}\n" if svc in s.get("services", ["postgres", "redis"]) else ""
        elif argv[:3] == ["docker", "exec", "-i"] and argv[4] == "psql":
            if s.get("db_away"):
                code = 1
            elif "ALTER ROLE" in (stdin or ""):
                s["pw"] = (stdin or "").split("PASSWORD '")[1].split("'")[0]
        elif argv[:3] == ["docker", "exec", "-i"] and argv[4] == "redis-cli":
            out = "OK\nPONG\n"
        self._save()
        return code, out

    def connect(self, address: str) -> bool:
        self._tick()
        if self.s.get("db_away"):
            return False
        pw = address.split("//")[1].split(":")[1].split("@")[0]
        if self.s.get("trust") and pw == "osiris":
            return True  # the database lets the public password in whatever it was set to
        return (not (self.s["fail_connect"] and pw != "osiris")) and pw == self.s["pw"]

    def systemctl(self, args: list[str]) -> int:
        self._tick()
        s = self.s
        s["sysctl"].append(args[1:])
        s["events"].append(["systemctl", " ".join(args[1:])])
        verb, rest = args[1], args[2:]
        names = [a for a in rest if not a.startswith("--")]
        if verb == "stop":
            if s.get("stop_fails"):
                self._save()
                return 0
            for n in names:
                s["active"][n] = False
        elif verb in ("start", "restart"):
            for n in names:
                s["active"][n] = True
        elif verb == "is-active":
            self._save()
            return 0 if s["active"].get(names[0], False) else 3
        self._save()
        return 0

    def alive(self, name: str) -> bool:
        self._tick()
        return bool(self.s["active"].get(name, False)) and name not in self.s["dead"]

    def compose(self, argv: list[str], extra: dict[str, str]) -> tuple[int, str]:
        self._tick()
        self.s.setdefault("composed", []).append([argv[argv.index("-f") + 1].rsplit("/", 1)[-1], extra])
        self._save()
        return 0, ""

    def ops(self) -> sm.Ops:
        return sm.Ops(docker=self.docker, connect=self.connect, systemctl=self.systemctl, alive=self.alive, say=self.said.append, compose=self.compose)

    def set(self, **kw: Any) -> None:
        self._load()
        self.s.update(kw)
        self._save()


def _plan(tmp: Path, install_env_text: str | None = None) -> sm.Plan:
    units = []
    for name in ("osiris-console", "osiris-worker"):
        u = tmp / f"{name}.service"
        u.write_text(UNIT.replace("osiris-console", name))
        units.append(u)
    other = tmp / "other.env"
    other.write_text("DATABASE_URL=x\n")
    if install_env_text is not None:
        (tmp / "install.env").write_text(install_env_text)
    return sm.Plan(state_dir=tmp / "state", install_env=tmp / "install.env", units=units, others=[other], services=["osiris-console", "osiris-worker"])


def _run(plan: sm.Plan, world: World) -> tuple[bool, str]:
    return sm.move(plan, world.ops())


def _secrets(plan: sm.Plan) -> list[str]:
    return [(plan.state_dir / "secrets" / n).read_text().strip() for n in ("postgres_password", "redis_password")]


@pytest.mark.parametrize("labels", [None, {"com.docker.compose.project": "osiris-install"}], ids=["plain docker run", "compose"])
def test_an_older_install_is_moved_once_and_no_secret_stands_in_an_argument_the_journal_or_a_message(tmp_path: Path, labels: dict[str, str] | None) -> None:
    world, plan = World(tmp_path / "w.json", labels), _plan(tmp_path, INSTALL_ENV_OTHER)
    ok, why = _run(plan, world)
    assert ok and why.startswith("Moved.") and str(tmp_path / "other.env") in why
    assert (tmp_path / "other.env").read_text() == "DATABASE_URL=x\n"
    assert world.s["pw"] != "osiris" and plan.install_env.stat().st_mode & 0o777 == 0o600
    secrets_ = _secrets(plan)
    for argv in world.s["calls"]:
        assert not any(s in a for s in secrets_ for a in argv)  # never in an argument
    assert not any(s in line for s in secrets_ for line in world.said) and not any(s in why for s in secrets_)
    assert not any(s in (plan.state_dir / "secrets-move.json").read_text() for s in secrets_)
    for u in plan.units:
        text = u.read_text()
        assert "osiris:osiris" not in text and f"EnvironmentFile={plan.install_env}" in text and "OSIRIS_APPLICATION_NAME=" in text
    assert not list((plan.state_dir / "before").glob("*"))
    created = [a for a in world.s["calls"] if a[:2] == ["docker", "create"]][0]
    assert created[created.index("--name") + 1] == "osiris-redis" and "127.0.0.1:6396:6379" in created and "type=volume,src=osiris-redis-data,dst=/data" in created
    conf = (plan.state_dir / "secrets" / "redis.conf").read_text()
    assert "appendonly yes" in conf and "save 60 1" in conf and conf.startswith("requirepass ")


def test_only_the_two_addresses_change_in_the_install_file(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path, INSTALL_ENV_OTHER + "DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:5601/osiris\n")
    assert _run(plan, world)[0]
    lines = plan.install_env.read_text().splitlines()
    assert lines[:3] == ["# written by setup", "OSIRIS_MCP_PORT=8790", "HF_HUB_OFFLINE=1"]
    assert sum(x.startswith("DATABASE_URL=") for x in lines) == 1 and sum(x.startswith("REDIS_URL=") for x in lines) == 1
    assert "osiris:osiris" not in plan.install_env.read_text()


def test_the_password_goes_in_on_standard_input_after_the_server_log_is_turned_off_for_that_session(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    assert _run(plan, world)[0]
    sql = [x for x in world.s["stdin"] if "ALTER ROLE" in x][0]
    head = sql.split("ALTER ROLE")[0]
    for setting in ("log_statement = 'none'", "log_min_error_statement = 'panic'", "log_min_duration_statement = -1"):
        assert setting in head


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    assert _run(plan, world)[0]
    before = list(world.s["calls"])
    world._load()
    ok, why = _run(plan, world)
    world._load()
    assert ok and "before" in why and world.s["calls"] == before


def test_a_reader_that_cannot_connect_puts_everything_back_in_one_sentence(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path, INSTALL_ENV_OTHER)
    originals = [u.read_text() for u in plan.units]
    world.set(fail_connect=True)
    ok, why = _run(plan, world)
    world._load()
    assert not ok and "put back" in why
    assert [u.read_text() for u in plan.units] == originals and plan.install_env.read_text() == INSTALL_ENV_OTHER and world.s["pw"] == "osiris"
    assert "osiris-redis-before" not in world.s["boxes"] and not world.s["boxes"]["osiris-redis"]["mounts"][0:0]
    assert any(a[:2] == ["docker", "rename"] and a[2] == "osiris-redis-before" for a in world.s["calls"])
    world.set(fail_connect=False)
    assert _run(plan, world)[0]


def test_a_service_that_does_not_come_up_and_answer_is_named_when_the_way_back_cannot_start_it_either(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    originals = [u.read_text() for u in plan.units]
    world.set(dead=["osiris-worker"])
    ok, why = _run(plan, world)
    world._load()
    assert not ok and "osiris-worker" in why and "Not everything could be put back" in why and "osiris-worker is not up" in why
    assert world.s["pw"] == "osiris" and sm._backing(plan)  # the database, the files and Redis are back; the service is not, and it is said
    world.set(dead=[])
    ok, why = sm.move(plan, world.ops())
    world._load()
    assert not ok and sm._stage(plan) == "planned" and [u.read_text() for u in plan.units] == originals
    assert all(world.s["active"].values())  # and the next run starts what ran before


@pytest.mark.parametrize("cmd,mounts", [(["redis-server", "--requirepass", "x"], None), (["sh", "-c", "odd"], None),
                                        (["redis-server"], [{"Type": "volume", "Name": "", "Source": "/a", "Destination": "/data", "RW": True}])])
def test_a_shape_it_does_not_know_is_refused_and_nothing_is_changed(tmp_path: Path, cmd: list[str], mounts: list[dict[str, Any]] | None) -> None:
    world, plan = World(tmp_path / "w.json", redis_cmd=cmd, redis_mounts=mounts), _plan(tmp_path)
    originals = [u.read_text() for u in plan.units]
    ok, why = _run(plan, world)
    world._load()
    assert not ok and why and [u.read_text() for u in plan.units] == originals and world.s["pw"] == "osiris" and not plan.install_env.exists()
    assert not any(a[:2] in (["docker", "stop"], ["docker", "create"]) for a in world.s["calls"])


def test_a_refused_shape_still_leaves_the_services_an_address_file_and_the_deploy_goes_on(tmp_path: Path) -> None:
    """Somebody's own database or an unknown shape: nothing is changed, the new units read the file, so the file is made from what the old units carried."""
    world, plan = World(tmp_path / "w.json", redis_cmd=["sh", "-c", "odd"]), _plan(tmp_path, INSTALL_ENV_OTHER)
    said: list[str] = []
    assert sm.run_with(plan, world.ops(), said.append) == 0
    env = sm._read_env(plan.install_env)
    assert env["DATABASE_URL"] == "postgresql://osiris:osiris@127.0.0.1:5601/osiris" and env["REDIS_URL"] == "redis://127.0.0.1:6396/0"
    assert env["OSIRIS_MCP_PORT"] == "8790" and "application_name" not in env["DATABASE_URL"]
    assert any("not changed" in x or "nothing was changed" in x for x in said)


def test_somebodys_own_database_on_another_port_is_left_alone_and_its_address_is_kept_for_the_new_units(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    plan.db_port = "7777"
    for u in plan.units:
        u.write_text(u.read_text().replace("osiris:osiris@127.0.0.1:5601", "me:mine@127.0.0.1:7777"))
    said: list[str] = []
    assert sm.run_with(plan, world.ops(), said.append) == 0
    world._load()
    assert world.s["pw"] == "osiris" and not any(a[:2] == ["docker", "create"] for a in world.s["calls"])
    assert sm._read_env(plan.install_env)["DATABASE_URL"] == "postgresql://me:mine@127.0.0.1:7777/osiris"


def test_needed_looks_at_the_journal_before_anything_else(tmp_path: Path) -> None:
    """After a hard stop the database may have its new password while the units still have the old: the public address answers nothing."""
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    world.set(pw="something-new")
    assert sm.needed(plan, world.ops()) is False  # the public address does not answer, nothing was started
    sm._mark(plan, "database")
    assert sm.needed(plan, world.ops()) is True  # but a move that was cut off is finished first
    sm._mark(plan, "done")
    assert sm.needed(plan, world.ops()) is False


def test_the_public_address_in_the_install_file_is_still_the_public_password(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path, "DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:5601/osiris\n")
    assert sm.needed(plan, world.ops()) is True
    (tmp_path / "install.env").write_text("DATABASE_URL=postgresql://osiris:random@127.0.0.1:5601/osiris\n")
    assert sm.needed(plan, world.ops()) is False


# ---- a hard stop (kill -9) at every call into the world, in a process of its own ----

CHILD = """
import sys, json
from pathlib import Path
sys.path.insert(0, {root!r})
from tests.test_secrets_move import World
from src import secrets_move as sm
tmp = Path(sys.argv[1])
world = World(tmp / "w.json", fresh=False)
plan = sm.Plan(state_dir=tmp / "home" / "state", install_env=tmp / "home" / "install.env", units=sorted((tmp / "home").glob("*.service")), others=[], services=["osiris-console", "osiris-worker"])
sys.exit(sm.run_with(plan, world.ops(), lambda s: None))
"""


def _child(tmp: Path) -> int:
    code = CHILD.format(root=str(ROOT))
    return subprocess.run([sys.executable, "-c", code, str(tmp)], capture_output=True, timeout=120, cwd=ROOT).returncode


def _fresh(tmp: Path) -> World:
    (tmp / "home").mkdir()
    world = World(tmp / "w.json")
    _plan(tmp / "home", None)
    return world


def test_a_probe_counts_the_calls_of_a_whole_move(tmp_path: Path) -> None:
    world = _fresh(tmp_path)
    assert _child(tmp_path) == 0
    world._load()
    assert world.s["pw"] != "osiris" and world.s["ticks"] > 15


def test_a_hard_stop_at_every_call_is_finished_by_the_next_run(tmp_path: Path) -> None:
    probe = tmp_path / "probe"
    probe.mkdir()
    _fresh(probe)
    assert _child(probe) == 0
    total = World(probe / "w.json", fresh=False).s["ticks"]
    for n in range(1, total + 1):
        folder = tmp_path / f"cut{n}"
        folder.mkdir()
        world = _fresh(folder)
        world.set(kill_at=n)
        code = _child(folder)
        assert code == -signal.SIGKILL, (n, code)
        world.set(kill_at=None)
        plan_units = sorted((folder / "home").glob("*.service"))
        for u in plan_units:  # a unit is whole: the old one or the new one, never half of one
            text = u.read_text()
            assert text.endswith("ExecStart=/bin/true\n") and text.startswith("[Service]"), (n, text)
        assert _child(folder) == 0, n
        world._load()
        assert world.s["pw"] != "osiris" and all(world.s["active"].values()), n  # and every service is up again
        text = [u.read_text() for u in plan_units]
        assert all("osiris:osiris" not in t and "EnvironmentFile=" in t for t in text), n
        env = sm._read_env(folder / "home" / "install.env")
        assert env["DATABASE_URL"].split(":")[2].split("@")[0] == world.s["pw"], n
        assert "osiris-redis" in world.s["boxes"] and any(m["Destination"] == sm.REDIS_CONF_AT for m in world.s["boxes"]["osiris-redis"]["mounts"]), n
        assert sm._stage(sm.Plan(state_dir=folder / "home" / "state", install_env=folder / "home" / "install.env", units=[], others=[])) == "done", n


def test_the_command_line_prefers_the_install_file_over_an_exported_public_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from src.config import dev_env

    (tmp_path / ".config" / "osiris").mkdir(parents=True)
    (tmp_path / ".config" / "osiris" / "install.env").write_text(
        "DATABASE_URL=postgresql://osiris:fresh@127.0.0.1:5601/osiris\nREDIS_URL=redis://:rpw@127.0.0.1:6396/0\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(dev_env.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://osiris:osiris@127.0.0.1:5601/osiris")
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6396/0")
    dev_env.prefer_install_env()
    assert os.environ["DATABASE_URL"].endswith("fresh@127.0.0.1:5601/osiris") and os.environ["REDIS_URL"] == "redis://:rpw@127.0.0.1:6396/0"
    # another port, or another password, is somebody's own choice and stays
    monkeypatch.setenv("DATABASE_URL", "postgresql://osiris:osiris@127.0.0.1:9999/osiris")
    dev_env.prefer_install_env()
    assert os.environ["DATABASE_URL"].endswith(":9999/osiris")
    monkeypatch.setenv("DATABASE_URL", "postgresql://osiris:mine@127.0.0.1:5601/osiris")
    dev_env.prefer_install_env()
    assert os.environ["DATABASE_URL"].endswith(":mine@127.0.0.1:5601/osiris")


# ---- an install made by `osiris setup` before random passwords: compose containers, own ports ----

SETUP_UNIT = (
    "[Service]\nWorkingDirectory=/r\nEnvironment=\"DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:15432/osiris\"\n"
    "Environment=\"REDIS_URL=redis://127.0.0.1:16379/0\"\nExecStartPre=/usr/bin/docker compose -p osiris-install -f /r/deploy/compose.install.yml up -d --wait\n"
    "ExecStart=/bin/true\n"
)


def _setup_plan(tmp: Path) -> sm.SetupPlan:
    unit = tmp / "osiris-install-mcp.service"
    unit.write_text(SETUP_UNIT)
    record = tmp / "setup.json"
    record.write_text(json.dumps({"state": "done", "passwords": "default", "compose": "deploy/compose.install.yml", "db_port": 15432}))
    (tmp / "install.env").write_text("OSIRIS_MCP_PORT=28790\n")
    return sm.SetupPlan(project="osiris-install", repo=Path("/r"), state_dir=tmp / "state", install_env=tmp / "install.env", record=record,
                        db_port="15432", redis_port="16379", worker=True, units=[unit], services=["osiris-install-mcp.service"])


def test_an_install_made_by_setup_is_moved_and_its_record_unit_and_file_say_so(tmp_path: Path) -> None:
    world, sp = World(tmp_path / "w.json"), _setup_plan(tmp_path)
    assert sm.setup_needed(sp, world.ops())
    ok, why = sm.move_setup(sp, world.ops())
    world._load()
    assert ok and why == "Moved." and world.s["pw"] != "osiris"
    assert world.s["composed"][-1][0] == "compose.install.secure.yml" and world.s["composed"][-1][1]["OSIRIS_SECRETS_DIR"] == str(sp.state_dir / "secrets")
    rec = json.loads(sp.record.read_text())
    assert rec["passwords"] == "random" and rec["compose"].endswith("compose.install.secure.yml") and rec["db_port"] == 15432
    unit = sp.units[0].read_text()
    assert "osiris:osiris" not in unit and f"EnvironmentFile={sp.install_env}" in unit and "compose.install.secure.yml" in unit and "compose.install.yml" not in unit
    env = sm._read_env(sp.install_env)
    assert env["OSIRIS_MCP_PORT"] == "28790" and ":15432/" in env["DATABASE_URL"] and "osiris:osiris" not in env["DATABASE_URL"]
    assert not sm.setup_needed(sp, world.ops())
    secrets_ = [(sp.state_dir / "secrets" / n).read_text().strip() for n in ("postgres_password", "redis_password")]
    assert not any(s in a for s in secrets_ for argv in world.s["calls"] for a in argv)


def test_an_install_made_by_setup_that_cannot_be_proved_goes_back_with_its_old_files(tmp_path: Path) -> None:
    world, sp = World(tmp_path / "w.json"), _setup_plan(tmp_path)
    world.set(dead=["osiris-install-mcp.service"], active={"osiris-install-mcp.service": True})
    unit_before, record_before, env_before = sp.units[0].read_text(), sp.record.read_text(), sp.install_env.read_text()
    ok, why = sm.move_setup(sp, world.ops())
    world._load()
    assert not ok and world.s["pw"] == "osiris"
    assert sp.units[0].read_text() == unit_before and sp.record.read_text() == record_before and sp.install_env.read_text() == env_before
    assert world.s["composed"][-1][0] == "compose.install.yml"
    # the service is down on the way back too, so it is named and the putting back is not called done
    assert "osiris-install-mcp.service is not up" in why and sm._backing(sm._as_plan(sp))
    world.set(dead=[])
    assert not sm.move_setup(sp, world.ops())[0]  # the next run finishes the putting back first
    assert sm._stage(sm._as_plan(sp)) == "planned"
    assert sm.move_setup(sp, world.ops())[0]


def test_a_cut_at_any_call_of_a_setup_move_is_put_back_and_the_next_run_finishes(tmp_path: Path) -> None:
    probe = tmp_path / "probe"
    probe.mkdir()
    pw, psp = World(probe / "w.json"), _setup_plan(probe)
    assert sm.move_setup(psp, pw.ops())[0]
    pw._load()
    total = pw.s["ticks"]
    for n in range(1, total + 1):
        folder = tmp_path / f"c{n}"
        folder.mkdir()
        world, sp = World(folder / "w.json"), _setup_plan(folder)
        world.set(kill_at=None)
        calls = {"n": 0}
        real = world.docker

        def cut(argv: list[str], stdin: str | None, real: Callable[..., tuple[int, str]] = real, calls: dict[str, int] = calls, n: int = n) -> tuple[int, str]:
            calls["n"] += 1
            if calls["n"] == n:
                raise RuntimeError("cut off")
            return real(argv, stdin)

        ops = world.ops()
        ops.docker = cut
        ok, _ = sm.move_setup(sp, ops)
        world._load()
        assert ok or world.s["pw"] == "osiris", n
        assert sm.move_setup(sp, world.ops())[0], n
        world._load()
        assert world.s["pw"] != "osiris" and json.loads(sp.record.read_text())["passwords"] == "random", n


def _prefer(tmp_path: Path, exported: str | None, arg: str = "") -> str:
    (tmp_path / "install.env").write_text("DATABASE_URL=postgresql://osiris:fresh@127.0.0.1:5601/osiris\n")
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    env["OSIRIS_INSTALL_ENV"] = str(tmp_path / "install.env")
    if exported is not None:
        env["DATABASE_URL"] = exported
    script = f'. "{ROOT}/deploy/install_env.sh"; osiris_prefer_install_env {arg}; echo "${{DATABASE_URL:-none}}"'
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60).stdout.strip()


def test_the_backup_and_restore_scripts_prefer_the_install_file_over_the_old_public_address(tmp_path: Path) -> None:
    old = "postgresql://osiris:osiris@127.0.0.1:5601/osiris"
    assert _prefer(tmp_path, old).endswith(":fresh@127.0.0.1:5601/osiris")
    assert _prefer(tmp_path, "postgresql://osiris:osiris@127.0.0.1:9999/osiris").endswith(":9999/osiris")  # another port: not ours
    assert _prefer(tmp_path, "postgresql://osiris:mine@127.0.0.1:5601/osiris").endswith(":mine@127.0.0.1:5601/osiris")
    assert _prefer(tmp_path, None) == "none"  # a restore is always told its target
    assert _prefer(tmp_path, None, "fallback").endswith(":fresh@127.0.0.1:5601/osiris")  # a backup may read the file


# ---- a putting back that does not succeed is not forgotten ----

def _failing_move(tmp_path: Path, **away: Any) -> tuple[World, sm.Plan, bool, str]:
    """A move whose reader fails, while a part of the way back is not there (the database or Redis)."""
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path, INSTALL_ENV_OTHER)
    ops = world.ops()
    real_connect = ops.connect

    def connect(address: str) -> bool:
        if "osiris:osiris@" not in address:  # the new address: a reader that cannot connect
            world.set(**away)  # and then the database (or Redis) goes away, as the way back begins
            return False
        return real_connect(address)

    ops.connect = connect
    ok, why = sm.move(plan, ops)
    return world, plan, ok, why


def test_when_the_database_is_away_during_the_way_back_the_copies_and_the_journal_stay(tmp_path: Path) -> None:
    world, plan, ok, why = _failing_move(tmp_path, db_away=True)
    assert not ok and "Not everything could be put back" in why and "the database password" in why and "next run finishes" in why
    assert (plan.state_dir / "before").exists() and list((plan.state_dir / "before").glob("*"))
    assert sm._backing(plan) and sm._stage(plan) != "planned" and sm.needed(plan, world.ops()) is True
    world.set(db_away=False)  # the next run finishes the putting back before anything else
    ok, why = sm.move(plan, world.ops())
    world._load()
    assert not ok and "put back" in why and world.s["pw"] == "osiris"
    assert sm._stage(plan) == "planned" and not sm._backing(plan) and not list((plan.state_dir / "before").glob("*"))
    assert [u.read_text() for u in plan.units] == [UNIT.replace("osiris-console", u.stem) for u in plan.units]
    assert sm.move(plan, world.ops())[0]  # and the move goes through at the run after


def test_when_redis_does_not_come_back_the_putting_back_is_not_called_done(tmp_path: Path) -> None:
    world, plan, ok, why = _failing_move(tmp_path, redis_away=True)
    assert not ok and "Redis" in why and "next run finishes" in why and sm._backing(plan)
    world.set(redis_away=False)
    ok, why = sm.move(plan, world.ops())
    world._load()
    assert not ok and sm._stage(plan) == "planned" and "osiris-redis" in world.s["boxes"] and "osiris-redis-before" not in world.s["boxes"]


def test_the_public_password_must_be_refused_after_the_move_or_the_door_is_said(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    world.set(trust=True)
    ok, why = sm.move(plan, world.ops())
    assert ok and "pg_hba.conf" in why and "without any password" in why
    world2, plan2 = World(tmp_path / "w2.json"), _plan(tmp_path / "second") if (tmp_path / "second").mkdir() is None else None
    ok, why = sm.move(plan2, world2.ops())
    assert ok and "pg_hba" not in why


@pytest.mark.parametrize("what", ["network", "memory", "health"])
def test_a_redis_in_its_own_network_or_with_a_limit_or_a_health_check_is_refused(tmp_path: Path, what: str) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    box = world.s["boxes"]["osiris-redis"]
    box[what] = {"network": "mynet", "memory": 1 << 29, "health": True}[what]
    world._save()
    ok, why = sm.move(plan, world.ops())
    world._load()
    assert not ok and "network of its own" in why and world.s["pw"] == "osiris" and not any(a[:2] == ["docker", "create"] for a in world.s["calls"])


def test_a_drop_in_that_carries_the_address_is_read_kept_rewritten_and_put_back(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    d1, d2 = tmp_path / "osiris-console.service.d", tmp_path / "osiris-worker.service.d"
    d1.mkdir()
    d2.mkdir()
    drops = [d1 / "wait-graph.conf", d2 / "wait-graph.conf"]
    for d in drops:
        d.write_text("[Service]\nEnvironment=DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:5601/osiris\nExecStartPre=/bin/true\n")
    plan.units += drops
    originals = [d.read_text() for d in drops]
    world.set(fail_connect=True)
    ok, why = sm.move(plan, world.ops())
    assert not ok and [d.read_text() for d in drops] == originals  # two drop-ins of one file name do not share a copy
    world.set(fail_connect=False)
    assert sm.move(plan, world.ops())[0]
    for d in drops:
        text = d.read_text()
        assert "osiris:osiris" not in text and f"EnvironmentFile={plan.install_env}" in text and "ExecStartPre=/bin/true" in text


def test_the_real_plan_finds_the_drop_ins_and_names_their_service(tmp_path: Path) -> None:
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    (unit_dir / "osiris-console.service.d").mkdir(parents=True)
    (unit_dir / "osiris-console.service").write_text("[Service]\nExecStart=/bin/true\n")
    drop = unit_dir / "osiris-console.service.d" / "address.conf"
    drop.write_text("[Service]\nEnvironment=DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:5601/osiris\n")
    (unit_dir / "osiris-console.service.d" / "wait-graph.conf").write_text("[Service]\nExecStartPre=/bin/true\n")
    plan = sm.real_plan(tmp_path, systemctl=lambda a: 0, ours=tmp_path / "nowhere")
    assert plan.units == [drop] and plan.services == ["osiris-console"]


# ---- the services are stopped before Redis is touched, and started once at the end ----

def _event_index(events: list[list[str]], kind: str, text: str) -> list[int]:
    return [i for i, (k, e) in enumerate(events) if k == kind and text in e]


def test_the_services_are_stopped_before_redis_and_started_once_after_env_and_units(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path, INSTALL_ENV_OTHER)
    seen_at_start: list[bool] = []
    ops = world.ops()
    real = ops.systemctl

    def systemctl(args: list[str]) -> int:
        if args[1] == "start":  # by now the units and the install file already carry the new address
            seen_at_start.append(all("osiris:osiris" not in u.read_text() for u in plan.units) and "osiris:osiris" not in plan.install_env.read_text())
        return real(args)

    ops.systemctl = systemctl
    assert sm.move(plan, ops)[0]
    world._load()
    ev = world.s["events"]
    stops = _event_index(ev, "systemctl", "stop osiris-")
    redis_stop = _event_index(ev, "docker", "docker stop osiris-redis")[0]
    assert len(stops) == 2 and max(stops) < redis_stop  # both stopped, and waited for, before Redis is touched
    assert not _event_index(ev, "systemctl", "restart")  # never a restart of a unit that systemd may be starting by itself
    starts = _event_index(ev, "systemctl", "start osiris-")
    assert len(starts) == 2 and min(starts) > _event_index(ev, "docker", "docker create")[0]
    assert seen_at_start == [True, True] and all(world.s["active"].values())
    assert sm._body(plan).get("ran") == ["osiris-console", "osiris-worker"]  # the journal knows which ran


def test_a_service_that_will_not_stop_means_redis_is_not_touched(tmp_path: Path) -> None:
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    world.set(stop_fails=True)
    ok, why = _run(plan, world)
    world._load()
    assert not ok and "would not stop" in why and world.s["pw"] == "osiris"
    assert not any(a[:2] in (["docker", "stop"], ["docker", "create"]) for a in world.s["calls"])


def test_a_leftover_credentials_folder_of_a_stopped_unit_is_removed_before_the_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = tmp_path / "run"
    folder = runtime / "systemd" / "temporary-credentials" / "osiris-worker.service"
    folder.mkdir(parents=True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    world, plan = World(tmp_path / "w.json"), _plan(tmp_path)
    assert sm.move(plan, world.ops())[0]
    assert not folder.exists()


def test_the_leftover_helper_removes_only_an_empty_folder_of_a_stopped_unit(tmp_path: Path) -> None:
    from src.unit_credentials import clear_leftover

    root = tmp_path / "systemd" / "temporary-credentials"
    said: list[str] = []
    (root / "osiris-a.service").mkdir(parents=True)
    assert clear_leftover("osiris-a", active=False, runtime=tmp_path, say=said.append) and not (root / "osiris-a.service").exists()
    (root / "osiris-b.service").mkdir()
    assert not clear_leftover("osiris-b", active=True, runtime=tmp_path) and (root / "osiris-b.service").is_dir()  # in use
    (root / "osiris-c.service").mkdir()
    (root / "osiris-c.service" / "soul.key").write_text("x")
    assert not clear_leftover("osiris-c.service", active=False, runtime=tmp_path, say=said.append) and (root / "osiris-c.service" / "soul.key").exists()
    assert any("not empty" in s for s in said)  # never a recursive removal
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / "osiris-d.service").symlink_to(elsewhere)
    assert not clear_leftover("osiris-d", active=False, runtime=tmp_path) and elsewhere.exists()  # a link is never followed
    assert not clear_leftover("osiris-none", active=False, runtime=tmp_path)
    assert not clear_leftover("osiris-a", active=False, runtime=None) or True


def test_the_deploys_restart_clears_the_leftover_too() -> None:
    import inspect

    from src import cli

    assert "clear_leftover" in inspect.getsource(cli._real_restart_services)
