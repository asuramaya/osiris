"""src.config.dev_env: the canonical dev-box fallback, the ONE
place the fallback values every dev-facing systemd user unit already inlines by hand live,
so a bare `osiris` invocation targets the same instance those units do instead of silently
falling to Settings' prod-shaped 5432/6379 default.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from src.config.dev_env import (
    DEV_DATABASE_URL,
    DEV_REDIS_URL,
    apply_dev_fallback,
    refuse_silent_live_db,
)


@pytest.fixture(autouse=True)
def _the_operators_box(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """These rules are about a home that has the deployed copy; the test makes its own, so it
    says the same on any machine. Every other home: tests/test_dev_env_rules.py."""
    (tmp_path / ".local" / "share" / "osiris" / "deployed").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))


def test_fills_both_when_neither_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    apply_dev_fallback()
    import os

    assert os.environ["DATABASE_URL"] == DEV_DATABASE_URL
    assert os.environ["REDIS_URL"] == DEV_REDIS_URL


def test_never_overrides_an_explicit_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://real:prod@10.0.0.1:5432/osiris")
    monkeypatch.delenv("REDIS_URL", raising=False)
    apply_dev_fallback()
    import os

    assert os.environ["DATABASE_URL"] == "postgresql://real:prod@10.0.0.1:5432/osiris"
    # changed on purpose: another database used to be paired with this box's live queue
    assert "REDIS_URL" not in os.environ


def test_our_own_services_name_themselves_and_keep_their_queue(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", DEV_DATABASE_URL + "?application_name=osiris-worker")
    monkeypatch.delenv("REDIS_URL", raising=False)
    apply_dev_fallback()
    import os

    assert os.environ["REDIS_URL"] == DEV_REDIS_URL


def test_never_overrides_an_explicit_redis_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REDIS_URL", "redis://real-prod:6379/0")
    apply_dev_fallback()
    import os

    assert os.environ["DATABASE_URL"] == DEV_DATABASE_URL
    assert os.environ["REDIS_URL"] == "redis://real-prod:6379/0"


# ═══ refuse_silent_live_db: the CLASS fix cmd_bootstrap's own guard
# (commit 0f99d49) was scoped away from: the shared check every one-off script now reuses.


def test_refuse_silent_live_db_refuses_with_neither_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    msg = refuse_silent_live_db("some_script")
    assert msg is not None
    assert "some_script" in msg
    assert "DATABASE_URL" in msg and "OSIRIS_ALLOW_LIVE" in msg


def test_refuse_silent_live_db_allows_an_explicit_database_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://real:prod@10.0.0.1:5432/osiris")
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    assert refuse_silent_live_db("some_script") is None


def test_refuse_silent_live_db_allows_the_explicit_confirmation_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OSIRIS_ALLOW_LIVE", "1")
    assert refuse_silent_live_db("some_script") is None


def test_refuse_silent_live_db_never_prints_or_exits_itself(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """The caller decides its own exit convention (a CLI return code vs. a bare script's
    SystemExit): this function only ever returns a message or None."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    msg = refuse_silent_live_db("some_script")
    assert msg is not None
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


async def test_the_live_graph_is_closed_to_a_program_that_does_not_say_who_it_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """Two debugging trials wrote made-up agents into it. Nothing here connects anywhere."""
    from src.config import dev_env
    from src.db import pool as db

    live = dev_env.DEV_DATABASE_URL
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    monkeypatch.setattr(dev_env, "_deployed_copy", lambda: tmp_path)
    for dsn in (live, live + "?default_transaction_read_only=on",
                live.replace("127.0.0.1", "localhost")):
        assert "live graph" in str(dev_env.nameless_live_db(dsn, None))
        with pytest.raises(RuntimeError, match="live graph"):
            await db.create_pool(dsn)
    assert dev_env.nameless_live_db(live, "osiris-console") is None
    assert dev_env.nameless_live_db(live.replace("5601", "5999"), None) is None
    monkeypatch.setenv("OSIRIS_ALLOW_LIVE", "1")
    assert dev_env.nameless_live_db(live, None) is None
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE")
    monkeypatch.setattr(dev_env, "_deployed_copy", lambda: tmp_path / "none")
    assert dev_env.nameless_live_db(live, None) is None         # not the operator's own box
