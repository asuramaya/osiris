"""At home or away, for a network offload target: an sftp target is present only while the route
to it leaves through a local interface. Away from home the NAS still answers, but over the VPN,
and a full upload over a tunnel is what must not happen."""
from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import network_presence, offload_runner, recovery_copies
from src.orchestrator.backup_settings import write_backup_settings
from src.orchestrator.network_presence import is_tunnel, lan_presence, route_interface, sftp_host

NAS = "192.168.4.198"
AT_HOME = f"{NAS} dev wlp0s20f3 src 192.168.4.57 uid 1000\n    cache\n"
AWAY = f"{NAS} dev tailscale0 table 52 src 100.101.102.103 uid 1000\n    cache\n"
# public wifi, the Tailscale route gone: the private address falls to the default gateway
VIA_GATEWAY = f"{NAS} via 172.20.20.1 dev wlp0s20f3 src 172.20.20.5 uid 1000\n    cache\n"


@pytest.fixture(autouse=True)
def _no_look_at_the_nas(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tick looks at the NAS for the old folders; these tests send nothing over ssh."""
    from src.orchestrator import plaintext_copy

    async def record(target: dict[str, Any], by: str, deps: Any = None) -> None:
        return None

    monkeypatch.setattr(plaintext_copy, "record_look", record)


@pytest.fixture(autouse=True)
def _receipts_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(offload_runner._RECEIPTS_ENV, str(tmp_path / "receipts.json"))
    monkeypatch.setenv("OSIRIS_RESTIC_PASSWORD", "a-test-password")


@pytest.fixture(autouse=True)
def _no_probe_memory() -> None:
    network_presence._answer_cache.clear()


class _Probe:
    """Fake neighbour table and TCP connect: records what was asked."""

    def __init__(self, neigh: str | None, connects: bool) -> None:
        self.neigh, self.connects = neigh, connects
        self.neigh_asked: list[str] = []
        self.connect_asked: list[tuple[str, int]] = []

    def state(self, address: str) -> str | None:
        self.neigh_asked.append(address)
        return self.neigh

    def connect(self, address: str, port: int) -> bool:
        self.connect_asked.append((address, port))
        return self.connects


def _probe(monkeypatch: pytest.MonkeyPatch, neigh: str | None = "REACHABLE",
           connects: bool = True, port: int = 22) -> _Probe:
    fake = _Probe(neigh, connects)
    monkeypatch.setattr(network_presence, "_neighbour_state", fake.state)
    monkeypatch.setattr(network_presence, "_tcp_answers", fake.connect)
    monkeypatch.setattr(network_presence, "_ssh_port", lambda host: port)
    return fake


def _route(monkeypatch: pytest.MonkeyPatch, text: str | None,
           nets: Any = None) -> list[str]:
    """Fake `ip route get`: records the address it was asked about."""
    asked: list[str] = []

    def _fake(address: str) -> str | None:
        asked.append(address)
        return text

    monkeypatch.setattr(network_presence, "resolve_address", lambda host: NAS)
    monkeypatch.setattr(network_presence, "_run_ip_route_get", _fake)
    # the interface's own subnets: unknown unless a test says (never ask the real `ip`)
    monkeypatch.setattr(network_presence, "_dev_networks", lambda dev: nets)
    _probe(monkeypatch)
    return asked


def _target(**extra: Any) -> dict[str, Any]:
    return {"name": "nas", "kind": "restic", "path_or_url": "sftp:truenas:/mnt/Bunker/restic",
            "schedule": "*-*-* 03:00:00", "enabled": True, **extra}


def test_the_host_of_an_sftp_repository_is_found_in_each_spelling() -> None:
    assert sftp_host("sftp:truenas:/mnt/Bunker/restic") == "truenas"
    assert sftp_host("sftp:backup@192.168.4.198:/srv/r") == "192.168.4.198"
    assert sftp_host("sftp://backup@nas.lan:2222/srv/r") == "nas.lan"
    assert sftp_host("sftp://[fe80::1]/srv/r") == "fe80::1"
    assert sftp_host("s3:s3.amazonaws.com/bucket") is None
    assert sftp_host("/mnt/local/repo") is None


def test_a_tunnel_is_told_by_its_interface_name_or_its_routing_table() -> None:
    assert route_interface(AWAY) == {"dev": "tailscale0", "table": "52", "via": None}
    assert route_interface(AT_HOME) == {"dev": "wlp0s20f3", "table": None, "via": None}
    assert route_interface(VIA_GATEWAY)["via"] == "172.20.20.1"
    for dev in ("tailscale0", "wg0", "tun0", "tap1", "utun3", "ppp0", "zt1"):
        assert is_tunnel(dev, None) is True
    assert is_tunnel("wlp0s20f3", None) is False
    assert is_tunnel("eth0", None) is False
    assert is_tunnel("eth0", "52") is True  # Tailscale's table, whatever the device is called


def test_at_home_the_nas_is_present(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _route(monkeypatch, AT_HOME)
    assert lan_presence(_target()) == {"present": True, "reason": None, "dev": "wlp0s20f3"}
    assert asked == [NAS]


def test_away_the_nas_is_absent_with_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, AWAY)
    out = lan_presence(_target())
    assert out["present"] is False and out["reason"] == "reachable only over tailscale0"
    assert out["table"] == "52" and out["address"] == NAS


def test_a_target_can_opt_in_to_the_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _route(monkeypatch, AWAY)
    assert lan_presence(_target(allow_tunnel=True))["present"] is True
    assert asked == []  # the check is skipped, not just overruled


def test_allow_tunnel_false_still_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, AWAY)
    assert lan_presence(_target(allow_tunnel=False))["present"] is False


def test_not_being_able_to_tell_leaves_the_old_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, None)  # no `ip` binary
    assert lan_presence(_target())["present"] is True
    monkeypatch.setattr(network_presence, "resolve_address", lambda host: None)
    assert lan_presence(_target())["present"] is True  # the name did not resolve


def test_on_link_but_silent_is_away(monkeypatch: pytest.MonkeyPatch) -> None:
    """THE DOCK SPECIMEN: a manual 192.168.4.67/24 on the wired interface makes any cable look
    like the home subnet, yet nothing at 192.168.4.198 answers."""
    _route(monkeypatch, AT_HOME, nets=[ipaddress.ip_network("192.168.4.0/24")])
    fake = _probe(monkeypatch, neigh="FAILED", connects=False)
    out = lan_presence(_target())
    assert out["present"] is False
    assert out["reason"] == "not reachable on the local network (no answer from 192.168.4.198)"
    assert out["address"] == NAS and out["dev"] == "wlp0s20f3"
    assert fake.connect_asked == [(NAS, 22)]  # a FAILED entry does not stand in for a try


def test_a_reachable_neighbour_entry_is_an_answer_without_a_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _route(monkeypatch, AT_HOME)
    fake = _probe(monkeypatch, neigh="REACHABLE", connects=False)
    assert lan_presence(_target())["present"] is True
    assert fake.neigh_asked == [NAS] and fake.connect_asked == []


def test_a_stale_or_missing_entry_is_settled_by_a_connect_to_the_ssh_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _route(monkeypatch, AT_HOME)
    fake = _probe(monkeypatch, neigh="STALE", connects=True, port=2222)
    assert lan_presence(_target())["present"] is True
    assert fake.connect_asked == [(NAS, 2222)]
    network_presence._answer_cache.clear()
    fake = _probe(monkeypatch, neigh=None, connects=False, port=2222)
    assert lan_presence(_target())["present"] is False


def test_one_probe_serves_the_several_looks_of_a_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, AT_HOME)
    fake = _probe(monkeypatch, neigh=None, connects=True)
    for _ in range(3):
        assert lan_presence(_target())["present"] is True
    assert fake.connect_asked == [(NAS, 22)]


def test_the_probe_memory_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, AT_HOME)
    fake = _probe(monkeypatch, neigh=None, connects=True)
    clock = [1000.0]
    monkeypatch.setattr(network_presence.time, "monotonic", lambda: clock[0])
    assert lan_presence(_target())["present"] is True
    clock[0] += network_presence._ANSWER_CACHE_SECS + 1
    fake.connects = False
    assert lan_presence(_target())["present"] is False
    assert len(fake.connect_asked) == 2


def test_nothing_is_probed_when_the_route_already_says_away_or_the_check_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for text in (AWAY, VIA_GATEWAY, ""):
        _route(monkeypatch, text)
        fake = _probe(monkeypatch)
        assert lan_presence(_target())["present"] is False
        assert fake.neigh_asked == [] and fake.connect_asked == []
    _route(monkeypatch, AT_HOME)
    fake = _probe(monkeypatch, neigh=None, connects=False)
    assert lan_presence(_target(allow_tunnel=True))["present"] is True
    assert fake.neigh_asked == [] and fake.connect_asked == []


def test_a_public_address_is_never_probed(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, "8.8.8.8 dev wlp0s20f3 src 192.168.4.57\n")
    monkeypatch.setattr(network_presence, "resolve_address", lambda host: "8.8.8.8")
    fake = _probe(monkeypatch, neigh=None, connects=False)
    assert lan_presence(_target())["present"] is True
    assert fake.connect_asked == []


def test_an_on_link_route_in_the_same_subnet_is_home(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, AT_HOME, nets=[ipaddress.ip_network("192.168.4.0/24")])
    assert lan_presence(_target())["present"] is True


def test_a_route_through_a_gateway_is_away_even_though_it_is_not_a_tunnel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE INCIDENT (2026-11-05 10:00-10:17, public wifi): the Tailscale route dropped and the
    private address went to the default gateway, which the old check read as home."""
    _route(monkeypatch, VIA_GATEWAY)
    out = lan_presence(_target())
    assert out["present"] is False
    assert out["reason"] == ("not on the local network (the route to 192.168.4.198 goes via "
                             "172.20.20.1 on wlp0s20f3)")
    assert out["via"] == "172.20.20.1" and out["address"] == NAS


def test_an_interface_whose_subnet_does_not_hold_the_address_is_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _route(monkeypatch, AT_HOME, nets=[ipaddress.ip_network("172.20.20.0/22")])
    out = lan_presence(_target())
    assert out["present"] is False and "not on the local network" in str(out["reason"])


def test_no_route_at_all_is_away(monkeypatch: pytest.MonkeyPatch) -> None:
    _route(monkeypatch, "")  # `ip` ran and found no route (network unreachable)
    out = lan_presence(_target())
    assert out["present"] is False and out["reason"] == f"no route to {NAS}"


def test_allow_tunnel_still_overrides_a_gateway_route(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _route(monkeypatch, VIA_GATEWAY)
    assert lan_presence(_target(allow_tunnel=True))["present"] is True
    assert asked == []


def test_a_public_address_through_the_default_gateway_is_still_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home means nothing for a public address: only a tunnel makes it absent."""
    _route(monkeypatch, "8.8.8.8 via 172.20.20.1 dev wlp0s20f3 src 172.20.20.5\n")
    monkeypatch.setattr(network_presence, "resolve_address", lambda host: "8.8.8.8")
    assert lan_presence(_target())["present"] is True


def test_unreachable_failures_are_told_apart_from_a_bad_repository() -> None:
    from src.orchestrator.network_presence import is_unreachable_error

    assert is_unreachable_error("ssh: connect to host 192.168.4.198 port 22: No route to host")
    assert is_unreachable_error("connect: Network is unreachable")
    assert not is_unreachable_error("Fatal: repository contains errors")
    assert not is_unreachable_error(None)


async def test_a_drill_that_hits_no_route_to_host_records_a_skip_not_a_failed_drill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator import scheduled_drill, soul_key

    recorded: list[dict[str, Any]] = []
    monkeypatch.setattr(soul_key, "record_restore_drill",
                        lambda url, **kw: recorded.append({"url": url, **kw}))
    monkeypatch.setattr(soul_key, "restore_drill_receipts", lambda: {})
    monkeypatch.setattr(scheduled_drill, "drill_due", lambda *a, **k: True)

    def _drill(url: str) -> str | None:
        return "ssh: connect to host 192.168.4.198 port 22: No route to host"

    out = await scheduled_drill.run_due_drills([_target()], {"nas": {}}, run_drill=_drill)
    assert out == [{"name": "nas", "skipped": "target not reachable from this network"}]
    assert recorded == []  # no failed-attempt receipt, so no six-hour retry window either

    def _bad(url: str) -> str | None:
        return "repository contains errors"

    out = await scheduled_drill.run_due_drills([_target()], {"nas": {}}, run_drill=_bad)
    assert out[0]["ok"] is False and recorded and recorded[0]["ok"] is False


def test_only_sftp_targets_are_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _route(monkeypatch, AWAY)
    assert lan_presence(_target(path_or_url="s3:s3.amazonaws.com/bucket"))["present"] is True
    assert asked == []


# --- the real tick ------------------------------------------------------------------------

async def _nas(actions: Actions, **extra: Any) -> None:
    await write_backup_settings(
        actions.pool, actor="operator", because="x", offload_targets=[_target(**extra)])


async def test_the_tick_skips_a_tunnel_target_quietly_and_keeps_its_last_success(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _nas(actions)
    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T1", "last_attempt_at": "T1", "last_error": None})
    calls: list[str] = []
    monkeypatch.setattr(offload_runner, "_run_restic_backup",
                        lambda **kw: calls.append(kw["repository"]))
    _route(monkeypatch, AWAY)

    out = await offload_runner.run_offload_tick(actions.pool)

    assert out["targets"] == [{"name": "nas", "skipped": "reachable only over tailscale0"}]
    assert calls == []
    receipt = offload_runner.offload_receipts()["nas"]
    assert receipt["last_skip_reason"] == "reachable only over tailscale0"
    assert receipt["last_successful_offload"] == "T1"  # a skip never clobbers a success
    assert receipt["last_error"] is None  # and is not reported as a failure


async def test_the_tick_treats_no_route_to_host_as_a_quiet_skip_and_keeps_the_last_success(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE INCIDENT'S OTHER HALF: the presence check said home, restic could not reach the
    NAS. That is away, not a failed backup: no last_error, the last success untouched."""
    await _nas(actions)
    offload_runner._write_receipt(
        "nas", {"last_successful_offload": "T1", "last_attempt_at": "T1", "last_error": None})
    monkeypatch.setattr(
        offload_runner, "_run_restic_backup",
        lambda **kw: "unable to open repository: ssh: connect to host 192.168.4.198 port 22: "
                     "No route to host")
    _route(monkeypatch, AT_HOME)

    out = await offload_runner.run_offload_tick(actions.pool)

    assert out["targets"] == [{"name": "nas",
                               "skipped": "target not reachable from this network"}]
    receipt = offload_runner.offload_receipts()["nas"]
    assert receipt["last_skip_reason"] == "target not reachable from this network"
    assert receipt["last_successful_offload"] == "T1"
    assert receipt["last_error"] is None and receipt["last_attempt_at"] == "T1"


async def test_the_tick_still_records_a_real_backup_failure(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _nas(actions)
    monkeypatch.setattr(offload_runner, "_run_restic_backup",
                        lambda **kw: "Fatal: repository contains errors")
    _route(monkeypatch, AT_HOME)

    out = await offload_runner.run_offload_tick(actions.pool)

    assert out["targets"][0]["ok"] is False
    assert offload_runner.offload_receipts()["nas"]["last_error"] == (
        "Fatal: repository contains errors")


async def test_the_tick_uploads_at_home_and_clears_the_skip_reason(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _nas(actions)
    offload_runner._write_receipt("nas", {"last_skip_reason": "reachable only over tailscale0"})
    calls: list[str] = []

    def _backup(**kw: Any) -> None:
        calls.append(kw["repository"])

    monkeypatch.setattr(offload_runner, "_run_restic_backup", _backup)
    _route(monkeypatch, AT_HOME)

    out = await offload_runner.run_offload_tick(actions.pool)

    assert out["targets"] == [{"name": "nas", "ok": True}]
    assert calls == ["sftp:truenas:/mnt/Bunker/restic"]
    assert offload_runner.offload_receipts()["nas"]["last_skip_reason"] is None


async def test_the_tick_uploads_over_a_tunnel_when_the_target_allows_it(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _nas(actions, allow_tunnel=True)
    calls: list[str] = []
    monkeypatch.setattr(offload_runner, "_run_restic_backup",
                        lambda **kw: calls.append(kw["repository"]))
    _route(monkeypatch, AWAY)
    out = await offload_runner.run_offload_tick(actions.pool)
    assert out["targets"] == [{"name": "nas", "ok": True}] and len(calls) == 1


async def test_recovery_copies_and_drills_also_skip_a_tunnel_target(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _nas(actions)
    _route(monkeypatch, AWAY)
    assert await recovery_copies.present_targets(actions.pool) == []
    _route(monkeypatch, AT_HOME)
    assert [t["name"] for t in await recovery_copies.present_targets(actions.pool)] == ["nas"]


async def test_the_setting_accepts_only_a_boolean_allow_tunnel(actions: Actions) -> None:
    ok = await write_backup_settings(
        actions.pool, actor="operator", because="x", offload_targets=[_target(allow_tunnel=True)])
    assert "error" not in ok
    bad = await write_backup_settings(
        actions.pool, actor="operator", because="x",
        offload_targets=[_target(allow_tunnel="yes")])
    assert "error" in bad
