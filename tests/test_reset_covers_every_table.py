"""The reset between tests must empty every table a test can write to.

`agent_sessions` (and three tables like it) were missing from the list the reset walks, so a
session one test recorded was still there for the next: tests saw each other's sessions.
Two tests show it directly (the first writes, the second must find nothing), and one census
keeps the class from coming back: a table that exists, is not kept on purpose and is not
reset fails here, by name."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from src.actions.core import Actions

from tests.conftest import _RESET_TABLES

# kept between tests on purpose: the catalog and what it hangs on, and the migration mark
_KEPT = {"alembic_version", "objects", "assertions", "assertions_hot", "assertions_cold",
         "cases", "rooms"}


async def test_a_session_recorded_by_one_test_is_there_for_the_next_writer(
        actions: Actions) -> None:
    await actions.pool.execute(
        "INSERT INTO agent_sessions (agent_id, harness, session_id, from_at) "
        "VALUES ('agent:probe', 'claude-code', 'leak-probe-0001', $1)", dt.datetime.now(dt.UTC))


async def test_and_the_next_test_finds_none_of_it(actions: Actions) -> None:
    n = await actions.pool.fetchval(
        "SELECT count(*) FROM agent_sessions WHERE session_id = 'leak-probe-0001'")
    assert n == 0


async def test_every_table_is_reset_or_kept_on_purpose(actions: Actions) -> None:
    rows = await actions.pool.fetch(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    # a table no migration names is one that another test made for itself
    ours = set(re.findall(r"\w+", " ".join(
        f.read_text() for f in Path("alembic/versions").glob("*.py"))))
    assert "agent_sessions" in ours
    missing = sorted(r["tablename"] for r in rows if r["tablename"] in ours
                     and r["tablename"] not in _RESET_TABLES and r["tablename"] not in _KEPT)
    assert not missing, f"tables the reset between tests does not empty: {missing}"
    assert "agent_sessions" in _RESET_TABLES
