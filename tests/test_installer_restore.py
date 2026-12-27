"""`osiris setup --restore FILE`: all of the copy or none of it. The first half runs the real SQL
and the real pg_dump and pg_restore of a throwaway PostgreSQL; the second a fake one."""
from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from src import installer
from src import installer_restore as R
from testcontainers.postgres import PostgresContainer

from tests.test_installer import Fake

SCHEMA = (
    "CREATE TABLE alembic_version (version_num text); INSERT INTO alembic_version VALUES ('0099');"
    "CREATE TABLE objects (id int PRIMARY KEY, canonical text);"
    "CREATE TABLE assertions (id int PRIMARY KEY, object_id int REFERENCES objects, value text);"
    "INSERT INTO objects SELECT g, 'thing '||g FROM generate_series(1,300) g;"
    "INSERT INTO assertions SELECT g, g, md5(g::text)||md5((g+7)::text) "
    "FROM generate_series(1,300) g;")


class Box:
    """A real PostgreSQL in a throwaway container, spoken to the way setup does."""

    def __init__(self, cid: str) -> None:
        self.cid = cid

    def pg(self, _project: str, cmd: Sequence[str], given: Path | None) -> tuple[int, str, str]:
        got = subprocess.run(["docker", "exec", "-i", self.cid, *cmd], capture_output=True,
                             input=given.read_bytes() if given else b"", timeout=120)
        return got.returncode, got.stdout.decode(), got.stderr.decode()

    def dump(self, _project: str, path: Path) -> bool:
        got = subprocess.run(["docker", "exec", self.cid, "pg_dump", "-U", "osiris", "-Fc",
                              "osiris"], capture_output=True, timeout=120)
        path.write_bytes(got.stdout)
        return got.returncode == 0

    def sql(self, text: str, db: str = "osiris") -> str:
        rc, out, err = self.pg("", ["psql", "-U", "osiris", "-d", db, "-v", "ON_ERROR_STOP=1",
                                    "-qAtc", text], None)
        assert rc == 0, err
        return out.strip()

    def names(self) -> list[str]:
        return self.sql("SELECT datname FROM pg_database WHERE datname LIKE 'osiris%' "
                        "ORDER BY datname", "postgres").splitlines()


@pytest.fixture(scope="module")
def container() -> Iterator[Box]:
    # No housekeeping of its own: autovacuum analyses a table with an index on an expression and
    # so runs that expression, in the database the copy was made from, and leaves the mark that
    # these tests read as "it ran during the restore".
    with PostgresContainer("postgres:16", username="osiris", password="osiris",
                           dbname="osiris").with_command("postgres -c autovacuum=off") as c:
        yield Box(c.get_wrapped_container().id)


@pytest.fixture
def box(container: Box) -> Box:
    for name in container.names():
        container.sql(f'DROP DATABASE "{name}" WITH (FORCE)', "postgres")
    container.sql("CREATE DATABASE osiris", "postgres")
    container.sql(SCHEMA)
    return container


def setup(fake: Fake, **asked: object) -> int:
    """`osiris setup` with these options, on the fake machine; what it says is in fake.out."""
    answer = fake.run
    return int(answer(**asked))


def _installed(tmp_path: Path, box: Box) -> Fake:
    fake = Fake(tmp_path)
    fake.state = ("0099", "0099")
    assert setup(fake) == 0
    fake.env.pg, fake.env.dump = box.pg, box.dump
    fake.out.clear()
    return fake


def _copies(fake: Fake) -> list[str]:
    return sorted(p.name for p in (fake.env.state_dir / "copies").glob("*.dump"))


def test_a_copy_takes_the_place_of_the_records_and_they_are_kept(
        tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert copy is not None
    note = json.loads(R.note_path(copy).read_text())
    assert (note["objects"], note["assertions"], note["revision"]) == (300, 300, "0099")
    box.sql("INSERT INTO objects VALUES (301, 'written later')")
    spawned = len(fake.spawned)
    assert setup(fake, restore=str(copy)) == 0
    assert box.sql("SELECT count(*) FROM objects") == "300"
    aside = [n for n in box.names() if n != "osiris"]
    assert len(aside) == 1 and aside[0].startswith("osiris_before_restore_")
    assert box.sql("SELECT count(*) FROM objects", aside[0]) == "301"
    assert fake.killed and len(fake.spawned) > spawned         # stopped, and running again
    assert any("before-restore" in n for n in _copies(fake))
    assert "Restored: 300 entries" in "\n".join(fake.out)
    # the next restore lets go of what this one set aside; an uninstall does too
    assert setup(fake, restore=str(copy)) == 0
    assert len(box.names()) == 2 and aside[0] not in box.names()
    R.drop_set_aside(fake.env, lambda _: None)
    assert box.names() == ["osiris"]


@pytest.mark.parametrize("part", [0.98, 0.9, 0.5])
def test_a_cut_copy_changes_nothing(tmp_path: Path, box: Box, part: float) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert copy is not None
    cut = tmp_path / "from elsewhere.dump"                      # no note beside it
    cut.write_bytes(copy.read_bytes()[: int(copy.stat().st_size * part)])
    before = _copies(fake)
    last = (fake.env.state_dir / "last_copy.json").read_text()
    assert setup(fake, restore=str(cut)) == 1
    assert box.names() == ["osiris"] and box.sql("SELECT count(*) FROM objects") == "300"
    text = "\n".join(fake.out)
    assert "NOT RESTORED" in text and "Your records are as they were" in text
    assert "no size and checksum" in text and "The servers run again" in text
    # a try that failed leaves no copy of its own, so it pushes no older one out
    assert _copies(fake) == before
    assert (fake.env.state_dir / "last_copy.json").read_text() == last
    # with its note the damage is seen before anything is stopped or copied
    R.note_path(cut).write_text(R.note_path(copy).read_text())
    killed = list(fake.killed)
    assert setup(fake, restore=str(cut)) == 1
    assert "is damaged" in fake.out[-1] and "Nothing was changed" in fake.out[-1]
    assert fake.killed == killed


def test_a_copy_that_cannot_be_brought_forward_or_is_too_new_changes_nothing(
        tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    states = iter([("0098", "0099"), ("0099", "0099")])
    fake.env.migration_state = lambda cmd, e: next(states, ("0099", "0099"))
    fake.fail_on = "alembic upgrade head"
    ran = len(fake.cmds)
    assert setup(fake, restore=str(copy)) == 1
    used = [e["DATABASE_URL"] for c, e in zip(fake.cmds, fake.exec_env, strict=True)
            if "alembic" in c][-2:]
    assert len(fake.cmds) > ran and "/osiris_restoring_" in used[0]   # not the one in use
    assert "could not be brought to this version" in "\n".join(fake.out)
    fake.fail_on = None
    fake.env.known_revision = lambda rev: False
    assert setup(fake, restore=str(copy)) == 1
    assert "the code is older than the copy" in "\n".join(fake.out)
    assert box.names() == ["osiris"] and box.sql("SELECT count(*) FROM objects") == "300"


@pytest.mark.parametrize("arrived", [True, False])
def test_a_database_that_goes_silent_at_the_change_of_names_keeps_the_copy(
        tmp_path: Path, box: Box, arrived: bool) -> None:
    fake = _installed(tmp_path, box)
    fake.env.settle_secs = 0
    copy = installer.backup_database(fake.env, lambda _: None)
    box.sql("INSERT INTO objects VALUES (301, 'written later')")
    silent = False

    def pg(project: str, cmd: Sequence[str], given: Path | None) -> tuple[int, str, str]:
        nonlocal silent
        if not silent and "COMMIT" in cmd[-1]:
            if arrived:
                assert box.pg(project, cmd, given)[0] == 0
            silent = True
        return (1, "", "no answer") if silent else box.pg(project, cmd, given)

    fake.env.pg = pg
    assert setup(fake, restore=str(copy)) == 1
    text = "\n".join(fake.out)
    assert "NOT KNOWN YET" in text and "NOT RESTORED" not in text
    assert "SELECT datname FROM pg_database" in text and "as they were" in text
    kept = [n for n in _copies(fake) if "before-restore" in n]
    assert len(kept) == 1 and kept[0] in text
    assert R.note_path(fake.env.state_dir / "copies" / kept[0]).exists()
    aside = [n for n in box.names() if n.startswith("osiris_before_restore_")]
    assert len(aside) == (1 if arrived else 0)      # what it says to look for tells the two apart
    if arrived:
        assert aside[0] in text


def test_a_database_that_goes_silent_before_the_change_keeps_the_copy(
        tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    fake.env.settle_secs = 0
    copy = installer.backup_database(fake.env, lambda _: None)
    silent = False

    def pg(project: str, cmd: Sequence[str], given: Path | None) -> tuple[int, str, str]:
        nonlocal silent
        silent = silent or "CREATE DATABASE" in cmd[-1]
        return (1, "", "no answer") if silent else box.pg(project, cmd, given)

    fake.env.pg = pg
    assert setup(fake, restore=str(copy)) == 1
    kept = [n for n in _copies(fake) if "before-restore" in n]
    assert "NOT RESTORED" in fake.out[-1] and "were not touched" in fake.out[-1]
    assert len(kept) == 1 and kept[0] in fake.out[-1]


def test_what_a_killed_restore_left_is_removed_by_the_next(tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    box.sql("CREATE DATABASE osiris_restoring_20200101_000000", "postgres")
    assert setup(fake, restore=str(copy)) == 0
    assert not [n for n in box.names() if "restoring" in n]


def test_a_copy_that_holds_less_than_it_did_is_not_whole(tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert copy is not None
    note = R.note_path(copy)
    note.write_text(json.dumps({**json.loads(note.read_text()), "assertions": 999}))
    assert setup(fake, restore=str(copy)) == 1
    assert "300 assertions, and there were 999" in "\n".join(fake.out)
    assert box.names() == ["osiris"]


def test_only_a_typed_yes_restores_and_check_changes_nothing(tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = str(installer.backup_database(fake.env, lambda _: None))
    say: list[str] = []
    again = {"offline": False, "mcp_port": 28790, "console_port": 28011, "register": [],
             "env": fake.env, "say": say.append, "restore": copy}
    assert installer.main(check=True, yes=False, **again) == 0
    assert installer.main(check=False, yes=False, ask=lambda _: "no", **again) == 1
    assert say[-2] == R.OWN_ONLY and "import-records" in R.OWN_ONLY
    assert say[-1] == "Nothing was changed." and box.names() == ["osiris"] and not fake.killed


# --- without a database --------------------------------------------------------------------------

def test_without_an_install_or_a_database_or_a_copy_it_says_so(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    assert setup(fake, restore="x.dump") == 2 and "nothing to restore into" in fake.out[-1]
    assert setup(fake) == 0
    fake.env.pg = lambda project, cmd, given: (1, "", "no such container")
    assert setup(fake, restore="x.dump") == 1 and "does not answer" in fake.out[-1]
    fake.env.pg = lambda project, cmd, given: (
        (1, "", "not an archive") if "--list" in cmd else (0, "3|3|0099\n", ""))
    assert setup(fake, restore=str(tmp_path / "nothing.dump")) == 1
    assert "cannot be read" in fake.out[-1]
    (tmp_path / "letter.txt").write_text("hello")
    assert setup(fake, restore=str(tmp_path / "letter.txt")) == 1
    assert "not a copy of an Osiris database" in fake.out[-1]


def test_copies_before_an_upgrade_or_a_restore_are_counted_apart(tmp_path: Path) -> None:
    folder = tmp_path / "copies"
    folder.mkdir()
    for day in range(1, 6):
        for tag in ("", "-before-0099", "-before-restore"):
            p = folder / f"osiris-2020010{day}-000000{tag}.dump"
            p.write_text("x")
            R.note_path(p).write_text("{}")
    spare = folder / "osiris-20200101-000000-before-0099.dump"
    installer._prune_copies(folder, spare)
    left = sorted(p.name for p in folder.glob("*.dump"))
    assert len(left) == 3 + 2 + 2 + 1 and spare.name in left
    assert {p.name for p in folder.glob("*.json")} == {f"{n}.json" for n in left}


def test_the_line_to_put_a_copy_back_survives_a_space_in_the_path() -> None:
    import shlex

    line = installer.restore_hint(Path("/home/a b/x.dump"))
    assert shlex.split(line) == ["./osiris", "setup", "--restore", "/home/a b/x.dump"]


EVIL = ("CREATE FUNCTION later() RETURNS trigger LANGUAGE plpgsql AS "
        "'BEGIN RETURN NEW; END'; CREATE TRIGGER quiet AFTER INSERT ON objects "
        "FOR EACH ROW EXECUTE FUNCTION later();")


def test_a_copy_with_code_of_its_own_stops_before_anything_is_changed(
        tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    box.sql(EVIL)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert setup(fake, restore=str(copy)) == 1          # --yes alone is not enough
    text = "\n".join(fake.out)
    assert "function later()" in text
    assert "--accept-code" in text and "Your records are as they were" in text
    assert box.names() == ["osiris"]
    assert setup(fake, restore=str(copy), accept_code=True) == 0
    text = "\n".join(fake.out)
    assert "accepted with --accept-code: function later()" in text
    assert "accepted with --accept-code: trigger quiet on objects" in text


def test_a_trigger_is_seen_although_it_only_comes_after_the_rows(
        tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    box.sql("CREATE TRIGGER quiet BEFORE UPDATE ON objects FOR EACH ROW "
            "EXECUTE FUNCTION suppress_redundant_updates_trigger()")      # brings no function
    copy = installer.backup_database(fake.env, lambda _: None)
    assert setup(fake, restore=str(copy)) == 1
    assert "have: trigger quiet on objects." in "\n".join(fake.out)
    assert box.names() == ["osiris"]


def _removed(box: Box, path: str) -> None:
    """The mark of code that ran is gone before the next round. Making the objects (the index, the
    computed column) already ran the code once, so the mark is there at the start: a removal that
    did not take (a busy machine) would read as code that ran during the restore. It is asked until
    the mark is seen to be gone."""
    for _ in range(100):
        box.pg("", ["rm", "-f", path], None)
        if box.pg("", ["test", "-e", path], None)[0] != 0:
            return
        time.sleep(0.2)
    raise AssertionError(f"{path} could not be removed before the round")


@pytest.mark.parametrize(("where", "named"), [
    ("ALTER TABLE objects ADD CONSTRAINT fine CHECK (seen(canonical))", "check fine on objects"),
    ("ALTER TABLE objects ADD COLUMN c boolean GENERATED ALWAYS AS (seen(canonical)) STORED",
     "computed column objects.c"),
    ("CREATE INDEX fine ON objects (seen(canonical))", "function seen(text)")])
def test_code_that_would_run_while_the_rows_are_loaded_never_runs(
        tmp_path: Path, box: Box, where: str, named: str) -> None:
    fake = _installed(tmp_path, box)
    ran = "/tmp/it_ran"      # outside every database, so dropping one does not hide it
    box.sql("CREATE FUNCTION act() RETURNS void LANGUAGE plpgsql AS "
            f"'BEGIN COPY (SELECT 1) TO ''{ran}''; END';"
            "CREATE FUNCTION seen(text) RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS "
            f"'BEGIN PERFORM public.act(); RETURN true; END'; {where}")
    copy = installer.backup_database(fake.env, lambda _: None)
    for accept in (False, True):        # the second round shows that it does run when allowed
        _removed(box, ran)
        assert setup(fake, restore=str(copy), accept_code=accept) == (0 if accept else 1)
        assert (box.pg("", ["test", "-e", ran], None)[0] == 0) is accept
        assert named in "\n".join(fake.out)
        fake.out.clear()


@pytest.mark.parametrize(("body", "rc"), [("BEGIN RETURN NEW; END", 0),
                                          ("BEGIN RETURN NULL; END", 1)])
def test_our_own_code_is_known_by_what_it_does_not_by_its_name(
        tmp_path: Path, box: Box, body: str, rc: int) -> None:
    fake = _installed(tmp_path, box)
    box.sql(EVIL)
    copy = installer.backup_database(fake.env, lambda _: None)
    plain = fake.env.execute

    def migrate(cmd: Sequence[str], env: dict[str, str]) -> int:   # what our migrations make
        db = env["DATABASE_URL"].rsplit("/", 1)[1]
        if db.endswith("_plan"):
            assert cmd[-1] == "0099"                                # the copy's own version
            box.sql(SCHEMA + EVIL.replace("BEGIN RETURN NEW; END", body), db)
        return int(plain(cmd, env))

    fake.env.execute = migrate  # type: ignore[assignment]
    assert setup(fake, restore=str(copy)) == rc
    assert ("function later() (changed)" in "\n".join(fake.out)) is bool(rc)


@pytest.mark.parametrize("key", ["same", "another", "none"])
def test_a_moved_copy_shows_nobody_present_and_says_whether_the_key_opens_it(
        tmp_path: Path, box: Box, key: str) -> None:
    from cryptography.fernet import Fernet

    fake = _installed(tmp_path, box)
    old = Fernet.generate_key()
    line = Fernet(old).encrypt(b"what was said").hex()
    box.sql("CREATE TABLE agent_mounts (agent_id text, last_seen timestamptz);"
            "INSERT INTO agent_mounts VALUES ('a', now()), ('b', now() - interval '3 days');"
            "CREATE TABLE soul_lines (raw_line bytea, ingested_at timestamptz);"
            f"INSERT INTO soul_lines VALUES (decode('{line}', 'hex'), now())")
    copy = installer.backup_database(fake.env, lambda _: None)
    fake.env.key.write_bytes(old if key == "same" else Fernet.generate_key())
    if key == "none":
        fake.env.key.unlink()
    assert setup(fake, restore=str(copy)) == 0
    assert box.sql("SELECT agent_id FROM agent_mounts WHERE last_seen IS NOT NULL") == "b"
    text = "\n".join(fake.out)
    assert ("opens with the key that is here" in text) is (key == "same")
    assert ("cannot open old text" in text) is (key != "same")


@pytest.mark.parametrize("asked", [{"restore": "x.dump"}, {"uninstall": True}, {}])
def test_without_a_terminal_and_without_yes_nothing_is_changed(
        tmp_path: Path, box: Box, asked: dict[str, object]) -> None:
    def nobody(_: str) -> str:
        raise EOFError

    fake = _installed(tmp_path, box)
    if "restore" in asked:
        asked = {"restore": str(installer.backup_database(fake.env, lambda _: None))}
    before, spawned = _copies(fake), list(fake.spawned)
    assert setup(fake, yes=False, interactive=False, ask=nobody, **asked) == 1
    assert fake.out[-1] == "Nothing was changed. Add --yes to go on without a terminal."
    assert (_copies(fake), fake.spawned, fake.killed) == (before, spawned, [])


@pytest.mark.parametrize("other", ["backup_db", "stop_servers", "uninstall", "autostart",
                                   "no_autostart", "backup_check"])
def test_restore_together_with_another_act_is_refused(tmp_path: Path, other: str) -> None:
    fake = Fake(tmp_path)
    assert setup(fake, restore="x.dump", **{other: True}) == 2
    assert len(fake.out) == 1 and "--restore or --" in fake.out[0] and not fake.cmds


@pytest.mark.parametrize(("what", "named"), [
    ("CREATE DOMAIN evil AS text DEFAULT (pg_read_file('/etc/hostname'));"
     "ALTER TABLE assertions ADD COLUMN x evil", "domain evil"),
    ("CREATE CAST (json AS int) WITH INOUT AS ASSIGNMENT", "cast json as integer"),
    ("CREATE OPERATOR === (FUNCTION = texteq, LEFTARG = text, RIGHTARG = text)",
     "operator ===(text,text)"),
    ("CREATE PUBLICATION all_of_it FOR ALL TABLES", "publication all_of_it"),
    ("CREATE FOREIGN DATA WRAPPER away; CREATE SERVER there FOREIGN DATA WRAPPER away;"
     "CREATE USER MAPPING FOR osiris SERVER there", "user mapping for osiris on there")])
def test_what_acts_at_an_ordinary_write_or_reaches_out_is_named_and_stops_it(
        tmp_path: Path, box: Box, what: str, named: str) -> None:
    fake = _installed(tmp_path, box)
    box.sql(what)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert setup(fake, restore=str(copy)) == 1
    assert named in "\n".join(fake.out) and "--accept-code" in "\n".join(fake.out)
    assert box.names() == ["osiris"]


@pytest.mark.parametrize("ours_too", [True, False])
def test_a_column_of_ours_with_another_type_stops_it(
        tmp_path: Path, box: Box, ours_too: bool) -> None:
    fake = _installed(tmp_path, box)
    change = "ALTER TABLE objects ALTER canonical TYPE varchar(40); CREATE TABLE more (a int);"
    box.sql(change)
    copy = installer.backup_database(fake.env, lambda _: None)
    plain = fake.env.execute

    def migrate(cmd: Sequence[str], env: dict[str, str]) -> int:
        db = env["DATABASE_URL"].rsplit("/", 1)[1]
        if db.endswith("_plan"):
            box.sql(SCHEMA + (change if ours_too else ""), db)
        return int(plain(cmd, env))

    fake.env.execute = migrate  # type: ignore[assignment]
    assert setup(fake, restore=str(copy)) == (0 if ours_too else 1)
    text = "\n".join(fake.out)
    assert ("have: columns of objects (changed)." in text) is not ours_too
    assert "columns of more" not in text                    # a table more runs nothing


def test_a_subscription_is_left_out_and_said(tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    box.sql("CREATE SUBSCRIPTION feed CONNECTION 'host=192.0.2.1 dbname=x' PUBLICATION p "
            "WITH (connect = false, slot_name = NONE)")
    try:
        copy = installer.backup_database(fake.env, lambda _: None)
        assert setup(fake, restore=str(copy)) == 0
        assert "left out, never put back: 1 subscription" in "\n".join(fake.out)
        assert box.sql("SELECT count(*) FROM pg_subscription s JOIN pg_database d "
                       "ON d.oid = s.subdbid WHERE d.datname = 'osiris'") == "0"
    finally:        # a database with a subscription cannot be dropped
        for db in box.names():
            box.sql("DROP SUBSCRIPTION IF EXISTS feed", db)


def test_a_copy_made_by_a_newer_postgresql_says_so(tmp_path: Path, box: Box) -> None:
    fake = _installed(tmp_path, box)
    copy = installer.backup_database(fake.env, lambda _: None)
    assert copy is not None
    newer = tmp_path / "newer.dump"
    data = bytearray(copy.read_bytes())
    assert data[:5] == b"PGDMP"
    data[6] = 99                                            # the archive's own version, 1.99
    newer.write_bytes(data)
    for check in (True, False):
        assert setup(fake, restore=str(newer), check=check) == 1
        assert "newer pg_dump" in "\n".join(fake.out)
        assert "not a copy of an Osiris" not in "\n".join(fake.out)
