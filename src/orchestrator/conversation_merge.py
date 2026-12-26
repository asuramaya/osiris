"""Joining the conversations that are the same two people (or only programs' notices).

Old filing keyed an agent by whatever it was then: a generation's own id, a line's root, a seat.
So one pair of people could stand twice, a program could have a conversation of its own, and an
agent that later got a seat left its conversations behind. `merge` works every pair out again by
the one rule (conversations.keys_of) and joins what is the same:

  * the oldest conversation of a pair survives and takes the messages, the people and the new
    pair key, so new mail finds it; the others stay as pointers (merged_into), each with a note
    of exactly what moved, and `unmerge` puts one back;
  * a conversation with a program (cron:, deploy:, system: ...) is not between two people: its
    messages go to its project's one quiet list of notices;
  * no message is changed except which conversation it is in: not its words, its readers, its
    receipts or its answers. Run again, it finds nothing to do.
"""
from __future__ import annotations

from typing import Any

import asyncpg

from src.orchestrator import conversations as conv
from src.orchestrator.mailbox import OPERATOR_ADDR


def _is_person(key: str) -> bool:
    return key == OPERATOR_ADDR or key.startswith(("agent:", "seat:"))


async def report(pool: asyncpg.Pool) -> dict[str, Any]:
    """How the private conversations stand, and a checksum of every message's number and words."""
    rows = await pool.fetch(
        "SELECT pair FROM conversations WHERE kind='private' AND pair IS NOT NULL "
        "AND merged_into IS NULL")
    parts = [(r["pair"].split("|") + [""])[:2] for r in rows]
    sums = await pool.fetchrow(
        "SELECT count(*) AS n, "
        "md5(string_agg(id::text || ':' || md5(body), ',' ORDER BY id)) AS sum FROM fleet_messages")
    return {
        "private": len(rows),
        "with_agent_id": sum(1 for p in parts if any(x.startswith("agent:") for x in p)),
        "with_program": sum(1 for a, b in parts if not (_is_person(a) and _is_person(b or a))),
        "with_oneself": sum(1 for a, b in parts if a == b),
        "merged_pointers": int(await pool.fetchval(
            "SELECT count(*) FROM conversations WHERE merged_into IS NOT NULL")),
        "messages": sums["n"], "checksum": sums["sum"],
        "recipients": int(await pool.fetchval("SELECT count(*) FROM message_recipients")),
    }


async def plan(pool: asyncpg.Pool) -> dict[str, Any]:
    """What `merge` would do: new pair key of every private conversation, who survives, what goes
    to a project's notices."""
    rows = await pool.fetch(
        "SELECT id, pair, project FROM conversations WHERE kind='private' AND pair IS NOT NULL "
        "AND merged_into IS NULL AND merged_note IS DISTINCT FROM '{\"apart\": true}'::jsonb "
        "ORDER BY id")
    halves = {x for r in rows for x in (r["pair"].split("|") + [""])[:2] if x}
    keys = await conv.keys_of(pool, halves)
    groups: dict[str, list[int]] = {}
    notices: dict[int, str | None] = {}
    rekey: dict[int, str] = {}
    for r in rows:
        a, b = (r["pair"].split("|") + [""])[:2]
        a, b = keys.get(a, a), keys.get(b or a, b or a)
        if not (_is_person(a) and _is_person(b)):
            notices[r["id"]] = r["project"]
            continue
        new = "|".join(sorted((a, b)))
        groups.setdefault(new, []).append(r["id"])
        rekey[r["id"]] = new
    return {"groups": groups, "notices": notices, "rekey": rekey,
            "old": {r["id"]: r["pair"] for r in rows}}


async def merge(pool: asyncpg.Pool, *, dry_run: bool = True) -> dict[str, Any]:
    """Join the doubles. With dry_run only counts. Returns what was (or would be) done."""
    got = await plan(pool)
    joins = {k: v for k, v in got["groups"].items() if len(v) > 1}
    rekeyed = [(ids[0], k) for k, ids in got["groups"].items() if got["old"][ids[0]] != k]
    out = {"joined_groups": len(joins),
           "conversations_joined": sum(len(v) - 1 for v in joins.values()),
           "rekeyed": len(rekeyed), "to_notices": len(got["notices"]), "moved": 0}
    if dry_run:
        out["moved"] = int(await pool.fetchval(
            "SELECT count(*) FROM fleet_messages WHERE conversation_id = ANY($1::bigint[])",
            [c for ids in joins.values() for c in ids[1:]] + list(got["notices"])))
        return out
    async with pool.acquire() as db, db.transaction():
        for new, ids in got["groups"].items():
            keep, rest = ids[0], ids[1:]
            for loser in rest:
                out["moved"] += await _fold(db, loser, keep, got["old"][loser])
            if got["old"][keep] != new:
                await db.execute("UPDATE conversations SET pair=$2 WHERE id=$1", keep, new)
            for key in new.split("|"):
                await conv.add_people(db, keep, [key])
        for cid, project in got["notices"].items():
            into = await conv.notices_of(db, project)
            out["moved"] += await _fold(db, cid, into, None)
    return out


async def _fold(db: Any, loser: int, keep: int, pair: str | None) -> int:
    """Move one conversation's messages into another and leave it as a pointer."""
    ids = [r["id"] for r in await db.fetch(
        "SELECT id FROM fleet_messages WHERE conversation_id=$1 ORDER BY id", loser)]
    people = [r["agent_id"] for r in await db.fetch(
        "SELECT agent_id FROM conversation_people WHERE conversation_id=$1", loser)]
    have = {r["agent_id"] for r in await db.fetch(
        "SELECT agent_id FROM conversation_people WHERE conversation_id=$1", keep)}
    await db.execute("UPDATE fleet_messages SET conversation_id=$2 WHERE conversation_id=$1",
                     loser, keep)
    added = [p for p in people if p not in have]
    if added:
        await db.execute(
            "INSERT INTO conversation_people (conversation_id, agent_id) "
            "SELECT $1, x FROM unnest($2::text[]) x ON CONFLICT DO NOTHING", keep, added)
    import json
    await db.execute(
        "UPDATE conversations SET merged_into=$2, merged_at=now(), pair=NULL, "
        "merged_note=$3::jsonb WHERE id=$1", loser, keep,
        json.dumps({"messages": ids, "pair": pair, "people_added": added}))
    return len(ids)


async def unmerge(pool: asyncpg.Pool, loser: int) -> int:
    """Put a joined conversation back: its messages (only those still in the survivor), its pair
    key and the people it brought. It is marked apart, so the next join leaves it alone: an undo
    lasts. Returns how many messages went back."""
    row = await pool.fetchrow(
        "SELECT merged_into, merged_note FROM conversations WHERE id=$1", loser)
    if row is None or row["merged_into"] is None:
        return 0
    import json
    note = row["merged_note"]
    note = json.loads(note) if isinstance(note, str) else dict(note or {})
    async with pool.acquire() as db, db.transaction():
        moved = await db.execute(
            "UPDATE fleet_messages SET conversation_id=$1 WHERE id = ANY($2::bigint[]) "
            "AND conversation_id=$3", loser, note.get("messages") or [], row["merged_into"])
        if note.get("people_added"):
            await db.execute(
                "DELETE FROM conversation_people WHERE conversation_id=$1 "
                "AND agent_id = ANY($2::text[])", row["merged_into"], note["people_added"])
        survivor_pair = await db.fetchval(
            "SELECT pair FROM conversations WHERE id=$1", row["merged_into"])
        old_pair = note.get("pair")
        await db.execute(
            "UPDATE conversations SET merged_into=NULL, merged_at=NULL, "
            "merged_note='{\"apart\": true}'::jsonb, "
            "pair=CASE WHEN $2::text IS DISTINCT FROM $3::text THEN $2 END WHERE id=$1",
            loser, old_pair, survivor_pair)
    return int(str(moved).rsplit(" ", 1)[-1])


def summary(got: dict[str, Any]) -> str:
    return (f"{got['conversations_joined']} double conversations joined into "
            f"{got['joined_groups']}, {got['rekeyed']} given the key of the person, "
            f"{got['to_notices']} of programs moved to the project's notices; "
            f"{got['moved']} messages moved, none changed")
