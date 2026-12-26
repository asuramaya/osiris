"""Conversations: a place where messages are read together, beside the mail that already exists.

A conversation is a title, a project, the people in it, private or for the whole project, open or
finished. Mail keeps its own rows and doors; this only says which conversation a message is in.

Who is in one: people are seats. An agent id changes with every compaction, so a person is the
seat an agent holds, and only an agent that holds none is kept by its own id (the root of its
lineage, followed to the newest generation when read). A successor is therefore in the
conversations of its seat and owes what was asked of it.

Where a message goes, by plain rules, never by meaning:
  1. the conversation it names;
  2. the conversation of the mail it answers (reply_to);
  3. the conversation of a mail it cites by number in its text (the word mail and a number,
     or a number after a hash), when that mail was between the same people;
  4. a new one, when somebody gives a title;
  5. a project's one standing conversation, for a message to the whole project;
  6. otherwise the one standing conversation of those two people.

Old mail keeps conversation_id empty. An old exchange (the first message and every reply under
it) is read as a conversation by its first message's number, which is far below any
conversation's number, so the two can never be mistaken for each other.
"""
from __future__ import annotations

import re
from typing import Any

import asyncpg

from src.orchestrator.mailbox import OPERATOR_ADDR

# conversation numbers start here; mail numbers are far below (the sequence in migration 0085)
FIRST_CONVERSATION = 1_000_000_000

_CITES = re.compile(
    r"(?:\b(?:mail|message|msg|reply|answer|answering|re)\b[ :]*(?:to |number |no\.? )?#?(\d{1,9})"
    r"|(?<![\w/])#(\d{3,9}))\b", re.I)


async def keys_of(pool: asyncpg.Pool | asyncpg.Connection,
                  addresses: set[str]) -> dict[str, str]:
    """`{address: the person it is}`, the ONE place a person's key is worked out. An agent is the
    seat it holds (the newest holder's, when several generations of its line hold one), else the
    root of its lineage after any merge, so every generation is the same person and an agent that
    gets a seat later is found under that seat, and one that lost its seat keeps the seat it last
    held. Seats, the operator and programs are themselves."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.folds import canonical_agent

    agents = [a for a in addresses if a.startswith("agent:")]
    holds = await pool.fetch(
        "SELECT h.canonical AS holder, t.canonical AS seat, l.first_seen AS since, "
        "(l.valid_until IS NULL OR l.valid_until > now()) AS now FROM links l "
        "JOIN objects h ON h.id=l.from_id AND h.type='Agent' "
        "JOIN objects t ON t.id=l.to_id AND t.type='Seat' WHERE l.type='holds'"
    ) if agents else []
    out = {a: a for a in addresses if not a.startswith("agent:")}
    for a in agents:
        base = _generation(a)[0]
        mine = [r for r in holds if r["holder"] in (a, base) or r["holder"].startswith(base + "-")]
        exact = [r for r in mine if r["holder"] == a]
        # a seat held now wins, else the seat last held: a person who lost a seat keeps it
        pick = max(exact or mine, key=lambda r: (r["now"], r["since"], r["holder"]), default=None)
        out[a] = str(pick["seat"]) if pick is not None else _generation(
            await canonical_agent(pool, a))[0]
    return out


async def person(pool: asyncpg.Pool | asyncpg.Connection, address: str) -> str:
    """The key a person is kept under (see `keys_of`)."""
    return (await keys_of(pool, {address}))[address]


def cited(body: str) -> list[int]:
    """Mail numbers a text names, in the order named (a number counts only after a word that
    says it is mail, or after a #)."""
    return [int(n) for n in dict.fromkeys(a or b for a, b in _CITES.findall(body))]


async def add_people(pool: asyncpg.Pool | asyncpg.Connection, conversation: int,
                     keys: list[str]) -> None:
    for key in dict.fromkeys(k for k in keys if k):
        await pool.execute(
            "INSERT INTO conversation_people (conversation_id, agent_id) VALUES ($1,$2) "
            "ON CONFLICT DO NOTHING", conversation, key)


async def standing(pool: asyncpg.Pool, project: str, who: str) -> int:
    """A project's one conversation for everyone in it."""
    cid = await pool.fetchval(
        "INSERT INTO conversations (project, kind, created_by) VALUES ($1,'project',$2) "
        "ON CONFLICT (project) WHERE kind = 'project' DO UPDATE SET project = excluded.project "
        "RETURNING id", project, who)
    return int(cid)


async def notices_of(pool: asyncpg.Pool, project: str | None) -> int:
    """A project's one quiet list of what programs wrote: notices never make a conversation each."""
    where = (project or "osiris").removeprefix("repo:")
    cid = await pool.fetchval(
        "INSERT INTO conversations (project, kind, created_by) VALUES ($1,'notices','programs') "
        "ON CONFLICT (project) WHERE kind = 'notices' DO UPDATE SET project = excluded.project "
        "RETURNING id", where)
    return int(cid)


async def pair_of(pool: asyncpg.Pool, a: str, b: str, project: str | None) -> int:
    """The one standing conversation of two people."""
    key = "|".join(sorted((a, b)))
    cid = await pool.fetchval(
        "INSERT INTO conversations (pair, kind, project, created_by) VALUES ($1,'private',$2,$3) "
        "ON CONFLICT (pair) WHERE pair IS NOT NULL DO UPDATE SET pair = excluded.pair "
        "RETURNING id", key, project, a)
    await add_people(pool, int(cid), [a, b])
    return int(cid)


async def of_exchange(pool: asyncpg.Pool, exchange: int, who: str) -> int:
    """The conversation an old exchange continues in, made the first time a new message joins it."""
    cid = await pool.fetchval(
        "INSERT INTO conversations (exchange_id, kind, created_by) VALUES ($1,'private',$2) "
        "ON CONFLICT (exchange_id) WHERE exchange_id IS NOT NULL DO UPDATE "
        "SET exchange_id = excluded.exchange_id RETURNING id", exchange, who)
    rows = await pool.fetch(
        "SELECT DISTINCT from_agent AS a FROM fleet_messages "
        "WHERE coalesce(thread_id, id) = $1 UNION "
        "SELECT DISTINCT to_agent FROM fleet_messages "
        "WHERE coalesce(thread_id, id) = $1 AND to_agent IS NOT NULL", exchange)
    await add_people(pool, int(cid), [await person(pool, r["a"]) for r in rows])
    return int(cid)


async def of_message(pool: asyncpg.Pool, mail: int, who: str) -> int | None:
    row = await pool.fetchrow(
        "SELECT conversation_id, coalesce(thread_id, id) AS ex FROM fleet_messages WHERE id=$1",
        mail)
    if row is None:
        return None
    if row["conversation_id"] is not None:
        return int(row["conversation_id"])
    return await of_exchange(pool, int(row["ex"]), who)


async def place(
    pool: asyncpg.Pool, mid: int, *, sender: str, from_project: str | None,
    to_project: str | None, to_agent: str | None, named: list[str], body: str,
    reply_to: int | None, conversation: int | None, title: str | None,
    event: bool,
) -> int:
    """Put message `mid` in its conversation and mark it. Returns the conversation's number."""
    me = await person(pool, sender)
    addressed = named or ([to_agent] if to_agent else [])
    others = [await person(pool, a) for a in dict.fromkeys(addressed)]
    to_whom = others or ([OPERATOR_ADDR] if to_project == OPERATOR_ADDR else [])
    cid: int | None = conversation
    if cid is None and reply_to is not None:
        cid = await of_message(pool, reply_to, me)
    if cid is None:
        for n in cited(body):
            if n == mid:
                continue
            ref = await pool.fetchrow(
                "SELECT from_agent, to_agent, to_project FROM fleet_messages WHERE id=$1", n)
            if ref is None:
                continue
            there = {await person(pool, ref["from_agent"]),
                     await person(pool, ref["to_agent"] or ref["to_project"] or "")}
            if me in there and (not to_whom or to_whom[0] in there):
                cid = await of_message(pool, n, me)
                break
    project = to_project if to_project and to_project != OPERATOR_ADDR else from_project
    if cid is None and event and not title:
        cid = await notices_of(pool, project)       # what a program wrote: one quiet list
    if cid is None and title:
        cid = int(await pool.fetchval(
            "INSERT INTO conversations (title, project, kind, created_by) "
            "VALUES ($1,$2,'private',$3) RETURNING id", title.strip()[:110], project, me))
    if cid is None and to_project and to_project != OPERATOR_ADDR:
        cid = await standing(pool, to_project, me)
    if cid is None:
        cid = await pair_of(pool, me, to_whom[0] if to_whom else me, project)
    await add_people(pool, cid, [me, *others])
    multi = len(others) > 1
    await pool.execute(
        "UPDATE fleet_messages SET conversation_id=$2, event=$3, multi=$4 WHERE id=$1",
        mid, cid, event, multi)
    if multi:
        for key in others:
            await pool.execute(
                "INSERT INTO message_addressees (message_id, agent_id) VALUES ($1,$2) "
                "ON CONFLICT DO NOTHING", mid, key)
    return cid


def result_keys(res: dict[str, Any], cid: int) -> dict[str, Any]:
    return {**res, "conversation": cid}


async def other_addressees(pool: asyncpg.Pool | asyncpg.Connection,
                           mid: int) -> list[tuple[int, str]]:
    """`[(slot, address to wake)]` for everyone a message names after the first. The first is the
    row's own to_agent; the others are numbered 1, 2... in the order of their keys, which is the
    same whenever it is asked (a wake is filed under message and slot, so each person has their
    own once-per-message brake)."""
    row = await pool.fetchrow("SELECT to_agent, multi FROM fleet_messages WHERE id=$1", mid)
    if row is None or not row["multi"]:
        return []
    first = await person(pool, row["to_agent"]) if row["to_agent"] else None
    keys = sorted(r["agent_id"] for r in await pool.fetch(
        "SELECT agent_id FROM message_addressees WHERE message_id=$1", mid)
        if r["agent_id"] != first)
    from src.orchestrator.agents import lineage_head

    return [(i + 1, k if not k.startswith("agent:") else await lineage_head(pool, k))
            for i, k in enumerate(keys)]


async def multi_pending(pool: asyncpg.Pool, max_age_secs: int, limit: int = 50
                        ) -> list[tuple[str, int, str, int]]:
    """`(address, message, sender, slot)` for the later people a message names who have not yet
    read it: the backstop sweep's work, since its own query only sees the first."""
    rows = await pool.fetch(
        "SELECT id, from_agent FROM fleet_messages WHERE multi AND read_at IS NULL "
        "AND grade IS DISTINCT FROM 'fyi' "
        "AND ($1 <= 0 OR created_at > now() - make_interval(secs => $1)) "
        "ORDER BY id DESC LIMIT $2", max_age_secs, limit)
    out: list[tuple[str, int, str, int]] = []
    for r in rows:
        for slot, address in await other_addressees(pool, r["id"]):
            base = address.split("-")[0] if address.startswith("agent:") else address
            if await pool.fetchval(
                    "SELECT 1 FROM message_recipients WHERE message_id=$1 AND read_at IS NOT NULL "
                    "AND (agent_id = $2 OR agent_id = $3 OR agent_id LIKE $3 || '-%') LIMIT 1",
                    r["id"], address, base):
                continue
            out.append((address, r["id"], r["from_agent"], slot))
    return out
