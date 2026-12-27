"""A mail reaches its reader whole, or says plainly where it was cut.

The case behind it: a notice carried the first 160 letters of an ask, cut at the end of a
sentence, so it looked complete and the job after it was never begun. The command that was
meant to print the whole mail printed nothing, because an earlier call had already leased it,
and the acknowledgement was then accepted although the text never stood in the reader's
conversation.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from src.actions.core import Actions
from src.orchestrator.agents import AgentIdentity, claim_name
from src.orchestrator.mailbox import send_message
from src.orchestrator.trigger import NOTICE_LETTERS, _mail_envelope, notice_text
from src.parsers.base import EvidenceClass

_ASK = ("Thoth: NEW JOB, start now. It stood at the end of the other mail and was missed. "
        "Go through every wake attempt of the last 7 days (read only): who was asked, was "
        "the box read, after how many minutes. Mail me the table in ten lines.")


def test_a_notice_carries_the_whole_text_of_an_ordinary_mail() -> None:
    assert len(_ASK) > 160
    assert notice_text(_ASK) == _ASK
    assert "Mail me the table in ten lines." in _mail_envelope(
        27109, sender_label="thoth", addressee_label="you", grade="ask",
        preview=notice_text(_ASK))


def test_a_long_mail_is_cut_at_the_size_and_the_cut_says_so() -> None:
    text = "x" * (NOTICE_LETTERS + 123)
    out = notice_text(text)
    assert out.startswith("x" * NOTICE_LETTERS)
    assert out.endswith("[cut here, 123 more letters, read all with inbox()]")
    assert notice_text("y" * NOTICE_LETTERS) == "y" * NOTICE_LETTERS   # at the size: whole


def test_lines_run_together_and_empty_text_is_empty() -> None:
    assert notice_text("one\n\n  two\tthree") == "one two three"
    assert notice_text(None) == ""


class _Ctx:
    class request_context:  # noqa: N801
        request = None
        session = object()


@pytest.fixture
async def _pool(actions: Actions):
    import src.mcp_server as srv

    saved = srv._pool
    srv._pool = actions.pool
    yield actions.pool
    srv._pool = saved


async def _reader(actions: Actions, name: str) -> tuple[str, _Ctx]:
    import src.mcp_server as srv

    agent = f"agent:{name}"
    oid = await actions.create_or_find_object("Agent", agent, "test")
    await actions.assert_property(oid, "project", "osiris", "test", datetime.now(UTC), 0.9,
                                  evidence_class=EvidenceClass.SELF_DECLARED.value)
    await claim_name(actions, agent, name.capitalize() + "holder", source="test")
    ctx = _Ctx()
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(
        agent_id=agent, session=agent, project="osiris", model=None, cwd=None)
    return agent, ctx


async def test_mail_fetched_and_not_settled_stands_in_the_next_read_whole(
    actions: Actions, _pool,
) -> None:
    from src.mcp_server import inbox as inbox_tool

    agent, ctx = await _reader(actions, "wholeone")
    out = await send_message(actions.pool, from_agent="agent:sender", from_project="osiris",
                             to_agent=agent, body=_ASK, grade="ask")
    msg_id = int(out["id"])
    first = await inbox_tool(ctx=ctx)
    assert [m["id"] for m in first["messages"]] == [msg_id]
    # a second read, minutes later or at once: the text is returned again, whole
    second = await inbox_tool(ctx=ctx)
    assert [m["id"] for m in second["messages"]] == [msg_id]
    assert second["messages"][0]["body"] == _ASK
    assert second["messages"][0].get("redelivered") is True
    third = await inbox_tool(peek=True, ctx=ctx)
    assert [m["body"] for m in third["messages"]] == [_ASK]
    # settling ends it
    done = await inbox_tool(ack=[msg_id], ctx=ctx)
    assert done["settled"] == [msg_id]
    assert (await inbox_tool(ctx=ctx))["messages"] == []


async def test_an_ack_whose_call_returned_no_text_does_not_count_as_a_read(
    actions: Actions, _pool,
) -> None:
    """Exactly the specimen: the ack went out in a call that printed nothing of the mail
    (the shell's `--ack`), and the next ack was accepted for mail the reader never saw."""
    from src.mcp_server import inbox as inbox_tool

    agent, ctx = await _reader(actions, "wholetwo")
    out = await send_message(actions.pool, from_agent="agent:sender", from_project="osiris",
                             to_agent=agent, body=_ASK, grade="ask")
    msg_id = int(out["id"])
    for _ in range(2):   # the shell's settle-only call, twice
        r = await inbox_tool(peek=True, ack=[msg_id], ctx=ctx)
        assert r["settled"] == []
        assert "not yet read in full" in r["skipped"][msg_id]
    seen = await inbox_tool(ctx=ctx)           # the read that returns the text
    assert seen["messages"][0]["body"] == _ASK
    ok = await inbox_tool(peek=True, ack=[msg_id], ctx=ctx)
    assert ok["settled"] == [msg_id]
