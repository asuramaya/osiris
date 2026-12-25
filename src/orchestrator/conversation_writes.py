"""Writing conversations: the operator writes into one, starts one, ends one, says it is done."""
from __future__ import annotations

import asyncpg

from src.orchestrator.conversation_reads import kcte
from src.orchestrator.mailbox import (
    OPERATOR_ADDR,
    ack_messages,
    send_message,
)
from src.orchestrator.messages import _WAITS

NOTE_WINDOW_SECS = 600


async def _settle_mine(pool: asyncpg.Pool, cid: int) -> int:
    """What the conversation still asks of the operator is dealt with."""
    cte, args = await kcte(pool, [cid])
    ids = [r["id"] for r in await pool.fetch(
        f"{cte} SELECT m.id FROM k m WHERE m.cid = ($1::bigint[])[1] AND {_WAITS}", *args)]
    if not ids:
        return 0
    got = await ack_messages(pool, OPERATOR_ADDR, ids, reader_agent=OPERATOR_ADDR)
    return len(got["settled"])


async def write_into(
    pool: asyncpg.Pool, cid: int, text: str, to: list[str] | None = None,
) -> tuple[bool, str]:
    """The operator writes into a conversation. With names in `to` it is an ask to them; with
    none it is read by the others and calls nobody."""
    from src.orchestrator.home_actions import _bad

    if (wrong := _bad(text)) is not None:
        return False, wrong
    row = await pool.fetchrow(
        "SELECT state FROM conversations WHERE id = $1", cid)
    cte, args = await kcte(pool, [cid])
    if row is None and not await pool.fetchval(
            f"{cte} SELECT 1 FROM k WHERE cid = ($1::bigint[])[1] LIMIT 1", *args):
        return False, "There is no such conversation."
    if row is not None and row["state"] == "finished":
        await pool.execute("UPDATE conversations SET state='open', finished_at=NULL WHERE id=$1",
                           cid)
    if cid < 1_000_000_000:  # an old exchange: it becomes a conversation when written into
        from src.orchestrator import conversations as conv
        cid = await conv.of_exchange(pool, cid, OPERATOR_ADDR)
    if to:
        try:
            await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                               body=text.strip(), grade="ask", people=to, conversation=cid)
        except ValueError as exc:
            return False, str(exc)
    else:
        from src.orchestrator import conversations as conv
        body = text.strip()
        dup = await pool.fetchval(
            "SELECT id FROM fleet_messages WHERE from_agent=$1 AND conversation_id=$2 "
            "AND to_agent IS NULL AND to_project IS NULL AND body=$3 "
            "AND created_at > now() - make_interval(secs => $4)",
            OPERATOR_ADDR, cid, body, NOTE_WINDOW_SECS)
        if dup is None:
            await pool.fetchval(
                "INSERT INTO fleet_messages (from_agent, body, conversation_id) "
                "VALUES ($1,$2,$3) RETURNING id", OPERATOR_ADDR, body, cid)
            await conv.add_people(pool, cid, [OPERATOR_ADDR])
    await _settle_mine(pool, cid)
    return True, "Sent."


async def start(
    pool: asyncpg.Pool, title: str, people: list[str], text: str, project: str | None,
    everyone: bool = False,
) -> tuple[bool, str, int | None]:
    """The operator starts a private conversation with some people. With `everyone` the words go
    into the project's one standing conversation instead, and `people` are the ones called."""
    if everyone:
        if not project or not await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE project=$1 LIMIT 1", project):
            return False, "There is no such project.", None
        from src.orchestrator import conversations as conv
        from src.orchestrator.home_actions import _bad

        if (wrong := _bad(text)) is not None:
            return False, wrong, None
        cid = await conv.standing(pool, project, OPERATOR_ADDR)
        ok, detail = await write_into(pool, cid, text, people)
        return ok, detail, cid if ok else None
    from src.orchestrator.headline import checked

    try:
        title = checked(title) or ""
    except ValueError as exc:
        return False, str(exc), None
    if not title:
        return False, "Give it a title in one plain sentence.", None
    if not people:
        return False, "Say who it is with.", None
    from src.orchestrator.home_actions import _bad

    if (wrong := _bad(text)) is not None:
        return False, wrong, None
    try:
        res = await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                 body=text.strip(), grade="ask", people=people, title=title)
    except ValueError as exc:
        return False, str(exc), None
    cid = int(res["conversation"])
    if project:
        await pool.execute("UPDATE conversations SET project=$2 WHERE id=$1", cid, project)
    return True, "Started.", cid


async def set_state(pool: asyncpg.Pool, cid: int, state: str) -> tuple[bool, str]:
    if state not in ("open", "finished"):
        return False, "A conversation is open or finished."
    if cid < 1_000_000_000:
        cte, args = await kcte(pool, [cid])
        if not await pool.fetchval(
                f"{cte} SELECT 1 FROM k WHERE cid = ($1::bigint[])[1] LIMIT 1", *args):
            return False, "There is no such conversation."
        from src.orchestrator import conversations as conv
        cid = await conv.of_exchange(pool, cid, OPERATOR_ADDR)
    got = await pool.execute(
        "UPDATE conversations SET state=$2, finished_at = CASE WHEN $2='finished' THEN now() "
        "END WHERE id=$1", cid, state)
    if got.endswith(" 0"):
        return False, "There is no such conversation."
    return True, "Done."


async def done(pool: asyncpg.Pool, cid: int) -> int:
    """The operator has dealt with what the conversation asks of them."""
    return await _settle_mine(pool, cid)
