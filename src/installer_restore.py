"""`osiris setup --restore FILE`: put a copy of the records back, all of it or none.

The copy is never restored over the records that are there. It goes into a new database beside
them, is checked and brought up to this version of the code there, and only then do the two
databases change names, in one transaction. Whatever goes wrong before that leaves the records
exactly as they were. The replaced database stays, under a name with the time in it, until the
next restore or an uninstall.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from src import installer as I  # noqa: N812  (the module this one extends)

LIVE = "osiris"
NEW = "osiris_restoring_"          # being filled; ours to drop, never in use
ASIDE = "osiris_before_restore_"   # what a restore replaced
COUNTED = ("objects", "assertions")
Say = Callable[[str], None]
OWN_ONLY = ("Only put back copies you made yourself: a copy is restored with full rights over the "
            "database, so a file made by somebody else can run its own code. For records from "
            "other people there is `./osiris import-records FILE`.")


class Stopped(Exception):  # noqa: N818  (a reason to stop, said to the person as it is)
    """The restore cannot go on; the message is the reason in one sentence."""


# --- talking to the database -------------------------------------------------------------------

def _sql(env: I.Env, db: str, text: str) -> tuple[int, str]:
    rc, out, err = env.pg(env.project, ["psql", "-U", "osiris", "-d", db, "-v",
                                        "ON_ERROR_STOP=1", "-qAtc", text], None)
    return rc, (out if rc == 0 else err).strip()


def _names(env: I.Env) -> list[str] | None:
    """Every database there is, or None when the server does not answer."""
    rc, out = _sql(env, "postgres", "SELECT datname FROM pg_database ORDER BY datname")
    return out.splitlines() if rc == 0 else None


def _databases(env: I.Env, prefix: str) -> list[str]:
    return [d for d in _names(env) or [] if d.startswith(prefix)]


def _changed(env: I.Env, aside: str) -> bool | None:
    """Did the two databases change names? None when that cannot be told: no answer is not a no."""
    for turn in range(5):
        if turn:
            time.sleep(env.settle_secs / 3)     # it may be starting again
        names = _names(env)
        if names is not None and aside in names:
            return True
        if names is not None and LIVE in names:
            return False
    return None


def _drop(env: I.Env, names: list[str]) -> list[str]:
    """Drop these databases; the ones that would not go."""
    return [n for n in names
            if _sql(env, "postgres", f'DROP DATABASE IF EXISTS "{n}" WITH (FORCE)')[0] != 0]


def drop_set_aside(env: I.Env, say: Say, *, but: str = "") -> None:
    """Drop what earlier restores set aside (all except `but`) or left unfinished; say so."""
    _drop(env, _databases(env, NEW))
    old = [n for n in _databases(env, ASIDE) if n != but]
    if not old:
        return
    stuck = _drop(env, old)
    if len(stuck) < len(old):
        say("  removed the database an earlier restore had set aside")
    if stuck:
        say(f"  could not remove {', '.join(stuck)}, set aside by an earlier restore; it only "
            "takes up room")


def look(env: I.Env, db: str) -> dict[str, object] | None:
    """How many records a database holds and its version, or None when it cannot be read."""
    rc, out = _sql(env, db, "SELECT (SELECT count(*) FROM objects), "
                            "(SELECT count(*) FROM assertions), "
                            "(SELECT version_num FROM alembic_version)")
    part = out.split("|")
    if rc != 0 or len(part) != 3 or not (part[0].isdigit() and part[1].isdigit()):
        return None
    return {"objects": int(part[0]), "assertions": int(part[1]), "revision": part[2]}


# --- the note beside a copy ----------------------------------------------------------------------

def note_path(copy: Path) -> Path:
    return copy.with_name(copy.name + ".json")


def _sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_note(copy: Path, held: dict[str, object] | None) -> None:
    """Size, checksum and what the database held just before the copy was made: records are only
    ever added, so a whole copy holds at least that much."""
    I._atomic_write(note_path(copy), json.dumps(
        {"bytes": copy.stat().st_size, "sha256": _sha(copy), **(held or {})}, indent=1), 0o600)


def check_file(env: I.Env, copy: Path, say: Say) -> dict[str, object]:
    """Is this a whole copy, as far as can be told without restoring it? Its note, or {}."""
    try:
        size = copy.stat().st_size if copy.is_file() else -1
        with copy.open("rb") as f:
            f.read(1)
    except OSError as e:
        raise Stopped(f"{copy} cannot be read ({e.strerror}).") from e
    if size <= 0:
        raise Stopped(f"{copy} is {'empty' if size == 0 else 'not a file'}.")
    note: dict[str, object] = {}
    try:
        got = json.loads(note_path(copy).read_text())
        note = got if isinstance(got, dict) else {}
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        say(f"  the note beside the copy ({note_path(copy).name}) cannot be read; going on "
            "without it")
    if note.get("sha256"):
        if size != note.get("bytes") or _sha(copy) != note["sha256"]:
            raise Stopped(f"{copy} is damaged: it has {size} bytes and is not the file that was "
                          f"written ({note.get('bytes')} bytes).")
        say("  the file is the one that was written (size and checksum)")
    else:
        say("  this copy has no size and checksum beside it (it is an older one, or was moved "
            "without its .json file); it is checked by restoring it")
    rc, out, _err = env.pg(env.project, ["pg_restore", "--list"], copy)
    if rc != 0 or " TABLE DATA public objects " not in out:
        raise Stopped(f"{copy} is not a copy of an Osiris database that can be read.")
    return note


# --- the steps ---------------------------------------------------------------------------------

@contextmanager
def _one_at_a_time(env: I.Env) -> Iterator[None]:
    fd = I._private_file(env.state_dir / "restore.lock", os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise Stopped("Another restore is running.") from e
        yield
    finally:
        os.close(fd)


def _stop_servers(env: I.Env, rec: dict[str, object], say: Say) -> None:
    boot = rec.get("autostart")
    if isinstance(boot, dict) and boot.get("kind") == "systemd" and boot.get("units"):
        units = [str(u) for u in boot.get("units", [])]
        if env.execute(["systemctl", "--user", "stop", "--", *units], dict(os.environ)) != 0:
            raise Stopped("The servers could not be stopped (systemctl failed).")
        return
    I._stop_all(env, rec, say)
    end = time.monotonic() + 20     # one still finishing could write into what is replaced
    while any(I._ours(env, rec, name) for name in I.PROCESSES):
        if time.monotonic() > end:
            raise Stopped("The servers did not stop within 20 seconds.")
        time.sleep(0.2)


def _fill(env: I.Env, copy: Path, new: str, note: dict[str, object], say: Say) -> None:
    """Restore the copy into the new database and look whether it is whole."""
    rc, err = _sql(env, "postgres", f'CREATE DATABASE "{new}" TEMPLATE template0')
    if rc != 0:
        raise Stopped(f"A new database could not be made: {err[:200]}")
    say("  ... restoring into a new database, beside the one in use")
    rc, _out, err = env.pg(env.project, ["pg_restore", "-U", "osiris", "-d", new, "--no-owner",
                                         "--exit-on-error"], copy)
    if rc != 0:
        why = (err.strip().splitlines() or ["no reason given"])[0]
        raise Stopped(f"The copy could not be restored whole: {why[:200]}")
    held = look(env, new)
    if held is None or not held["objects"]:
        raise Stopped("The copy holds no records.")
    for what in COUNTED:
        want = note.get(what)
        if isinstance(want, int) and int(str(held[what])) < want:
            raise Stopped(f"The copy is not whole: {held[what]} {what}, and there were {want} "
                          "when it was made.")
    if not env.known_revision(str(held["revision"])):
        raise Stopped(f"The copy is at version {held['revision']}, which this code does not "
                      "know: the code is older than the copy. Update the code first.")
    say(f"  the copy is whole: {held['objects']} entries, {held['assertions']} facts")


def _bring_forward(env: I.Env, new: str, uv: list[str], e: dict[str, str], profile: str,
                   say: Say) -> None:
    """Migrate the restored database to this version of the code, and seed as an upgrade does."""
    e = {**e, "DATABASE_URL": e["DATABASE_URL"].rsplit("/", 1)[0] + f"/{new}"}
    current, head = env.migration_state(uv, e)
    if I.UNKNOWN in (current, head) or head is None:
        raise Stopped("The version of the restored database could not be read.")
    if current == head:
        return
    say(f"  ... bringing the copy forward, {current} -> {head}")
    if env.execute([*uv, "alembic", "upgrade", "head"], e) != 0:
        raise Stopped("The copy could not be brought to this version of the code.")
    if env.execute([*uv, *I.seed_command(profile)], e) != 0:
        raise Stopped("The catalog could not be written into the copy.")


def _change_names(env: I.Env, new: str, aside: str) -> None:
    """Both names in one transaction: there is never a moment without a database. What counts is
    what the database says afterwards, not whether the answer of the command arrived."""
    err = ""
    for _ in range(5):
        _sql(env, "postgres", "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                              f"WHERE datname IN ('{LIVE}', '{new}') AND pid <> pg_backend_pid()")
        _rc, err = _sql(env, "postgres",
                        f'BEGIN; ALTER DATABASE "{LIVE}" RENAME TO "{aside}"; '
                        f'ALTER DATABASE "{new}" RENAME TO "{LIVE}"; COMMIT')
        if _changed(env, aside) is not False:
            return      # done, or no answer: the caller looks once more and says which
        time.sleep(env.settle_secs / 3)     # a program connected again in between
    raise Stopped(f"The restored database could not take the place of the old one: {err[:200]}")


def _give_up(env: I.Env, new: str, reason: str, stopped: bool, start: Callable[[Say], int],
             uv: list[str], e: dict[str, str], kept: Path | None, say: Say) -> None:
    """Nothing was swapped: drop what was being filled, start the servers again, say it once."""
    left = _drop(env, [d for d in _databases(env, NEW) if d == new])
    there = look(env, LIVE) is not None
    words = f"NOT RESTORED. {reason.rstrip('.')}. " + (
        "Your records are as they were." if there else
        "Your records were not touched, but the database does not answer now.")
    if kept is not None:
        words += f" The copy made just before is kept: {kept}."
    if left:
        words += f" The unfinished database {new} could not be removed; the next restore does it."
    if stopped:
        # only where that is a plain start: a database still to be migrated is setup's to handle
        current, head = env.migration_state(uv, e) if there else (None, None)
        up = current is not None and current == head and start(lambda _: None) == 0
        words += (" The servers run again." if up else
                  " The servers are stopped; `./osiris setup --yes` starts them.")
    say(words)


def _not_known(env: I.Env, aside: str, made: Path | None, say: Say) -> None:
    """The change of names was sent and the database fell silent: say how to find out."""
    box = f"{env.project}-postgres-1"
    say("NOT KNOWN YET whether the copy was put back: the database stopped answering while the two "
        "databases changed names. Nothing is lost, it is one or the other. To look:")
    say(f"  docker start {box}")
    say(f"  docker exec {box} psql -U osiris -d postgres -Atc 'SELECT datname FROM pg_database'")
    say(f"If {aside} is in that list, the copy is in use and what was here before is that "
        "database. If it is not, your records are as they were.")
    say((f"What was here before is also kept as the copy {made}. " if made else "")
        + "The servers are stopped; `./osiris setup --yes` starts them.")


def restore(env: I.Env, file: str, start: Callable[[Say], int], say: Say = print, *,
            profile: str = "core", offline: bool = False, check: bool = False,
            yes: bool = False, ask: Callable[[str], str] = input) -> int:
    """The whole of `--restore`. `start` brings the servers up as `setup --yes` does."""
    copy = Path(file).expanduser().resolve()
    rec = I.read_record(env)
    if not rec:
        say("Setup has not made an install here; there is nothing to restore into. Run "
            "`./osiris setup` first.")
        return 2
    I.say_refused(rec, say)
    now = look(env, LIVE)
    if now is None:
        say("The database does not answer, so nothing was changed. `./osiris setup --yes` "
            "starts it.")
        return 1
    try:
        note = check_file(env, copy, say)
    except Stopped as why:
        say(f"{why} Nothing was changed.")
        return 1
    say(f"This puts back {copy} in place of what is here now ({now['objects']} entries), which "
        "is copied first and is also kept as a second database until the next "
        "restore. Anything written since the copy was made is only in those two.")
    say(OWN_ONLY)
    if check:
        say("Checks only: nothing was changed.")
        return 0
    if not yes and ask("Type yes to go ahead: ").strip().lower() != "yes":
        say("Nothing was changed.")
        return 1
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d_%H%M%S")
    new, aside = NEW + stamp, ASIDE + stamp
    stopped = sent = False
    made: Path | None = None
    last = env.state_dir / "last_copy.json"
    last_before = last.read_text() if last.exists() else None
    uv = ["uv", "run", *I.group_flags(env.worker, profile), *(["--offline"] if offline else [])]
    mcp_port = rec.get("mcp_port")
    e = I._env_for(env, mcp_port if isinstance(mcp_port, int) else 0, offline)
    try:
        with _one_at_a_time(env):
            _drop(env, _databases(env, NEW))     # left by a restore that was cut off
            made = I.backup_database(env, say, tag="before-restore", spare=copy, prune=False)
            if made is None:
                raise Stopped("What is here now could not be copied first.")
            stopped = True
            _stop_servers(env, rec, say)
            _fill(env, copy, new, note, say)
            _bring_forward(env, new, uv, e, profile, say)
            sent = True
            _change_names(env, new, aside)
            if _changed(env, aside) is not True:
                raise Stopped("The database stopped answering.")
    except (Stopped, KeyboardInterrupt) as why:
        reason = "Interrupted." if isinstance(why, KeyboardInterrupt) else str(why)
        swapped = _changed(env, aside)      # an interrupt may come after the change
        if swapped is None and sent:
            _not_known(env, aside, made, say)
            return 1
        if not swapped:
            if swapped is False and made is not None:   # seen to be unchanged, so the copy is not
                made.unlink(missing_ok=True)    # needed; tries that fail must not push out the
                note_path(made).unlink(missing_ok=True)     # older ones
                made = None
                if last_before is None:
                    last.unlink(missing_ok=True)
                else:
                    I._atomic_write(last, last_before, 0o600)
            _give_up(env, new, reason, stopped, start, uv, e, made, say)
            return 1
    say("  the restored database is in use now")
    I._prune_copies(env.state_dir / "copies", copy)
    drop_set_aside(env, say, but=aside)
    if start(say) != 0:
        say(f"The copy is restored, but the servers did not start (see above). What was here "
            f"before is kept as the database {aside}.")
        return 1
    held = look(env, LIVE)
    say("")
    say(f"Restored: {held['objects'] if held else 'the'} entries from {copy}. What was here before "
        f"is kept as the database {aside} until the next restore or an uninstall, and as a copy "
        f"in {env.state_dir / 'copies'}.")
    say(f"Stored session transcripts can be read only with the key they were written with "
        f"({env.key}).")
    return 0
