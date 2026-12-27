"""Old mail put into conversations, once.

Mail from before conversations existed names none, and read one exchange at a time most of it is a
single message. Here it is filed by the same plain rules as new mail that names no conversation:
the one conversation of the two people, or the project's one. Only `conversation_id` and `event`
are filled in, on rows where no conversation is named; no word, reader, answer or receipt of a
message changes, and emptying the two columns again undoes it. Run again, it does nothing."""
from __future__ import annotations

import re
from typing import Any

import asyncpg

from src.orchestrator import conversations as conv
from src.orchestrator.conversations import keys_of
from src.orchestrator.mailbox import OPERATOR_ADDR

# what an agent's own hooks sent in its name before a notice was marked as one
_NOTICE = re.compile(
    r"^(?:stopping; |[\w.-]+ just [\w ]+, new generation agent:|"
    r"[\w.-]+'s (?:memory was condensed|conversation was cleared|memory was renewed); |"
    r"smoke:|OBLIGATION |"
    r"NO-REGROW |obligation )")
BATCH = 2000


def is_notice(sender: str, body: str) -> bool:
    """A program's message, or one a hook wrote in an agent's name."""
    if not sender.startswith("agent:"):
        return sender != OPERATOR_ADDR
    return _NOTICE.match(body) is not None


async def file_old_mail(pool: asyncpg.Pool, *, batch: int = BATCH) -> dict[str, int]:
    """File every message that is in no conversation yet, a batch at a time."""
    rows = await pool.fetch(
        "SELECT id, from_agent, to_agent, to_project, from_project, left(body, 200) AS body, "
        "coalesce(thread_id, id) AS ex FROM fleet_messages WHERE conversation_id IS NULL "
        "ORDER BY id")
    # an exchange that already goes on in a conversation of its own stays with it
    gone_on = {r["exchange_id"]: r["id"] for r in await pool.fetch(
        "SELECT exchange_id, id FROM conversations WHERE exchange_id IS NOT NULL")}
    every = {r["from_agent"] for r in rows} | {r["to_agent"] for r in rows if r["to_agent"]}
    key = await keys_of(pool, every)
    pairs: dict[tuple[str | None, ...], int] = {}
    wide: dict[str, int] = {}
    notes: dict[str, int] = {}
    ids: list[int] = []
    cids: list[int] = []
    events: list[bool] = []
    for r in rows:
        me = key[r["from_agent"]]
        cid = gone_on.get(r["ex"])
        notice = is_notice(r["from_agent"], r["body"])
        if cid is None and notice:
            where = r["from_project"] or (
                r["to_project"] if r["to_project"] != OPERATOR_ADDR else None)
            if str(where) not in notes:
                notes[str(where)] = await conv.notices_of(pool, where)
            cid = notes[str(where)]
        if cid is None and r["to_agent"] is None and r["to_project"] not in (None, OPERATOR_ADDR):
            project = str(r["to_project"])
            if project not in wide:
                wide[project] = await conv.standing(pool, project, me)
            cid = wide[project]
        if cid is None:
            other = key[r["to_agent"]] if r["to_agent"] else (
                OPERATOR_ADDR if r["to_project"] == OPERATOR_ADDR else me)
            sig = (me, other, r["from_project"], r["to_project"])
            if sig not in pairs:
                pairs[sig], _ = await conv.destination(
                    pool, me=me, sender=r["from_agent"], others=[other],
                    from_project=r["from_project"], to_project=r["to_project"],
                    to_agent=r["to_agent"])
            cid = pairs[sig]
        ids.append(r["id"])
        cids.append(cid)
        events.append(notice)
    for i in range(0, len(ids), batch):
        await pool.execute(
            "UPDATE fleet_messages m SET conversation_id = v.cid, event = m.event OR v.event "
            "FROM unnest($1::bigint[], $2::bigint[], $3::boolean[]) AS v(id, cid, event) "
            "WHERE m.id = v.id AND m.conversation_id IS NULL",
            ids[i:i + batch], cids[i:i + batch], events[i:i + batch])
    return {"messages": len(ids), "people": len(pairs), "projects": len(wide),
            "notices": sum(events)}


def summary(got: dict[str, Any]) -> str:
    return (f"{got['messages']} old messages filed: {got['people']} conversations between two, "
            f"{got['projects']} of whole projects, {got['notices']} automatic notices")
