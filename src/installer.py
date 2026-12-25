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

DB_PORT = 15432
REDIS_PORT = 16379
COMPOSE_FILE = "deploy/compose.install.yml"
PROJECT = "osiris-install"
MODEL_CACHE = "models--minishlab--potion-base-8M"
# Sizes a person should expect on first install, rounded; shown as "about".
SIZES_MB = {"packages": 630, "python": 110, "postgres": 170, "redis": 50, "model": 60}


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
    redis_port: int = REDIS_PORT
    # is the database really taking connections (see _db_ready)
    db_ready: Callable[[str, float], bool] = field(default=lambda u, t: _db_ready(u, t))
    # does Docker hold any container or volume of this compose project (running or not)?
    project_exists: Callable[[str], bool] = field(default=lambda p: _project_exists(p))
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


def _docker_up() -> bool:
    return _probe(["docker", "info"])


def _image_present(image: str) -> bool:
    return _probe(["docker", "image", "inspect", image])


def _python312() -> bool:
    return _probe(["uv", "python", "find", "3.12", "--offline"])


def _run(cmd: Sequence[str], env: dict[str, str]) -> int:
    # unbounded-wait-ok: an install step (package sync, migrations) runs as long as it needs
    return subprocess.run(list(cmd), env=env).returncode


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
    try:
        data = json.loads(env.record.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


PROFILES = ("core", "full")


def inspect(env: Env, *, mcp_port: int, console_port: int,
            offline: bool = False, profile: str = "core") -> Report:
    """The checks, the plan and the mode. Reads, never writes."""
    rec = read_record(env)
    checks: list[Check] = []
    recorded = rec.get("ports")
    ours: set[object] = set(recorded) if isinstance(recorded, list) else set()

    def port(name: str, p: int) -> None:
        busy = env.port_busy(p)
        if busy and p in ours:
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
    for tool in ("claude", "crush"):
        found = env.which(tool) is not None
        checks.append(Check(tool, True, f"found, can be registered (--{tool})" if found
                            else "not found, nothing to register"))

    downloads: list[tuple[str, int]] = []
    if not (env.repo / ".venv").exists():
        downloads.append(("Python packages (uv sync)", SIZES_MB["packages"]))
    if not env.python312():
        downloads.append(("a Python 3.12 interpreter", SIZES_MB["python"]))
    if docker_ok:
        if not env.image_present("postgres:16"):
            downloads.append(("the postgres:16 image", SIZES_MB["postgres"]))
        if not env.image_present("redis:7"):
            downloads.append(("the redis:7 image", SIZES_MB["redis"]))
    model_missing = not (env.home / ".cache" / "huggingface" / "hub" / MODEL_CACHE).exists()
    if model_missing and not offline:
        downloads.append(("a search model, fetched by the worker on its first start",
                          SIZES_MB["model"]))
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
        f"start PostgreSQL 16 and Redis 7 as the Docker project {env.project} ({COMPOSE_FILE})",
        "make the encryption key if there is none",
        "apply the database migrations and seed the catalog",
        f"start the memory server (:{mcp_port}, the {profile} profile: "
        f"{'a short list of tools' if profile == 'core' else 'every tool'}), the worker and "
        f"the console (:{console_port})",
        "record one first decision and read it back",
    ]
    writes = [
        f"{env.repo}/.venv (packages)",
        f"Docker containers {env.project}-postgres-1, {env.project}-redis-1 and volumes "
        f"{env.project}_osiris-install-pgdata, {env.project}_osiris-install-redisdata "
        f"(ports {env.db_port} and {env.redis_port})",
        f"{env.key} (the encryption key, mode 600)",
        f"{env.run_dir}/ (process ids and logs)",
        f"{env.record} (what setup made, so a second run and an uninstall know)",
    ]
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

def _env_for(env: Env, mcp_port: int, offline: bool = False) -> dict[str, str]:
    e = dict(os.environ)
    e.update({
        "HOME": str(env.home),
        "DATABASE_URL": f"postgresql://osiris:osiris@127.0.0.1:{env.db_port}/osiris",
        "REDIS_URL": f"redis://127.0.0.1:{env.redis_port}/0",
        "OSIRIS_MCP_PORT": str(mcp_port),
        "OSIRIS_DB_PORT": str(env.db_port),
        "OSIRIS_REDIS_PORT": str(env.redis_port),
    })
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
    _atomic_write(env.record, json.dumps(rec, indent=1), 0o600)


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
    with open(log, "ab") as out:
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


PROCESSES = ("mcp", "worker", "console")


def apply(env: Env, rep: Report, *, mcp_port: int, console_port: int, offline: bool,
          register: Sequence[str], profile: str = "core",
          say: Callable[[str], None] = print) -> int:
    """Do the plan. The record is written BEFORE the first thing is made and updated as each
    thing is made, so a run that stops half way is repaired by the next run, never mistaken
    for a foreign install. Each step is safe to repeat. Returns a process exit code."""
    e = _env_for(env, mcp_port, offline)
    uv = ["uv", "run"] + (["--offline"] if offline else [])
    rec = read_record(env) or {}
    rec.update({"state": "started", "project": env.project, "db_port": env.db_port,
                "redis_port": env.redis_port,
                "ports": [env.db_port, env.redis_port, mcp_port, console_port],
                "compose": COMPOSE_FILE, "key": str(env.key), "mcp_port": mcp_port,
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

    def step(label: str, cmd: Sequence[str]) -> bool:
        say(f"  ... {label}")
        if env.execute(cmd, e) != 0:
            say(f"  FAILED: {label}. Nothing after it was run; fix that and run setup again, "
                "it picks up where this stopped.")
            return False
        return True

    if not (env.repo / ".venv").exists():
        if not step("installing packages", ["uv", "sync"] + (["--offline"] if offline else [])):
            return 1
        mark("packages")
    compose = ["docker", "compose", "-p", env.project, "-f", str(env.repo / COMPOSE_FILE),
               "up", "-d", "--wait"]
    if not step("starting PostgreSQL and Redis", compose):
        return 1
    if not env.db_ready(e["DATABASE_URL"], 60):
        say("  FAILED: the database did not start taking connections; see "
            f"`docker logs {env.project}-postgres-1`")
        return 1
    mark("containers")
    if not env.key.exists():
        if not step("making the encryption key",
                    uv + ["osiris", "soul-key", "init", "--backend", "file"]):
            return 1
        mark("key")
    if not step("applying migrations", uv + ["alembic", "upgrade", "head"]):
        return 1
    mark("migrations")
    if "seed" not in made:
        if not step("seeding the catalog", uv + ["python", "-m", "src.init"]):
            return 1
        mark("seed")
    env.run_dir.mkdir(parents=True, exist_ok=True)
    cmds = {
        "mcp": (uv + ["python", "-m", "src.mcp_server"],
                {"OSIRIS_MCP_TRANSPORT": "streamable-http", "OSIRIS_MCP_PROFILE": profile}),
        "worker": (uv + ["arq", "src.workers.arq_worker.WorkerSettings"], {}),
        "console": (uv + ["uvicorn", "--factory", "src.api.app:create_app", "--host",
                          "127.0.0.1", "--port", str(console_port)], {}),
    }
    procs_raw = rec.get("processes")
    procs: dict[str, object] = dict(procs_raw) if isinstance(procs_raw, dict) else {}
    rec["processes"] = procs
    for name in PROCESSES:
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
    for name in PROCESSES:
        if not _ours(env, rec, name):
            say(f"  FAILED: {name} stopped right after it started; see {env.run_dir}/{name}.log")
            return 1
    mark("processes")
    if not rec.get("decision"):
        if not step("recording a first decision", uv + [
                "osiris", "decide", "Osiris is installed and can remember",
                "--rationale", "the first decision, written by osiris setup",
                "--repo", "first-project", "--actor", "agent:setup"]):
            return 1
        rec["decision"] = True
        mark("decision")
    if not step("reading it back", uv + ["osiris", "search", "installed and can remember"]):
        return 1
    rec["registered"] = register_tools(env, register, mcp_port, say)
    rec["state"] = "done"
    _save(env, rec)
    say("")
    say("Done. In every shell where you use the osiris command, set:")
    say(f"  export DATABASE_URL=postgresql://osiris:osiris@127.0.0.1:{env.db_port}/osiris")
    say(f"  export REDIS_URL=redis://127.0.0.1:{env.redis_port}/0")
    say(f"  export OSIRIS_MCP_PORT={mcp_port}")
    say(f"Console: http://127.0.0.1:{console_port}/ui/")
    say("")
    say("After a restart of the computer nothing starts by itself: run "
        "`uv run osiris setup --yes` again. It only starts what stopped, about twenty "
        "seconds.")
    say("To stop the servers: `uv run osiris setup --stop`.")
    return 0


def stop(env: Env, say: Callable[[str], None] = print) -> int:
    """Stop the processes setup started, each only if it is still the process setup started
    (same number, start time and command line). Containers and data are left alone."""
    rec = read_record(env)
    procs = rec.get("processes")
    if not rec or not isinstance(procs, dict):
        say("Setup has not started anything here; nothing to stop.")
        return 0
    for name in PROCESSES:
        entry = procs.get(name)
        if not isinstance(entry, dict):
            continue
        if _ours(env, rec, name):
            pid = entry.get("pid")
            if isinstance(pid, int):
                env.kill_group(pid)
                say(f"  stopped {name}")
        else:
            say(f"  {name}: not running (or the number now belongs to something else; "
                "left alone)")
    say("The database and Redis keep running and keep your data: "
        f"`docker compose -p {env.project} -f {COMPOSE_FILE} stop` stops them.")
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


def register_tools(env: Env, picked: Sequence[str], mcp_port: int,
                   say: Callable[[str], None] = print) -> list[str]:
    """Register with the agent tools the person picked. Never replaces an `osiris` entry that
    setup did not make; says so and skips it."""
    url = f"http://127.0.0.1:{mcp_port}/mcp"
    mine = read_record(env).get("registered")
    mine = mine if isinstance(mine, list) else []
    made: list[str] = list(mine)
    if "claude" in picked and "claude" not in made:
        e = _env_for(env, mcp_port)
        if _claude_user_has_osiris(env.home):
            say("  ... Claude Code already has an 'osiris' entry that setup did not make; "
                "left alone")
        else:
            rc = env.execute(["claude", "mcp", "add", "--scope", "user", "--transport", "http",
                              "osiris", url, "--header", "X-Osiris-Job: ${CLAUDE_JOB_DIR}"], e)
            if rc == 0:
                made.append("claude")
                say("  ... registered with Claude Code")
    if "crush" in picked and "crush" not in made:
        path = env.home / ".config" / "crush" / "crush.json"
        try:
            cfg = json.loads(path.read_text()) if path.exists() else {}
            servers = cfg.setdefault("mcp", {})
            if "osiris" in servers:
                say("  ... Crush already has an 'osiris' entry that setup did not make; "
                    "left alone")
            else:
                servers["osiris"] = {"type": "http", "url": url}
                _atomic_write(path, json.dumps(cfg, indent=2))
                made.append("crush")
                say("  ... registered with Crush")
        except (OSError, ValueError, AttributeError):
            say(f"  ... could not safely edit {path}; left untouched. Add this to its 'mcp' "
                f'section by hand: "osiris": {{"type": "http", "url": "{url}"}}')
    return made


def main(*, check: bool, yes: bool, offline: bool, mcp_port: int, console_port: int,
         register: Sequence[str], profile: str | None = None, stop_servers: bool = False,
         project: str | None = None, db_port: int | None = None, redis_port: int | None = None,
         env: Env | None = None,
         ask: Callable[[str], str] = input, say: Callable[[str], None] = print) -> int:
    env = env or Env(home=Path.home(), repo=Path(__file__).resolve().parent.parent)
    if stop_servers:
        return stop(env, say)
    rec = read_record(env)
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
    rep = inspect(env, mcp_port=mcp_port, console_port=console_port, offline=offline,
                  profile=profile)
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
    return apply(env, rep, mcp_port=mcp_port, console_port=console_port, offline=offline,
                 register=register, profile=profile, say=say)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(check=True, yes=False, offline=True, mcp_port=8790, console_port=8011,
                  register=[]))
