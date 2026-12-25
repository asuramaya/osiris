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
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from src import installer as I  # noqa: N812  (the module this one extends)

LIVE = "osiris"
NEW = "osiris_restoring_"          # being filled; ours to drop, never in use
ASIDE = "osiris_before_restore_"   # what a restore replaced
COUNTED = ("objects", "assertions")
ACCEPT = "--accept-code"
# Everything in a database that runs by itself or is called by what runs. Numbers from 16384 on
# are what was made after the server's own set, in whatever schema and extension it hides.
CODE = """
SELECT 'function ' || p.oid::regprocedure, md5(concat_ws('|', p.prosrc, p.probin, l.lanname,
       p.prosecdef, p.proconfig, p.prorettype::regtype, pg_get_expr(p.proargdefaults, 0)))
  FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang
  WHERE p.oid >= 16384 AND NOT (l.lanname = 'c' AND EXISTS (SELECT 1 FROM pg_depend d
    JOIN pg_extension x ON x.oid = d.refobjid WHERE d.objid = p.oid AND d.deptype = 'e'
    AND x.extname = 'pgstattuple'))
UNION ALL SELECT 'trigger ' || t.tgname || ' on ' || t.tgrelid::regclass,
       concat_ws('|', t.tgfoid::regprocedure, t.tgtype, t.tgenabled)
  FROM pg_trigger t WHERE NOT t.tgisinternal
UNION ALL SELECT 'event trigger ' || evtname, evtfoid::regprocedure::text FROM pg_event_trigger
UNION ALL SELECT 'rule ' || r.rulename || ' on ' || r.ev_class::regclass, md5(r.ev_action::text)
  FROM pg_rewrite r WHERE r.oid >= 16384 AND r.rulename <> '_RETURN'
UNION ALL SELECT 'view ' || c.oid::regclass, md5(pg_get_viewdef(c.oid)) FROM pg_class c
  WHERE c.oid >= 16384 AND c.relkind IN ('v', 'm')
UNION ALL SELECT CASE a.attgenerated WHEN '' THEN 'default' ELSE 'computed column' END || ' ' ||
       d.adrelid::regclass || '.' || a.attname, md5(pg_get_expr(d.adbin, d.adrelid))
  FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
  WHERE d.adrelid >= 16384
UNION ALL SELECT 'check ' || k.conname || ' on ' || CASE k.conrelid WHEN 0 THEN
       k.contypid::regtype::text ELSE k.conrelid::regclass::text END,
       md5(pg_get_constraintdef(k.oid))
  FROM pg_constraint k WHERE k.contype IN ('c', 'x') AND k.oid >= 16384
UNION ALL SELECT 'index ' || i.indexrelid::regclass, md5(pg_get_indexdef(i.indexrelid))
  FROM pg_index i WHERE i.indexrelid >= 16384
  AND (i.indexprs IS NOT NULL OR i.indpred IS NOT NULL)
UNION ALL SELECT 'partitions of ' || partrelid::regclass, md5(pg_get_partkeydef(partrelid))
  FROM pg_partitioned_table WHERE partexprs IS NOT NULL
UNION ALL SELECT 'policy ' || polname || ' on ' || polrelid::regclass, md5(concat_ws('|',
       pg_get_expr(polqual, polrelid), pg_get_expr(polwithcheck, polrelid))) FROM pg_policy
UNION ALL SELECT 'domain ' || t.oid::regtype, md5(concat_ws('|', t.typbasetype::regtype,
       t.typtypmod, t.typnotnull, t.typdefault, pg_get_expr(t.typdefaultbin, 0)))
  FROM pg_type t WHERE t.typtype = 'd' AND t.oid >= 16384
UNION ALL SELECT 'columns of ' || c.oid::regclass, md5(string_agg(quote_ident(a.attname) || ' ' ||
       format_type(a.atttypid, a.atttypmod), ',' ORDER BY a.attname))
  FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
  WHERE c.oid >= 16384 AND c.relkind IN ('r', 'p') GROUP BY c.oid
UNION ALL SELECT 'cast ' || castsource::regtype || ' as ' || casttarget::regtype,
       concat_ws('|', castfunc::regprocedure, castcontext, castmethod)
  FROM pg_cast WHERE oid >= 16384
UNION ALL SELECT 'operator ' || oid::regoperator, concat_ws('|', oprcode::regprocedure,
       oprrest::regprocedure, oprjoin::regprocedure) FROM pg_operator WHERE oid >= 16384
UNION ALL SELECT 'publication ' || pubname, '' FROM pg_publication
UNION ALL SELECT 'foreign data wrapper ' || fdwname, '' FROM pg_foreign_data_wrapper
UNION ALL SELECT 'foreign server ' || srvname, '' FROM pg_foreign_server
UNION ALL SELECT 'user mapping for ' || coalesce(usename, 'public') || ' on ' || srvname, ''
  FROM pg_user_mappings
ORDER BY 1"""
Say = Callable[[str], None]
OWN_ONLY = ("Only put back copies you made yourself: a copy is restored with full rights over the "
            "database, so a file made by somebody else can run its own code. Setup looks for such "
            "code and stops when it sees some, but a file made to deceive can get past that. For "
            "records from other people there is `./osiris import-records FILE`.")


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
    rc, out, err = env.pg(env.project, ["pg_restore", "--list"], copy)
    if rc != 0 and "unsupported version" in err:
        raise Stopped(f"{copy} was made by a newer pg_dump than the pg_restore here can read. "
                      "Put it back with the PostgreSQL version it comes from.")
    if rc != 0 or " TABLE DATA public objects " not in out:
        raise Stopped(f"{copy} is not a copy of an Osiris database that can be read.")
    if feeds := re.findall(r"^\d+; \d+ \d+ SUBSCRIPTION - (.+)$", out, re.M):
        say(f"  left out, never put back: {len(feeds)} subscription(s) to another database")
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


def _load(env: I.Env, copy: Path, new: str, *sections: str) -> None:
    rc, _out, err = env.pg(env.project, [
        "pg_restore", "-U", "osiris", "-d", new, "--no-owner", "--exit-on-error",
        "--no-subscriptions",    # one pulls rows from elsewhere, and its database cannot be dropped
        *(f"--section={s}" for s in sections)], copy)
    if rc != 0:
        why = (err.strip().splitlines() or ["no reason given"])[0]
        raise Stopped(f"The copy could not be restored whole: {why[:200]}")


def _version_in(env: I.Env, copy: Path) -> str:
    """The version a copy says it is, read from the file as text: nothing in it runs for that."""
    rc, out, _err = env.pg(env.project, ["pg_restore", "--data-only", "--table=alembic_version",
                                         "--file=-"], copy)
    said = re.search(r"^COPY \S*alembic_version \([^)]*\) FROM stdin;\n([\w.-]+)\n\\\.$", out, re.M)
    if rc != 0 or said is None:
        raise Stopped("The copy does not say which version of the database it is.")
    if not env.known_revision(said[1]):
        raise Stopped(f"The copy is at version {said[1]}, which this code does not know: the "
                      "code is older than the copy. Update the code first.")
    return said[1]


def _fill(env: I.Env, copy: Path, new: str, note: dict[str, object], uv: list[str],
          e: dict[str, str], accept: bool, say: Say) -> None:
    """Restore the copy into the new database and look whether it is whole and brings nothing
    but records. Loading rows already runs what a check, a default, a computed column or an index
    calls, so the empty tables come first and are looked at before the first row."""
    revision = _version_in(env, copy)
    rc, err = _sql(env, "postgres", f'CREATE DATABASE "{new}" TEMPLATE template0')
    if rc != 0:
        raise Stopped(f"A new database could not be made: {err[:200]}")
    say("  ... restoring into a new database, beside the one in use")
    ours = _ours(env, new, revision, uv, e)
    _load(env, copy, new, "pre-data")
    known = _only_ours(env, new, ours, accept, say)
    _load(env, copy, new, "data", "post-data")
    _only_ours(env, new, known, accept, say)
    held = look(env, new)
    if held is None or not held["objects"]:
        raise Stopped("The copy holds no records.")
    for what in COUNTED:
        want = note.get(what)
        if isinstance(want, int) and int(str(held[what])) < want:
            raise Stopped(f"The copy is not whole: {held[what]} {what}, and there were {want} "
                          "when it was made.")
    if held["revision"] != revision:
        raise Stopped("The copy says two different versions of itself.")
    say(f"  the copy is whole: {held['objects']} entries, {held['assertions']} facts")


def _code(env: I.Env, db: str) -> dict[str, str]:
    rc, out = _sql(env, db, "SELECT translate(name, E'\\t\\n\\r', '   ') || E'\\t' || "
                            f"translate(what, E'\\n\\r', '  ') FROM ({CODE}) AS c(name, what)")
    if rc != 0:
        raise Stopped("What the copy holds besides records could not be read.")
    return {name: what for name, _, what in (line.partition("\t") for line in out.splitlines())}


def _ours(env: I.Env, new: str, revision: str, uv: list[str], e: dict[str, str]) -> dict[str, str]:
    """What a database of this version holds besides records: read from an empty one made by our
    own migrations, so that an older copy is measured by its own version."""
    plan = f"{new}_plan"
    rc, err = _sql(env, "postgres", f'CREATE DATABASE "{plan}" TEMPLATE template0')
    if rc != 0:
        raise Stopped(f"A new database could not be made: {err[:200]}")
    try:
        at = {**e, "DATABASE_URL": e["DATABASE_URL"].rsplit("/", 1)[0] + f"/{plan}"}
        if env.execute([*uv, "alembic", "-x", "quiet=1", "upgrade", revision], at) != 0:
            raise Stopped("What this version of the database should hold could not be worked out.")
        return _code(env, plan)
    finally:
        _drop(env, [plan])


def _only_ours(env: I.Env, new: str, ours: dict[str, str], accept: bool,
               say: Say) -> dict[str, str]:
    """Stop at code the copy brings that is not ours: it runs with full rights over the database,
    while rows are loaded or long after. What is known from now on, with anything accepted."""
    theirs = _code(env, new)
    extra = [name if name not in ours else f"{name} (changed)"
             for name, what in theirs.items() if ours.get(name) != what
             and (name in ours or not name.startswith("columns of "))]  # a table more runs nothing
    if not extra:
        return ours
    shown = ", ".join("".join(c if c.isprintable() else "?" for c in x)[:80] for x in extra[:8])
    more = f" and {len(extra) - 8} more" if len(extra) > 8 else ""
    if not accept:
        raise Stopped(f"The copy brings code that an Osiris database of its version does not "
                      f"have: {shown}{more}. It would run with full rights over the database. "
                      f"If you put it there yourself, add {ACCEPT}.")
    say(f"  the copy brings code of its own, accepted with {ACCEPT}: {shown}{more}")
    return {**ours, **theirs}


def _nobody_here(env: I.Env, new: str) -> None:
    """A session seen just before the copy was made is not connected to this one. Without its
    last sign of life it comes back the moment it calls; with it, it would count as present."""
    rc, there = _sql(env, new, "SELECT to_regclass('public.agent_mounts') IS NOT NULL")
    if rc == 0 and there == "t":
        _sql(env, new, "UPDATE agent_mounts SET last_seen = NULL "
                       "WHERE last_seen > now() - interval '1 hour'")


def _key_opens(env: I.Env) -> bool | None:
    """Does the key here open the stored session text? None when there is none to open."""
    from cryptography.fernet import Fernet, InvalidToken

    rc, there = _sql(env, LIVE, "SELECT to_regclass('public.soul_lines') IS NOT NULL")
    if rc != 0 or there != "t":
        return None
    rc, line = _sql(env, LIVE, "SELECT encode(raw_line, 'hex') FROM soul_lines "
                               "WHERE substring(raw_line FROM 1 FOR 5) = "
                               "decode('6741414141', 'hex') ORDER BY ingested_at DESC LIMIT 1")
    if rc != 0 or not line:
        return None
    try:
        Fernet(env.key.read_text().strip().encode()).decrypt(bytes.fromhex(line))
    except (InvalidToken, ValueError, OSError):
        return False
    return True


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
            yes: bool = False, accept_code: bool = False, ask: Callable[[str], str] = input) -> int:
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
            _fill(env, copy, new, note, uv, e, accept_code, say)
            _bring_forward(env, new, uv, e, profile, say)
            _nobody_here(env, new)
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
    opens = _key_opens(env)
    if opens:
        say(f"The stored session text in it opens with the key that is here ({env.key}).")
    elif opens is False:
        say("The stored session text in it was written with another key than the one here, so it "
            "cannot be read yet; everything else can. Put the key file of the computer the copy "
            f"comes from at {env.key} (keep the one that is there under another name). A new "
            "key cannot open old text.")
    return 0
