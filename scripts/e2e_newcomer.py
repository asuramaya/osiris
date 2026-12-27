# ruff: noqa: E501
"""The newcomer's whole path in one command, on a throwaway home and its own ports.

    python scripts/e2e_newcomer.py

  1. checks only: `osiris setup --check` writes nothing
  2. `osiris setup --yes --offline --crush --codex --opencode` installs: database, key, server (small profile)
  3. the install is what it says: Crush's config names the server, the server answers
  4. the everyday commands: search, decide and show work; the ones the small profile does not
     offer (backlog, desk, status) answer with one sentence, never a traceback
  5. a bare client (no job folder, no hook, like a stranger's) mounts by folder alone, gets a
     temporary name, writes a decision and a handoff, and a second bare client takes it on
  6. the handoff demo (Claude Code, Crush, Claude Code; scripted model) against THAT server
  7. `osiris setup --stop` stops what setup started
  8. `osiris setup --uninstall` takes back what setup added to Crush, Codex and OpenCode (their
     files, which held the person's own settings, are byte for byte as before), keeps the
     records (volume, key, passwords, copies) and removes the containers
  9. teardown: this run's own containers and volumes removed, ports free, folder gone, and
     every container and volume of a real install (project osiris-install, running or
     stopped) exactly as it was before

The run uses its OWN Docker project name and ports, so it cannot touch a real install even
when that one is stopped (its ports are free then, its data volume is not). `--decoy` makes a
stand-in volume of the real project first, to prove it survives.

Prints PASS or FAIL per step with its time. Leaves nothing behind. Never reads the real graph:
every child gets a built environment and the isolated home. Downloads nothing (--offline).
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demo_handoff as base  # noqa: E402
import demo_handoff_core as core  # noqa: E402
from handoff_stack import ROOT, Stack  # noqa: E402

REAL_PROJECT = "osiris-install"  # the project a real install uses; this script never touches it
COMPOSE = ROOT / "deploy" / "compose.install.yml"
results: list[tuple[str, bool, float, str]] = []
WRITERS = {"decide", "settle", "send", "thread", "merge", "retire-object", "amend-decision"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def project_things(project: str) -> list[str]:
    """Every container and volume Docker holds for a compose project, running or not."""
    label = f"label=com.docker.compose.project={project}"
    out: list[str] = []
    for cmd in (["docker", "ps", "-a", "--filter", label, "--format", "c:{{.Names}}"],
                ["docker", "volume", "ls", "--filter", label, "--format", "v:{{.Name}}"]):
        out += sorted(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.split())
    return out


def busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def step(name: str, fn) -> bool:  # type: ignore[no-untyped-def]
    start = time.monotonic()
    try:
        fn()
        ok, why = True, ""
    except Exception as exc:  # noqa: BLE001
        ok, why = False, " | ".join(str(exc).strip().splitlines()[-4:])[:500] if str(exc).strip() else repr(exc)
    took = time.monotonic() - start
    results.append((name, ok, took, why))
    print(f"{'PASS' if ok else 'FAIL'}  {took:5.1f}s  {name}" + (f"\n        {why}" if why else ""), flush=True)
    return ok


def main() -> int:
    crush, claude = base.find_crush(), shutil.which("claude")
    if not crush or not claude or not shutil.which("docker") or not shutil.which("uv"):
        print("e2e_newcomer: needs uv, docker, crush and claude installed here")
        return 2
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    work = Path(tempfile.mkdtemp(prefix="osiris-newcomer-", dir=os.environ.get("TMPDIR")))
    home = work / "home"
    home.mkdir()
    mcp_port, console_port, db_port = free_port(), free_port(), free_port()
    project = f"osiris-trial-{os.getpid()}"
    decoy = "--decoy" in sys.argv
    if decoy:  # a stand-in for a stopped real install's data volume
        subprocess.run(["docker", "volume", "create", "--label", f"com.docker.compose.project={REAL_PROJECT}",
                        f"{REAL_PROJECT}_decoy-{os.getpid()}"], check=True, capture_output=True)
    real_before = project_things(REAL_PROJECT)
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "UV_CACHE_DIR": uv_cache}
    # the throwaway home has no Python of its own, and offline nothing can be fetched: the walk
    # reads the one this computer's uv already holds (read only), as a person's second run would
    pythons = Path.home() / ".local" / "share" / "uv" / "python"
    if pythons.is_dir():
        env["UV_PYTHON_INSTALL_DIR"] = str(pythons)
    for key in ("XDG_RUNTIME_DIR", "DOCKER_HOST", "DOCKER_CONFIG"):
        if key in os.environ:
            env[key] = os.environ[key]
    if "DOCKER_CONFIG" not in env and (Path.home() / ".docker").exists():
        env["DOCKER_CONFIG"] = str(Path.home() / ".docker")
    setup = ["uv", "run", "--offline", "osiris", "setup", "--offline", "--mcp-port", str(mcp_port), "--console-port", str(console_port),
             "--project", project, "--db-port", str(db_port)]

    def run(cmd: list[str], **kw) -> subprocess.CompletedProcess[str]:  # type: ignore[no-untyped-def]
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, **kw)
        if r.returncode != 0:
            raise RuntimeError((r.stdout + r.stderr).strip()[-600:] or f"exit {r.returncode}")
        return r

    own_files = {
        home / ".codex" / "config.toml": b'# my own notes\nmodel = "mine"   # keep this\n\n[profiles.a]\nk = 1\n',
        home / ".config" / "opencode" / "opencode.json": b'{"model":"mine"}',
        home / ".config" / "crush" / "crush.json": b'{ "options": { "mine": true } }\n',
    }
    for path, data in own_files.items():     # a person's settings that setup must not disturb
        path.parent.mkdir(parents=True)
        path.write_bytes(data)

    def check_only() -> None:
        run(setup + ["--check"])
        if {p: p.read_bytes() for p in own_files} != own_files:
            raise RuntimeError("--check changed a tool's settings")

    def install() -> None:
        run(setup + ["--yes", "--crush", "--codex", "--opencode", "--profile", "core"], timeout=300)

    def installed() -> None:
        conf = json.loads((home / ".config" / "crush" / "crush.json").read_text())
        if conf["mcp"]["osiris"]["url"] != f"http://127.0.0.1:{mcp_port}/mcp":
            raise RuntimeError("Crush's config does not name this server")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{mcp_port}/mcp", timeout=5)  # noqa: S310
        except urllib.error.HTTPError as exc:
            if exc.code != 406:
                raise RuntimeError(f"the server answered {exc.code}, not 406") from exc
        # the real programs read what setup wrote. They are run on COPIES of their settings:
        # a program may rewrite its own file when it runs (OpenCode adds its schema line), which
        # would be its doing, not setup's, and is not what the uninstall check below is about.
        peek = work / "peek"
        shutil.copytree(home / ".config", peek / ".config", ignore=shutil.ignore_patterns("osiris", "systemd"))
        shutil.copytree(home / ".codex", peek / ".codex")
        peek_env = {**env, "XDG_CONFIG_HOME": str(peek / ".config"), "CODEX_HOME": str(peek / ".codex")}
        for tool, cmd in (("codex", ["codex", "mcp", "list"]), ("opencode", ["opencode", "mcp", "list"])):
            if shutil.which(tool):
                got = subprocess.run(cmd, env=peek_env, capture_output=True, text=True, timeout=60)
                if "osiris" not in got.stdout + got.stderr:
                    raise RuntimeError(f"`{' '.join(cmd)}` does not list osiris: {(got.stdout + got.stderr)[-300:]}")
        shutil.rmtree(peek)
        secrets_dir = home / ".local" / "state" / "osiris" / "secrets"
        modes = {p.name: p.stat().st_mode & 0o777 for p in [secrets_dir, *secrets_dir.iterdir(), home / ".config" / "osiris" / "install.env"]}
        if modes.pop("secrets") != 0o700 or any(m != 0o600 for m in modes.values()):
            raise RuntimeError(f"the password files are not private: {modes}")
        pg = (secrets_dir / "postgres_password").read_text()
        rd = (secrets_dir / "redis_password").read_text()
        import asyncio

        import asyncpg

        async def database() -> None:
            for password, should_work in ((None, False), ("osiris", False), (pg, True)):
                try:
                    conn = await asyncpg.connect(host="127.0.0.1", port=db_port, user="osiris", password=password, database="osiris", timeout=10)
                except (asyncpg.PostgresError, OSError):
                    if should_work:
                        raise RuntimeError("the database refused its own password") from None
                    continue
                await conn.close()
                if not should_work:
                    raise RuntimeError(f"the database let in password {password!r}")

        asyncio.run(database())
        # a small install is the database, the memory server and the console: no Redis, no worker
        seen = subprocess.run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
                               "--format", "{{.Image}}"], capture_output=True, text=True, check=True).stdout.split()
        if any(i.startswith("redis") for i in seen) or not any(i.startswith("postgres") for i in seen):
            raise RuntimeError(f"expected only a postgres container, found {seen}")
        record = json.loads((home / ".local" / "state" / "osiris" / "setup.json").read_text())
        if "worker" in (record.get("processes") or {}) or record.get("worker"):
            raise RuntimeError("a worker was started in a small install")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{console_port}/health", timeout=5)  # noqa: S310
        except Exception as exc:
            raise RuntimeError(f"the console does not answer without Redis: {exc}") from exc
        everyone = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, timeout=30).stdout
        if pg in everyone or rd in everyone:
            raise RuntimeError("a password is visible in the machine's process list")
        if not (home / ".config" / "osiris" / "soul.key").exists():
            raise RuntimeError("no encryption key")

    def commands() -> None:
        cenv = dict(env)    # no DATABASE_URL, no port: the command finds this install by itself
        osiris = ["uv", "run", "--offline", "osiris"]
        guard = subprocess.run(
            ["uv", "run", "--offline", "python", "-c",
             "from src.config.dev_env import apply_dev_fallback as a; from src.config.settings import get_settings as g; "
             "a(); import urllib.parse as u; print(u.urlparse(g().database_url).port)"],
            cwd=ROOT, env=cenv, capture_output=True, text=True, timeout=120)
        if guard.stdout.strip() != str(db_port):    # never let a command reach any other database
            raise RuntimeError(f"the osiris command would use database port {guard.stdout.strip()!r}, not this run's {db_port}: stopped before writing anything")

        def resolved_port() -> str:
            """The database port the command line would use with this environment."""
            got = subprocess.run(
                ["uv", "run", "--offline", "python", "-c",
                 "from src.config.dev_env import apply_dev_fallback as a; "
                 "from src.config.settings import get_settings as g; a(); "
                 "import urllib.parse as u; print(u.urlparse(g().database_url).port)"],
                cwd=ROOT, env=cenv, capture_output=True, text=True, timeout=120)
            return got.stdout.strip()

        def go(*args: str) -> subprocess.CompletedProcess[str]:
            if args[0] in WRITERS:   # before EVERY command that writes: only this run's database
                port = resolved_port()
                if port != str(db_port):
                    raise RuntimeError(f"`osiris {args[0]}` would use database port {port!r}, "
                                       f"not this run's {db_port}: stopped before writing")
            return subprocess.run(osiris + list(args), cwd=ROOT, env=cenv, capture_output=True,
                                  text=True, timeout=120)

        made = go("decide", "The newcomer test can write", "--rationale", "step 4", "--repo",
                  "newcomer-test", "--actor", "agent:newcomer-test")
        if made.returncode != 0 or "summary" not in made.stdout:
            raise RuntimeError(f"decide failed: {(made.stdout + made.stderr)[-300:]}")
        found = go("search", "newcomer test can write", "--json")
        if found.returncode != 0 or "newcomer test can write" not in found.stdout.lower():
            raise RuntimeError(f"search did not find it: {(found.stdout + found.stderr)[-300:]}")
        ref = json.loads(found.stdout)["hits"][0]["id"]
        shown = go("show", ref)
        if shown.returncode != 0 or "newcomer test can write" not in shown.stdout.lower():
            raise RuntimeError(f"show failed: {(shown.stdout + shown.stderr)[-300:]}")
        for cmd in ("backlog", "desk", "status"):
            out = go(cmd)
            text = out.stdout + out.stderr
            if out.returncode == 0 or "Traceback" in text or "TextContent" in text:
                raise RuntimeError(f"`osiris {cmd}`: expected one sentence, got: {text[-300:]}")
            if "small profile" not in text:
                raise RuntimeError(f"`osiris {cmd}` did not say why: {text[-300:]}")

    def bare_client() -> None:
        import asyncio

        from mcp import ClientSession, types
        from mcp.client.streamable_http import streamablehttp_client

        folder = work / "bare-project"
        folder.mkdir()

        async def session(fn: Any) -> Any:
            async with streamablehttp_client(f"http://127.0.0.1:{mcp_port}/mcp") as (r, w, _):
                info = types.Implementation(name="bare-client", version="1")
                async with ClientSession(r, w, client_info=info) as s:
                    await s.initialize()
                    return await fn(s)

        async def call(s: Any, tool: str, **args: Any) -> dict[str, Any]:
            got = await s.call_tool(tool, args)
            if got.isError:
                raise RuntimeError(f"{tool}: {got.content[0].text if got.content else got}")
            return got.structuredContent or {}

        async def first(s: Any) -> tuple[str, str]:
            me = await call(s, "mount", cwd=str(folder))
            if not me.get("temporary") or not str(me.get("agent", "")).startswith("agent:temp-bare-client-"):
                raise RuntimeError(f"expected a temporary name, got {me}")
            await call(s, "record_decision", summary="Bare clients can write", rationale="step 5")
            left = await call(s, "settle", decisions=[{"summary": "HANDOFF: the bare client was here", "is_handoff": True}])
            return me["agent"], left["accepted"]["decisions"][0]["id"]

        async def second(s: Any) -> str:
            me = await call(s, "mount", cwd=str(folder))
            seen = await call(s, "orient")
            if "bare client was here" not in json.dumps(seen):
                raise RuntimeError("the second client did not see the first one's handoff")
            took = await call(s, "acknowledge", ref=handoff_id)
            if not took.get("acknowledged"):
                raise RuntimeError(f"acknowledge answered {took}")
            return str(me["agent"])

        agent1, handoff_id = asyncio.run(session(first))
        agent2 = asyncio.run(session(second))
        if agent1 == agent2:
            raise RuntimeError("two connections got the same temporary name")

    def handoff() -> None:
        base.second_session, base.third_session, base._config_crush = core.second_session, core.third_session, core._config_crush
        stack = Stack(work, f"postgresql://osiris:osiris@127.0.0.1:{db_port}/osiris", "", mcp_port)
        entries = base.play(stack, crush, claude, None)
        who = {e["harness"] for e in entries}
        if not {"claude-code", "crush"} <= who:
            raise RuntimeError(f"expected entries from both programs, got {sorted(who)}")

    def stop() -> None:
        run(setup + ["--stop"])
        time.sleep(2)
        for port in (mcp_port, console_port):
            if busy(port):
                raise RuntimeError(f"port {port} still answers after --stop")

    def uninstall() -> None:
        shown = run(setup + ["--uninstall", "--check"]).stdout
        if "KEEPS your records" not in shown:
            raise RuntimeError(f"--uninstall --check did not show the list: {shown[-300:]}")
        if any(p.read_bytes() == d for p, d in own_files.items()):
            raise RuntimeError("setup did not register with the tools (nothing to take back)")
        run(setup + ["--uninstall", "--yes"], timeout=300)
        changed = [f"{p.name}: {p.read_bytes()[:160]!r}" for p, d in own_files.items() if p.read_bytes() != d]
        if changed:
            raise RuntimeError("a tool's settings are not byte for byte as before: " + " | ".join(changed))
        state = home / ".local" / "state" / "osiris"
        for kept in (state / "secrets" / "postgres_password", state / "last_copy.json", home / ".config" / "osiris" / "soul.key"):
            if not kept.exists():
                raise RuntimeError(f"uninstall removed {kept}, which holds the person's records")
        if not list((state / "copies").glob("*.dump")):
            raise RuntimeError("no copy of the records was kept")
        volumes = subprocess.run(["docker", "volume", "ls", "-q", "--filter", f"label=com.docker.compose.project={project}"], capture_output=True, text=True, timeout=30).stdout.split()
        if not volumes:
            raise RuntimeError("the data volume is gone")
        if (home / ".config" / "osiris" / "install.env").exists() or (state / "run").exists():
            raise RuntimeError("setup's own files were not removed")

    def teardown() -> None:
        run(["docker", "compose", "-p", project, "-f", str(COMPOSE), "down", "-v"])
        if project_things(project):
            raise RuntimeError("this run's own containers or volumes are still there")
        if project_things(REAL_PROJECT) != real_before:
            raise RuntimeError("the containers or volumes of project osiris-install changed during this run")
        if decoy:
            subprocess.run(["docker", "volume", "rm", f"{REAL_PROJECT}_decoy-{os.getpid()}"], check=True, capture_output=True)
        if busy(db_port):
            raise RuntimeError("the database port is still in use")
        shutil.rmtree(work)
        if work.exists():
            raise RuntimeError("the folder is still there")

    ok = step("checks only, nothing written", check_only)
    ok = ok and step("install (setup --yes --offline, registered with Crush, Codex, OpenCode)", install)
    ok = ok and step("the install is what it says", installed)
    ok = ok and step("everyday commands: work, or say in one sentence why not", commands)
    ok = ok and step("a bare client: temporary name, writes, hands off, is picked up", bare_client)
    ok = ok and step("handoff: Claude Code, Crush, Claude Code on that server", handoff)
    ok = ok and step("stop what setup started", stop)
    ok = ok and step("uninstall: tool settings byte for byte as before, records kept", uninstall)
    step("teardown: containers, volumes, ports, folder", teardown)
    shutil.rmtree(work, ignore_errors=True)
    passed = all(r[1] for r in results)
    print(f"\n{'ALL PASSED' if passed else 'FAILED'}: {sum(r[1] for r in results)}/{len(results)} steps, {sum(r[2] for r in results):.0f}s")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
