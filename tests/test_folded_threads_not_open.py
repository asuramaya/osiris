"""A thread that was folded into another (status merged) or archived keeps the old "open" status
it had, and nothing may count it, list it or hand it out as open: only objects with status
active are live. Every place that counts open threads is held to it here, with one folded
copy and one live thread side by side."""
from __future__ import annotations

import pytest
from src.actions.core import Actions
from src.ingest import threads as ingest_threads
from src.orchestrator import capture, stophook_logic, work

AGENT = "agent:folded1-g1"


async def _pair(actions: Actions) -> tuple[str, str]:
    """A live open obligation of the agent, and an identical one folded into it."""
    live = await capture.open_thread(
        actions, "Wire the harbour lamp", repo="harbor", kind="obligation", owner=AGENT,
        source=AGENT)
    folded = await capture.open_thread(
        actions, "Wire the harbour lamp (a copy)", repo="harbor", kind="obligation",
        owner=AGENT, source=AGENT)
    await actions.pool.execute("UPDATE objects SET status='merged' WHERE id=$1", folded)
    return str(live), str(folded)


async def test_the_obligations_an_agent_owes_leave_out_the_folded_copy(
        actions: Actions) -> None:
    await _pair(actions)
    assert (await stophook_logic.owned_obligations(actions.pool, AGENT))["owned"] == 1


async def test_the_work_list_leaves_out_the_folded_and_the_archived(actions: Actions) -> None:
    live, folded = await _pair(actions)
    archived = await capture.open_thread(
        actions, "Wire the harbour lamp (archived)", repo="harbor", kind="obligation",
        owner=AGENT, source=AGENT)
    await actions.pool.execute("UPDATE objects SET status='archived' WHERE id=$1", archived)
    ids = {i["id"] for i in await work.read_items(actions.pool)}
    assert live in ids and folded not in ids and str(archived) not in ids


def test_the_miners_look_for_a_sources_open_threads_asks_for_status_active() -> None:
    import inspect

    assert "o.type='Thread' AND o.status='active'" in inspect.getsource(ingest_threads)


@pytest.mark.parametrize("module", ["handoffs", "stophook_logic", "obligation_hygiene",
                                    "no_regrow", "owner_normalization", "neighborhoods"])
def test_the_modules_that_count_open_threads_ask_for_status_active(module: str) -> None:
    import importlib
    import inspect
    import re

    source = inspect.getsource(importlib.import_module(f"src.orchestrator.{module}"))
    actives = len(re.findall(r"status\s*=\s*'active'", source))
    assert actives >= 1, f"{module} counts open threads and never asks for status active"
