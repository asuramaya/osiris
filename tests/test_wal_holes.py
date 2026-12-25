"""An archived WAL segment leaves the container only when its copy is whole and on the disk, and a
hole in the archive is found the same day (2026-12-23: three segments came back empty after a
power cut and no restore could pass them for two days)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import osiris_preflight as preflight
from scripts import osiris_wal_holes as wal_holes

ROOT = Path(__file__).resolve().parent.parent
IN_BOX = "/var/lib/postgresql/data/wal_archive"
A, B, C = (f"000000010000013A{n:08X}" for n in (253, 254, 255))
D = "000000010000013B00000000"


def _zst(data: bytes) -> bytes:
    return subprocess.run(["zstd", "-qc"], input=data, capture_output=True, check=True,
                          timeout=30).stdout


@pytest.fixture
def box(tmp_path: Path) -> SimpleNamespace:
    """A stand-in for the container (a folder), a `docker` that reads it, and an empty vault."""
    inside, vault, bin_ = tmp_path / "inside", tmp_path / "vault", tmp_path / "bin"
    for d in (inside, vault / "wal_archive", bin_):
        d.mkdir(parents=True)
    log = tmp_path / "log"
    (bin_ / "docker").write_text(f"""#!/bin/bash
shift 2                                    # exec osiris-pg
args=()
for a in "$@"; do args+=("${{a/#{IN_BOX.replace('/', chr(92) + '/')}/{inside}}}"); done
if [ "$1" = rm ]; then echo "rm $*" >> {log}; fi
if [ "$1" = cat ] && [ -e {tmp_path}/half ]; then head -c 5 "${{args[1]}}"; exit 0; fi
exec "${{args[@]}}"
""")
    (bin_ / "sync").write_text(f"""#!/bin/bash
echo "sync $*" >> {log}
[ ! -e {tmp_path}/sync_fails ]
""")
    for f in bin_.iterdir():
        f.chmod(0o755)

    def pull() -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "OSIRIS_VAULT": str(vault)}
        return subprocess.run(["bash", str(ROOT / "scripts/osiris_wal_pull.sh")], env=env,
                              capture_output=True, text=True, timeout=30)

    return SimpleNamespace(tmp=tmp_path, inside=inside, vault=vault, wal=vault / "wal_archive",
                           log=log, pull=pull)


def test_a_segment_is_synced_before_its_original_is_removed(box: SimpleNamespace) -> None:
    (box.inside / f"{A}.zst").write_bytes(_zst(b"a" * 1000))
    (box.inside / f"{B}.zst.tmp").write_bytes(b"still being written")
    assert box.pull().returncode == 0
    assert (box.wal / f"{A}.zst").read_bytes() == _zst(b"a" * 1000)
    assert [p.name for p in box.inside.iterdir()] == [f"{B}.zst.tmp"]   # never half a segment
    did = box.log.read_text().splitlines()
    assert did[0].startswith("sync ") and f"{A}.zst" in did[0] and did[0].endswith("wal_archive")
    assert did[1].startswith("rm ") and len(did) == 2


def test_nothing_is_removed_when_the_copy_is_not_on_the_disk(box: SimpleNamespace) -> None:
    (box.inside / f"{A}.zst").write_bytes(_zst(b"a"))
    (box.tmp / "sync_fails").touch()
    box.pull()
    assert (box.inside / f"{A}.zst").exists()
    assert "nothing removed" in box.pull().stderr


def test_half_a_copy_is_thrown_away_and_the_original_stays(box: SimpleNamespace) -> None:
    (box.inside / f"{A}.zst").write_bytes(_zst(b"a" * 1000))
    (box.tmp / "half").touch()
    assert "did not arrive whole" in box.pull().stderr
    assert list(box.wal.iterdir()) == [] and (box.inside / f"{A}.zst").exists()
    (box.tmp / "half").unlink()
    box.pull()
    assert (box.wal / f"{A}.zst").exists() and not (box.inside / f"{A}.zst").exists()


def test_an_empty_copy_in_the_vault_is_replaced_while_the_original_is_there(
        box: SimpleNamespace) -> None:
    (box.wal / f"{A}.zst").touch()                                   # what the power cut left
    (box.inside / f"{A}.zst").write_bytes(_zst(b"a"))
    box.pull()
    assert (box.wal / f"{A}.zst").read_bytes() == _zst(b"a")


def test_a_plain_copy_cut_short_in_the_vault_never_costs_the_original(box: SimpleNamespace) -> None:
    (box.wal / A).write_bytes(b"a" * 300)
    (box.inside / A).write_bytes(b"a" * 1000)
    box.pull()
    assert (box.wal / A).read_bytes() == b"a" * 1000 and not (box.inside / A).exists()


def test_segments_that_are_there_but_not_whole_are_named(tmp_path: Path) -> None:
    whole = _zst(b"wal record " * 500)
    (tmp_path / f"{A}.zst").write_bytes(whole)
    (tmp_path / f"{B}.zst").write_bytes(whole[:-9])
    (tmp_path / C).write_bytes(b"x" * 1000)                           # plain, not 16 MB
    said = wal_holes.cut(tmp_path, A)
    assert sorted(line.split()[0] for line in said) == [f"{B}.zst", C]
    assert wal_holes.cut(tmp_path, D) == []


def test_a_later_timeline_must_join_on_to_the_one_before(tmp_path: Path) -> None:
    second = "00000002" + D[8:]
    (tmp_path / f"{A}.zst").write_bytes(b"x")
    (tmp_path / f"{second}.zst").write_bytes(b"x")
    said = wal_holes.holes(tmp_path, A)
    assert len(said) == 2 and all("missing" in line for line in said)  # B and C, on either line
    for name in (B, C):
        (tmp_path / f"{name}.zst").write_bytes(b"x")
    assert wal_holes.holes(tmp_path, A) == []


def test_empty_and_missing_segments_are_named_across_a_log_boundary(tmp_path: Path) -> None:
    for name in (A, C, D):
        (tmp_path / f"{name}.zst").write_bytes(b"x")
    (tmp_path / f"{A}.00000028.backup").touch()                       # not a segment
    assert wal_holes.holes(tmp_path, A) == [f"{B} is missing"]
    (tmp_path / f"{B}.zst").touch()
    assert wal_holes.holes(tmp_path, A) == [f"{B} is empty"]
    assert wal_holes.holes(tmp_path, C) == []                         # before the base: no matter
    assert wal_holes.holes(tmp_path, D[:-1] + "9") == []              # nothing pulled since yet


def _base(vault: Path, stamp: str, start: str) -> None:
    (vault / "basebackups").mkdir(exist_ok=True)
    label = f"START WAL LOCATION: 13A/FD000028 (file {start})\n".encode()
    with tarfile.open(vault / "basebackups" / f"osiris-basebackup-{stamp}.tar.gz", "w:gz") as tf:
        info = tarfile.TarInfo("backup_label")
        info.size = len(label)
        tf.addfile(info, io.BytesIO(label))


def test_a_new_base_backup_closes_the_hole(box: SimpleNamespace) -> None:
    assert wal_holes.check(box.vault) == []                           # nothing to restore from yet
    for name in (A, C, D):
        (box.wal / f"{name}.zst").write_bytes(_zst(b"x"))
    assert "no base backup" in wal_holes.check(box.vault)[0]          # segments nobody can use
    _base(box.vault, "20261220-154307", A)
    cmd = [sys.executable, str(ROOT / "scripts/osiris_wal_holes.py"), str(box.vault)]
    got = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert got.returncode == 10 and got.stdout.strip() == f"{B} is missing"
    _base(box.vault, "20261225-025300", C)
    assert subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0


def test_the_rewind_map_does_not_count_an_empty_segment() -> None:
    from src.orchestrator import restore_points as rp

    rows = [{"type": "file", "path": f"/h/osiris-vault/wal_archive/{n}.zst",
             "mtime": "2026-12-23T03:00:01-06:00", "size": size}
            for n, size in ((A, 5), (B, 0), (C, 5))]
    reply = SimpleNamespace(returncode=0, stdout=json.dumps([{"matches": rows}]), stderr="")
    files = rp.collect(lambda *_a, **_k: reply, [{"id": "s"}])
    assert sorted(files) == [f"{A}.zst", f"{C}.zst"]
    assert rp.compute(files)["gaps"][0]["missing_segments"] == 1


def test_the_restore_test_waits_for_the_real_server_and_says_why_it_failed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dump = tmp_path / "osiris-20261224-043000.dump"
    dump.write_bytes(b"x")
    asked = []

    def run(cmd: list[str], **kw: object) -> SimpleNamespace:
        asked.append(cmd)
        if "pg_restore" in cmd:
            raise subprocess.CalledProcessError(1, cmd, stderr=b"the server closed the connection")
        return SimpleNamespace(returncode=0, stdout="osiris-pg:16-repack", stderr="")

    monkeypatch.setattr(preflight.subprocess, "run", run)
    said = preflight.drill(str(dump))
    assert said and "the server closed the connection" in said
    ready = next(c for c in asked if "pg_isready" in c)
    assert ready[ready.index("-h") + 1] == "127.0.0.1"   # the socket answers during first-run setup
