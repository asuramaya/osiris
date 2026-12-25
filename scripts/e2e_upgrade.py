# ruff: noqa: E501
"""A newcomer installs, writes, pulls new code next month: nothing is lost.

    python scripts/e2e_upgrade.py

On a throwaway copy of this checkout (its own git history), its own home, project and ports:

  1. install with `osiris setup --yes` ("last month's code")
  2. write a decision (command line) and a handoff (a bare client)
  3. "pull": a new migration arrives; `osiris setup --yes` copies the database first, migrates,
     restarts the servers on the new code; the decision and the handoff are still there
  4. "pull" a migration that fails: setup stops, says what it left, the database is still at
     the revision before, the servers are stopped and the copy from before exists
  5. `osiris setup --backup`, write one more decision, put the copy back: the extra one is gone,
     the earlier ones are back
  6. the bad migration is fixed: `osiris setup --yes` repairs and the servers answer again
  7. stop and tear down: only this run's own containers and volumes, ports free, folders gone

Prints PASS or FAIL per step. Offline. Never touches a real install: own Docker project name.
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
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from handoff_stack import ROOT  # noqa: E402

results: list[tuple[str, bool, float]] = []
GIT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def step(name: str, fn: Any) -> bool:
    start = time.monotonic()
    try:
        fn()
        ok, why = True, ""
    except Exception as exc:  # noqa: BLE001
        ok, why = False, " | ".join(str(exc).strip().splitlines()[-5:])[:700] or repr(exc)
    took = time.monotonic() - start
    results.append((name, ok, took))
    print(f"{'PASS' if ok else 'FAIL'}  {took:5.1f}s  {name}" + (f"\n        {why}" if why else ""), flush=True)
    return ok


MIGRATION_OK = '''"""A made-up migration standing in for what a pull brings."""
from alembic import op

revision = "{rev}"
down_revision = "{down}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE upgrade_witness (n int)")


def downgrade() -> None:
    op.execute("DROP TABLE upgrade_witness")
'''
MIGRATION_BAD = '''"""A made-up migration that fails half way."""
from alembic import op

revision = "{rev}"
down_revision = "{down}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE upgrade_half_done (n int)")
    op.execute("SELECT 1/0")


def downgrade() -> None:
    pass
'''


def head_of(root: Path) -> int:
    """The newest migration number the checkout has, so the made-up ones come after it and can
    never be the number of a real one."""
    found = [int(p.name[:4]) for p in (root / "alembic" / "versions").glob("[0-9][0-9][0-9][0-9]_*.py")]
    return max(found)


def main() -> int:
    if not shutil.which("docker") or not shutil.which("uv"):
        print("e2e_upgrade: needs uv and docker installed here")
        return 2
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    py_dir = subprocess.run(["uv", "python", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    head = head_of(ROOT)
    old, good, bad = f"{head:04d}", f"{head + 1:04d}", f"{head + 2:04d}"
    work = Path(tempfile.mkdtemp(prefix="osiris-upgrade-", dir=os.environ.get("TMPDIR")))
    home, code = work / "home", work / "code"
    home.mkdir()
    mcp_port, console_port, db_port, redis_port = (free_port() for _ in range(4))
    project = f"osiris-trial-up-{os.getpid()}"
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "UV_CACHE_DIR": uv_cache, "UV_PYTHON_INSTALL_DIR": py_dir, **GIT}
    for key in ("XDG_RUNTIME_DIR", "DOCKER_HOST", "DOCKER_CONFIG"):
        if key in os.environ:
            env[key] = os.environ[key]
    if "DOCKER_CONFIG" not in env and (Path.home() / ".docker").exists():
        env["DOCKER_CONFIG"] = str(Path.home() / ".docker")
    cenv = dict(env)    # the command finds this install by itself (install.env in the isolated home)
    setup = ["uv", "run", "--offline", "osiris", "setup", "--offline", "--yes", "--profile", "core", "--mcp-port", str(mcp_port),
             "--console-port", str(console_port), "--project", project, "--db-port", str(db_port), "--redis-port", str(redis_port)]
    osiris = ["uv", "run", "--offline", "osiris"]
    state: dict[str, Any] = {}

    def sh(cmd: list[str], cwd: Path = code, e: dict[str, str] | None = None, check: bool = True, **kw: Any) -> subprocess.CompletedProcess[str]:
        r = subprocess.run(cmd, cwd=cwd, env=e or env, capture_output=True, text=True, timeout=kw.pop("timeout", 600), **kw)
        if check and r.returncode != 0:
            raise RuntimeError((r.stdout + r.stderr).strip()[-700:] or f"exit {r.returncode}")
        return r

    def sql(query: str) -> str:
        return sh(["docker", "exec", f"{project}-postgres-1", "psql", "-U", "osiris", "-d", "osiris", "-tAc", query], cwd=work).stdout.strip()

    def commit(msg: str) -> None:
        sh(["git", "add", "-A"])
        sh(["git", "commit", "-q", "-m", msg])

    def build_copy() -> None:
        shutil.copytree(ROOT, code, ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__", "node_modules", ".mypy_cache", ".ruff_cache", ".pytest_cache"))
        sh(["git", "init", "-q"])
        commit("last month")
        sh(["uv", "sync", "--offline"], timeout=900)

    def install() -> None:
        sh(setup, timeout=600)
        state["pids"] = json.loads((home / ".local/state/osiris/setup.json").read_text())["processes"]
        if sql("SELECT version_num FROM alembic_version") != old:
            raise RuntimeError(f"expected the install to start at migration {old}")

    def write_things() -> None:
        guard = sh(["uv", "run", "--offline", "python", "-c",
                    "from src.config.dev_env import apply_dev_fallback as a; from src.config.settings import get_settings as g; "
                    "a(); import urllib.parse as u; print(u.urlparse(g().database_url).port)"], e=cenv).stdout.strip()
        if guard != str(db_port):    # never let a command reach any other database
            raise RuntimeError(f"the osiris command would use database port {guard!r}, not this run's {db_port}: stopped before writing anything")
        sh(osiris + ["decide", "The export is named by the UTC day", "--rationale", "two offices", "--repo", "widget", "--actor", "agent:upgrade-test"], e=cenv)
        import asyncio

        from mcp import ClientSession, types
        from mcp.client.streamable_http import streamablehttp_client

        folder = work / "widget"
        folder.mkdir()

        async def go() -> None:
            async with streamablehttp_client(f"http://127.0.0.1:{mcp_port}/mcp") as (r, w, _):
                async with ClientSession(r, w, client_info=types.Implementation(name="bare-client", version="1")) as s:
                    await s.initialize()
                    await s.call_tool("mount", {"cwd": str(folder)})
                    got = await s.call_tool("settle", {"decisions": [{"summary": "HANDOFF: the export command is not written", "is_handoff": True}]})
                    if got.isError:
                        raise RuntimeError(f"settle: {got.content}")

        asyncio.run(go())
        state["decisions"] = int(sql("SELECT count(*) FROM objects WHERE type='Decision'"))
        if state["decisions"] < 2:
            raise RuntimeError("expected a decision and a handoff to be stored")

    def still_there() -> None:
        found = sh(osiris + ["search", "export is named by the UTC day", "--json"], e=cenv).stdout
        if "utc day" not in found.lower():
            raise RuntimeError("the decision is gone")
        got = sh(osiris + ["search", "export command is not written", "--json"], e=cenv).stdout
        if "not written" not in got.lower():
            raise RuntimeError("the handoff is gone")
        if int(sql("SELECT count(*) FROM objects WHERE type='Decision'")) != state["decisions"]:
            raise RuntimeError("the number of decisions changed")

    def pull_good() -> None:
        (code / "alembic" / "versions" / f"{good}_upgrade_witness.py").write_text(
            MIGRATION_OK.format(rev=good, down=old))
        commit("a new month")
        out = sh(setup, timeout=600)
        text = out.stdout + out.stderr
        for need in ("copying the database", f"migrated {old} -> {good}", "stopped mcp", "starting mcp"):
            if need not in text:
                raise RuntimeError(f"setup did not say {need!r}: {text[-500:]}")
        if sql("SELECT version_num FROM alembic_version") != good:
            raise RuntimeError(f"the database is not at {good}")
        if sql("SELECT to_regclass('upgrade_witness') IS NOT NULL") != "t":
            raise RuntimeError("the new table is missing")
        new = json.loads((home / ".local/state/osiris/setup.json").read_text())["processes"]
        if any(new[k]["pid"] == state["pids"][k]["pid"] for k in new):
            raise RuntimeError("a server kept running on the old code")
        state["pids"] = new
        copies = sorted((home / ".local/state/osiris/copies").glob("osiris-*.dump"))
        if len(copies) != 1:
            raise RuntimeError(f"expected one copy, found {len(copies)}")

    def pull_and_check() -> None:
        pull_good()
        still_there()

    def pull_bad() -> None:
        (code / "alembic" / "versions" / f"{bad}_bad.py").write_text(
            MIGRATION_BAD.format(rev=bad, down=good))
        commit("a bad pull")
        out = sh(setup, check=False, timeout=600)
        text = out.stdout + out.stderr
        if out.returncode != 1:
            raise RuntimeError(f"expected exit 1, got {out.returncode}: {text[-400:]}")
        for need in ("one transaction", good, "the copy from before can be put back", "--restore"):
            if need not in text:
                raise RuntimeError(f"the failure message lacks {need!r}: {text[-600:]}")
        if sql("SELECT version_num FROM alembic_version") != good:
            raise RuntimeError("the failed migration moved the database")
        if sql("SELECT to_regclass('upgrade_half_done') IS NOT NULL") != "f":
            raise RuntimeError("the half-done table of the failed migration is still there")
        time.sleep(2)
        if busy(mcp_port) or busy(console_port):
            raise RuntimeError("a server is still running after the failed migration")
        if len(sorted((home / ".local/state/osiris/copies").glob("osiris-*.dump"))) != 2:
            raise RuntimeError("the copy from before the failed migration is missing")
        if int(sql("SELECT count(*) FROM objects WHERE type='Decision'")) != state["decisions"]:
            raise RuntimeError("records changed")

    def backup_restore() -> None:
        out = sh(setup[:setup.index("--yes")] + ["--backup"] + setup[setup.index("--yes") + 1:], timeout=300)
        path = next(ln.split("Copy written: ")[1].split("  (")[0] for ln in out.stdout.splitlines() if "Copy written: " in ln)
        sh(osiris + ["decide", "A decision written after the copy", "--repo", "widget", "--actor", "agent:upgrade-test"], e=cenv)
        if int(sql("SELECT count(*) FROM objects WHERE type='Decision'")) != state["decisions"] + 1:
            raise RuntimeError("the extra decision was not stored")
        with open(path, "rb") as f:
            r = subprocess.run(["docker", "exec", "-i", f"{project}-postgres-1", "pg_restore", "-U", "osiris", "-d", "osiris", "--clean", "--if-exists", "--no-owner"],
                               stdin=f, capture_output=True, text=True, timeout=600)
        if r.returncode not in (0, 1):  # 1 = warnings about objects that did not exist
            raise RuntimeError(r.stderr[-500:])
        if int(sql("SELECT count(*) FROM objects WHERE type='Decision'")) != state["decisions"]:
            raise RuntimeError("after the restore the extra decision is still there, or the earlier ones are not")

    def repaired() -> None:
        (code / "alembic" / "versions" / f"{bad}_bad.py").unlink()
        commit("the fix")
        sh(setup, timeout=600)
        if sql("SELECT version_num FROM alembic_version") != good:
            raise RuntimeError(f"expected {good} after the repair")
        if not busy(mcp_port):
            raise RuntimeError("the memory server does not answer after the repair")
        still_there()

    def teardown() -> None:
        sh(setup[:setup.index("--yes")] + ["--stop"] + setup[setup.index("--yes") + 1:], check=False)
        sh(["docker", "compose", "-p", project, "-f", str(code / "deploy" / "compose.install.yml"), "down", "-v"], cwd=work)
        left = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True).stdout
        if project in left:
            raise RuntimeError("this run's container is still there")
        if any(busy(p) for p in (mcp_port, console_port, db_port, redis_port)):
            raise RuntimeError("a port is still in use")
        shutil.rmtree(work)

    ok = step("a throwaway copy of this checkout, packages synced offline", build_copy)
    ok = ok and step("install (setup --yes) at 'last month's' migrations", install)
    ok = ok and step("write a decision and a handoff", write_things)
    ok = ok and step("a pull with a new migration: copy, migrate, restart, nothing lost", pull_and_check)
    ok = ok and step("a pull whose migration fails: says what it left, the copy exists, servers stopped", pull_bad)
    ok = ok and step("backup, write more, restore: back to the copy", backup_restore)
    ok = ok and step("the fix arrives: setup repairs, servers answer, nothing lost", repaired)
    step("stop and teardown: own containers, ports, folders", teardown)
    shutil.rmtree(work, ignore_errors=True)
    passed = all(r[1] for r in results)
    print(f"\n{'ALL PASSED' if passed else 'FAILED'}: {sum(r[1] for r in results)}/{len(results)} steps, {sum(r[2] for r in results):.0f}s")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
