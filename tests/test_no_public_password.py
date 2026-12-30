# ruff: noqa: E501
"""No install keeps the public database password.

The shipped service files, the bring-up script, the compose files, the examples and the install
docs must not carry `osiris:osiris@` or a database that starts with the public password. Throwaway
test databases, the old-install file the move still has to read, and the settings fallbacks are
the only places that may keep it. Nothing here starts a database."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# every lasting file that makes or reads the address of a real install
LASTING = sorted(
    [
        *(ROOT / "deploy").glob("*.service"),
        *(ROOT / "deploy" / "user").glob("*.service"),
        ROOT / "deploy" / "up.sh",
        ROOT / "deploy" / "backup.sh",
        ROOT / "deploy" / "restore.sh",
        ROOT / "deploy" / "docker-compose.full.yml",
        ROOT / "deploy" / "compose.install.secure.yml",
        ROOT / "deploy" / "osiris.env.example",
        ROOT / "docker-compose.yml",
        ROOT / ".env.example",
        ROOT / "docs" / "INSTALL.md",
        ROOT / "docs" / "TEAM.md",
    ]
)

PUBLIC_MARKS = (
    "osiris:osiris@",
    "POSTGRES_PASSWORD: osiris",
    "POSTGRES_PASSWORD=osiris",
    "POSTGRES_PASSWORD: \"osiris\"",
)


def test_the_list_is_not_empty() -> None:
    names = {p.name for p in LASTING}
    assert "osiris-console.service" in names and "up.sh" in names and "INSTALL.md" in names
    assert all(p.exists() for p in LASTING)


@pytest.mark.parametrize("path", LASTING, ids=lambda p: str(p.relative_to(ROOT)))
def test_lasting_files_do_not_carry_the_public_password(path: Path) -> None:
    text = path.read_text()
    for mark in PUBLIC_MARKS:
        assert mark not in text, f"{path.relative_to(ROOT)} still carries the public password ({mark!r})"


@pytest.mark.parametrize(
    "path",
    [*(ROOT / "deploy").glob("*.service"), *(ROOT / "deploy" / "user").glob("*.service")],
    ids=lambda p: p.name,
)
def test_a_unit_that_reaches_the_database_reads_the_private_file(path: Path) -> None:
    text = path.read_text()
    lines = [x for x in text.splitlines() if not x.lstrip().startswith("#")]
    if any(x.startswith("EnvironmentFile=") and "install.env" in x for x in lines):
        assert any(x.startswith("Environment=OSIRIS_APPLICATION_NAME=") for x in lines), path.name
        assert not any(x.startswith(("Environment=DATABASE_URL=", "Environment=REDIS_URL=")) for x in lines)


def test_the_bring_up_script_hands_secrets_by_file_not_by_argument() -> None:
    text = (ROOT / "deploy" / "up.sh").read_text()
    assert "POSTGRES_PASSWORD_FILE=" in text
    assert "-e POSTGRES_PASSWORD=" not in text and "--requirepass" not in text
    assert "umask 077" in text


async def test_a_unit_names_itself_for_the_connection_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no name given, the pool takes the one the unit sets in its environment."""
    import src.db.pool as pool_mod

    seen: dict[str, object] = {}

    async def fake_create_pool(**kwargs: object) -> object:
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(pool_mod.asyncpg, "create_pool", fake_create_pool)
    monkeypatch.setenv("OSIRIS_APPLICATION_NAME", "osiris-console")
    await pool_mod.create_pool("postgresql://u:p@127.0.0.1:1/x")
    assert seen["server_settings"]["application_name"] == "osiris-console"  # type: ignore[index]
    await pool_mod.create_pool("postgresql://u:p@127.0.0.1:1/x", application_name="given")
    assert seen["server_settings"]["application_name"] == "given"  # type: ignore[index]
    monkeypatch.delenv("OSIRIS_APPLICATION_NAME")
    await pool_mod.create_pool("postgresql://u:p@127.0.0.1:1/x")
    assert "application_name" not in seen["server_settings"]  # type: ignore[operator]
