"""The scripts that copy the database ask a container by name. On this computer it is osiris-pg;
a team install names its own and says so in OSIRIS_PG_CONTAINER. Run here against a fake
`docker` that only writes down what it was asked, so nothing real is touched."""
from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
_FAKE = """#!/usr/bin/env bash
echo "$@" >> "$FAKE_DOCKER_LOG"
case "$*" in
  *pg_basebackup*) printf 'tar bytes' ;;
esac
exit 1
"""


def _run(script: str, tmp: Path, container: str | None) -> list[str]:
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(_FAKE)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    log = tmp / "docker.log"
    env = {k: v for k, v in os.environ.items() if k != "OSIRIS_PG_CONTAINER"}
    env.update(PATH=f"{bin_dir}:{env['PATH']}", FAKE_DOCKER_LOG=str(log),
               OSIRIS_VAULT=str(tmp / "vault"))
    if container is not None:
        env["OSIRIS_PG_CONTAINER"] = container
    subprocess.run(["bash", str(SCRIPTS / script)], env=env, capture_output=True, text=True,
                   timeout=60, check=False)
    return log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize("script", ["osiris_wal_pull.sh", "osiris_base_backup.sh"])
def test_the_container_is_osiris_pg_unless_the_install_names_its_own(
        script: str, tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    here = _run(script, tmp_path / "a", None)
    there = _run(script, tmp_path / "b", "teamdb")
    assert here and all(line.startswith("exec osiris-pg ") for line in here)
    assert there and all(line.startswith("exec teamdb ") for line in there)


def test_no_script_that_copies_the_database_names_the_container_by_hand() -> None:
    for name in ("osiris_backup.sh", "osiris_base_backup.sh", "osiris_wal_pull.sh"):
        text = (SCRIPTS / name).read_text()
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        assert not re.search(r"docker exec osiris-pg", code), name
        assert 'PG_CONTAINER="${OSIRIS_PG_CONTAINER:-osiris-pg}"' in text, name
