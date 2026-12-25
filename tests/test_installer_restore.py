"""`osiris setup --restore FILE`: all of the copy or none of it. The first half runs the real SQL
and the real pg_dump and pg_restore of a throwaway PostgreSQL; the second a fake one."""
from __future__ import annotations

import json
import subprocess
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
    with PostgresContainer("postgres:16", username="osiris", password="osiris",
                           dbname="osiris") as c:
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
