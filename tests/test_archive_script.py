"""The archive script inside the database container follows the checkout (archive_script.py).
A stand-in `docker` runs the same shell commands against a folder."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from src.orchestrator import archive_script

NEW = "#!/bin/bash\necho new\n"


@pytest.fixture
def box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repo, inside = tmp_path / "repo", tmp_path / "data" / "osiris_archive_wal.sh"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "osiris_archive_wal.sh").write_text(NEW)
    inside.parent.mkdir()
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    # drops exec, its flags and the container's name, then runs the rest
    fake.write_text('#!/bin/bash\nshift\nwhile [[ "$1" == -* ]]; do\n'
                    '  [ "$1" = "-u" ] && shift\n  shift\ndone\nshift\nexec "$@"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    monkeypatch.setattr(archive_script, "_PUT",
                        archive_script._PUT.replace(archive_script.INSIDE, str(inside)))
    monkeypatch.setattr(archive_script, "INSIDE", str(inside))
    return repo, inside


async def test_an_older_copy_is_replaced_and_kept(box: tuple[Path, Path]) -> None:
    repo, inside = box
    inside.write_text("#!/bin/bash\necho old\n")
    said = await archive_script.bring_up_to_date(repo)
    assert "ran an older copy, now this version" in said
    assert inside.read_text() == NEW
    assert "old" in Path(f"{inside}.bak-replaced").read_text()
    assert not Path(f"{inside}.new").exists()


async def test_the_same_copy_is_left_alone(box: tuple[Path, Path]) -> None:
    repo, inside = box
    inside.write_text(NEW)
    before = inside.stat().st_mtime_ns
    assert "runs this version" in await archive_script.bring_up_to_date(repo)
    assert inside.stat().st_mtime_ns == before
    assert not Path(f"{inside}.bak-replaced").exists()


async def test_a_broken_script_never_takes_the_place_of_a_working_one(
        box: tuple[Path, Path]) -> None:
    repo, inside = box
    inside.write_text("#!/bin/bash\necho old\n")
    (repo / "scripts" / "osiris_archive_wal.sh").write_text("if then fi (\n")
    was = hashlib.sha256(inside.read_bytes()).hexdigest()
    said = await archive_script.bring_up_to_date(repo)
    assert said.startswith("WARNING") and "could not be replaced" in said
    assert hashlib.sha256(inside.read_bytes()).hexdigest() == was


async def test_no_container_is_a_warning_and_not_a_stop(box: tuple[Path, Path]) -> None:
    repo, _ = box                                    # nothing inside: cat fails
    assert (await archive_script.bring_up_to_date(repo)).startswith("WARNING")
