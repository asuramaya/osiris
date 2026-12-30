"""The services are away as short as possible: what repairs their units runs before they are stopped, not while they are."""
# ruff: noqa: E501
from __future__ import annotations

import pytest
from src import cli


@pytest.fixture(autouse=True)
def no_systemd(monkeypatch: pytest.MonkeyPatch) -> None:
    class Probe:
        async def wait(self) -> int:
            return 0

    async def ask(*words: str, **_: object) -> Probe:
        assert words[:4] == ("systemctl", "--user", "is-active", "--quiet"), words     # nothing real is restarted here
        return Probe()
    monkeypatch.setattr(cli.asyncio, "create_subprocess_exec", ask)


@pytest.mark.parametrize(("units", "asked"), [
    (["osiris-boot-heal", "osiris-console", "osiris-mcp"], [["osiris-boot-heal"], ["osiris-console", "osiris-mcp"]]),
    (["osiris-console.service", "osiris-boot-heal.service"], [["osiris-boot-heal.service"], ["osiris-console.service"]]),
    (["osiris-console", "osiris-mcp"], [["osiris-console", "osiris-mcp"]]),
    (["osiris-boot-heal"], [["osiris-boot-heal"]]),
])
async def test_the_repair_of_the_units_runs_before_the_services_are_stopped(units: list[str], asked: list[list[str]]) -> None:
    seen: list[list[str]] = []

    async def restart(group: list[str]) -> tuple[int, str]:
        seen.append(group)
        return 0, ""
    assert await cli._real_restart_services(units, restart) == (0, "") and seen == asked


async def test_a_repair_that_fails_is_told_and_the_services_start_all_the_same() -> None:
    seen: list[list[str]] = []

    async def restart(group: list[str]) -> tuple[int, str]:
        seen.append(group)
        return (1, "Job for osiris-boot-heal failed. ") if len(seen) == 1 else (0, "")
    code, said = await cli._real_restart_services(["osiris-boot-heal", "osiris-console"], restart)
    assert code == 1 and "boot-heal failed" in said and seen[1] == ["osiris-console"]
