"""`osiris setup`: the one command for someone installing Osiris for the first time.

It checks first and changes nothing, prints a plan (every path it would write, every download
with its size), and acts only on a typed yes or --yes. A second run is safe: it repairs what
it made. It never touches an Osiris, database or agent-tool entry it did not create: what it
made is written to a small record, and anything else it finds is reported and left alone.

The checks are pure functions over an `Env` of probes so tests run them on throwaway folders
and fake machines. The doing is a short list of idempotent steps run one after another.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DB_PORT = 15432
REDIS_PORT = 16379
COMPOSE_FILE = "deploy/compose.install.yml"  # installs made before random passwords
COMPOSE_SECURE = "deploy/compose.install.secure.yml"
PROJECT = "osiris-install"
MODEL_CACHE = "models--minishlab--potion-base-8M"
# Sizes a person should expect on first install, rounded; shown as "about".
# packages: the whole set (a worker, or every tool) as `uv sync` brings it; small: what a small
# install downloads, the wheels of the 49 packages in uv.lock it needs (44.9 MB, summed there)
SIZES_MB = {"packages": 630, "small": 45, "python": 110, "postgres": 170, "redis": 50, "model": 60}


@dataclass
class Env:
    """Everything setup looks at, as functions, so a test can stand in for the machine."""
    home: Path
    repo: Path
    which: Callable[[str], str | None] = shutil.which
    port_busy: Callable[[int], bool] = field(default=lambda p: _port_busy(p))
    docker_up: Callable[[], bool] = field(default=lambda: _docker_up())
    image_present: Callable[[str], bool] = field(default=lambda i: _image_present(i))
    python312: Callable[[], bool] = field(default=lambda: _python312())
    execute: Callable[[Sequence[str], dict[str, str]], int] = field(
        default=lambda cmd, env: _run(cmd, env))
    # start a long-running process in its own group; returns its process number
    spawn: Callable[[Sequence[str], dict[str, str], Path, Path], int] = field(
        default=lambda cmd, env, cwd, log: _spawn(cmd, env, cwd, log))
    wait_http: Callable[[str, float], bool] = field(default=lambda u, s: _wait_http(u, s))
    # what a process number really is right now (start time and command line), or None
    ident: Callable[[int], str | None] = field(default=lambda pid: _ident(pid))
    kill_group: Callable[[int], None] = field(default=lambda pid: _kill_group(pid))
    settle_secs: float = 3.0
    # which Docker project, and which ports, this install uses; a trial uses its own so it
    # can never touch a real install's containers or volume
    project: str = PROJECT
    db_port: int = DB_PORT
    # "random": its own passwords in files only the person can read (new installs);
    # "default": the fixed ones an install made before this change still uses
    passwords: str = "random"
    # gives an install that still has the public password its own random ones (None: nothing is
    # done; the real door sets it, a test gives its own); True when the install now has them
    password_move: Callable[[Env, Callable[[str], None]], bool] | None = None
    redis_port: int = REDIS_PORT
    # the background worker and the Redis it needs: off in a small install, because nothing a
    # newcomer does goes through them (see work_queue.optional_queue_pool)
    worker: bool = False
    # a short fingerprint of the code that is checked out (revision plus uncommitted changes)
    revision: Callable[[], str] = field(default=lambda: "")
    # (revision the database is at, revision the code wants), either None when unknown
    migration_state: Callable[[Sequence[str], dict[str, str]], tuple[str | None, str | None]] = (
        field(default=lambda cmd, env: _migration_state(cmd, env)))
    # write a custom-format dump of the database to a file; True when it worked
    dump: Callable[[str, Path], bool] = field(default=lambda project, path: _dump(project, path))
    # run a PostgreSQL program inside the install's container, a file as its input:
    # (exit code, output, errors)
    pg: Callable[[str, Sequence[str], Path | None], tuple[int, str, str]] = field(
        default=lambda project, cmd, given: _pg(project, cmd, given))
    # is this migration known to the checked-out code (a file under alembic/versions)?
    known_revision: Callable[[str], bool] = field(default=lambda rev: True)
    # is lingering already on for this user (the user's services run without a login)?
    linger_on: Callable[[], bool] = field(default=lambda: _linger_on_now())
    # is the database really taking connections (see _db_ready)
    db_ready: Callable[[str, float], bool] = field(default=lambda u, t: _db_ready(u, t))
    # does Docker hold any container or volume of this compose project (running or not)?
    project_exists: Callable[[str], bool] = field(default=lambda p: _project_exists(p))
    # the folders Docker says the containers and volumes of this compose project were made from,
    # or None when Docker does not answer
    project_folders: Callable[[str], set[str] | None] = field(
        default=lambda p: _project_folders(p))
    platform: str = sys.platform

    @property
    def state_dir(self) -> Path:
        return self.home / ".local" / "state" / "osiris"

    @property
    def record(self) -> Path:
        return self.state_dir / "setup.json"

    @property
    def key(self) -> Path:
        return self.home / ".config" / "osiris" / "soul.key"

    @property
    def run_dir(self) -> Path:
        return self.state_dir / "run"


def _system_name(platform: str) -> str:
    return {"darwin": "macOS", "win32": "Windows"}.get(platform, platform)


def _port_busy(port: int) -> bool:
    with socket.socket() as s:  # unbounded-wait-ok: connect_ex on loopback, bounded below
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _probe(cmd: Sequence[str]) -> bool:
    """True when the command exits 0 within 20 seconds; False on any failure or timeout."""
    try:
        return subprocess.run(list(cmd), capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _project_exists(project: str) -> bool:
    """Whether Docker holds a container or a volume of the compose project, running or not.
    A stopped install keeps its data in a volume: that counts."""
    label = f"label=com.docker.compose.project={project}"
    for cmd in (["docker", "ps", "-a", "-q", "--filter", label],
                ["docker", "volume", "ls", "-q", "--filter", label]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return True  # cannot tell: assume it exists, never assume it is safe
        if out.returncode != 0 or out.stdout.strip():
            return True
    return False


def _project_folders(project: str) -> set[str] | None:
    """The working folders Compose recorded on the containers of the project, or None when that
    cannot be read. An empty set: no container of that project here, or none that says (Compose
    puts no folder on a volume, so a project of volumes only cannot be told from here)."""
    label = f"label=com.docker.compose.project={project}"
    ask = '{{.Label "com.docker.compose.project.working_dir"}}'
    try:
        out = subprocess.run(["docker", "ps", "-a", "--filter", label, "--format", ask],
                             capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return {line.strip() for line in out.stdout.splitlines() if line.strip()}


def _db_ready(url: str, seconds: float) -> bool:
    """True once the database has answered a real query three times in a row. The official
    PostgreSQL image runs a temporary server while it initialises a new data folder and then
    restarts: its health check passes during the first, so the first connection can still be
    refused a moment later. Three answers in a row, a second apart, is past that restart."""
    import asyncio

    import asyncpg

    async def ask() -> bool:
        try:
            conn = await asyncpg.connect(url, timeout=3)
        except (TimeoutError, OSError, asyncpg.PostgresError):
            return False
        try:
            return bool(await conn.fetchval("SELECT 1") == 1)
        finally:
            await conn.close()

    end, streak = time.monotonic() + seconds, 0
    while time.monotonic() < end:
        loop = asyncio.new_event_loop()
        try:
            answered = loop.run_until_complete(asyncio.wait_for(ask(), 6))
        except TimeoutError:
            answered = False
        finally:
            loop.close()
        streak = streak + 1 if answered else 0
        if streak >= 3:
            return True
        time.sleep(1)
    return False


def _fingerprint(repo: Path) -> str:
    """The checked-out revision plus a digest of uncommitted changes, so a pull AND a local
    edit both count as 'the code changed'. Empty when this is not a git checkout."""
    import hashlib

    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
                              text=True, timeout=20)
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True,
                               text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if head.returncode != 0:
        return ""
    return hashlib.sha1((head.stdout + dirty.stdout).encode()).hexdigest()[:12]  # noqa: S324


def _migration_state(cmd: Sequence[str], env: dict[str, str]) -> tuple[str | None, str | None]:
    """(revision the database is at, revision the code wants) from alembic itself."""
    def last(sub: str) -> str | None:
        try:
            out = subprocess.run([*cmd, "alembic", sub], env=env, capture_output=True,
                                 text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return UNKNOWN
        if out.returncode != 0:
            return UNKNOWN
        found = [m.group(1) for m in (re.match(r"^([0-9a-z_]+)(?: \(head\))?\s*$", ln)
                                      for ln in out.stdout.splitlines()) if m]
        return found[-1] if found else None

    return last("current"), last("heads")


def _private_dir(path: Path) -> None:
    """A folder only its owner can enter. Setup's own folders hold everything the person ever
    recorded (copies), their logs and the record of what was made."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def _private_file(path: Path, flags: int) -> int:
    """Open a file that only its owner can read, mode set at creation, not changed after."""
    return os.open(path, flags | os.O_CREAT, 0o600)


def _dump(project: str, path: Path) -> bool:
    _private_dir(path.parent)
    try:
        with os.fdopen(_private_file(path, os.O_WRONLY | os.O_TRUNC), "wb") as out:
            done = subprocess.run(
                ["docker", "exec", f"{project}-postgres-1", "pg_dump", "-U", "osiris", "-Fc",
                 "osiris"], stdout=out, stderr=subprocess.PIPE, timeout=1800)
    except (OSError, subprocess.TimeoutExpired):
        done = None
    if done is None or done.returncode != 0 or path.stat().st_size == 0:
        path.unlink(missing_ok=True)
        return False
    return True


def _pg(project: str, cmd: Sequence[str], given: Path | None) -> tuple[int, str, str]:
    try:
        with open(given or os.devnull, "rb") as f:
            got = subprocess.run(["docker", "exec", "-i", f"{project}-postgres-1", *cmd], stdin=f,
                                 capture_output=True, text=True, errors="replace", timeout=7200)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)
    return got.returncode, got.stdout, got.stderr


def _linger_on_now() -> bool:
    """True when `loginctl` says lingering is on for this user, or cannot be asked (then setup
    does not touch it: unknown is never a reason to change a system setting)."""
    try:
        got = subprocess.run(["loginctl", "show-user", os.environ.get("USER", ""), "-p",
                              "Linger", "--value"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return got.returncode != 0 or got.stdout.strip() != "no"


def _docker_up() -> bool:
    return _probe(["docker", "info"])


def _image_present(image: str) -> bool:
    return _probe(["docker", "image", "inspect", image])


def _python312() -> bool:
    return _probe(["uv", "python", "find", "3.12", "--offline"])


QUIET_LOG = "OSIRIS_SETUP_LOG"     # in a step's environment: write what it prints to this file


def _run(cmd: Sequence[str], env: dict[str, str]) -> int:
    log = env.get(QUIET_LOG)
    if log:
        clean = {k: v for k, v in env.items() if k != QUIET_LOG}
        with open(log, "ab") as fh:
            # unbounded-wait-ok: an install step (migrations) runs as long as it needs
            got = subprocess.run(list(cmd), env=clean, stdout=fh, stderr=subprocess.STDOUT)
            return got.returncode
    # unbounded-wait-ok: an install step (package sync, migrations) runs as long as it needs
    return subprocess.run(list(cmd), env=env).returncode


def migration_steps(env: Env, current: object) -> int:
    """How many migrations the database still has to take: those numbered after its version."""
    here = int(current) if isinstance(current, str) and current.isdigit() else 0
    folder = env.repo / "alembic" / "versions"
    try:
        return sum(1 for p in folder.glob("[0-9][0-9][0-9][0-9]_*.py") if int(p.name[:4]) > here)
    except OSError:
        return 0


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    blocker: bool = False  # a failed check that stops setup, as opposed to a note


@dataclass
class Report:
    checks: list[Check]
    mode: str  # "fresh" | "repair" | "existing"
    steps: list[str]
    writes: list[str]
    downloads: list[tuple[str, int]]  # (what, megabytes)

    @property
    def blocked(self) -> bool:
        return self.mode == "existing" or any(c.blocker and not c.ok for c in self.checks)


def read_record(env: Env) -> dict[str, object]:
    """setup.json as a note, never as an authority: whatever it says is checked here, once, for
    every user of it. What does not check out is left out and named under "_refused" (never
    written back). A file, a unit, a process or a Docker project in it is acted on only if it is
    one setup itself would have made."""
    try:
        data = json.loads(env.record.read_text())
    except (OSError, ValueError):
        return {}
    return check_record(env, data) if isinstance(data, dict) else {}


_PROJECT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
SERVICES = ("mcp", "worker", "console")
TOOLS = ("claude", "crush", "codex", "opencode")


def _tool_files(env: Env, tool: str) -> set[str]:
    """The files setup itself edits for a tool, and no others."""
    h = env.home
    return {
        "claude": {str(h / ".claude.json")},
        "crush": {str(h / ".config" / "crush" / "crush.json")},
        "codex": {str(codex_path(h)), str(h / ".codex" / "config.toml")},
        "opencode": {str(opencode_path(h)), str(h / ".config" / "opencode" / "opencode.json"),
                     str(h / ".config" / "opencode" / "opencode.jsonc")},
    }.get(tool, set())


def _ours_spelled(value: object, allowed: set[str]) -> str | None:
    """The one of `allowed` that `value` names, or None. The folders may be spelled another way
    (a home reached through a link); the last part is compared as it is and never followed, so a
    link that lies there does not stand for the file it points to."""
    def place(text: str) -> tuple[str, str]:
        return os.path.realpath(os.path.dirname(text)), os.path.basename(text)

    if not isinstance(value, str) or not os.path.isabs(value) or "\0" in value:
        return None
    if value in allowed:
        return value
    return next((a for a in sorted(allowed) if place(a) == place(value)), None)


def _is_port(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536


def check_record(env: Env, raw: dict[str, object]) -> dict[str, object]:
    from src import installer_boot

    rec = dict(raw)
    refused: list[str] = []

    def drop(key: str, why: str) -> None:
        rec.pop(key, None)
        refused.append(f"{key}: {why}")

    if "project" in rec and not (isinstance(rec["project"], str)
                                 and _PROJECT_NAME.match(rec["project"])):
        drop("project", "not a name setup would give a Docker project")
    for key in ("db_port", "redis_port", "mcp_port", "console_port"):
        if key in rec and not _is_port(rec[key]):
            drop(key, "not a port number")
    procs = rec.get("processes")
    if procs is not None:
        if not isinstance(procs, dict):
            drop("processes", "not a list of processes")
        else:
            rec["processes"] = {
                n: e for n, e in procs.items() if n in PROCESSES and isinstance(e, dict)
                and isinstance(e.get("pid"), int) and not isinstance(e.get("pid"), bool)
                and e["pid"] > 1 and isinstance(e.get("ident"), str)}
            if len(rec["processes"]) != len(procs):  # type: ignore[arg-type]
                refused.append("processes: an entry that is not one of setup's three")
    reg = rec.get("registered")
    if reg is not None:
        if not isinstance(reg, list):
            drop("registered", "not a list")
        else:
            rec["registered"] = [t for t in reg if t in TOOLS]
            if len(rec["registered"]) != len(reg):  # type: ignore[arg-type]
                refused.append("registered: a program setup does not connect")
    edited = rec.get("edited")
    if edited is not None:
        good: dict[str, object] = {}
        if isinstance(edited, dict):
            for tool, meta in edited.items():
                meta = dict(meta) if isinstance(meta, dict) else {}
                path = _ours_spelled(meta.get("path"), _tool_files(env, tool))
                orig = meta.get("orig")
                kept = _ours_spelled(orig, {str(env.state_dir / "originals" / f"{tool}.orig")})
                if (tool in TOOLS and path and (orig is None or kept)
                        and isinstance(meta.get("existed"), bool)
                        and isinstance(meta.get("after"), (str, type(None)))):
                    good[tool] = {**meta, "path": path, **({"orig": kept} if kept else {})}
                else:
                    refused.append(f"edited {tool}: not a file setup edits for that program")
        else:
            refused.append("edited: not a list of files")
        rec["edited"] = good
    boot = rec.get("autostart")
    if boot is not None:
        project = rec["project"] if isinstance(rec.get("project"), str) else env.project
        mac = isinstance(boot, dict) and boot.get("kind") == "launchagent"
        if not (isinstance(boot, dict) and boot.get("kind") in ("systemd", "launchagent")):
            drop("autostart", "not an autostart setup made")
        elif mac:
            ours = {str(installer_boot.launch_agent_dir(env)
                        / f"org.osiris.{project}.{svc}.plist") for svc in SERVICES}
            boot = dict(boot)
            boot["files"] = _only(boot.get("files"), ours, "autostart file", refused)
            boot["units"] = []
            rec["autostart"] = boot
        else:
            dirs = {installer_boot.unit_dir(env), env.home / ".config" / "systemd" / "user"}
            names = {f"{project}-{svc}.service" for svc in SERVICES}
            boot = dict(boot)
            boot["files"] = _only(boot.get("files"), {str(d / n) for d in dirs for n in names},
                                  "autostart file", refused)
            units = boot.get("units")
            boot["units"] = _only(units, names, "service name", refused, paths=False)
            rec["autostart"] = boot
    if refused:
        rec["_refused"] = refused
    return rec


def _only(values: object, allowed: set[str], what: str, refused: list[str], *,
          paths: bool = True) -> list[str]:
    """The entries of a list that are in `allowed`; each other one is named in `refused`."""
    out: list[str] = []
    if not isinstance(values, list):
        if values is not None:
            refused.append(f"{what}s: not a list")
        return out
    for v in values:
        ours = _ours_spelled(v, allowed) if paths else (
            v if isinstance(v, str) and v in allowed else None)
        if ours:
            out.append(ours)
        else:
            refused.append(f"{what} {str(v)[:200]!r}: not one setup made; left alone")
    return out


def say_refused(rec: dict[str, object], say: Callable[[str], None]) -> None:
    """Say what the record holds that was not acted on (see read_record)."""
    for line in rec.get("_refused") or []:  # type: ignore[attr-defined]
        say(f"  setup.json holds an entry that was not acted on, {line}")


PROFILES = ("core", "full")
AGENT_PROGRAMS = ("claude", "crush", "codex", "opencode")
FIRST_SENTENCE = "Carry on with this project. The shared memory server knows where things stand."
CLAUDE_ASKS = (
    "Claude Code asks before it uses a tool of osiris for the first time: allow it. A session "
    "that was already open does not see osiris; start a new one. `claude -p` cannot ask, so it "
    'needs --allowedTools "mcp__osiris".')


def _connect_file(env: Env, tool: str) -> str:
    """The file connecting `tool` adds its entry to, in words, so nothing is written unseen."""
    if tool == "claude":
        return "Claude Code's user settings, through `claude mcp add` (one entry)"
    if tool == "crush":
        return f"{env.home}/.config/crush/crush.json (one entry, the rest of the file kept)"
    if tool == "codex":
        return f"{_codex_path(env)} (one table appended, the rest of the file kept)"
    return f"{_opencode_path(env)} (one entry, the rest of the file kept)"


def inspect(env: Env, *, mcp_port: int, console_port: int,
            offline: bool = False, profile: str = "core",
            register: Sequence[str] = ()) -> Report:
    """The checks, the plan and the mode. Reads, never writes."""
    rec = read_record(env)
    checks: list[Check] = []
    recorded = rec.get("ports")
    ours: set[object] = set(recorded) if isinstance(recorded, list) else set()

    def port(name: str, p: int) -> None:
        busy = env.port_busy(p)
        proc = {"memory server": "mcp", "console": "console"}.get(name)
        if busy and p in ours and proc and not rec.get("autostart") and not _ours(env, rec, proc):
            # the record says the port is ours, but the server setup started there is not
            # running: whatever listens now is somebody else's. It used to pass as "ours", and
            # the run ended in "the memory server did not answer" with no port named.
            checks.append(Check(
                f"port {p} ({name})", False,
                "something else is listening here, not the server setup started. Stop it "
                f"(`ss -ltnp | grep :{p}` names it), or run `./osiris setup --uninstall` and set "
                f"up again with --{'mcp' if proc == 'mcp' else 'console'}-port to choose "
                "another port", blocker=True))
        elif busy and p in ours:
            checks.append(Check(f"port {p} ({name})", True, "in use by the install setup made"))
        elif busy:
            checks.append(Check(f"port {p} ({name})", False,
                                "something else is listening here; pick another port "
                                f"(--{'mcp' if name == 'memory server' else 'console'}-port)"
                                if name in ("memory server", "console")
                                else "something else is listening here", blocker=True))
        else:
            checks.append(Check(f"port {p} ({name})", True, "free"))

    checks.append(Check("uv", env.which("uv") is not None,
                        "found" if env.which("uv") else
                        "uv is not installed: https://docs.astral.sh/uv/", blocker=True))
    linux = env.platform.startswith("linux")
    checks.append(Check("system", linux,
                        "Linux" if linux else
                        f"setup runs on Linux so far and this is {_system_name(env.platform)}; "
                        "install by hand with docs/INSTALL.md", blocker=True))
    has_docker = env.which("docker") is not None
    docker_ok = has_docker and env.docker_up()
    checks.append(Check("docker", docker_ok,
                        "running" if docker_ok else
                        "Docker is installed but not running; start it and run setup again"
                        if has_docker else
                        "Docker is not installed; setup starts the database in Docker and "
                        "nothing else yet. Install Docker, or install by hand with "
                        "docs/INSTALL.md using your own PostgreSQL and Redis", blocker=True))
    port("database", env.db_port)
    if env.worker:
        port("redis", env.redis_port)
    port("memory server", mcp_port)
    port("console", console_port)
    key_there = env.key.exists()
    foreign_project = (not rec) and docker_ok and env.project_exists(env.project)
    if foreign_project:
        checks.append(Check(
            f"docker project {env.project}", False,
            "Docker already holds containers or a data volume of this project (a stopped "
            "install keeps its data) and setup did not make them. Setup leaves them alone: "
            "pass another --project, and other --db-port and --redis-port, to install "
            "next to it", blocker=True))
    if (rec and rec.get("passwords") == "random" and docker_ok
            and not (_secrets_dir(env) / "postgres_password").exists()
            and env.project_exists(env.project)):
        checks.append(Check(
            "database password", False,
            f"setup made this install with a random database password kept in "
            f"{_secrets_dir(env)}/postgres_password, that file is gone and the data volume "
            "is still there: the password cannot be recovered and setup will not make a new "
            "one for a volume that holds records. Put the file back, or remove the project "
            f"({env.project}) and its volumes yourself if the data is not wanted.",
            blocker=True))
    if rec:
        mode = "repair"
    elif key_there or foreign_project:
        mode = "existing"
        if key_there:
            checks.append(Check("encryption key", False,
                                f"{env.key} already exists and setup did not make it. "
                                "Setup will not touch an Osiris it did not create.",
                                blocker=True))
    else:
        mode = "fresh"
    had = rec.get("registered")
    connected = had if isinstance(had, list) else []
    for tool in AGENT_PROGRAMS:
        found = env.which(tool) is not None
        checks.append(Check(tool, True, "connected by setup earlier" if tool in connected
                            else f"found, not connected yet (--{tool} connects it)" if found
                            else "not found, nothing to connect"))

    downloads: list[tuple[str, int]] = []
    if not (env.repo / ".venv").exists():
        small = bool(group_flags(env.worker, profile))
        downloads.append(("Python packages (uv sync)", SIZES_MB["small" if small else "packages"]))
    if not env.python312():
        downloads.append(("a Python 3.12 interpreter", SIZES_MB["python"]))
    if docker_ok:
        if not env.image_present("postgres:16"):
            downloads.append(("the postgres:16 image", SIZES_MB["postgres"]))
        if env.worker and not env.image_present("redis:7"):
            downloads.append(("the redis:7 image", SIZES_MB["redis"]))
    model_missing = not (env.home / ".cache" / "huggingface" / "hub" / MODEL_CACHE).exists()
    if model_missing and not offline and env.worker:
        downloads.append(("a search model, fetched by the worker on its first start",
                          SIZES_MB["model"]))
    if not env.worker:
        checks.append(Check("search", True,
                            "in a small install search works by words only (the worker that "
                            "builds the meaning index is not started; --with-worker adds it)"))
    if offline:
        checks.append(Check("offline", not downloads,
                            "no downloads needed" if not downloads else
                            "--offline given but downloads would be needed", blocker=True))
        if model_missing:
            checks.append(Check("search model", True,
                                "not on this machine; with --offline the worker does not fetch "
                                "it and search ranks without it"))
    steps = [
        "install the Python packages (uv sync) if missing",
        f"start PostgreSQL 16{' and Redis 7' if env.worker else ''} as the Docker project "
        f"{env.project} ({_compose_file(env)})",
        "make the encryption key if there is none",
        "apply the database migrations and seed the catalog",
        f"start the memory server (:{mcp_port}, the {profile} profile: "
        f"{'a short list of tools' if profile == 'core' else 'every tool'}), "
        f"{'the worker and ' if env.worker else ''}the console (:{console_port})",
        "record one first decision and read it back",
    ]
    writes = [
        f"{env.repo}/.venv (packages)",
        (f"Docker containers {env.project}-postgres-1, {env.project}-redis-1 and volumes "
         f"{env.project}_osiris-install-pgdata, {env.project}_osiris-install-redisdata "
         f"(ports {env.db_port} and {env.redis_port})") if env.worker else
        (f"Docker container {env.project}-postgres-1 and volume "
         f"{env.project}_osiris-install-pgdata (port {env.db_port})"),
        f"{env.key} (the encryption key, mode 600)",
        *([f"{_secrets_dir(env)}/ (random passwords for PostgreSQL"
           f"{' and Redis' if env.worker else ''}, readable only "
           f"by you, never printed) and {_install_env_path(env)} (how the osiris command "
           "finds this install, readable only by you)"] if env.passwords == "random" else []),
        f"{env.run_dir}/ (process ids and logs)",
        f"{env.record} (what setup made, so a second run and an uninstall know)",
    ]
    boot_rec = rec.get("autostart")
    if (env.worker and isinstance(boot_rec, dict) and boot_rec.get("kind") == "systemd"
            and not any("worker" in str(u) for u in boot_rec.get("units", []))):
        writes.append(f"a service file for the worker next to the other autostart files, "
                      f"started and enabled ({env.project}-worker.service)")
    register = [t for t in register if t not in connected]
    if "claude" in register:
        writes.append("Claude Code's user settings, through `claude mcp add` (one server entry)")
    if "crush" in register:
        writes.append(f"{env.home}/.config/crush/crush.json (one server entry, the rest of the "
                      "file kept)")
    if "codex" in register:
        writes.append(f"{_codex_path(env)} (one table appended, the rest of the file kept; "
                      "a longer-output line is advised, never written)")
    if "opencode" in register:
        writes.append(f"{_opencode_path(env)} (one server entry, the rest of the file kept)")
    return Report(checks, mode, steps, writes, downloads)


def render(rep: Report) -> str:
    out = ["osiris setup: checks", ""]
    for c in rep.checks:
        mark = "ok  " if c.ok else ("STOP" if c.blocker else "note")
        out.append(f"  [{mark}] {c.name}: {c.detail}")
    out.append("")
    if rep.mode == "existing":
        out.append("An Osiris that setup did not create is here. Setup stops and leaves it "
                   "alone.")
        return "\n".join(out)
    out.append({"fresh": "This is a first install.",
                "repair": "Setup made this install earlier; a second run repairs it."}[rep.mode])
    out.append("")
    out.append("Plan:")
    out += [f"  {i}. {s}" for i, s in enumerate(rep.steps, 1)]
    out.append("")
    out.append("It would write:")
    out += [f"  {w}" for w in rep.writes]
    out.append("")
    if rep.downloads:
        total = sum(mb for _, mb in rep.downloads)
        out.append(f"Downloads (about {total} MB, sizes are rounded):")
        out += [f"  about {mb} MB  {what}" for what, mb in rep.downloads]
    else:
        out.append("Downloads: none, everything needed is already on this machine.")
    return "\n".join(out)


# --- the doing ---------------------------------------------------------------------------

def _has_worker(rec: dict[str, object], asked: bool) -> bool:
    """Does this install run the background worker (and the Redis it needs)? Yes when asked for
    now, or when the record says so, or when the record is older than this choice and shows a
    worker (a `worker` process, or a made Redis): an upgrade never quietly drops what it had."""
    if asked or rec.get("worker") is True:
        return True
    if "worker" in rec:
        return False  # recorded as small
    procs = rec.get("processes")
    made = rec.get("made")
    return (isinstance(procs, dict) and "worker" in procs) or (
        isinstance(made, list) and any("worker" in str(m) or "redis" in str(m) for m in made))


def _compose_file(env: Env) -> str:
    return COMPOSE_SECURE if env.passwords == "random" else COMPOSE_FILE


def _secrets_dir(env: Env) -> Path:
    return env.state_dir / "secrets"


def _secret(env: Env, name: str) -> str:
    return (_secrets_dir(env) / name).read_text().strip()


def _make_secrets(env: Env) -> None:
    """Random passwords for PostgreSQL and Redis, made once, in files only the person can read.
    Never overwritten: PostgreSQL takes its password only when its data volume is first made,
    so a second run reuses these."""
    _private_dir(env.state_dir)
    _private_dir(_secrets_dir(env))
    for name in ("postgres_password", "redis_password"):
        path = _secrets_dir(env) / name
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(24))
    conf = _secrets_dir(env) / "redis.conf"
    if not conf.exists():
        fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"requirepass {_secret(env, 'redis_password')}\nappendonly yes\n"
                    "save 60 1\nbind * -::*\n")


def _db_url(env: Env) -> str:
    pw = _secret(env, "postgres_password") if env.passwords == "random" else "osiris"
    return f"postgresql://osiris:{pw}@127.0.0.1:{env.db_port}/osiris"


def _redis_url(env: Env) -> str:
    if not env.worker:
        return ""  # no Redis in a small install: an empty address means no queue
    auth = f":{_secret(env, 'redis_password')}@" if env.passwords == "random" else ""
    return f"redis://{auth}127.0.0.1:{env.redis_port}/0"


def _install_env_path(env: Env) -> Path:
    return env.home / ".config" / "osiris" / "install.env"


def _write_boot_env_changed(env: Env, mcp_port: int) -> bool:
    """Write install.env before the services start (they read it); True if it changed."""
    if env.passwords != "random":
        return False
    before = _install_env_path(env).read_bytes() if _install_env_path(env).exists() else None
    _write_install_env(env, mcp_port)
    return before != _install_env_path(env).read_bytes()


def _write_install_env(env: Env, mcp_port: int) -> None:
    """The file the osiris command reads to find THIS install, so nothing has to be exported
    and no password is printed. Only the person can read it."""
    _atomic_write(_install_env_path(env), (
        f"DATABASE_URL={_db_url(env)}\nREDIS_URL={_redis_url(env)}\n"
        f"OSIRIS_MCP_PORT={mcp_port}\n"), 0o600)


def _env_for(env: Env, mcp_port: int, offline: bool = False) -> dict[str, str]:
    e = dict(os.environ)
    e.update({
        "HOME": str(env.home),
        "DATABASE_URL": _db_url(env),
        "REDIS_URL": _redis_url(env),
        "OSIRIS_MCP_PORT": str(mcp_port),
        "OSIRIS_DB_PORT": str(env.db_port),
        "OSIRIS_REDIS_PORT": str(env.redis_port),
    })
    if not env.worker:
        e.pop("OSIRIS_REDIS_PORT")
    if offline:
        e["HF_HUB_OFFLINE"] = "1"
    return e


def _atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    """Write to a temporary file beside `path`, then rename over it: a crash leaves the old
    file or the new one, never half of either. Keeps the old file's mode."""
    path = path.resolve()  # a link (dotfiles kept elsewhere) stays a link; its target changes
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    tmp = path.with_name(path.name + ".osiris-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _save(env: Env, rec: dict[str, object]) -> None:
    _private_dir(env.state_dir)
    _atomic_write(env.record, json.dumps(
        {k: v for k, v in rec.items() if k != "_refused"}, indent=1), 0o600)


def _ident(pid: int) -> str | None:
    """Start time and command line of process `pid`, or None if there is none. A process
    number alone proves nothing after a reboot: another program can hold the same number."""
    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text()
        start = stat_line.rsplit(")", 1)[1].split()[19]
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
        return f"{start}|{cmdline.strip()}"
    except (OSError, IndexError):
        pass
    try:  # no /proc (macOS)
        out = subprocess.run(["ps", "-o", "lstart=,command=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or None if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _spawn(cmd: Sequence[str], env: dict[str, str], cwd: Path, log: Path) -> int:
    with os.fdopen(_private_file(log, os.O_WRONLY | os.O_APPEND), "ab") as out:
        proc = subprocess.Popen(list(cmd), cwd=cwd, env=env, stdout=out, stderr=out,
                                start_new_session=True)
    return proc.pid


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        pass


def _ours(env: Env, rec: dict[str, object], name: str) -> bool:
    """Is process `name` of this install running right now: the recorded number AND the
    recorded start time and command line must still match."""
    procs = rec.get("processes")
    entry = procs.get(name) if isinstance(procs, dict) else None
    if not isinstance(entry, dict):
        return False
    pid, ident = entry.get("pid"), entry.get("ident")
    return isinstance(pid, int) and ident is not None and env.ident(pid) == ident


def _wait_http(url: str, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            urllib.request.urlopen(url, timeout=2)  # noqa: S310
            return True
        except urllib.error.HTTPError:
            return True  # the endpoint answered; a 406 on /mcp is the healthy answer
        except Exception:  # noqa: BLE001
            time.sleep(1)
    return False


def _real_password_move(env: Env, say: Callable[[str], None]) -> bool:
    """The install is moved off the public password by src/secrets_move.py; False when it was not
    (the install then goes on exactly as before)."""
    from src import secrets_move as sm

    sp = sm.SetupPlan(
        project=env.project, repo=env.repo, state_dir=env.state_dir,
        install_env=_install_env_path(env), record=env.record,
        db_port=str(env.db_port), redis_port=str(env.redis_port), worker=env.worker)
    boot = (read_record(env) or {}).get("autostart")
    if isinstance(boot, dict) and boot.get("kind") == "systemd":
        sp.units = [Path(str(f)) for f in boot.get("files", []) if str(f).endswith(".service")]
        sp.services = [str(u) for u in boot.get("units", []) if str(u).endswith(".service")]
    ops = sm.real_ops()
    ops.say = say
    if not sm.setup_needed(sp, ops):
        return False
    ok, sentence = sm.move_setup(sp, ops)
    say(sentence)
    return ok


def group_flags(worker: bool, profile: str) -> list[str]:
    """The uv flags that keep a small install small. An install with a background worker, or
    the full tool set, names the `full` group; every other `uv run` leaves out the developer
    tools (88 MB) so that nothing we run adds them back. ./osiris applies the same rule."""
    return ["--group", "full"] if worker or profile == "full" else ["--no-default-groups"]


PROCESSES = ("mcp", "worker", "console")  # a small install starts all of these but "worker"


def processes_of(env: Env) -> tuple[str, ...]:
    return PROCESSES if env.worker else tuple(p for p in PROCESSES if p != "worker")
UNKNOWN = "?"  # alembic could not be asked: never the same thing as an empty database
KEEP_COPIES = 3        # of the copies a person asked for (and the one an uninstall makes)
KEEP_BEFORE = 2        # of those made before an upgrade, and of those made before a restore


def _prune_copies(folder: Path, spare: Path | None) -> None:
    """Keep the newest few of each kind, and always `spare` (the copy being put back)."""
    copies = sorted(folder.glob("osiris-*.dump"))
    restores = [p for p in copies if "-before-restore" in p.name]
    upgrades = [p for p in copies if "-before-" in p.name and p not in restores]
    asked = [p for p in copies if "-before-" not in p.name]
    for stale in (restores[:-KEEP_BEFORE] + upgrades[:-KEEP_BEFORE] + asked[:-KEEP_COPIES]):
        if spare is None or stale.resolve() != spare:
            stale.unlink(missing_ok=True)
            stale.with_name(stale.name + ".json").unlink(missing_ok=True)


def backup_database(env: Env, say: Callable[[str], None] = print, tag: str = "",
                    spare: Path | None = None, prune: bool = True) -> Path | None:
    """A copy of the database in setup's own data folder, with its size, checksum and what it
    holds in a note beside it. None when it could not be made (nothing half-written is left)."""
    import datetime as dt

    from src import installer_restore

    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")
    path = env.state_dir / "copies" / f"osiris-{stamp}{('-' + tag) if tag else ''}.dump"
    _private_dir(env.state_dir)
    _private_dir(path.parent)
    say(f"  ... copying the database to {path}")
    held = installer_restore.look(env, installer_restore.LIVE)
    if not env.dump(env.project, path):
        return None
    installer_restore.write_note(path, held)
    # one small file anything can read to know a copy exists and when it was made
    _atomic_write(env.state_dir / "last_copy.json", json.dumps({
        "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "path": str(path),
        "bytes": path.stat().st_size,
        "kind": f"before-{tag.removeprefix('before-')}" if tag else "manual"}, indent=1), 0o600)
    if prune:
        _prune_copies(path.parent, spare)
    return path


def restore_hint(path: Path) -> str:
    return f"./osiris setup --restore {shlex.quote(str(path))}"


def seed_command(profile: str) -> list[str]:
    """The design papers (a Reference each, in the project "osiris") are ours, not a newcomer's
    records: the short list of tools cannot consult them and search would hand them over as the
    person's own, so only a full install seeds them."""
    return ["python", "-m", "src.init", "--quiet"] + (
        ["--compositions-only"] if profile == "core" else [])


def backup(env: Env, say: Callable[[str], None] = print) -> int:
    """`osiris setup --backup`: one copy of the records, and how to put it back."""
    rec = read_record(env)
    if not rec:
        say("Setup has not made an install here; nothing to copy.")
        return 2
    path = backup_database(env, say)
    if path is None:
        say("The copy could not be made (is the database container running? "
            "`./osiris setup --yes` starts it).")
        return 1
    say(f"Copy written: {path}  (the newest {KEEP_COPIES} are kept)")
    say("To put it back in place of what is in the database then:")
    say(f"  {restore_hint(path)}")
    say(f"The copy does not hold the encryption key. Keep {env.key} somewhere else too: "
        "without it the stored session transcripts in a restored copy cannot be read.")
    return 0


def backup_status(env: Env, say: Callable[[str], None] = print) -> int:
    """`osiris setup --backup-status`: is there a copy of the records, and how old is it.
    Exit 0 when there is one, 1 when there is none (so a console or a script can ask)."""
    import time as _t

    from src.orchestrator.disk_warning import current as disk_warning

    if (low := disk_warning()) is not None:
        say(low)            # a copy needs room too: said before anything else
    copies = sorted((env.state_dir / "copies").glob("osiris-*.dump"))
    if not copies:
        say("No copy of your records exists yet. Make one: ./osiris setup --backup")
        return 1
    newest = copies[-1]
    days = (_t.time() - newest.stat().st_mtime) / 86400
    say(f"Newest copy: {newest} ({days:.1f} days old); {len(copies)} kept.")
    return 0


def _stop_all(env: Env, rec: dict[str, object], say: Callable[[str], None]) -> int:
    """Stop the processes of this install that are still the processes setup started."""
    stopped = 0
    procs = rec.get("processes")
    if isinstance(procs, dict):
        for name in PROCESSES:
            entry = procs.get(name)
            if isinstance(entry, dict) and _ours(env, rec, name):
                pid = entry.get("pid")
                if isinstance(pid, int):
                    env.kill_group(pid)
                    say(f"  stopped {name}")
                    stopped += 1
    return stopped


def apply(env: Env, rep: Report, *, mcp_port: int, console_port: int, offline: bool,
          register: Sequence[str], profile: str = "core", suggest: Sequence[str] = (),
          say: Callable[[str], None] = print) -> int:
    """Do the plan. The record is written BEFORE the first thing is made and updated as each
    thing is made, so a run that stops half way is repaired by the next run, never mistaken
    for a foreign install. Each step is safe to repeat. Returns a process exit code."""
    if env.passwords != "random" and env.password_move is not None:
        # an install made before random passwords gets its own, once, with a way back
        if env.password_move(env, say):
            env.passwords = "random"
    if env.passwords == "random":
        _make_secrets(env)
    e = _env_for(env, mcp_port, offline)
    e["OSIRIS_SECRETS_DIR"] = str(_secrets_dir(env))
    rec = read_record(env) or {}
    gflags = group_flags(env.worker, profile)
    uv = ["uv", "run", *gflags] + (["--offline"] if offline else [])
    rec.update({"state": "started", "project": env.project, "db_port": env.db_port,
                "redis_port": env.redis_port, "worker": env.worker,
                "ports": ([env.db_port, env.redis_port, mcp_port, console_port] if env.worker
                          else [env.db_port, mcp_port, console_port]),
                "compose": _compose_file(env), "passwords": env.passwords, "key": str(env.key),
                "mcp_port": mcp_port,
                "console_port": console_port,
                "profile": profile})
    made_raw = rec.get("made")
    made: list[str] = [str(m) for m in made_raw] if isinstance(made_raw, list) else []
    rec["made"] = made
    _save(env, rec)

    def mark(what: str) -> None:
        if what not in made:
            made.append(what)
        _save(env, rec)

    def step(label: str, cmd: Sequence[str], log: Path | None = None) -> bool:
        """Run one step. With `log`, what it prints goes to that file and only its last lines are
        shown, and only if it fails."""
        say(f"  ... {label}")
        if log is not None:
            _private_dir(log.parent)
            log.write_bytes(b"")
        quiet = {**e, QUIET_LOG: str(log)} if log is not None else e
        if env.execute(cmd, quiet) != 0:
            if log is not None:
                lines = log.read_text(errors="replace").splitlines()
                tail = [ln for ln in lines if ln.strip()][-12:]
                say("  The last lines it printed:")
                for ln in tail:
                    say(f"    {ln}")
                say(f"  The whole of it is in {log}")
            say(f"  FAILED: {label}. Nothing after it was run; fix that and run setup again, "
                "it picks up where this stopped.")
            return False
        return True

    if not (env.repo / ".venv").exists() or (env.worker and "packages-full" not in made):
        # a small install syncs without the developer tools; one with a worker gets the whole
        # default set (and keeps it: the launcher and the services then ask for the same)
        if not step("installing packages",
                    ["uv", "sync", *gflags] + (["--offline"] if offline else [])):
            return 1
        mark("packages-full" if env.worker else "packages")
    compose = ["docker", "compose", "-p", env.project, "-f", str(env.repo / _compose_file(env)),
               "up", "-d", "--wait", *(["postgres", "redis"] if env.worker else ["postgres"])]
    if not step("starting PostgreSQL and Redis" if env.worker else "starting PostgreSQL",
                compose):
        return 1
    if not env.db_ready(e["DATABASE_URL"], 60):
        say("  FAILED: the database did not start taking connections; see "
            f"`docker logs {env.project}-postgres-1`")
        return 1
    mark("containers")
    if not env.key.exists():
        if not step("making the encryption key",
                    uv + ["osiris", "soul-key", "init", "--backend", "file", "--quiet"]):
            return 1
        mark("key")
    rev = env.revision()
    previous_rev = rec.get("revision")
    code_changed = bool(previous_rev) and previous_rev != rev
    current, head = env.migration_state(uv, e)
    if current not in (None, UNKNOWN) and not env.known_revision(str(current)):
        say(f"  FAILED: the database is at migration {current}, which this version of the "
            "code does not know: the code is older than the database (a version was gone "
            "back to). Update the code, or put back a copy made before; nothing was changed.")
        return 1
    unknown = current == UNKNOWN or head in (None, UNKNOWN)
    # a database that setup migrated before has records even if its version cannot be read
    held_before = "migrations" in made
    pending = unknown or current != head
    holds_records = current not in (None,) or held_before
    boot = rec.get("autostart")
    by_systemd = isinstance(boot, dict) and boot.get("kind") == "systemd"
    if by_systemd:
        from src import installer_boot

        installer_boot.sync_units(env, rec, say, offline)  # a worker asked for later: its unit
        boot = rec.get("autostart")
    boot_units = [str(u) for u in boot.get("units", [])] if isinstance(boot, dict) else []
    if pending or code_changed:
        # stop first: whatever is written between the copy and the stop would be missing
        if by_systemd:
            env.execute(["systemctl", "--user", "stop", "--", *boot_units], e)
        if _stop_all(env, rec, say):
            say("  ... the servers ran the old code; stopped, so the copy is complete, and "
                "they start again on the new code below")
    copy: Path | None = None
    if pending and holds_records:  # records may exist: copy them first, or stop here
        tag = head if head not in (None, UNKNOWN) else "new"
        copy = backup_database(env, say, tag=f"before-{tag}")
        if copy is None:
            say("  FAILED: the copy before migrating could not be made"
                + (" (and the database version could not be read)" if unknown else "")
                + ", so nothing was migrated and nothing was changed.")
            return 1
        rec["last_copy"] = str(copy)
        _save(env, rec)
    before = current if current not in (None, UNKNOWN) else "none known"
    steps = migration_steps(env, current)
    if not step(f"preparing the database ({steps} steps)" if steps else "checking the database",
                uv + ["alembic", "upgrade", "head"], log=env.run_dir / "migrate.log"):
        say("  The database changes of one upgrade run in one transaction, so a failed run "
            f"leaves the database at the revision it had before ({before}). "
            "The servers are stopped. Fix the cause and run setup again; until then the code you "
            "had before runs on the database as it is" + (
                f", and with that code the copy from before can be put back: {restore_hint(copy)}"
                if copy else "") + ".")
        return 1
    if pending and current not in (None, UNKNOWN):
        say(f"  ... migrated {current} -> {head}")
    mark("migrations")
    if "seed" not in made or pending or code_changed:
        if not step("seeding the catalog", uv + seed_command(profile)):
            return 1
        mark("seed")
    _private_dir(env.run_dir)
    cmds = {
        "mcp": (uv + ["python", "-m", "src.mcp_server"],
                {"OSIRIS_MCP_TRANSPORT": "streamable-http", "OSIRIS_MCP_PROFILE": profile}),
        "worker": (uv + ["arq", "src.workers.arq_worker.WorkerSettings"], {}),
        "console": (uv + ["uvicorn", "--factory", "src.api.app:create_app", "--loop", "asyncio",
                          "--host", "127.0.0.1", "--port", str(console_port)], {}),
    }
    procs_raw = rec.get("processes")
    procs: dict[str, object] = dict(procs_raw) if isinstance(procs_raw, dict) else {}
    rec["processes"] = procs
    if by_systemd:  # the services start them; setup starts no process of its own
        say("  ... starting the services (autostart is on)")
        address_changed = _write_boot_env_changed(env, mcp_port)
        if address_changed:
            say("  ... the install's address file changed; the services restart")
        action = "restart" if (pending or code_changed or address_changed) else "start"
        if env.execute(["systemctl", "--user", action, "--", *boot_units], e) != 0:
            say("  FAILED: systemctl could not start the services; see "
                f"`journalctl --user -u {boot_units[0]}`")
            return 1
    for name in ([] if by_systemd else processes_of(env)):
        if _ours(env, rec, name):
            say(f"  ... {name} already running")
            continue
        say(f"  ... starting {name}")
        cmd, extra = cmds[name]
        pid = env.spawn(cmd, {**e, **extra}, env.repo, env.run_dir / f"{name}.log")
        procs[name] = {"pid": pid, "ident": env.ident(pid)}
        _save(env, rec)
    if not env.wait_http(f"http://127.0.0.1:{mcp_port}/mcp", 90):
        say(f"  FAILED: the memory server did not answer; see {env.run_dir}/mcp.log")
        return 1
    if not env.wait_http(f"http://127.0.0.1:{console_port}/health", 90):
        say(f"  FAILED: the console did not answer; see {env.run_dir}/console.log")
        return 1
    time.sleep(env.settle_secs)
    for name in ([] if by_systemd else processes_of(env)):
        if not _ours(env, rec, name):
            say(f"  FAILED: {name} stopped right after it started; see {env.run_dir}/{name}.log")
            return 1
    rec["revision"] = rev
    mark("processes")
    if env.passwords == "random":
        _write_install_env(env, mcp_port)
    if not rec.get("decision"):
        if not step("recording a first decision", uv + [
                "osiris", "decide", "Setup: Osiris is installed and can remember",
                "--kind", "choice",
                "--rationale", "the first decision, written by osiris setup",
                "--repo", "first-project", "--actor", "agent:setup"]):
            return 1
        rec["decision"] = True
        mark("decision")
    if not step("reading it back", uv + ["osiris", "search", "installed and can remember"]):
        return 1
    rec["registered"] = register_tools(env, register, mcp_port, say)
    noted = read_record(env).get("edited")     # what register_tools noted in the file
    if noted:
        rec["edited"] = noted
    rec["state"] = "done"
    _save(env, rec)
    say("")
    if env.passwords == "random":
        say("Done. The osiris command finds this install by itself: it reads "
            f"{_install_env_path(env)}, which only you can read. The database"
            f"{' and Redis have their' if env.worker else ' has its'} "
            "own random password, kept in files only you can read.")
    else:
        say("Done. In every shell where you use the osiris command, set:")
        say(f"  export DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:{env.db_port}/osiris")
        if env.worker:
            say(f"  export REDIS_URL=redis://127.0.0.1:{env.redis_port}/0")
        say(f"  export OSIRIS_MCP_PORT={mcp_port}")
    say(f"Console: http://127.0.0.1:{console_port}/ui/")
    say("")
    if isinstance(rec.get("autostart"), dict):
        say("Autostart is on: after a restart of the computer the servers start by themselves. "
            "Turn it off with `./osiris setup --no-autostart`.")
    else:
        say("After a restart of the computer nothing starts by itself: run "
            "`./osiris setup --yes` again. It only starts what stopped, about twenty "
            "seconds.")
    say("To stop the servers: `./osiris setup --stop`.")
    say("To keep a copy of your records: `./osiris setup --backup` (it also says how to "
        f"put one back; keep {env.key} somewhere else too, the copy does not hold it).")
    say("After you pull new code, run `./osiris setup --yes` again: it copies the "
        "database first, migrates, and restarts the servers on the new code.")
    if suggest:
        flags = " ".join(f"--{t}" for t in suggest)
        say("")
        say(f"Not connected yet: {', '.join(suggest)} (found on this computer). To connect "
            f"them, with a list of what it changes first: ./osiris setup --yes {flags}")
    return 0


def adopt_record(env: Env, rec: dict[str, object]) -> None:
    """Take the install's own names from its record: the Docker project, the ports, the kind of
    passwords and whether it has a worker. Every command that acts on an existing install starts
    here, so none can name or touch another one by the defaults of the command line."""
    for key, attr in (("project", "project"), ("db_port", "db_port"),
                      ("redis_port", "redis_port")):
        if rec.get(key):
            setattr(env, attr, rec[key])
    env.passwords = str(rec.get("passwords", "default"))
    env.worker = _has_worker(rec, False)


def stop(env: Env, say: Callable[[str], None] = print) -> int:
    """Stop the processes setup started, each only if it is still the process setup started
    (same number, start time and command line). Containers and data are left alone."""
    rec = read_record(env)
    if not rec or not (isinstance(rec.get("processes"), dict) or rec.get("autostart")):
        say("Setup has not started anything here; nothing to stop.")
        return 0
    say_refused(rec, say)
    adopt_record(env, rec)
    boot = rec.get("autostart")
    if isinstance(boot, dict) and boot.get("kind") == "systemd" and boot.get("units"):
        units = [str(u) for u in boot.get("units", [])]
        if env.execute(["systemctl", "--user", "stop", "--", *units], dict(os.environ)) != 0:
            say(f"  FAILED: `systemctl --user stop {' '.join(units)}`. The services may still "
                "be running; look with `systemctl --user status`.")
            return 1
        say("  stopped the services (they start again at the next login or boot while "
            "autostart is on; `./osiris setup --no-autostart` turns that off)")
    elif not _stop_all(env, rec, say):
        say("  nothing of setup's is running (a number that now belongs to something else is "
            "left alone)")
    needs = (f" (it needs OSIRIS_SECRETS_DIR={_secrets_dir(env)} in its environment)"
             if env.passwords == "random" else "")
    say(f"The database{' and Redis keep' if env.worker else ' keeps'} running and "
        f"{'keep' if env.worker else 'keeps'} your data: "
        f"`docker compose -p {env.project} -f {env.repo / _compose_file(env)} stop` "
        f"stops them{needs}.")
    return 0


def _claude_user_has_osiris(home: Path) -> bool:
    """Whether Claude Code's own user settings already hold an `osiris` server. Read from the
    file, not asked of `claude mcp get`, which also answers for a project's .mcp.json (every
    clone of this repo carries one) and would hide a missing user-level entry."""
    try:
        data = json.loads((home / ".claude.json").read_text())
    except (OSError, ValueError):
        return False
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return isinstance(servers, dict) and "osiris" in servers


def codex_path(home: Path) -> Path:
    codex_home = os.environ.get("CODEX_HOME")
    return (Path(codex_home) if codex_home else home / ".codex") / "config.toml"


def opencode_path(home: Path) -> Path:
    base = home / ".config" / "opencode"
    for name in ("opencode.json", "opencode.jsonc"):
        if (base / name).exists():
            return base / name
    return base / "opencode.json"


def _codex_path(env: Env) -> Path:
    return codex_path(env.home)


def _opencode_path(env: Env) -> Path:
    return opencode_path(env.home)


def claude_add_command(url: str) -> list[str]:
    """The command that connects Claude Code: the one setup runs, and the console shows."""
    return ["claude", "mcp", "add", "--scope", "user", "--transport", "http",
            "osiris", url, "--header", "X-Osiris-Job: ${CLAUDE_JOB_DIR}"]


def crush_entry(url: str) -> dict[str, str]:
    return {"type": "http", "url": url}


def connect_lines(url: str, home: Path | None = None) -> list[dict[str, str]]:
    """One way to connect each program, as text to copy, made from the helpers setup writes with:
    what the console's first-day page shows is what `osiris setup` would add."""
    home = home or Path.home()
    return [
        {"program": "Claude Code", "where": "In a terminal:",
         "text": " ".join(
             f"'{a}'" if " " in a or "$" in a else a for a in claude_add_command(url))},
        {"program": "Crush", "where": f"Add to {home / '.config' / 'crush' / 'crush.json'}:",
         "text": json.dumps({"mcp": {"osiris": crush_entry(url)}}, indent=2)},
        {"program": "OpenCode", "where": f"Add to {opencode_path(home)}:",
         "text": json.dumps({"mcp": {"osiris": opencode_entry(url)}}, indent=2)},
        {"program": "Codex", "where": f"Add to {codex_path(home)}:",
         "text": codex_entry_text(url).rstrip("\n")},
    ]


CODEX_ADVICE = (
    "Advice for Codex, not changed for you: Codex keeps about 12,000 characters of a tool's "
    "answer and cuts out the middle, so a long orient can lose the handoff. One line at the "
    "TOP of {path}, above every [...] line, lifts that: tool_output_token_limit = 40000. "
    "Codex also asks before each tool call; to let a memory tool run without asking, add "
    '[mcp_servers.osiris.tools.<tool>] with approval_mode = "approve" for it.')


def codex_entry_text(url: str) -> str:
    """What setup writes into Codex's config.toml for this server (one table)."""
    return f'[mcp_servers.osiris]\nurl = "{url}"\n'


def opencode_entry(url: str) -> dict[str, str]:
    """What setup writes under "mcp" -> "osiris" in OpenCode's config."""
    return {"type": "remote", "url": url}


def _register_codex(env: Env, url: str, say: Callable[[str], None]) -> bool:
    import tomllib

    path = _codex_path(env)
    block = codex_entry_text(url)
    try:
        text = path.read_text() if path.exists() else ""
        cfg = tomllib.loads(text) if text.strip() else {}
        servers = cfg.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise ValueError("mcp_servers is not a table")
        say(CODEX_ADVICE.format(path=path) if int(cfg.get("tool_output_token_limit", 0) or 0)
            < 40000 else "  ... Codex already lifts the tool-output limit")
        if "osiris" in servers:
            say("  ... Codex already has an 'osiris' server that setup did not make; left alone")
            return False
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        say(f"  ... adding to {path}:")
        for line in block.splitlines():
            say(f"        {line}")
        from src import installer_boot

        before = path.read_bytes() if path.exists() else None
        _atomic_write(path, text + sep + block)
        installer_boot.note_edit(env, "codex", path, before)
        return True
    except (OSError, ValueError):  # tomllib.TOMLDecodeError is a ValueError
        say(f"  ... could not safely edit {path}; left untouched. Add this at its end by hand:")
        for line in block.splitlines():
            say(f"        {line}")
        return False


def _register_opencode(env: Env, url: str, say: Callable[[str], None]) -> bool:
    path = _opencode_path(env)
    entry = opencode_entry(url)
    hand = (f'  ... could not safely edit {path}; left untouched. Add under "mcp" by hand: '
            f'"osiris": {json.dumps(entry)}')
    try:
        cfg = load_json_strict(path.read_text()) if path.exists() else {
            "$schema": "https://opencode.ai/config.json"}
        if not isinstance(cfg, dict):
            raise ValueError("not an object")
        servers = cfg.setdefault("mcp", {})
        if not isinstance(servers, dict):
            raise ValueError("mcp is not an object")
        if "osiris" in servers:
            say("  ... OpenCode already has an 'osiris' server that setup did not make; "
                "left alone")
            return False
        servers["osiris"] = entry
        say(f'  ... adding to {path}, under "mcp": "osiris": {json.dumps(entry)}')
        from src import installer_boot

        before = path.read_bytes() if path.exists() else None
        _atomic_write(path, json.dumps(cfg, indent=2) + "\n")
        installer_boot.note_edit(env, "opencode", path, before)
        return True
    except (OSError, ValueError):  # a file with comments is not plain JSON: never rewrite it
        say(hand)
        return False


def _no_double_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"the key {key!r} stands twice")
        out[key] = value
    return out


def load_json_strict(text: str) -> object:
    """json.loads that refuses a key standing twice: reading keeps only the last, and a file
    written back from that would silently lose the first."""
    return json.loads(text, object_pairs_hook=_no_double_keys)


def _entry_present(env: Env, tool: str) -> bool:
    """Is there an `osiris` entry in the program's own file right now? A file that cannot be read
    (comments in it, half written) says nothing, and then the record stands."""
    import tomllib

    try:
        if tool == "claude":
            return _claude_user_has_osiris(env.home)
        if tool == "codex":
            data = tomllib.loads(_codex_path(env).read_text())
            return "osiris" in (data.get("mcp_servers") or {})
        path = (env.home / ".config" / "crush" / "crush.json") if tool == "crush" \
            else _opencode_path(env)
        servers = json.loads(path.read_text()).get("mcp")
        return isinstance(servers, dict) and "osiris" in servers
    except FileNotFoundError:
        return False
    except (OSError, ValueError, AttributeError):
        return True


def register_tools(env: Env, picked: Sequence[str], mcp_port: int,
                   say: Callable[[str], None] = print) -> list[str]:
    """Register with the agent tools the person picked. Never replaces an `osiris` entry that
    setup did not make; says so and skips it."""
    url = f"http://127.0.0.1:{mcp_port}/mcp"
    mine = read_record(env).get("registered")
    mine = mine if isinstance(mine, list) else []
    made: list[str] = list(mine)
    for tool in picked:
        if tool in made and not _entry_present(env, tool):
            # the record says it was connected, but the entry is gone (taken out by hand, or by
            # the program): connecting again must add it again, not trust the record
            made.remove(tool)
            say(f"  ... {tool}: the entry setup added earlier is not there any more; adding it")
    if "claude" in picked and "claude" not in made:
        e = _env_for(env, mcp_port)
        if _claude_user_has_osiris(env.home):
            say("  ... Claude Code already has an 'osiris' entry that setup did not make; "
                "left alone")
        else:
            from src import installer_boot

            claude_path = env.home / ".claude.json"
            rc = env.execute(claude_add_command(url), e)
            if rc == 0:
                installer_boot.note_edit(env, "claude", claude_path, None, keep_copy=False)
                made.append("claude")
                say("  ... registered with Claude Code")
    if "crush" in picked and "crush" not in made:
        path = env.home / ".config" / "crush" / "crush.json"
        try:
            cfg = load_json_strict(path.read_text()) if path.exists() else {}
            if not isinstance(cfg, dict):
                raise ValueError("not an object")
            servers = cfg.setdefault("mcp", {})
            if "osiris" in servers:
                say("  ... Crush already has an 'osiris' entry that setup did not make; "
                    "left alone")
            else:
                servers["osiris"] = crush_entry(url)
                from src import installer_boot

                before = path.read_bytes() if path.exists() else None
                _atomic_write(path, json.dumps(cfg, indent=2))
                installer_boot.note_edit(env, "crush", path, before)
                made.append("crush")
                say("  ... registered with Crush")
        except (OSError, ValueError, AttributeError):
            say(f"  ... could not safely edit {path}; left untouched. Add this to its 'mcp' "
                f'section by hand: "osiris": {{"type": "http", "url": "{url}"}}')
    if "codex" in picked and "codex" not in made and _register_codex(env, url, say):
        made.append("codex")
        say("  ... registered with Codex")
    if "opencode" in picked and "opencode" not in made and _register_opencode(env, url, say):
        made.append("opencode")
        say("  ... registered with OpenCode")
    return made


def _say(line: str) -> None:
    """Setup's own line, flushed at once: through a pipe it would otherwise come after the
    output of the programs it runs (alembic, the search), out of order."""
    print(line, flush=True)


def _take_run_lock(env: Env) -> int | None:
    """One setup at a time per person and computer. Two of them write the same record and the same
    files and one crashes half way (seen: two terminals at once, a traceback in the middle of the
    record). The lock is the operating system's, so it goes when the process does, Ctrl+C included.
    Returns the open file, or None when another setup holds it."""
    import fcntl

    # one fixed place, whatever TMPDIR or XDG_RUNTIME_DIR say: they differ between a terminal, a
    # service and cron, and two places are two locks. Not in setup's state folder: a run that
    # stops at its checks must leave that folder uncreated
    folder = env.home / ".cache"
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(folder / "osiris-setup.lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError:
        return os.open(os.devnull, os.O_RDONLY)   # no lock can be had: setup itself still works
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def main(**kw: Any) -> int:
    """`osiris setup`. Everything that changes something takes the one-at-a-time lock first."""
    say: Callable[[str], None] = kw.get("say") or _say
    kw["say"] = say
    env = kw.get("env")
    if env is None:
        repo = Path(__file__).resolve().parent.parent
        env = kw["env"] = Env(
            home=Path.home(), repo=repo, revision=lambda: _fingerprint(repo),
            password_move=_real_password_move,
            known_revision=lambda rev: any((repo / "alembic" / "versions").glob(f"{rev}_*")))
    fd: int | None = None
    if not (kw.get("check") or kw.get("backup_check")):
        fd = _take_run_lock(env)
        if fd is None:
            say("Another `./osiris setup` is running on this computer right now. Wait for it "
                "to finish (or press Ctrl+C in its terminal), then run this again; two at once "
                "would write the same files.")
            return 2
    try:
        return _one_act(**kw)
    finally:
        if fd is not None:
            os.close(fd)


def _one_act(*, check: bool, yes: bool, offline: bool, mcp_port: int, console_port: int,
         register: Sequence[str], profile: str | None = None, stop_servers: bool = False,
         project: str | None = None, db_port: int | None = None, redis_port: int | None = None,
         backup_db: bool = False, backup_check: bool = False, restore: str | None = None,
         with_worker: bool = False,
         autostart: bool = False,
         no_autostart: bool = False, uninstall: bool = False,
         delete_data: str | None = None, interactive: bool | None = None, env: Env | None = None,
         accept_code: bool = False,
         ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> int:
    """`osiris setup`. Every question comes before the first change, so a question nobody can
    answer (no terminal, end of input) ends it with nothing changed."""
    acts = [flag for flag, on in (
        ("--restore", restore is not None), ("--backup", backup_db),
        ("--backup-status", backup_check), ("--stop", stop_servers),
        ("--uninstall", uninstall), ("--autostart", autostart),
        ("--no-autostart", no_autostart)) if on]
    if len(acts) > 1:
        say(f"Setup does one of these at a time: {' or '.join(acts)}. Nothing was changed.")
        return 2
    try:
        return _main(
            check=check, yes=yes, offline=offline, mcp_port=mcp_port, console_port=console_port,
            register=register, profile=profile, stop_servers=stop_servers, project=project,
            db_port=db_port, redis_port=redis_port, backup_db=backup_db,
            backup_check=backup_check, restore=restore, with_worker=with_worker,
            autostart=autostart, no_autostart=no_autostart, uninstall=uninstall,
            delete_data=delete_data, interactive=interactive, env=env, accept_code=accept_code,
            ask=ask, say=say)
    except EOFError:
        say("")
        say("Nothing was changed. Add --yes to go on without a terminal.")
        return 1


def _main(*, check: bool, yes: bool, offline: bool, mcp_port: int, console_port: int,
          register: Sequence[str], profile: str | None, stop_servers: bool,
          project: str | None, db_port: int | None, redis_port: int | None,
          backup_db: bool, backup_check: bool, restore: str | None, with_worker: bool,
          autostart: bool, no_autostart: bool, uninstall: bool, delete_data: str | None,
          interactive: bool | None, env: Env | None, accept_code: bool,
          ask: Callable[[str], str], say: Callable[[str], None]) -> int:
    if env is None:
        repo = Path(__file__).resolve().parent.parent
        env = Env(home=Path.home(), repo=repo, revision=lambda: _fingerprint(repo),
                  password_move=_real_password_move,
                  known_revision=lambda rev: any((repo / "alembic" / "versions").glob(f"{rev}_*")))
    if stop_servers:
        return stop(env, say)
    rec = read_record(env)
    # a new install gets its own passwords; one made before keeps working as it is
    env.passwords = str(rec.get("passwords", "default")) if rec else "random"
    env.worker = _has_worker(rec, with_worker)
    if rec and (autostart or no_autostart or uninstall or backup_check):
        adopt_record(env, rec)
    if autostart or no_autostart or uninstall:
        from src import installer_boot

        if no_autostart:
            return installer_boot.disable_autostart(env, say)
        if autostart:
            return installer_boot.enable_autostart(env, say, offline=offline, yes=yes, ask=ask)
        return installer_boot.uninstall(env, say, check=check, delete_data=delete_data,
                                        yes=yes, ask=ask)
    if backup_check:
        return backup_status(env, say)
    if backup_db:
        for key, attr in (("project", "project"), ("db_port", "db_port"),
                          ("redis_port", "redis_port")):
            if rec.get(key):
                setattr(env, attr, rec[key])
        return backup(env, say)
    if project:
        env.project = project
    if db_port:
        env.db_port = db_port
    if redis_port:
        env.redis_port = redis_port
    kept_project, kept_db = rec.get("project"), rec.get("db_port")
    kept_redis = rec.get("redis_port")
    if (isinstance(kept_project, str) and isinstance(kept_db, int)
            and isinstance(kept_redis, int)):
        if (kept_project, kept_db, kept_redis) != (env.project, env.db_port, env.redis_port):
            say(f"Setup already made this install as Docker project {kept_project} on ports "
                f"{kept_db} and {kept_redis}; it keeps those.")
        env.project, env.db_port, env.redis_port = kept_project, kept_db, kept_redis
    rec_mcp, rec_console = rec.get("mcp_port"), rec.get("console_port")
    if isinstance(rec_mcp, int) and isinstance(rec_console, int) and (
            (rec_mcp, rec_console) != (mcp_port, console_port)):
        say(f"Setup already made this install on ports {rec_mcp} (memory server) and "
            f"{rec_console} (console); it keeps using those, never a second pair.")
        mcp_port, console_port = rec_mcp, rec_console
    kept = rec.get("profile")
    if isinstance(kept, str) and kept in PROFILES:
        if profile and profile != kept:
            say(f"Setup already made this install with the {kept} profile and keeps it; "
                "changing the profile of an existing install is not built yet.")
        profile = kept
    profile = profile or "core"
    keyboard = (sys.stdin.isatty() and not yes) if interactive is None else interactive
    already = rec.get("registered")
    connected = [str(t) for t in already] if isinstance(already, list) else []
    found = [t for t in AGENT_PROGRAMS if env.which(t) and t not in connected]
    suggest: list[str] = []
    if not register and found and not check and restore is None:
        if keyboard:
            say("Found on this computer: " + ", ".join(found) + ". Connecting a program adds "
                "one entry for the memory server to its own settings:")
            for tool in found:
                say(f"  {tool}: {_connect_file(env, tool)}")
            if ask("Connect them? [Y/n] (nothing else is written) ").strip().lower() in (
                    "", "y", "yes"):
                register = list(found)
        else:
            suggest = list(found)       # --yes or no keyboard: connect nothing, say how
    if restore is not None:
        from src import installer_restore

        def start(tell: Callable[[str], None]) -> int:
            again = inspect(env, mcp_port=mcp_port, console_port=console_port, offline=offline,
                            profile=profile)
            return apply(env, again, mcp_port=mcp_port, console_port=console_port,
                         offline=offline, register=[], profile=profile, say=tell)

        return installer_restore.restore(env, restore, start, say, profile=profile,
                                         offline=offline, check=check, yes=yes,
                                         accept_code=accept_code, ask=ask)
    rep = inspect(env, mcp_port=mcp_port, console_port=console_port, offline=offline,
                  profile=profile, register=register)
    say(render(rep))
    if rep.blocked:
        why = next((c.detail for c in rep.checks if c.blocker and not c.ok), "")
        say("")
        say(f"Setup stops here and changed nothing. {why}".rstrip())
        return 2
    if check:
        say("")
        say("Checks only: nothing was changed.")
        return 0
    if not yes:
        say("")
        if ask("Type yes to go ahead: ").strip().lower() != "yes":
            say("Nothing was changed.")
            return 1
    code = apply(env, rep, mcp_port=mcp_port, console_port=console_port, offline=offline,
                 register=register, profile=profile, suggest=suggest, say=say)
    asked = (sys.stdin.isatty() and not yes) if interactive is None else interactive
    if code == 0 and asked and not read_record(env).get("autostart"):
        say("")
        try:                # setup itself is done: no answer here is a plain no
            if ask("Start the servers by themselves after a restart of the computer? "
                   "Type yes to see what that would write (default no): ").strip().lower() in (
                       "y", "yes"):
                from src import installer_boot

                code = installer_boot.enable_autostart(env, say, offline=offline, yes=False,
                                                       ask=ask)
        except EOFError:
            say("")
    if code == 0:       # the last thing setup prints: what to say to the agent
        say("")
        have = read_record(env).get("registered")
        if isinstance(have, list) and have:
            if "claude" in have:
                say(CLAUDE_ASKS)
            say(f"Now start your agent in a project folder and say: {FIRST_SENTENCE}")
        else:
            say("Once a program is connected (see above), start it in a project folder and "
                f"say: {FIRST_SENTENCE}")
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(check=True, yes=False, offline=True, mcp_port=8790, console_port=8011,
                  register=[]))
