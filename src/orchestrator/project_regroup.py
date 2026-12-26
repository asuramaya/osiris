"""Regrouping the mail that exists into each project's conversation and the pairs of projects.

The new rule (conversations.destination): a message between two agents of one project is in that
project's conversation; between two projects, in their pair; what an agent and the operator say to
each other, in the agent's project conversation; what programs wrote, in the project's notices; a
reply stays with the thread it answers. This applies that rule to every message already filed in a
private conversation.

Only `fleet_messages.conversation_id` changes, and message_moves keeps the first conversation of
each message, so nothing is lost and `undo` puts them back. The destination of a message is worked
out from the message alone, never from where it is now, so a second run finds nothing to move.
Old conversations that end up empty point (merged_into) at the project conversation that took
most of them, so an old link still opens something."""
from __future__ import annotations

from typing import Any

import asyncpg

from src.orchestrator import conversations as conv
from src.orchestrator.conversation_filing import is_notice
from src.orchestrator.mailbox import OPERATOR_ADDR


async def plan(pool: asyncpg.Pool) -> dict[int, int]:
    """message number -> the conversation it belongs in, for the messages that are not there."""
    rows = await pool.fetch(
        "SELECT m.id, m.from_agent, m.to_agent, m.to_project, m.from_project, m.multi, "
        "coalesce(m.thread_id, m.id) AS root, m.reply_to, m.event, m.conversation_id AS cid, "
        "left(m.body, 200) AS body, c.kind "
        "FROM fleet_messages m JOIN conversations c ON c.id = m.conversation_id "
        "WHERE c.kind IN ('private', 'project', 'notices', 'pair') ORDER BY m.id")
    more: dict[int, list[str]] = {}
    for r in await pool.fetch("SELECT message_id, agent_id FROM message_addressees"):
        more.setdefault(r["message_id"], []).append(r["agent_id"])
    every = {r["from_agent"] for r in rows} | {r["to_agent"] for r in rows if r["to_agent"]}
    every |= {a for v in more.values() for a in v}
    key = await conv.keys_of(pool, every)
    cache: dict[tuple[Any, ...], int] = {}
    where: dict[int, int] = {}

    async def of(r: Any) -> int:
        others = [key[a] for a in (more.get(r["id"]) or ([r["to_agent"]] if r["to_agent"] else []))]
        if r["event"] or is_notice(r["from_agent"], r["body"]):
            project = r["from_project"] or (
                r["to_project"] if r["to_project"] != OPERATOR_ADDR else None)
            sig: tuple[Any, ...] = ("notice", project)
            if sig not in cache:
                cache[sig] = await conv.notices_of(pool, project)
            return cache[sig]
        me = key[r["from_agent"]]
        to_whom = others or ([OPERATOR_ADDR] if r["to_project"] == OPERATOR_ADDR else [])
        sig = (me, tuple(to_whom), r["from_project"], r["to_project"])
        if sig not in cache:
            cache[sig], _ = await conv.destination(
                pool, me=me, sender=r["from_agent"], others=to_whom,
                from_project=r["from_project"], to_project=r["to_project"],
                to_agent=r["to_agent"])
        return cache[sig]

    by_id = {r["id"]: r for r in rows}
    for r in rows:
        root = by_id.get(r["root"]) if r["reply_to"] is not None else None
        dest = await of(root if root is not None and not root["event"] else r)
        where[r["id"]] = dest
    return {i: d for i, d in where.items() if d != by_id[i]["cid"]}


async def regroup(pool: asyncpg.Pool, *, dry_run: bool = True) -> dict[str, int]:
    """Move every message to its project conversation or pair. With dry_run only counts."""
    todo = await plan(pool)
    out = {"messages": len(todo), "conversations": len(set(todo.values()))}
    if dry_run or not todo:
        return out
    ids = list(todo)
    # the pointers of before are taken once, on the very first run; a later first look at them would
    # take today's pointers for the former ones
    first = not await pool.fetchval("SELECT count(*) FROM message_moves")
    for at in range(0, len(ids), 2000):
        chunk = ids[at:at + 2000]
        dests = [todo[i] for i in chunk]
        async with pool.acquire() as db, db.transaction():
            await db.execute(
                "INSERT INTO message_moves (message_id, from_conversation, to_conversation) "
                "SELECT m.id, m.conversation_id, v.d FROM fleet_messages m "
                "JOIN unnest($1::bigint[], $2::bigint[]) AS v(id, d) ON v.id = m.id "
                "ON CONFLICT (message_id) DO UPDATE SET to_conversation = excluded.to_conversation",
                chunk, dests)
            await db.execute(
                "UPDATE fleet_messages m SET conversation_id = v.d FROM "
                "unnest($1::bigint[], $2::bigint[]) AS v(id, d) WHERE m.id = v.id",
                chunk, dests)
    # who is in each project conversation: whoever wrote or was written to there
    await pool.execute(
        "INSERT INTO conversation_people (conversation_id, agent_id) "
        "SELECT DISTINCT m.conversation_id, m.from_agent FROM fleet_messages m "
        "WHERE m.conversation_id = ANY($1::bigint[]) AND m.from_agent LIKE 'agent:%' "
        "ON CONFLICT DO NOTHING", list(set(todo.values())))
    await point_old_ones(pool, snapshot=first)
    out["former_pointers_held"] = int(await pool.fetchval(
        "SELECT count(*) FROM conversation_pointers") > 0)
    return out


async def point_old_ones(pool: asyncpg.Pool, *, snapshot: bool = True) -> None:
    """An old conversation with nothing left in it opens the one that took most of its messages."""
    # what each old conversation pointed at before (nothing, or an earlier join), kept once for undo
    if snapshot:
        await pool.execute(
            "INSERT INTO conversation_pointers (conversation_id, was_merged_into) "
            "SELECT id, merged_into FROM conversations WHERE kind = 'private' "
            "ON CONFLICT (conversation_id) DO NOTHING")
    await pool.execute(
        "UPDATE conversations c SET merged_into = m.to_c, merged_at = coalesce(c.merged_at, now()) "
        "FROM (SELECT from_conversation AS f, "
        "      mode() WITHIN GROUP (ORDER BY to_conversation) AS to_c "
        "      FROM message_moves WHERE from_conversation IS NOT NULL GROUP BY 1) m "
        "WHERE c.id = m.f AND c.kind = 'private' AND c.id <> m.to_c "
        "AND NOT EXISTS (SELECT 1 FROM fleet_messages x WHERE x.conversation_id = c.id) "
        "AND c.merged_into IS DISTINCT FROM m.to_c")
    for _ in range(3):      # a pointer to a pointer is made to point at the end of the chain
        await pool.execute(
            "UPDATE conversations c SET merged_into = s.merged_into FROM conversations s "
            "WHERE c.merged_into = s.id AND s.merged_into IS NOT NULL AND s.id <> c.id")


async def undo(pool: asyncpg.Pool) -> int:
    """Put every moved message back where it was, and let the old conversations open again."""
    n = await pool.execute(
        "UPDATE fleet_messages m SET conversation_id = v.from_conversation FROM message_moves v "
        "WHERE m.id = v.message_id AND v.from_conversation IS NOT NULL")
    # every old conversation points where it did before: nothing, or the join of the earlier merge;
    # where those were not kept (a first run before they were) the pointers are left alone
    await pool.execute(
        "UPDATE conversations c SET merged_into = p.was_merged_into FROM conversation_pointers p "
        "WHERE c.id = p.conversation_id")
    await pool.execute("DELETE FROM conversation_pointers")
    await pool.execute("DELETE FROM message_moves")
    return int(str(n).rsplit(" ", 1)[-1])


async def pointers_from(pool: asyncpg.Pool, path: str) -> int:
    """Fill the former pointers from a copy taken before the first run: a file of `id,merged_into`
    lines (merged_into empty where the conversation pointed nowhere)."""
    import asyncio
    import csv
    from pathlib import Path

    text = await asyncio.to_thread(Path(path).read_text)
    rows: list[tuple[int, int | None]] = []
    for line in csv.reader(text.splitlines()):
        if line and line[0].strip().isdigit():
            was = int(line[1]) if len(line) > 1 and line[1].strip() else None
            rows.append((int(line[0]), was))
    await pool.execute(
        "INSERT INTO conversation_pointers (conversation_id, was_merged_into) "
        "SELECT * FROM unnest($1::bigint[], $2::bigint[]) "
        "ON CONFLICT (conversation_id) DO UPDATE SET was_merged_into = excluded.was_merged_into",
        [r[0] for r in rows], [r[1] for r in rows])
    return len(rows)


async def _main(args: list[str]) -> int:
    """`python -m src.orchestrator.project_regroup [--apply | --undo | --pointers-from FILE.csv]`:
    counts by default."""
    import json

    from src.config.settings import get_settings

    pool = await asyncpg.create_pool(get_settings().database_url, min_size=1, max_size=4)
    try:
        if "--pointers-from" in args:
            path = args[args.index("--pointers-from") + 1]
            print(f"kept {await pointers_from(pool, path)} former pointers from {path}")
        elif "--undo" in args:
            held = await pool.fetchval("SELECT count(*) FROM conversation_pointers") > 0
            print(f"put back {await undo(pool)} messages")
            if not held:
                print("the former pointers of the first run are not held here: left as they are")
        else:
            print(json.dumps(await regroup(pool, dry_run="--apply" not in args)))
    finally:
        await pool.close()
    return 0


if __name__ == "__main__":
    import asyncio
    import sys

    raise SystemExit(asyncio.run(_main(sys.argv[1:])))
