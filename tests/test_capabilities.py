"""What an install can do, as yes or no each, for a page that must not offer what cannot work."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from src.missing import capabilities


def test_each_ability_follows_its_package_and_the_worker_also_needs_a_queue(
        monkeypatch: pytest.MonkeyPatch) -> None:
    real = importlib.util.find_spec
    gone: set[str] = set()
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: None if name in gone else real(name, *a))
    full = capabilities("redis://127.0.0.1:6379/0")
    assert set(full) == {"map", "security_key", "worker", "meaning_search", "deploy_units"}
    assert all(isinstance(v, bool) for v in full.values())
    assert full == {"map": True, "security_key": True, "worker": True, "meaning_search": True,
                    "deploy_units": True}
    assert capabilities("")["worker"] is False and capabilities("off")["worker"] is False
    for package, ability in (("igraph", "map"), ("fido2", "security_key"), ("arq", "worker"),
                             ("model2vec", "meaning_search")):
        gone.add(package)
        got = capabilities("redis://x")
        assert got[ability] is False
        assert [k for k, v in got.items() if not v] == [ability]
        gone.discard(package)


def test_an_install_made_by_setup_runs_no_backups_by_itself_with_a_worker_or_without(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert capabilities("redis://x")["deploy_units"] is True         # no record: not made by setup
    record = tmp_path / ".local" / "state" / "osiris" / "setup.json"
    record.parent.mkdir(parents=True)
    for worker in (True, False):
        record.write_text(json.dumps({"worker": worker}))
        got = capabilities("redis://x")
        assert got["deploy_units"] is False and got["worker"] is True


async def test_the_readiness_the_settings_page_reads_carries_them(actions) -> None:  # type: ignore[no-untyped-def]
    import httpx
    from src.api.app import create_app, get_pool

    class _Warm:
        async def get(self, key: str, make: object) -> dict[str, object]:
            return {"steps": []}

    app = create_app()
    app.state.warm = _Warm()
    app.dependency_overrides[get_pool] = lambda: actions.pool
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 5)),
                                 base_url="http://127.0.0.1:8011") as c:
        got = (await c.get("/readiness")).json()
    assert got["steps"] == [] and set(got["can"]) == {
        "map", "security_key", "worker", "meaning_search", "deploy_units"}
