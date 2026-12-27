"""Who asked: a decision, or a work item being closed, is tied to the ask it was made for. Named by
the agent, it is what it said; found because exactly one ask was open for it, it is only that the
thing was made while working on it. Several open and none named: no link, never a guess."""
from __future__ import annotations

from src.actions.core import Actions
from src.orchestrator import capture
from src.orchestrator.mailbox import read_inbox, send_message
from src.orchestrator.story import read_story


async def _agent(actions: Actions, name: str) -> str:
    agent = f"agent:{name}"
    await actions.create_or_find_object("Agent", agent, "test")
    return agent


async def _ask(actions: Actions, to: str, body: str) -> int:
    sent = await send_message(actions.pool, from_agent="agent:boss-x", from_project="harbor",
                              to_agent=to, body=body, grade="ask")
    return int(sent["id"])


async def _fetch(actions: Actions, agent: str) -> None:
    """The agent fetches its mail (leases it): the ask is open for it from here."""
    await read_inbox(actions.pool, "harbor", reader_agent=agent, mark_read=True)


async def _links(actions: Actions, decision: object) -> list[tuple[str, str]]:
    rows = await actions.pool.fetch(
        "SELECT b.canonical, l.properties::text AS p FROM links l JOIN objects b ON b.id = l.to_id "
        "WHERE l.from_id = $1 AND l.type = 'asked_by'", decision)
    return [(r["canonical"], r["p"]) for r in rows]


async def test_exactly_one_open_ask_is_the_one_a_decision_was_made_while_working_on(
        actions: Actions) -> None:
    agent = await _agent(actions, "worker-asked1")
    ask = await _ask(actions, agent, "Please wire the lamp.")
    await _fetch(actions, agent)
    d1 = await capture.record_decision(actions, "The lamp is wired in the porch.", source=agent)
    d2 = await capture.record_decision(actions, "The fan comes next, same ask.", source=agent)
    for d in (d1, d2):          # several decisions may point at one ask
        [(target, props)] = await _links(actions, d)
        assert target == f"message:{ask}" and '"derived"' in props
    story = await read_story(
        actions.pool, await actions.pool.fetchval("SELECT canonical FROM objects WHERE id=$1", d1))
    assert story is not None
    assert story["asked"]["ref"] == f"message:{ask}"
    assert story["asked"]["relation"] == "made while working on"
    assert story["asked_by"]["text"] == "Please wire the lamp."


async def test_several_open_asks_and_none_named_gives_no_link_never_a_guess(
        actions: Actions) -> None:
    agent = await _agent(actions, "worker-asked2")
    await _ask(actions, agent, "First thing.")
    await _ask(actions, agent, "Second thing.")
    await _fetch(actions, agent)
    d = await capture.record_decision(actions, "A decision with two asks open.", source=agent)
    assert await _links(actions, d) == []


async def test_an_ask_the_agent_names_is_what_it_said_whatever_else_is_open(
        actions: Actions) -> None:
    agent = await _agent(actions, "worker-asked3")
    first = await _ask(actions, agent, "First thing.")
    await _ask(actions, agent, "Second thing.")
    await _fetch(actions, agent)
    d = await capture.record_decision(actions, "Named.", source=agent, asked_by=f"mail {first}")
    [(target, props)] = await _links(actions, d)
    assert target == f"message:{first}" and '"named"' in props
    name = await actions.pool.fetchval("SELECT canonical FROM objects WHERE id=$1", d)
    story = await read_story(actions.pool, name)
    assert story is not None and story["asked"]["relation"] == "asked"


async def test_an_ask_that_is_settled_or_never_fetched_is_not_open(actions: Actions) -> None:
    agent = await _agent(actions, "worker-asked4")
    settled = await _ask(actions, agent, "Done long ago.")
    await _fetch(actions, agent)
    await actions.pool.execute(
        "UPDATE message_recipients SET read_at = now() WHERE message_id = $1", settled)
    await _ask(actions, agent, "Never fetched.")        # in the box, not leased
    d = await capture.record_decision(actions, "Nothing open here.", source=agent)
    assert await _links(actions, d) == []


async def test_closing_a_work_item_ties_it_to_the_one_open_ask(actions: Actions) -> None:
    agent = await _agent(actions, "worker-asked5")
    ask = await _ask(actions, agent, "Sweep the deck, please.")
    await _fetch(actions, agent)
    thread = await capture.open_thread(actions, "Sweep the deck", repo="harbor", kind="task",
                                       owner=agent, source=agent)
    await capture.resolve_thread(actions, str(thread), because="Swept.", source=agent)
    [(target, props)] = await _links(actions, thread)
    assert target == f"message:{ask}" and '"derived"' in props
