# ruff: noqa: E501
"""Bring an older install over from the public database password to random ones.

`osiris deploy` and the repair of `osiris setup` call `move()`. It says beforehand what it will do, asks nobody
to type or remember anything, can be cut off at any step and run again, and goes back to how things were with
one plain sentence when a step fails. A password is never put in an argument, a log, a message or the journal:
the SQL for the database goes in on standard input, Redis reads a config file, and the address that the
services read stands in one file only the person can read.

What is looked at first is what is really there: the two containers are read with `docker inspect` (image, ports,
volumes, restart rule, command), because an older install may have been started with plain `docker run` (deploy/up.sh)
and not by a compose file. A shape that is not known is refused in a sentence, and nothing is changed.
Somebody who brings their own database is left alone and only told.

Two ways are tried by the tests with a stand-in for docker: the compose shape and the plain `docker run` shape."""

from __future__ import annotations

import json
import os
import re
import secrets as _secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PUBLIC = "osiris"
# the steps, in order; the journal says which was done last
STEPS = (
    "planned",
    "secrets",
    "kept",
    "stopped",
    "database",
    "redis",
    "env",
    "units",
    "readers",
    "proved",
    "done",
)
REDIS_CONF_AT = "/run/secrets/redis_conf"
REDIS_START = (
    "cp /run/secrets/redis_conf /data/redis.conf && chmod 600 /data/redis.conf && "
    "exec docker-entrypoint.sh redis-server /data/redis.conf"
)


class Refused(Exception):
    """Nothing was changed, and the sentence says why."""


@dataclass(frozen=True)
class Mount:
    kind: str  # volume or bind
    name: str  # the volume's name (empty for a bind)
    source: str
    dest: str
    rw: bool = True


@dataclass(frozen=True)
class Box:
    """One container as it really is."""

    name: str
    image: str
    restart: str
    ports: tuple[tuple[str, str, str], ...]  # (host address, host port, container port)
    mounts: tuple[Mount, ...]
    entrypoint: tuple[str, ...]
    cmd: tuple[str, ...]
    labels: dict[str, str] = field(default_factory=dict)
    network: str = ""  # the network it is in ("" or "bridge" or "default" is the plain one)
    memory: int = 0  # a memory limit in bytes, 0 for none
    health: bool = False  # it has a health check of its own


def parse_inspect(raw: str) -> Box:
    """`docker inspect <name>` (never its environment: that holds the password)."""
    data = json.loads(raw)
    d = data[0] if isinstance(data, list) else data
    cfg, host = d.get("Config") or {}, d.get("HostConfig") or {}
    ports = tuple(
        (b.get("HostIp") or "127.0.0.1", str(b.get("HostPort")), cport.split("/")[0])
        for cport, binds in (host.get("PortBindings") or {}).items()
        for b in (binds or [])
    )
    mounts = tuple(
        Mount(
            m.get("Type", ""),
            m.get("Name") or "",
            m.get("Source") or "",
            m.get("Destination") or "",
            bool(m.get("RW", True)),
        )
        for m in d.get("Mounts") or []
    )
    return Box(
        str(d.get("Name", "")).lstrip("/"),
        str(cfg.get("Image", "")),
        str((host.get("RestartPolicy") or {}).get("Name") or ""),
        ports,
        mounts,
        tuple(cfg.get("Entrypoint") or ()),
        tuple(cfg.get("Cmd") or ()),
        dict(cfg.get("Labels") or {}),
        str(host.get("NetworkMode") or ""),
        int(host.get("Memory") or 0),
        bool(cfg.get("Healthcheck")),
    )


def shape_of(box: Box) -> str:
    """compose (made by a compose file), plain (docker run) or unknown."""
    if box.labels.get("com.docker.compose.project"):
        return "compose"
    return "plain" if box.name else "unknown"


def redis_options(cmd: tuple[str, ...]) -> list[str]:
    """The options of the old command (`redis-server --save 60 1 --appendonly yes`) as config lines, so the new
    container keeps them. A password already there, or a replica, is not ours to change."""
    if not cmd or cmd[0] != "redis-server":
        raise Refused(
            "The Redis container was started with a command this move does not know, so nothing was changed."
        )
    lines: list[str] = []
    rest = list(cmd[1:])
    while rest:
        word = rest.pop(0)
        if not word.startswith("--"):
            raise Refused(
                "The Redis container was started with a command this move does not know, so nothing was changed."
            )
        key, values = word[2:], []
        while rest and not rest[0].startswith("--"):
            values.append(rest.pop(0))
        if key in ("requirepass", "replicaof", "slaveof", "masterauth"):
            raise Refused(
                "Redis already has a password or follows another one, so it was left as it is."
            )
        lines.append(" ".join([key, *values]))
    return lines


def redis_create_argv(old: Box, conf: Path, name: str = "") -> list[str]:
    """The new Redis: the same name, image, ports, volumes and restart rule, with its config (and so its
    password) read from a file. Nothing secret is in the arguments."""
    if old.network not in ("", "default", "bridge") or old.memory or old.health:
        raise Refused(
            "The Redis container is in a network of its own, has a memory limit or a health check, which"
            " a new one would lose, so nothing was changed."
        )
    argv = [
        "docker",
        "create",
        "--name",
        name or old.name,
        "--restart",
        old.restart or "unless-stopped",
    ]
    for ip, hport, cport in old.ports:
        argv += ["-p", f"{ip}:{hport}:{cport}"]
    for m in old.mounts:
        if m.kind == "volume" and m.name:
            argv += ["--mount", f"type=volume,src={m.name},dst={m.dest}"]
        elif m.kind == "bind":
            argv += ["--mount", f"type=bind,src={m.source},dst={m.dest}" + ("" if m.rw else ",ro")]
        else:
            raise Refused(
                "The Redis container keeps its data in a volume this move does not know, so nothing was changed."
            )
    argv += [
        "--mount",
        f"type=bind,src={conf},dst={REDIS_CONF_AT},ro",
        old.image,
        "sh",
        "-c",
        REDIS_START,
    ]
    return argv


def _holds_address(text: str) -> bool:
    return any(
        line.startswith(("Environment=DATABASE_URL=", "Environment=REDIS_URL="))
        for line in text.splitlines()
    )


def _is_public(url: str) -> bool:
    return f"{PUBLIC}:{PUBLIC}@" in url


@dataclass
class Reader:
    """A user unit that holds the address of the database or of Redis."""

    path: Path

    def app_name(self) -> str:
        for line in self.path.read_text().splitlines():
            if line.startswith("Environment=OSIRIS_APPLICATION_NAME="):
                return line.split("=", 2)[2].strip()
            if line.startswith("Environment=DATABASE_URL=") and "application_name=" in line:
                return line.split("application_name=", 1)[1].split("&")[0].strip().strip('"')
        return ""


def rewrite_unit(text: str, install_env: str, app: str) -> str:
    """A unit without the address in it: it reads the one file, and keeps its own name for the database."""
    out, put = [], False
    for line in text.splitlines():
        if line.startswith(("Environment=DATABASE_URL=", "Environment=REDIS_URL=")):
            if not put:
                out.append(f"EnvironmentFile={install_env}")
                if app:
                    out.append(f"Environment=OSIRIS_APPLICATION_NAME={app}")
                put = True
            continue
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


@dataclass
class Ops:
    """What the move does to the world; the tests give stand-ins for all of it."""

    docker: Callable[
        [list[str], str | None], tuple[int, str]
    ]  # argv, standard input -> (code, output)
    connect: Callable[[str], bool]  # database address -> can it `select 1`
    systemctl: Callable[[list[str]], int]
    say: Callable[[str], None] = print
    # a service is active and answers (given time to come up)
    alive: Callable[[str], bool] = lambda name: True  # noqa: E731
    # `docker compose` with extra environment (the installs made by `osiris setup`)
    compose: Callable[[list[str], dict[str, str]], tuple[int, str]] = lambda argv, env: (1, "")  # noqa: E731


@dataclass
class Plan:
    state_dir: Path
    install_env: Path
    units: list[Path]
    others: list[Path]  # files of other people that name the address: never changed, named
    pg: str = "osiris-pg"
    redis: str = "osiris-redis"
    db_host: str = "127.0.0.1"
    db_port: str = "5601"
    redis_port: str = "6396"
    # the services in the order they are started again, and the sockets that hold their ports
    services: list[str] = field(default_factory=list)
    sockets: list[str] = field(default_factory=list)


# ---- files: every write is made beside and renamed, so a cut leaves the old or the new, never half


def _write_atomic(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o777
        except OSError:
            mode = 0o644
    tmp = path.with_name(path.name + ".new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _private(path: Path, text: str) -> None:
    _write_atomic(path, text, 0o600)


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def _merge_env(path: Path, updates: dict[str, str]) -> None:
    """Only the given keys change; every other line of the file stays as it is."""
    lines = path.read_text().splitlines() if path.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        key = line.partition("=")[0].strip()
        if "=" in line and key in updates and not line.lstrip().startswith("#"):
            if key not in seen:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
            continue
        out.append(line)
    for key, value in updates.items():
        if key not in seen:
            out.append(f"{key}={value}")
    _private(path, "\n".join(out) + "\n")


# ---- the journal: it says only how far the move got, never a secret


def _journal(plan: Plan) -> Path:
    return plan.state_dir / "secrets-move.json"


def _stage(plan: Plan) -> str:
    try:
        return str(json.loads(_journal(plan).read_text()).get("stage", "planned"))
    except (OSError, ValueError):
        return "planned"


def _backing(plan: Plan) -> bool:
    """True while the putting back has not been proved: the next run finishes it first."""
    try:
        return bool(json.loads(_journal(plan).read_text()).get("back", False))
    except (OSError, ValueError):
        return False


def _body(plan: Plan) -> dict[str, Any]:
    try:
        body = json.loads(_journal(plan).read_text())
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _mark(plan: Plan, stage: str, back: bool = False) -> None:
    body = _body(plan)
    body.update({"stage": stage, "back": back})
    _private(_journal(plan), json.dumps(body))


def _ran(plan: Plan) -> list[str] | None:
    """The services that were running when the move began (they are stopped during it and started
    again at the end, or on the way back); None before they were noted."""
    got = _body(plan).get("ran")
    return [str(x) for x in got] if isinstance(got, list) else None


def _set_ran(plan: Plan, names: list[str]) -> None:
    body = _body(plan)
    body["ran"] = names
    body.setdefault("stage", "planned")
    body.setdefault("back", False)
    _private(_journal(plan), json.dumps(body))


def _services(plan: Plan) -> list[str]:
    ran = _ran(plan)
    return ran if ran is not None else plan.services


def _keepname(path: Path) -> str:
    """A name for the kept copy of a file; drop-ins of different units share their file name."""
    return f"{path.parent.name}__{path.name}" if path.parent.name.endswith(".d") else path.name


def _advance(plan: Plan, stage: str) -> None:
    """Mark a stage before its work is done, and never go back to an earlier one."""
    if not _reached(plan, stage):
        _mark(plan, stage)


def _reached(plan: Plan, stage: str) -> bool:
    return STEPS.index(_stage(plan)) >= STEPS.index(stage) if _stage(plan) in STEPS else False


def _make(plan: Plan) -> dict[str, str]:
    """The random passwords, made once and never overwritten (a second run reads them)."""
    folder = plan.state_dir / "secrets"
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    got: dict[str, str] = {}
    for name in ("postgres_password", "redis_password"):
        path = folder / name
        if not path.exists():
            _private(path, _secrets.token_hex(24))
        got[name] = path.read_text().strip()
    return got


def _redis_conf(plan: Plan, redis_password: str, options: list[str]) -> Path:
    extra = [o for o in options if o.split()[0] not in ("requirepass", "bind")]
    text = "\n".join([f"requirepass {redis_password}", "bind * -::*", *extra]) + "\n"
    path = plan.state_dir / "secrets" / "redis.conf"
    _private(path, text)
    return path


def _address(plan: Plan, pw: str, app: str = "") -> str:
    return f"postgresql://{PUBLIC}:{pw}@{plan.db_host}:{plan.db_port}/osiris" + (
        f"?application_name={app}" if app else ""
    )


# The password goes to the database on standard input, and the session first stops the server from
# writing statements, errors and slow statements into its log: a failed ALTER ROLE would put its
# own text, with the password, there.
QUIET = (
    "SET log_statement = 'none';\n"
    "SET log_min_error_statement = 'panic';\n"
    "SET log_min_duration_statement = -1;\n"
)


def _set_role_password(ops: Ops, container: str, password: str) -> bool:
    sql = QUIET + f"ALTER ROLE {PUBLIC} WITH PASSWORD '{password}';\n"
    code, _ = ops.docker(
        [
            "docker",
            "exec",
            "-i",
            container,
            "psql",
            "-U",
            PUBLIC,
            "-d",
            "osiris",
            "-v",
            "ON_ERROR_STOP=1",
        ],
        sql,
    )
    return code == 0


def describe(plan: Plan, resumed: bool = False) -> list[str]:
    """What will be done, in words, said before anything is done."""
    out = []
    if resumed:
        out.append("A password move that was cut off is finished first.")
    out += [
        "Your database and Redis use the public password. This will give them random ones, made on this computer.",
        "Nothing is asked of you. The data stays where it is. If a step fails, everything goes back as it was.",
    ]
    if plan.others:
        out.append(
            "These files of other people name the database and are NOT changed: "
            + ", ".join(str(p) for p in plan.others)
            + ". Their owners need the new address from "
            + str(plan.install_env)
            + "."
        )
    return out


def _box(ops: Ops, name: str) -> Box | None:
    code, raw = ops.docker(["docker", "inspect", name], None)
    if code != 0 or not raw.strip():
        return None
    try:
        return parse_inspect(raw)
    except (ValueError, KeyError, IndexError):
        return None


def _is_new_redis(box: Box) -> bool:
    return any(m.dest == REDIS_CONF_AT for m in box.mounts)


def _stop_services(
    names: list[str], sockets: list[str], ops: Ops, strict: bool = True
) -> list[str]:
    """Stop the services (and the sockets that would start them again at the first caller) and wait
    for it: `systemctl stop` returns when they are down. Returns those that are still active."""
    for sock in sockets:
        ops.systemctl(["--user", "stop", sock])
    for s in reversed(names):
        ops.systemctl(["--user", "stop", s])
    still = [s for s in names if ops.systemctl(["--user", "is-active", "--quiet", s]) == 0]
    return still if strict else []


def _start_services(names: list[str], sockets: list[str], ops: Ops) -> None:
    """Start each service ONCE, never restart one that systemd is starting by itself. A leftover empty
    credentials folder of a stopped unit is removed first (see src/unit_credentials.py)."""
    from src.unit_credentials import clear_leftover

    ops.systemctl(["--user", "daemon-reload"])
    for s in names:
        active = ops.systemctl(["--user", "is-active", "--quiet", s]) == 0
        clear_leftover(s, active=active, say=ops.say)
    for sock in sockets:
        ops.systemctl(["--user", "start", sock])
    for s in names:
        ops.systemctl(["--user", "start", s])


def needed(plan: Plan, ops: Ops) -> bool:
    """True when this computer still uses the public password, or a move was cut off half way. The
    journal is looked at FIRST: after a hard stop the database may already have its new password
    while the units still have the old one, and then the public address answers nothing."""
    stage = _stage(plan)
    if stage == "done":
        return False
    if stage != "planned":
        return True
    mine = _read_env(plan.install_env).get("DATABASE_URL", "")
    if mine:
        return _is_public(mine) and ops.connect(mine)
    if not any(_holds_address(u.read_text()) for u in plan.units if u.exists()):
        return False
    return ops.connect(f"postgresql://{PUBLIC}:{PUBLIC}@{plan.db_host}:{plan.db_port}/osiris")


def adopt_address(plan: Plan) -> str:
    """The units that read the install file need one. When the move does not change a database
    (somebody's own, or a shape it refuses), the file is made from the address the old units
    carry, and nothing else is changed. Returns a sentence, or an empty one."""
    if _read_env(plan.install_env).get("DATABASE_URL"):
        return ""
    found: dict[str, str] = {}
    for unit in plan.units:
        if not unit.exists():
            continue
        for line in unit.read_text().splitlines():
            if line.startswith("Environment=DATABASE_URL="):
                found.setdefault(
                    "DATABASE_URL", line.split("=", 2)[2].split("?")[0].strip().strip('"')
                )
            elif line.startswith("Environment=REDIS_URL="):
                found.setdefault("REDIS_URL", line.split("=", 2)[2].strip().strip('"'))
    if "DATABASE_URL" not in found:
        return ""
    _merge_env(plan.install_env, found)
    return f"The address the services use was kept as it is, in {plan.install_env}."


def move(plan: Plan, ops: Ops) -> tuple[bool, str]:
    """True and a sentence when it is done (or was done before); False and a sentence when it was not,
    and then things are as they were. Every step can be done twice, so a move that was cut off (even
    by a hard stop) is finished by running it again."""
    if _stage(plan) == "done":
        return True, "The passwords were moved before; nothing to do."
    if _backing(plan):  # a putting back that was not proved is finished before anything else
        problems = _back(plan, ops)
        if problems:
            return False, _wasnt_back(problems)
        return (
            False,
            "An earlier move was put back; nothing is changed. It is tried again at the next run.",
        )
    resumed = _stage(plan) != "planned"
    for line in describe(plan, resumed):
        ops.say(line)
    changed = resumed
    try:
        pg = _box(ops, plan.pg)
        if pg is None:
            raise Refused(
                "The database container was not found by the name this move expects, so nothing was changed."
            )
        if pg.ports and not any(p[1] == plan.db_port for p in pg.ports):
            raise Refused(
                "The database does not listen where the services look for it, so it is somebody's own and was left alone."
            )
        current = _box(ops, plan.redis)
        before_box = _box(ops, plan.redis + "-before")
        if current is not None and before_box is not None and not _is_new_redis(current):
            raise Refused(
                "Redis is there twice under names this move does not know, so nothing was changed."
            )
        redis_done = current is not None and _is_new_redis(current)
        source = None if redis_done else (before_box if before_box is not None else current)
        if source is None and not redis_done:
            raise Refused(
                "Redis was not found by the name this move expects, so nothing was changed."
            )
        if source is not None:
            options = redis_options(source.cmd)
            redis_create_argv(
                source, Path("/x"), plan.redis
            )  # refuses a shape it does not know, before anything changes
        else:
            options = []

        secrets_ = _make(plan)
        conf = plan.state_dir / "secrets" / "redis.conf"
        if source is not None or not conf.exists():
            conf = _redis_conf(plan, secrets_["redis_password"], options)
        _advance(plan, "secrets")
        changed = True

        # what is put back from: the units and the install file as they were, kept once
        keep = plan.state_dir / "before"
        keep.mkdir(parents=True, exist_ok=True)
        keep.chmod(0o700)
        for p in plan.units:
            if not (keep / _keepname(p)).exists() and _holds_address(p.read_text()):
                _private(keep / _keepname(p), p.read_text())
        if not (keep / "install.env.had").exists() and not (keep / "install.env.none").exists():
            if plan.install_env.exists():
                _private(keep / "install.env.had", plan.install_env.read_text())
            else:
                _private(keep / "install.env.none", "")
        _advance(plan, "kept")

        # the services that use the database or Redis are stopped (and waited for) before either is
        # touched, so nothing restarts by itself on a Redis that is away; the journal says which
        # ran, so a hard stop in between starts them again
        if _ran(plan) is None:
            _set_ran(plan, list(plan.services))
        _advance(plan, "stopped")
        still = _stop_services(_services(plan), plan.sockets, ops)
        if still:
            raise Refused(f"{', '.join(still)} would not stop, so everything was put back.")

        # the database: the new password is set from inside, the stored data is not touched
        _advance(plan, "database")
        if not _set_role_password(ops, plan.pg, secrets_["postgres_password"]):
            raise Refused("The database would not take a new password, so nothing was changed.")

        # Redis: the old container is kept under another name until everything is proved
        _advance(plan, "redis")
        if source is not None:
            if before_box is None:
                ops.docker(["docker", "stop", plan.redis], None)
                ops.docker(["docker", "rename", plan.redis, plan.redis + "-before"], None)
            code, _ = ops.docker(redis_create_argv(source, conf, plan.redis), None)
            if code != 0:
                raise Refused("Redis could not be made again, so it was put back.")
        code, _ = ops.docker(["docker", "start", plan.redis], None)
        if code != 0:
            raise Refused("The new Redis did not start, so it was put back.")

        # the services read one private file: only the two addresses in it change
        _advance(plan, "env")
        _merge_env(
            plan.install_env,
            {
                "DATABASE_URL": _address(plan, secrets_["postgres_password"]),
                "REDIS_URL": f"redis://:{secrets_['redis_password']}@127.0.0.1:{plan.redis_port}/0",
            },
        )
        _advance(plan, "units")
        for p in plan.units:
            text = p.read_text()
            if _holds_address(text):
                _write_atomic(p, rewrite_unit(text, str(plan.install_env), Reader(p).app_name()))
        _start_services(_services(plan), plan.sockets, ops)
        _advance(plan, "readers")

        # prove: every reader's address answers, Redis answers, and each service is up and answering
        for p in plan.units:
            if not ops.connect(_address(plan, secrets_["postgres_password"], Reader(p).app_name())):
                raise Refused(
                    f"{p.name} could not connect with the new password, so everything was put back."
                )
        code, out = ops.docker(
            ["docker", "exec", "-i", plan.redis, "redis-cli"],
            f"AUTH {secrets_['redis_password']}\nPING\n",
        )
        if code != 0 or "PONG" not in out:
            raise Refused("Redis did not answer with its new password, so everything was put back.")
        for s in _services(plan):
            if not ops.alive(s):
                raise Refused(
                    f"{s} did not come up and answer with the new password, so everything was put back."
                )
        still_open = ops.connect(_address(plan, PUBLIC))
        _mark(plan, "proved")
    except Refused as why:
        return False, _failed(str(why), changed, _back(plan, ops) if changed else [])
    except Exception as exc:  # noqa: BLE001 - any failure goes back, in one sentence
        return False, _failed(
            f"The move could not be finished ({type(exc).__name__}), so everything was put back.",
            True,
            _back(plan, ops),
        )
    # The move is complete once it is proved: it is marked first, and the clean-up after it may
    # fail without harm (a stopped old Redis may be left, which holds no password).
    _mark(plan, "done")
    try:
        for p in (plan.state_dir / "before").glob("*"):
            p.unlink()
        ops.docker(["docker", "rm", plan.redis + "-before"], None)
    except Exception:  # noqa: BLE001
        pass
    said = "Moved."
    if plan.others:
        said = (
            "Moved. Not changed, and still using the old address: "
            + ", ".join(str(p) for p in plan.others)
            + "."
        )
    return True, said + (" " + _OPEN if still_open else "")


def _wasnt_back(problems: list[str]) -> str:
    return (
        "Not everything could be put back (" + ", ".join(problems) + "). It is not forgotten:"
        " the next run finishes the putting back first."
    )


def _failed(why: str, changed: bool, problems: list[str]) -> str:
    """The sentence of a move that did not finish: whether everything is back is said as it is."""
    if not changed:
        return why
    base = re.sub(r", so (everything was put back|it was put back)\.$", ".", why)
    return base + (" Everything was put back." if not problems else " " + _wasnt_back(problems))


_OPEN = (
    "The database still lets in the old password: this address is let in without any password in the"
    " database's pg_hba.conf, which this move cannot close."
)


def _back(plan: Plan, ops: Ops) -> list[str]:
    """Everything is put back as it was, from what is really there and from the copies kept; it can be
    done twice. What did not come back is returned, and then the copies and the journal stay (the next run
    finishes it): they go only when every part is proved."""
    stage = _stage(plan)
    _mark(plan, stage, back=True)
    problems: list[str] = []
    keep = plan.state_dir / "before"
    ran = _services(plan)
    stopped = STEPS.index(stage) >= STEPS.index("stopped")
    if stopped:  # nothing runs while Redis, the database and the files are being put back
        _stop_services(ran, plan.sockets, ops, strict=False)
    try:
        for p in plan.units:
            kept = keep / _keepname(p)
            if kept.exists():
                _write_atomic(p, kept.read_text())
        if (keep / "install.env.had").exists():
            _private(plan.install_env, (keep / "install.env.had").read_text())
        elif (keep / "install.env.none").exists():
            plan.install_env.unlink(missing_ok=True)
    except OSError:
        problems.append("the service files")
    if _box(ops, plan.redis + "-before") is not None:
        ops.docker(["docker", "rm", "-f", plan.redis], None)
        if ops.docker(["docker", "rename", plan.redis + "-before", plan.redis], None)[0] != 0:
            problems.append("Redis")
        elif ops.docker(["docker", "start", plan.redis], None)[0] != 0:
            problems.append("Redis (it does not start)")
    old = _box(ops, plan.redis)
    if old is not None and _is_new_redis(old) and "Redis" not in problems:
        problems.append("Redis (the new one is still there)")
    if STEPS.index(stage) >= STEPS.index("database"):
        if not _set_role_password(ops, plan.pg, PUBLIC):
            problems.append("the database password")
        elif not ops.connect(_address(plan, PUBLIC)):
            problems.append("the database does not answer to the public password")
    if stopped:
        _start_services(ran, plan.sockets, ops)
        for s in ran:
            if not ops.alive(s):
                problems.append(f"{s} is not up")
    if problems:
        return problems
    for f in keep.glob("*"):
        f.unlink()
    _mark(plan, "planned")
    return []


# ---- installs made by `osiris setup` before random passwords: compose containers, own ports ----


@dataclass
class SetupPlan:
    """An install `osiris setup` made with the public password: compose project, ports and files are
    the ones its setup record names."""

    project: str
    repo: Path
    state_dir: Path
    install_env: Path
    record: Path
    db_port: str
    redis_port: str
    worker: bool
    legacy_file: str = "deploy/compose.install.yml"
    secure_file: str = "deploy/compose.install.secure.yml"
    # the service files setup made for autostart, and their names
    units: list[Path] = field(default_factory=list)
    services: list[str] = field(default_factory=list)
    sockets: list[str] = field(default_factory=list)


def rewrite_setup_unit(text: str, sp: SetupPlan) -> str:
    """A service file made by setup before random passwords: no address in it (it reads the install
    file), and the compose file it starts the containers from is the one with the random passwords."""
    esc = str(sp.install_env).replace("%", "%%")
    out: list[str] = []
    put = False
    for line in text.splitlines():
        if line.startswith("Environment=") and ("DATABASE_URL=" in line or "REDIS_URL=" in line):
            if not put:
                out.append(f"EnvironmentFile={esc}")
                out.append(f"Environment=OSIRIS_SECRETS_DIR={sp.state_dir / 'secrets'}")
                put = True
            continue
        out.append(line.replace(str(sp.repo / sp.legacy_file), str(sp.repo / sp.secure_file)))
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _compose_id(ops: Ops, project: str, service: str) -> str:
    code, out = ops.docker(
        [
            "docker", "ps", "-aq",
            "--filter", f"label=com.docker.compose.project={project}",
            "--filter", f"label=com.docker.compose.service={service}",
        ],
        None,
    )  # fmt: skip
    return out.split()[0] if code == 0 and out.split() else ""


def setup_needed(sp: SetupPlan, ops: Ops) -> bool:
    plan = _as_plan(sp)
    stage = _stage(plan)
    if stage == "done":
        return False
    if stage != "planned":
        return True
    try:
        rec = json.loads(sp.record.read_text())
    except (OSError, ValueError):
        return False
    return rec.get("passwords") != "random" and bool(_compose_id(ops, sp.project, "postgres"))


def _as_plan(sp: SetupPlan) -> Plan:
    return Plan(
        state_dir=sp.state_dir, install_env=sp.install_env, units=[], others=[],
        db_port=sp.db_port, redis_port=sp.redis_port,
    )  # fmt: skip


def _compose_up(sp: SetupPlan, ops: Ops, file: str) -> bool:
    argv = [
        "docker", "compose", "-p", sp.project, "-f", str(sp.repo / file), "up", "-d", "--wait",
        *(["postgres", "redis"] if sp.worker else ["postgres"]),
    ]  # fmt: skip
    extra = {
        "OSIRIS_SECRETS_DIR": str(sp.state_dir / "secrets"),
        "OSIRIS_DB_PORT": sp.db_port,
        "OSIRIS_REDIS_PORT": sp.redis_port,
    }
    code, _ = ops.compose(argv, extra)
    return code == 0


def _set_record(sp: SetupPlan, passwords: str, compose: str) -> None:
    try:
        rec = json.loads(sp.record.read_text())
    except (OSError, ValueError):
        rec = {}
    rec["passwords"], rec["compose"] = passwords, compose
    _private(sp.record, json.dumps(rec, indent=2))


def move_setup(sp: SetupPlan, ops: Ops) -> tuple[bool, str]:
    """The same move for an install made by `osiris setup`: the containers belong to a compose project,
    so Redis is not remade by hand: the install is started again from the file with random passwords
    (same project, same volumes, same ports), after the database has its new password."""
    plan = _as_plan(sp)
    if _stage(plan) == "done":
        return True, "The passwords were moved before; nothing to do."
    if _backing(plan):
        problems = _back_setup(sp, ops)
        if problems:
            return False, _wasnt_back(problems)
        return (
            False,
            "An earlier move was put back; nothing is changed. It is tried again at the next run.",
        )
    resumed = _stage(plan) != "planned"
    for line in describe(plan, resumed):
        ops.say(line)
    changed = resumed
    try:
        pg = _compose_id(ops, sp.project, "postgres")
        if not pg:
            raise Refused(
                "The database of this install is not there to be changed, so nothing was changed."
            )
        if sp.worker and not _compose_id(ops, sp.project, "redis"):
            raise Refused(
                "Redis of this install is not there to be changed, so nothing was changed."
            )
        secrets_ = _make(plan)
        _redis_conf(plan, secrets_["redis_password"], ["appendonly yes", "save 60 1"])
        _advance(plan, "secrets")
        changed = True
        keep = plan.state_dir / "before"
        keep.mkdir(parents=True, exist_ok=True)
        keep.chmod(0o700)
        if not (keep / "setup.json.had").exists() and sp.record.exists():
            _private(keep / "setup.json.had", sp.record.read_text())
        if not (keep / "install.env.had").exists() and not (keep / "install.env.none").exists():
            if sp.install_env.exists():
                _private(keep / "install.env.had", sp.install_env.read_text())
            else:
                _private(keep / "install.env.none", "")
        _advance(plan, "kept")
        if _ran(plan) is None:
            _set_ran(plan, list(sp.services))
        _advance(plan, "stopped")
        still = _stop_services(_ran(plan) or [], sp.sockets, ops)
        if still:
            raise Refused(f"{', '.join(still)} would not stop, so everything was put back.")
        _advance(plan, "database")
        if not _set_role_password(ops, pg, secrets_["postgres_password"]):
            raise Refused("The database would not take a new password, so nothing was changed.")
        _advance(plan, "redis")
        if not _compose_up(sp, ops, sp.secure_file):
            raise Refused(
                "The install could not be started again with the new passwords, so it was put back."
            )
        _advance(plan, "env")
        updates = {"DATABASE_URL": _address(plan, secrets_["postgres_password"])}
        if sp.worker:
            updates["REDIS_URL"] = (
                f"redis://:{secrets_['redis_password']}@127.0.0.1:{sp.redis_port}/0"
            )
        _merge_env(sp.install_env, updates)
        _advance(plan, "units")
        for p in sp.units:
            if p.exists() and not (keep / _keepname(p)).exists():
                _private(keep / _keepname(p), p.read_text())
        for p in sp.units:
            text = p.read_text() if p.exists() else ""
            new = rewrite_setup_unit(text, sp) if text else ""
            if new and new != text:
                _write_atomic(p, new)
        _set_record(sp, "random", sp.secure_file)
        _start_services(_ran(plan) or [], sp.sockets, ops)
        _advance(plan, "readers")
        if not ops.connect(_address(plan, secrets_["postgres_password"])):
            raise Refused(
                "The database did not answer with its new password, so everything was put back."
            )
        if sp.worker:
            rid = _compose_id(ops, sp.project, "redis")
            code, out = ops.docker(
                ["docker", "exec", "-i", rid, "redis-cli"],
                f"AUTH {secrets_['redis_password']}\nPING\n",
            )
            if code != 0 or "PONG" not in out:
                raise Refused(
                    "Redis did not answer with its new password, so everything was put back."
                )
        for s in _ran(plan) or []:
            if not ops.alive(s):
                raise Refused(
                    f"{s} did not come up with the new password, so everything was put back."
                )
        still_open = ops.connect(_address(plan, PUBLIC))
        _advance(plan, "proved")
    except Refused as why:
        return False, _failed(str(why), changed, _back_setup(sp, ops) if changed else [])
    except Exception as exc:  # noqa: BLE001
        return False, _failed(
            f"The move could not be finished ({type(exc).__name__}), so everything was put back.",
            True,
            _back_setup(sp, ops),
        )
    _mark(plan, "done")
    try:
        for p in (plan.state_dir / "before").glob("*"):
            p.unlink()
    except OSError:
        pass
    return True, "Moved." + (" " + _OPEN if still_open else "")


def _back_setup(sp: SetupPlan, ops: Ops) -> list[str]:
    plan = _as_plan(sp)
    stage = _stage(plan)
    _mark(plan, stage, back=True)
    problems: list[str] = []
    keep = plan.state_dir / "before"
    ran = _ran(plan) or []
    if STEPS.index(stage) >= STEPS.index("stopped"):
        _stop_services(ran, sp.sockets, ops, strict=False)
    try:
        if (keep / "install.env.had").exists():
            _private(sp.install_env, (keep / "install.env.had").read_text())
        elif (keep / "install.env.none").exists():
            sp.install_env.unlink(missing_ok=True)
        if (keep / "setup.json.had").exists():
            _private(sp.record, (keep / "setup.json.had").read_text())
        for p in sp.units:
            if (keep / _keepname(p)).exists():
                _write_atomic(p, (keep / _keepname(p)).read_text())
    except OSError:
        problems.append("the setup files")
    if STEPS.index(stage) >= STEPS.index("database"):
        pg = _compose_id(ops, sp.project, "postgres")
        if not pg or not _set_role_password(ops, pg, PUBLIC):
            problems.append("the database password")
        elif not ops.connect(_address(plan, PUBLIC)):
            problems.append("the database does not answer to the public password")
    if STEPS.index(stage) >= STEPS.index("redis") and not _compose_up(sp, ops, sp.legacy_file):
        problems.append("the containers (the old file would not start them)")
    if STEPS.index(stage) >= STEPS.index("stopped"):
        _start_services(ran, sp.sockets, ops)
        for s in ran:
            if not ops.alive(s):
                problems.append(f"{s} is not up")
    if problems:
        return problems
    for f in keep.glob("*"):
        f.unlink()
    _mark(plan, "planned")
    return []


# ---- the real world: used by `osiris secrets move` and by `osiris deploy` ----

# Run first when the services are started again: the ones others wait for.
SERVICE_ORDER = ("osiris-mcp", "osiris-worker", "osiris-console", "osiris-pulse", "osiris-manager")
# What each service answers once it is up (a tcp address or a url that gives 200)
ANSWERS = {
    "osiris-console": "http://127.0.0.1:8011/health",
    "osiris-mcp": "tcp://127.0.0.1:8790",
}


def _others(home: Path, units: list[Path], ours: Path | None) -> list[Path]:
    """Files of other people (a project's own .env, a tool's settings) that name the public address.
    They are read and named, never changed. This checkout's own settings file is not one of them:
    the command line prefers the install file over what it exports (see dev_env)."""
    found: list[Path] = []
    candidates = list((home / "code").glob("*/.env")) + list(
        (home / "code").glob("*/.claude/settings*.json")
    )
    for path in sorted(set(candidates)):
        if ours is not None and path == ours / ".claude" / "settings.local.json":
            continue
        try:
            if f"{PUBLIC}:{PUBLIC}@127.0.0.1" in path.read_text() and path not in units:
                found.append(path)
        except OSError:
            continue
    return found


def real_plan(
    home: Path | None = None,
    systemctl: Callable[[list[str]], int] | None = None,
    ours: Path | None = None,
) -> Plan:
    """What is on this computer: the user units that carry the address, the files of other people that
    name it, and which of the services run."""
    home = home or Path.home()
    unit_dir = home / ".config" / "systemd" / "user"
    drop_ins = unit_dir.glob("osiris-*.service.d/*.conf")  # a drop-in may carry the address too
    units = sorted(
        p
        for p in [*unit_dir.glob("osiris-*.service"), *drop_ins]
        if p.is_file() and (_holds_address(p.read_text()) or "install.env" in p.read_text())
    )
    names = {
        p.stem if p.suffix == ".service" else p.parent.name[: -len(".service.d")] for p in units
    }
    running = []
    for name in (n for n in SERVICE_ORDER if n in names):
        if systemctl is None or systemctl(["--user", "is-active", "--quiet", name]) == 0:
            running.append(name)
    return Plan(
        state_dir=home / ".local" / "state" / "osiris",
        install_env=home / ".config" / "osiris" / "install.env",
        units=units,
        others=_others(
            home, units, ours if ours is not None else Path(__file__).resolve().parents[1]
        ),
        services=running,
        sockets=[f"{n}.socket" for n in names if (unit_dir / f"{n}.socket").exists()],
    )


def real_ops(answers: dict[str, str] | None = None, wait: float = 90.0) -> Ops:
    import asyncio
    import socket
    import subprocess
    import time
    import urllib.request

    answers = ANSWERS if answers is None else answers

    def docker(argv: list[str], stdin: str | None) -> tuple[int, str]:
        try:
            done = subprocess.run(  # noqa: S603 - argv is a list, never a shell line
                argv, input=stdin, capture_output=True, text=True, timeout=120, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return 1, ""
        return done.returncode, done.stdout

    def compose(argv: list[str], extra: dict[str, str]) -> tuple[int, str]:
        try:
            done = subprocess.run(  # noqa: S603
                argv,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                env={**os.environ, **extra},
            )
        except (OSError, subprocess.SubprocessError):
            return 1, ""
        return done.returncode, done.stdout

    def systemctl(args: list[str]) -> int:
        try:
            return subprocess.run(  # noqa: S603, S607
                ["systemctl", *args], capture_output=True, timeout=120, check=False
            ).returncode
        except (OSError, subprocess.SubprocessError):
            return 1

    def connect(url: str) -> bool:
        import asyncpg

        async def one() -> bool:
            conn = await asyncpg.connect(url, timeout=5)
            try:
                return bool(await conn.fetchval("select 1") == 1)
            finally:
                await conn.close()

        try:
            return asyncio.run(one())  # unbounded-wait-ok: connect(timeout=5), then `select 1`
        except Exception:  # noqa: BLE001 - any failure to connect is "no"
            return False

    def answers_now(name: str) -> bool:
        where = answers.get(name)
        if not where:
            return True
        try:
            if where.startswith("tcp://"):
                host, _, port = where[6:].partition(":")
                with socket.create_connection((host, int(port)), timeout=5):
                    return True
            with urllib.request.urlopen(where, timeout=5) as resp:  # noqa: S310 - our own address
                return bool(resp.status == 200)
        except (OSError, ValueError):
            return False

    def alive(name: str) -> bool:
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if systemctl(["--user", "is-active", "--quiet", name]) == 0 and answers_now(name):
                return True
            time.sleep(2)
        return False

    return Ops(docker=docker, connect=connect, systemctl=systemctl, alive=alive, compose=compose)


def run_with(plan: Plan, ops: Ops, say: Callable[[str], None] = print) -> int:
    """The door, for a plan and a world given. 0 when nothing was needed, the move is done, or it was
    not done but the services have an address to read; 1 only when no address file could be made."""
    ops.say = say
    if not needed(plan, ops):
        note = adopt_address(plan)
        if note:
            say(note)
        return 0
    ok, sentence = move(plan, ops)
    say(sentence)
    if not ok:
        note = adopt_address(plan)
        if note:
            say(note)
        if plan.units and not _read_env(plan.install_env).get("DATABASE_URL"):
            return 1
    return 0


def run(home: Path | None = None, say: Callable[[str], None] = print) -> int:
    ops = real_ops()
    return run_with(real_plan(home, ops.systemctl), ops, say)


def adopt_only(home: Path | None = None, say: Callable[[str], None] = print) -> None:
    """Changes no password: only makes sure the install file has the address the services use now, so
    that the new service files (which read it) start exactly as the old ones did."""
    note = adopt_address(real_plan(home))
    if note:
        say(note)
