"""The two gaps after `osiris setup`: starting again by itself after a reboot, and the way out.

Autostart (Linux): three user services through systemd --user, named after the install's
project so they never collide with the units of any other Osiris on the machine, nothing that
needs root. Shown before they are written, recorded, undone by `--no-autostart`. On a Mac a
LaunchAgent file is written and said plainly to be untried.

Uninstall: stops what setup started, takes back exactly what setup added to the agent tools
(byte for byte when the file is still what setup wrote), removes autostart and the containers,
and KEEPS the records: the data volume, the key, the copies and the passwords stay, with
where they are and the exact command to delete them. Data is deleted only with --delete-data
and the project's name typed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

from src import installer as I  # noqa: N812  (the module this one extends)
from src import installer_restore

SERVICES = ("mcp", "worker", "console")  # all there can be; an install runs processes_of(env)


def sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# --- remembering what setup changed in a tool's own files ------------------------------------

def note_edit(env: I.Env, tool: str, path: Path, before: bytes | None, *,
              keep_copy: bool = True) -> None:
    """Called right after setup wrote `path`: keep the bytes it had before (or that it was
    absent) in a private folder and the hash of what setup wrote, so the way out can put it
    back exactly, and knows when the person changed the file since."""
    orig_dir = env.state_dir / "originals"
    keep = orig_dir / f"{tool}.orig"
    if before is not None and keep_copy:
        I._private_dir(orig_dir)
        fd = I._private_file(keep, os.O_WRONLY | os.O_TRUNC)
        with os.fdopen(fd, "wb") as f:
            f.write(before)
    rec = I.read_record(env)
    edited = rec.get("edited")
    edited = dict(edited) if isinstance(edited, dict) else {}
    kept = before is not None and keep_copy
    edited[tool] = {"path": str(path), "existed": before is not None, "after": sha(path),
                    "orig": str(keep) if kept else None, "copy": keep_copy}
    rec["edited"] = edited
    I._save(env, rec)


# --- autostart ----------------------------------------------------------------------------------

def unit_dir(env: I.Env) -> Path:
    """Where this home's systemd --user reads units: $OSIRIS_UNIT_DIR (a throwaway test points
    it at the runtime folder), else $XDG_CONFIG_HOME/systemd/user, else ~/.config/systemd/user."""
    override = os.environ.get("OSIRIS_UNIT_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        try:       # only a config folder that belongs to THIS home: never another user's
            Path(base).resolve().relative_to(env.home.resolve())
            return Path(base) / "systemd" / "user"
        except ValueError:
            pass
    return env.home / ".config" / "systemd" / "user"


def runtime_only() -> bool:
    """A throwaway test links its units into the runtime folder only, never ~/.config."""
    return bool(os.environ.get("OSIRIS_UNIT_DIR"))


def ctl(*args: str) -> list[str]:
    return ["systemctl", "--user", *(["--runtime"] if runtime_only() and args[0] in (
        "enable", "disable") else []), *args]


def q(text: object) -> str:
    """One word of an ExecStart/Environment line: quoted when it holds a space or a quote, with
    `%` and `$` doubled because systemd reads them as specifiers and variables."""
    word = str(text).replace("\\", "\\\\").replace("%", "%%").replace("$", "$$")
    if any(c in word for c in ' \t"\'\\'):
        word = '"' + word.replace('"', '\\"') + '"'
    return word


def pct(path: object) -> str:
    """A path in a directive that takes the rest of the line as is: only `%` needs doubling."""
    return str(path).replace("%", "%%")


def unit_names(env: I.Env) -> list[str]:
    return [f"{env.project}-{svc}.service" for svc in I.processes_of(env)]


def launch_agent_dir(env: I.Env) -> Path:
    return env.home / "Library" / "LaunchAgents"


def unit_text(env: I.Env, rec: dict[str, object], svc: str, offline: bool) -> str:
    """One service file. No password in it: the database address comes from the install's own
    0600 file (new installs) or is the fixed one of an install made before."""
    uv = shutil.which("uv") or "uv"
    mcp_port, console_port = rec.get("mcp_port"), rec.get("console_port")
    profile = str(rec.get("profile", "core"))
    uvrun = [uv, "run", *I.group_flags(env.worker, profile)] + (["--offline"] if offline else [])
    cmd = {
        "mcp": [*uvrun, "python", "-m", "src.mcp_server"],
        "worker": [*uvrun, "arq", "src.workers.arq_worker.WorkerSettings"],
        "console": [*uvrun, "uvicorn", "--factory", "src.api.app:create_app", "--loop", "asyncio",
                    "--host", "127.0.0.1", "--port", str(console_port)],
    }[svc]
    lines = ["[Unit]",
             f"Description=Osiris ({env.project}) {svc}, made by `osiris setup`",
             "After=network.target docker.service"]
    if svc != "mcp":
        lines += [f"After={env.project}-mcp.service", f"Wants={env.project}-mcp.service"]
    lines += ["", "[Service]", f"WorkingDirectory={pct(env.repo)}"]
    if env.passwords == "random":
        lines.append(f"EnvironmentFile={pct(I._install_env_path(env))}")
        lines.append("Environment=" + q(f"OSIRIS_SECRETS_DIR={I._secrets_dir(env)}"))
    else:
        lines += ["Environment=" + q(f"DATABASE_URL={I._db_url(env)}"),
                  "Environment=" + q(f"REDIS_URL={I._redis_url(env)}")]
    lines += [f"Environment=OSIRIS_MCP_PORT={mcp_port}",
              f"Environment=OSIRIS_DB_PORT={env.db_port}",
              f"Environment=OSIRIS_REDIS_PORT={env.redis_port}"]
    if svc == "mcp":
        lines += ["Environment=OSIRIS_MCP_TRANSPORT=streamable-http",
                  f"Environment=OSIRIS_MCP_PROFILE={profile}"]
    if offline:
        lines.append("Environment=HF_HUB_OFFLINE=1")
    if svc == "mcp":  # the database and Redis first; idempotent when they already run
        docker = shutil.which("docker") or "docker"
        lines.append("ExecStartPre=" + " ".join(q(w) for w in [
            docker, "compose", "-p", env.project, "-f", str(env.repo / I._compose_file(env)),
            "up", "-d", "--wait"]))
    lines += ["ExecStart=" + " ".join(q(w) for w in cmd), "Restart=on-failure", "RestartSec=5", "",
              "[Install]", "WantedBy=default.target", ""]
    return "\n".join(lines)


def launch_agent_text(env: I.Env, rec: dict[str, object], svc: str, offline: bool) -> str:
    """UNTRIED: written from Apple's documented format, never run on a Mac."""
    uv = shutil.which("uv") or "uv"
    argv = [uv, "run", *I.group_flags(env.worker, str(rec.get("profile", "core")))] + (
        ["--offline"] if offline else []) + {
        "mcp": ["python", "-m", "src.mcp_server"],
        "worker": ["arq", "src.workers.arq_worker.WorkerSettings"],
        "console": ["uvicorn", "--factory", "src.api.app:create_app", "--loop", "asyncio",
                    "--host", "127.0.0.1", "--port", str(rec.get("console_port"))]}[svc]
    args = "".join(f"    <string>{a}</string>\n" for a in argv)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>\n'
            f"  <key>Label</key><string>org.osiris.{env.project}.{svc}</string>\n"
            f"  <key>WorkingDirectory</key><string>{env.repo}</string>\n"
            f"  <key>ProgramArguments</key><array>\n{args}  </array>\n"
            "  <key>RunAtLoad</key><true/>\n  <key>KeepAlive</key><true/>\n</dict></plist>\n")


def autostart_plan(env: I.Env, rec: dict[str, object], offline: bool) -> dict[str, str]:
    """{path: text} of every file autostart would write."""
    if env.platform.startswith("darwin"):
        return {str(launch_agent_dir(env) / f"org.osiris.{env.project}.{svc}.plist"):
                launch_agent_text(env, rec, svc, offline) for svc in I.processes_of(env)}
    return {str(unit_dir(env) / f"{env.project}-{svc}.service"):
            unit_text(env, rec, svc, offline) for svc in I.processes_of(env)}


def _linger_on(env: I.Env) -> bool:
    """Whether lingering is already on for this user (the services then run without a login)."""
    return env.linger_on()


def enable_autostart(env: I.Env, say: Callable[[str], None] = print, *, offline: bool = True,
                     yes: bool = False, ask: Callable[[str], str] = input) -> int:
    rec = I.read_record(env)
    if not rec:
        say("Setup has not made an install here; nothing to start again after a reboot.")
        return 2
    for key, attr in (("project", "project"), ("db_port", "db_port"),
                      ("redis_port", "redis_port")):
        if rec.get(key):
            setattr(env, attr, rec[key])
    env.passwords = str(rec.get("passwords", "default"))
    plan = autostart_plan(env, rec, offline)
    mac = env.platform.startswith("darwin")
    if not mac and not env.platform.startswith("linux"):
        say("Autostart is written for Linux (systemd --user) and, untried, for a Mac.")
        return 2
    ours = rec.get("autostart")
    ours_files = set(ours.get("files", [])) if isinstance(ours, dict) else set()
    for path in plan:
        if Path(path).exists() and path not in ours_files:
            say(f"Refusing: {path} exists and setup did not write it. Setup never replaces a "
                "service file it did not make; use another --project name.")
            return 2
    want_linger = (not mac) and os.environ.get("OSIRIS_NO_LINGER") != "1"
    linger_was_on = _linger_on(env) if want_linger else True
    before_linger_set = False
    if isinstance(ours, dict):
        # run again: what the first run found and did stays true, or --no-autostart would leave
        # lingering on although setup was the one that switched it on
        before_linger_set = bool(ours.get("linger_set"))
        if "linger_was_on" in ours:
            linger_was_on = bool(ours["linger_was_on"])
    say("Autostart would write these files:")
    for path, text in plan.items():
        say(f"\n  {path}")
        for line in text.splitlines():
            say(f"      {line}")
    if want_linger and not linger_was_on:
        say("\nAnd it would change one setting of your system, for your user: lingering "
            "(`loginctl enable-linger`), so the services run at boot without a login. "
            "`--no-autostart` switches it off again, because setup is the one that switched it "
            "on.")
    elif want_linger:
        say("\nLingering is already on for your user; setup leaves it as it is.")
    if env.passwords == "random":
        say("No password is in these files, and nothing else is written.")
    else:
        say("These files hold the fixed database password of an install made before random "
            "ones (it is the same one on every such install), so they are readable only by "
            "you. Nothing else is written.")
    if not yes and ask("\nType yes to go ahead: ").strip().lower() != "yes":
        say("Nothing was changed.")
        return 1
    names = unit_names(env)
    # the record FIRST: whatever happens next, `--no-autostart` knows what to take away
    rec["autostart"] = {"kind": "launchagent" if mac else "systemd", "files": list(plan),
                        "units": [] if mac else names, "linger_was_on": linger_was_on,
                        "linger_set": before_linger_set}
    I._save(env, rec)
    for path, text in plan.items():
        I._atomic_write(Path(path), text, 0o600)
    if mac:
        say("Written. This is UNTRIED on a Mac. To use them: "
            + "; ".join(f"launchctl load {p}" for p in plan))
        return 0
    I._stop_all(env, rec, say)          # the processes setup started by hand: systemd takes over
    e = dict(os.environ)
    for cmd in (ctl("daemon-reload"), ctl("enable", "--now", *names)):
        if env.execute(cmd, e) != 0:
            say(f"  FAILED: {' '.join(cmd)}. The files are written and recorded; undo with "
                "`./osiris setup --no-autostart`.")
            return 1
    if want_linger and not linger_was_on and not before_linger_set:
        user = os.environ.get("USER", "")
        if env.execute(["loginctl", "enable-linger", user], e) == 0:
            boot = rec["autostart"]
            if isinstance(boot, dict):
                boot["linger_set"] = True
            I._save(env, rec)
        else:
            say("  Could not switch on lingering, so the services start at your next login, "
                f"not at boot. To start at boot: sudo loginctl enable-linger {user or '$USER'}")
    say("Autostart is on: after a restart of the computer the servers start by themselves. "
        "Undo with `./osiris setup --no-autostart`.")
    return 0


def sync_units(env: I.Env, rec: dict[str, object], say: Callable[[str], None],
               offline: bool) -> None:
    """Autostart was switched on for some services; the install now has more (a worker asked for
    later with --with-worker). Show the new service file like the others, record it, write it,
    and enable it. Never replaces a file setup did not make; never removes a service."""
    boot = rec.get("autostart")
    if not isinstance(boot, dict) or boot.get("kind") != "systemd":
        return
    have = {str(f) for f in boot.get("files", [])}
    new = {p: t for p, t in autostart_plan(env, rec, offline).items() if p not in have}
    if not new:
        return
    for path in new:
        if Path(path).exists():
            say(f"  Refusing to start the worker with autostart: {path} exists and setup did "
                "not write it.")
            return
    say("Autostart gets one more service file, because this install now has a worker:")
    for path, text in new.items():
        say(f"\n  {path}")
        for line in text.splitlines():
            say(f"      {line}")
    names = [Path(p).name for p in new]
    boot["files"] = sorted(have | set(new))        # recorded first, so --no-autostart removes it
    boot["units"] = sorted({*(str(u) for u in boot.get("units", [])), *names})
    I._save(env, rec)
    for path, text in new.items():
        I._atomic_write(Path(path), text, 0o600)
    for cmd in (ctl("daemon-reload"), ctl("enable", *names)):
        if env.execute(cmd, dict(os.environ)) != 0:
            say(f"  FAILED: {' '.join(cmd)}. The file is written and recorded; undo with "
                "`./osiris setup --no-autostart`.")
            return


def disable_autostart(env: I.Env, say: Callable[[str], None] = print) -> int:
    rec = I.read_record(env)
    I.say_refused(rec, say)
    boot = rec.get("autostart")
    if not isinstance(boot, dict):
        say("Autostart is not on; nothing to undo.")
        return 0
    e = dict(os.environ)
    units = [str(u) for u in boot.get("units", [])]
    if boot.get("kind") == "systemd" and units:
        if env.execute(ctl("disable", "--now", "--", *units), e) != 0:
            say(f"  FAILED: `systemctl --user disable --now {' '.join(units)}`. Nothing was "
                "removed: the files and the record are still here, so running the same "
                "command again tries again.")
            return 1
    for path in boot.get("files", []):
        Path(str(path)).unlink(missing_ok=True)
    if boot.get("kind") == "systemd":
        if env.execute(ctl("daemon-reload"), e) != 0:
            say("  The files are removed, but `systemctl --user daemon-reload` failed; run it "
                "yourself so systemd forgets them.")
    if boot.get("linger_set"):
        if env.execute(["loginctl", "disable-linger", os.environ.get("USER", "")], e) == 0:
            say("Lingering is switched off again (setup had switched it on).")
        else:
            say("  Could not switch lingering off again; `loginctl disable-linger "
                f"{os.environ.get('USER', '$USER')}` does it.")
    rec.pop("autostart", None)
    I._save(env, rec)
    say("Autostart is off and its files are removed."
        + (" The servers it was running are stopped too; `./osiris setup --yes` starts them "
           "again." if units else ""))
    return 0


# --- the way out ------------------------------------------------------------------------------

def _without_entry(tool: str, text: str, url: str, orig: str | None) -> str | None:
    """`text` with setup's own entry taken out, or None when that cannot be done so that the
    result is exactly the old content minus that entry (a person may have edited the file
    under our table or around our entry): then the file is left alone."""
    import copy
    import tomllib

    if tool == "codex":
        block = I.codex_entry_text(url)
        now = tomllib.loads(text)
        want = copy.deepcopy(now)
        servers = want.get("mcp_servers")
        if not isinstance(servers, dict) or "osiris" not in servers:
            return None
        servers.pop("osiris")
        if not servers:
            want.pop("mcp_servers")
        if block not in text:
            return None
        out = text.replace("\n" + block, "", 1) if ("\n" + block) in text else text.replace(
            block, "", 1)
        return out if tomllib.loads(out) == want else None
    cfg = json.loads(text)
    want = copy.deepcopy(cfg)
    servers = want.get("mcp")
    if not isinstance(servers, dict) or servers.get("osiris", {}).get("url") != url:
        return None
    servers.pop("osiris")
    if not servers and orig is not None and "mcp" not in json.loads(orig):
        want.pop("mcp")                # setup created the section: it goes with its entry
    out = json.dumps(want, indent=2) + "\n"
    return out if json.loads(out) == want else None


def _restore_tool_file(env: I.Env, tool: str, meta: dict[str, object],
                       say: Callable[[str], None], url: str) -> None:
    path = Path(str(meta["path"]))
    if sha(path) == meta.get("after"):  # still exactly what setup wrote: put the old bytes back
        if meta.get("existed") and meta.get("orig"):
            try:
                old = Path(str(meta["orig"])).read_bytes().decode()
            except (OSError, ValueError):
                say(f"  {tool}: the copy of {path} that setup kept is gone, so the file cannot "
                    "be put back byte for byte; taking back only setup's entry instead")
            else:
                I._atomic_write(path, old, None)
                say(f"  {tool}: {path} put back byte for byte")
                return
        else:
            path.unlink(missing_ok=True)
            say(f"  {tool}: {path} did not exist before; removed")
            return
    if not path.exists():
        say(f"  {tool}: {path} is gone already")
        return
    orig = None
    if meta.get("orig"):
        try:
            orig = Path(str(meta["orig"])).read_text()
        except OSError:
            orig = None
    try:                                 # the person edited it since: take back only our entry
        out = _without_entry(tool, path.read_text(), url, orig)
    except (OSError, ValueError, AttributeError):
        out = None
    if out is not None:
        I._atomic_write(path, out, None)
        say(f"  {tool}: took back setup's entry from {path}, the rest untouched")
        return
    say(f"  {tool}: {path} changed since setup wrote it in a way setup cannot undo safely; "
        "left alone. Remove the 'osiris' entry (the [mcp_servers.osiris] table, or "
        '"mcp" -> "osiris") by hand.')


def _claude_entry_url(home: Path) -> str | None:
    try:
        data = json.loads((home / ".claude.json").read_text())
        return str(data["mcpServers"]["osiris"]["url"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _undo_claude(env: I.Env, say: Callable[[str], None], url: str) -> None:
    """Claude Code's settings file holds sign-in data and is rewritten all the time: setup keeps
    no copy of it and always asks Claude Code itself to take its entry back, but only an entry
    that still points where setup pointed it."""
    if not I._claude_user_has_osiris(env.home):
        say("  claude: no osiris entry to take back")
        return
    now = _claude_entry_url(env.home)
    if now != url:
        say(f"  claude: its osiris entry points at {now or 'somewhere else'}, not at the server "
            "setup made; it is yours now and was left alone")
        return
    rc = env.execute(["claude", "mcp", "remove", "osiris", "--scope", "user"],
                     dict(os.environ))
    say("  claude: took back the entry setup added" if rc == 0 else
        "  claude: could not take the entry back; run `claude mcp remove osiris --scope user`")


def _setup_fits(env: I.Env, rec: dict[str, object]) -> bool:
    """Does the record say this install is made from this checkout: its project, the compose
    file setup uses here (which exists here), and a database port."""
    name = I._compose_file(env)
    return (rec.get("project") == env.project and rec.get("compose") == name
            and (env.repo / name).is_file() and isinstance(rec.get("db_port"), int))


def _inside(folder: str, repo: Path) -> bool:
    try:
        return Path(folder).resolve().is_relative_to(repo.resolve())
    except OSError:
        return False


def uninstall(env: I.Env, say: Callable[[str], None] = print, *, check: bool = False,
              delete_data: str | None = None, yes: bool = False,
              ask: Callable[[str], str] = input) -> int:
    rec = I.read_record(env)
    if not rec:
        say("Setup has not made an install here; nothing to take away.")
        return 2
    for key, attr in (("project", "project"), ("db_port", "db_port"),
                      ("redis_port", "redis_port")):
        if rec.get(key):
            setattr(env, attr, rec[key])
    env.passwords = str(rec.get("passwords", "default"))
    I.say_refused(rec, say)     # the whole record is read and checked before anything is stopped
    boot = rec.get("autostart")
    edited = rec.get("edited") if isinstance(rec.get("edited"), dict) else {}
    reg = rec.get("registered")
    registered = [str(t) for t in reg] if isinstance(reg, list) else []
    made_raw = rec.get("made")
    made = [str(m) for m in made_raw] if isinstance(made_raw, list) else []
    url = f"http://127.0.0.1:{rec.get('mcp_port')}/mcp"
    compose = ["docker", "compose", "-p", env.project, "-f",
               str(env.repo / I._compose_file(env))]
    folders = env.project_folders(env.project)
    if folders is None:
        say(f"Docker did not say which folder the containers of project {env.project} were made "
            "from, so nothing was changed. Is Docker running?")
        return 1
    others = sorted(f for f in folders if not _inside(f, env.repo))
    there = [f for f in others if Path(f).exists()]
    if there:
        say(f"The Docker project {env.project} belongs to {there[0]}, not to this checkout "
            f"({env.repo}); nothing was changed. Run the uninstall from there, or remove those "
            "containers with Docker yourself.")
        return 2
    for moved in others:
        say(f"The containers of project {env.project} were made from {moved}, which is not there "
            f"any more (was this checkout moved to {env.repo}?). Going on.")
    # Compose records no folder on a volume: with no container left (after a stop with down) the
    # volumes cannot say where they came from
    volumes_only = not folders and env.project_exists(env.project)
    if volumes_only and delete_data is not None and not _setup_fits(env, rec):
        say(f"Docker does not record where the volumes of project {env.project} came from, and "
            "no container of it is left to say. They are deleted only when this checkout's own "
            "setup record names the project and its compose file; it does not, so nothing was "
            "changed.")
        return 2
    wipe = delete_data is not None
    if wipe and delete_data != env.project:
        say(f"--delete-data needs the project's name typed exactly ({env.project}); "
            "nothing was changed.")
        return 2
    holds = [f"the data: the Docker volumes of project {env.project}",
             f"the passwords: {I._secrets_dir(env)}", f"the copies: {env.state_dir / 'copies'}"]
    if "key" in made:       # only a key setup itself made is ever deleted
        holds.append(f"the encryption key setup made: {env.key}")
    kept_key = [] if "key" in made else [f"the encryption key: {env.key} (it was not made by "
                                          "setup, so it stays in every case)"]
    todo = ["stop the servers setup started",
            *(["switch autostart off and remove its files"] if boot else []),
            *[f"take back the {t} entry setup added" for t in registered],
            f"remove the containers of project {env.project} (the volumes stay)"
            if not wipe else f"remove the containers AND the data volumes of {env.project}",
            "remove setup's run folder, install.env and the private copies of your tools' "
            "settings (state/originals)"]
    if not wipe:
        todo.append("write one more copy of your records before anything is removed")
    say("Uninstall would:")
    for item in todo:
        say(f"  - {item}")
    if wipe:
        say("AND DELETE, which cannot be undone, only if the containers and volumes really "
            "go first: " + "; ".join(holds))
        for item in kept_key:
            say(f"It KEEPS {item}")
    else:
        say("It KEEPS your records, and says where they are:")
        for item in [*holds, *kept_key]:
            say(f"  - {item}")
        say("Setup again later reuses them; to delete them for good: "
            f"`./osiris setup --uninstall --delete-data {env.project}`")
    if check:
        say("Checks only: nothing was changed.")
        return 0
    if not yes and ask("Type yes to go ahead: ").strip().lower() != "yes":
        say("Nothing was changed.")
        return 1
    if not wipe:
        copy = I.backup_database(env, say, tag="uninstall")
        if copy is None:
            say("The copy of your records could not be made, so nothing was removed. "
                "(Is the database container running? `./osiris setup --yes` starts it.)")
            return 1
        say(f"  copy of your records: {copy}")
        installer_restore.drop_set_aside(env, say)
    if isinstance(boot, dict):
        disable_autostart(env, say)
        rec = I.read_record(env)
    I._stop_all(env, rec, say)
    for tool in registered:
        meta = edited.get(tool) if isinstance(edited, dict) else None
        if tool == "claude":
            _undo_claude(env, say, url)
        elif isinstance(meta, dict):
            _restore_tool_file(env, tool, meta, say, url)
        else:
            say(f"  {tool}: setup kept no record of the file it changed; left alone")
    e = dict(os.environ)
    e["OSIRIS_SECRETS_DIR"] = str(I._secrets_dir(env))
    down = env.execute([*compose, "down", *(["-v"] if wipe else [])], e)
    left = env.project_exists(env.project)
    if down != 0 or (wipe and left):
        say(f"  FAILED: the containers{' and volumes' if wipe else ''} of project {env.project} "
            "could not be removed (is Docker running, is a volume in use?). Nothing else was "
            "deleted: your passwords, key, copies and record are all still here, and so is "
            "the data. Fix that and run the same command again.")
        return 1
    shutil.rmtree(env.run_dir, ignore_errors=True)
    shutil.rmtree(env.state_dir / "originals", ignore_errors=True)
    I._install_env_path(env).unlink(missing_ok=True)
    if wipe:
        for gone in (I._secrets_dir(env), env.state_dir / "copies"):
            shutil.rmtree(gone, ignore_errors=True)
        (env.state_dir / "last_copy.json").unlink(missing_ok=True)
        if "key" in made:
            env.key.unlink(missing_ok=True)
            Path(str(env.key) + ".fingerprint.json").unlink(missing_ok=True)
        stayed = [p for p in (I._secrets_dir(env), env.state_dir / "copies",
                              env.state_dir / "last_copy.json",
                              *([env.key] if "key" in made else []))
                  if p.exists()]
        if stayed:
            # the record stays, so that running the same command again knows what is left
            say("NOT everything was deleted. Still here: " + ", ".join(str(p) for p in stayed)
                + ". Remove them by hand (check who owns them and whether the folder is "
                "read-only) and run the same command again; setup's record is kept for that.")
            return 1
        env.record.unlink(missing_ok=True)
        say("Everything of this install, including your records, is deleted.")
    else:
        rec = I.read_record(env)
        for gone_key in ("processes", "registered", "edited", "autostart"):
            rec.pop(gone_key, None)
        rec["state"] = "uninstalled"
        I._save(env, rec)
        say("Uninstalled. Your records are kept (see above). "
            "`./osiris setup --yes` brings the install back on the same data.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(0)
