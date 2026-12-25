# ruff: noqa: E501
"""Autostart for real: systemd --user starts the servers, restarts one that is killed, stops and
forgets them. On this machine's own user manager, so it is careful:

    python scripts/e2e_autostart.py          (not while a deploy is running)

  1. the box's own osiris-* units are noted (process id, when they last became active; scheduled one-shot jobs such as the backup service are left out, they change on their own clock)
  2. install (setup --yes --offline) on its own project, ports and home
  3. `setup --autostart --yes`: three services appear and are active, the server answers
  4. the memory server's process is killed (SIGKILL): systemd starts a new one, it answers again
  5. `setup --stop`: the services are inactive and the ports are free
  6. `setup --yes`: the services start again
  7. `setup --no-autostart`: the service files are gone and systemd knows no such unit
  8. teardown, and the box's own osiris-* units are exactly as noted in step 1

The services are linked into the user manager's RUNTIME folder only (OSIRIS_UNIT_DIR), never into
~/.config/systemd; their names carry this run's own project (osiris-trial-<pid>); lingering is
never touched and `loginctl` is never called (OSIRIS_NO_LINGER=1). Units, containers and files
of this run are removed also when it fails in the middle. Offline.
"""
from __future__ import annotations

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


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ctl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60)


def box_units() -> dict[str, str]:
    """For every osiris-* unit the manager knows (not ours): its main process and the time it last
    became active. A deploy or a restart changes these; nothing this script does may."""
    names = [ln.split()[0] for ln in ctl("list-units", "--all", "--plain", "--no-legend", "osiris-*").stdout.splitlines() if ln.split()]
    out = {}
    for name in names:
        if name.startswith("osiris-trial-") or name.startswith("osiris-install-"):
            continue
        if ctl("show", name, "-p", "Type", "--value").stdout.strip() == "oneshot":
            continue       # a scheduled job (a backup timer's service) changes on its own clock
        shown = ctl("show", name, "-p", "MainPID", "-p", "ActiveEnterTimestamp", "-p", "ActiveState").stdout
        out[name] = " ".join(sorted(shown.split("\n")))
    return out


def step(name: str, fn: Any) -> bool:
    start = time.monotonic()
    try:
        fn()
        ok, why = True, ""
    except Exception as exc:  # noqa: BLE001
        ok, why = False, " | ".join(str(exc).strip().splitlines()[-4:])[:600] or repr(exc)
    took = time.monotonic() - start
    results.append((name, ok, took))
    print(f"{'PASS' if ok else 'FAIL'}  {took:5.1f}s  {name}" + (f"\n        {why}" if why else ""), flush=True)
    return ok


def main() -> int:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime or not shutil.which("systemctl") or not shutil.which("docker") or not shutil.which("uv"):
        print("e2e_autostart: needs systemd --user (XDG_RUNTIME_DIR), docker and uv here")
        return 2
    if ctl("is-system-running").stdout.strip() not in ("running", "degraded"):
        print("e2e_autostart: the user manager is not running")
        return 2
    unit_dir = Path(runtime) / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    uv_cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    py_dir = subprocess.run(["uv", "python", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    work = Path(tempfile.mkdtemp(prefix="osiris-autostart-", dir=os.environ.get("TMPDIR")))
    home = work / "home"
    home.mkdir()
    mcp_port, console_port, db_port, redis_port = (free_port() for _ in range(4))
    project = f"osiris-trial-{os.getpid()}"
    names = [f"{project}-{s}.service" for s in ("mcp", "worker", "console")]
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "UV_CACHE_DIR": uv_cache, "UV_PYTHON_INSTALL_DIR": py_dir, "XDG_RUNTIME_DIR": runtime,
           "OSIRIS_UNIT_DIR": str(unit_dir), "OSIRIS_NO_LINGER": "1"}
    for key in ("DBUS_SESSION_BUS_ADDRESS", "DOCKER_HOST", "DOCKER_CONFIG"):
        if key in os.environ:
            env[key] = os.environ[key]
    if "DOCKER_CONFIG" not in env and (Path.home() / ".docker").exists():
        env["DOCKER_CONFIG"] = str(Path.home() / ".docker")
    setup = ["uv", "run", "--offline", "osiris", "setup", "--offline", "--mcp-port", str(mcp_port), "--console-port", str(console_port),
             "--project", project, "--db-port", str(db_port), "--redis-port", str(redis_port), "--profile", "core"]
    state: dict[str, Any] = {}

    def run(extra: list[str], timeout: int = 600) -> str:
        r = subprocess.run(setup + extra, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError((r.stdout + r.stderr).strip()[-600:] or f"exit {r.returncode}")
        return r.stdout + r.stderr

    def same_box() -> None:
        now = box_units()
        if now != state["box"]:
            diff = [k for k in set(now) | set(state["box"]) if now.get(k) != state["box"].get(k)]
            raise RuntimeError(f"the box's own units changed during this run: {diff}")

    def active(expect: bool, secs: float = 60) -> None:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            got = [ctl("is-active", n).stdout.strip() for n in names]
            if all(g == "active" for g in got) == expect and (expect or all(g != "active" for g in got)):
                return
            time.sleep(1)
        raise RuntimeError(f"the services are not {'active' if expect else 'stopped'}: {got}")

    def answers(port: int, secs: float = 90) -> None:
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if busy(port):
                return
            time.sleep(1)
        raise RuntimeError(f"nothing answers on port {port}")

    def note() -> None:
        state["box"] = box_units()
        if not state["box"]:
            print("        (note: the box has no osiris-* units to compare)")

    def install() -> None:
        run(["--yes"])
        same_box()

    def enable() -> None:
        text = run(["--autostart", "--yes"])
        if "lingering" in text and "would change" in text:
            raise RuntimeError("it offered to touch lingering")
        files = sorted(p.name for p in unit_dir.glob(f"{project}-*.service"))
        if files != sorted(names):
            raise RuntimeError(f"unexpected unit files {files}")
        active(True)
        answers(mcp_port)
        same_box()

    def kill_and_restart() -> None:
        old = int(ctl("show", names[0], "-p", "MainPID", "--value").stdout.strip())
        if old <= 1:
            raise RuntimeError("the memory server unit has no main process")
        os.kill(old, 9)
        end = time.monotonic() + 60
        while time.monotonic() < end:
            new = int(ctl("show", names[0], "-p", "MainPID", "--value").stdout.strip() or "0")
            if new not in (0, old) and ctl("is-active", names[0]).stdout.strip() == "active":
                break
            time.sleep(1)
        else:
            raise RuntimeError("systemd did not start the killed memory server again")
        answers(mcp_port)
        same_box()

    def stop() -> None:
        run(["--stop"])
        active(False)
        end = time.monotonic() + 30
        while time.monotonic() < end and (busy(mcp_port) or busy(console_port)):
            time.sleep(1)
        if busy(mcp_port) or busy(console_port):
            raise RuntimeError("a port still answers after --stop")
        same_box()

    def start_again() -> None:
        run(["--yes"])
        active(True)
        answers(mcp_port)
        same_box()

    def no_autostart() -> None:
        run(["--no-autostart"])
        if list(unit_dir.glob(f"{project}-*.service")):
            raise RuntimeError("service files are left")
        if ctl("list-unit-files", f"{project}-*").stdout.strip().count(project):
            raise RuntimeError("systemd still knows a unit of this run")
        same_box()

    def teardown() -> None:
        _cleanup()
        if list(unit_dir.glob(f"{project}-*")):
            raise RuntimeError("unit files left")
        same_box()

    def _cleanup() -> None:
        """Only this run's own names, also after a failure."""
        subprocess.run(["systemctl", "--user", "--runtime", "disable", "--now", *names], capture_output=True, timeout=120)
        for p in unit_dir.glob(f"{project}-*"):
            p.unlink(missing_ok=True)
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=120)
        subprocess.run(["systemctl", "--user", "reset-failed", *names], capture_output=True, timeout=60)
        subprocess.run(["uv", "run", "--offline", "osiris", "setup", "--stop", "--project", project], cwd=ROOT, env=env, capture_output=True, timeout=120)
        sd = home / ".local" / "state" / "osiris" / "secrets"
        subprocess.run(["docker", "compose", "-p", project, "-f", str(ROOT / "deploy" / "compose.install.secure.yml"), "down", "-v"],
                       env={**env, "OSIRIS_SECRETS_DIR": str(sd), "OSIRIS_DB_PORT": str(db_port), "OSIRIS_REDIS_PORT": str(redis_port)}, capture_output=True, timeout=300)
        shutil.rmtree(work, ignore_errors=True)

    try:
        ok = step("the box's own osiris-* units are noted", note)
        ok = ok and step("install (setup --yes --offline), own project and ports", install)
        ok = ok and step("autostart: three services active, the server answers", enable)
        ok = ok and step("kill the memory server: systemd starts it again", kill_and_restart)
        ok = ok and step("setup --stop: services stopped, ports free", stop)
        ok = ok and step("setup --yes: the services start again", start_again)
        ok = ok and step("setup --no-autostart: files gone, no such unit", no_autostart)
    finally:
        step("teardown: this run's own units, containers and files; the box's units unchanged", teardown)
    passed = all(r[1] for r in results)
    print(f"\n{'ALL PASSED' if passed else 'FAILED'}: {sum(r[1] for r in results)}/{len(results)} steps, {sum(r[2] for r in results):.0f}s")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
