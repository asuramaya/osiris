"""The compose file a new install uses must never share a name, a volume or a port with the
operator's own box (docker-compose.yml): a stranger who runs it must not clash with, or
attach to, someone else's data."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load(rel: str) -> dict:  # type: ignore[type-arg]
    return yaml.safe_load((ROOT / rel).read_text())  # type: ignore[no-any-return]


def test_install_compose_is_loopback_only_with_its_own_names() -> None:
    new = _load("deploy/compose.install.yml")
    live = _load("docker-compose.yml")
    for svc in new["services"].values():
        assert svc["image"] in ("postgres:16", "redis:7")
        assert all(p.startswith("127.0.0.1:") for p in svc["ports"])
    assert set(new["volumes"]).isdisjoint(
        v.get("name", k) for k, v in live["volumes"].items())
    import re

    new_ports = {re.search(r"-(\d+)\}", p).group(1)  # type: ignore[union-attr]
                 for s in new["services"].values() for p in s["ports"]}
    live_ports = {p.split(":")[1] for s in live["services"].values() for p in s["ports"]}
    assert new_ports.isdisjoint(live_ports)
    assert new["name"] == "osiris-install"


def test_the_box_file_says_it_is_not_for_new_installs() -> None:
    assert "NOT FOR NEW INSTALLS" in (ROOT / "docker-compose.yml").read_text()[:400]


def test_the_secure_compose_file_holds_no_password_and_keeps_none_on_a_command_line() -> None:
    new = _load("deploy/compose.install.secure.yml")
    text = yaml.safe_dump(new)             # what the file says, not what its comments say
    live = _load("docker-compose.yml")
    assert "POSTGRES_PASSWORD:" not in text and "--requirepass" not in text
    assert new["services"]["postgres"]["environment"]["POSTGRES_PASSWORD_FILE"].startswith(
        "/run/secrets/")
    for svc in new["services"].values():
        assert all(p.startswith("127.0.0.1:") for p in svc["ports"])
        assert "-a " not in " ".join(map(str, svc.get("healthcheck", {}).get("test", [])))
    assert set(new["volumes"]).isdisjoint(v.get("name", k) for k, v in live["volumes"].items())
    assert new["name"] == "osiris-install"
    assert set(new["secrets"]) == {"postgres_password", "redis_password", "redis_conf"}
