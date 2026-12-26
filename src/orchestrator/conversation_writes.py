"""Writing conversations: the operator writes into one, starts one, ends one, says it is done."""
from __future__ import annotations

from typing import Any

import asyncpg

from src.orchestrator.conversation_reads import kcte
from src.orchestrator.mailbox import (
    OPERATOR_ADDR,
    ack_messages,
    send_message,
)
from src.orchestrator.messages import _WAITS, Names, together

NOTE_WINDOW_SECS = 600


async def _settle_mine(pool: asyncpg.Pool, cid: int, told: set[str] | None = None,
                       within: set[int] | None = None) -> int:
    """What the conversation still asks of the operator is dealt with. With `told` (the people the
    reply went to) a question of an agent who is not among them stays open. With `within` (the
    messages of one thread) nothing outside it is dealt with."""
    from src.orchestrator import conversations as conv

    cte, args = await kcte(pool, [cid])
    ids = []
    for r in await pool.fetch(
            f"{cte} SELECT m.id, m.grade, m.from_agent FROM k m "
            f"WHERE m.cid = ($1::bigint[])[1] AND {_WAITS}", *args):
        if within is not None and r["id"] not in within:
            continue
        if (told is not None and r["grade"] == "ask" and r["from_agent"].startswith("agent:")
                and await conv.person(pool, r["from_agent"]) not in told):
            continue
        ids.append(r["id"])
    if not ids:
        return 0
    got = await ack_messages(pool, OPERATOR_ADDR, ids, reader_agent=OPERATOR_ADDR)
    return len(got["settled"])


async def resolve_names(pool: asyncpg.Pool, given: list[str]) -> tuple[list[str], str]:
    """The addresses of the people a message is for, or a sentence for a person when one of the
    names is nobody. Both a name and an address are accepted, the same in every door."""
    from src.orchestrator.mailbox import _name_to_address

    found: list[str] = []
    for name in given:
        name = name.strip()
        if not name or name.lower() == "you":
            continue
        try:
            found.append(await _name_to_address(pool, name))
        except ValueError:
            return [], f"There is nobody called {name}."
    return list(dict.fromkeys(found)), ""


async def members_of(pool: asyncpg.Pool, cid: int) -> list[str]:
    """Who is in a conversation, as addresses to deliver to; in a project's own conversation
    every seat of that project that has a holder."""
    from src.orchestrator.agents import lineage_head

    row = await pool.fetchrow("SELECT kind, project FROM conversations WHERE id = $1", cid)
    keys = [r["agent_id"] for r in await pool.fetch(
        "SELECT agent_id FROM conversation_people WHERE conversation_id = $1", cid)]
    if row is not None and row["kind"] == "project" and row["project"]:
        keys += await project_seats(pool, row["project"])
    out: list[str] = []
    for key in dict.fromkeys(keys):
        if key == OPERATOR_ADDR or not key.startswith(("agent:", "seat:")):
            continue
        out.append(key if key.startswith("seat:") else await lineage_head(pool, key))
    return list(dict.fromkeys(out))


async def project_seats(pool: asyncpg.Pool, project: str) -> list[str]:
    """Everyone of a project who can read now: every seat of it that has a holder, and the agents
    without a seat that were at work in it in the last day (a small install may have no seats)."""
    from src.orchestrator import conversations as conv
    from src.orchestrator.agents import lineage_head

    out = [r["canonical"] for r in await pool.fetch(
        "SELECT s.canonical FROM objects s WHERE s.type = 'Seat' AND s.status = 'active' "
        "AND EXISTS (SELECT 1 FROM links g JOIN objects t ON t.id = g.to_id "
        "  WHERE g.from_id = s.id AND g.type = 'governs' "
        "  AND (g.valid_until IS NULL OR g.valid_until > now()) "
        "  AND split_part(t.canonical, ':', 2) = $1) "
        "AND EXISTS (SELECT 1 FROM links h WHERE h.to_id = s.id AND h.type = 'holds' "
        "  AND (h.valid_until IS NULL OR h.valid_until > now()))", project)]
    for r in await pool.fetch(
            "SELECT DISTINCT agent_id FROM agent_mounts WHERE project = $1 "
            "AND agent_id LIKE 'agent:%' AND last_seen > now() - interval '1 day'", project):
        if not (await conv.person(pool, r["agent_id"])).startswith("seat:"):
            out.append(await lineage_head(pool, r["agent_id"]))
    return list(dict.fromkeys(out))


async def _open_asks(pool: asyncpg.Pool, cid: int) -> list[Any]:
    cte, args = await kcte(pool, [cid])
    return list(await pool.fetch(
        f"{cte} SELECT m.id, m.from_agent FROM k m WHERE m.cid = ($1::bigint[])[1] "
        f"AND {_WAITS} AND m.grade = 'ask' AND m.from_agent LIKE 'agent:%' ORDER BY m.id DESC",
        *args))


async def write_into(
    pool: asyncpg.Pool, cid: int, text: str, to: list[str] | None = None,
    names: Names | None = None, everyone: bool = False, answers: list[int] | None = None,
    thread: int | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """The operator writes into a conversation, and the words always reach somebody or are not
    stored at all. With names in `to` it is an ask to them (and they are added to the conversation
    if they were not in it). With none: if people in it wait for the operator it is the answer to
    the newest open ask of each, which settles them; else it is read by everyone in it, who are
    not woken (`everyone` says so outright, also while somebody waits). A question of somebody who
    is not told stays open. With a `thread` the words are typed under that exchange: they answer
    only its open asks, or with none open they are a reply to its last message, to the other
    person. The third part says who was told, and who was added."""
    from src.orchestrator import conversations as conv
    from src.orchestrator.conversation_reads import resolve
    from src.orchestrator.home_actions import _bad

    names = names or Names()
    if (wrong := _bad(text)) is not None:
        return False, wrong, {}
    cid = await resolve(pool, cid) if cid >= conv.FIRST_CONVERSATION else cid
    row = await pool.fetchrow("SELECT state FROM conversations WHERE id = $1", cid)
    cte, args = await kcte(pool, [cid])
    if row is None and not await pool.fetchval(
            f"{cte} SELECT 1 FROM k WHERE cid = ($1::bigint[])[1] LIMIT 1", *args):
        return False, "There is no such conversation.", {}
    addresses, why = await resolve_names(pool, to or [])
    if why:
        return False, why, {}
    if answers is not None and not answers and not addresses:
        everyone = True   # the page saw no question: a note; one that came meanwhile stays open
    if cid < conv.FIRST_CONVERSATION:   # an old exchange becomes a conversation when written to
        cid = await conv.of_exchange(pool, cid, OPERATOR_ADDR)
    body = text.strip()
    await names.load(pool)
    told: list[str] = []
    added: list[str] = []
    mine_ids: set[int] | None = None
    if addresses:
        before = set(await pool.fetchval(
            "SELECT coalesce(array_agg(agent_id), '{}') FROM conversation_people "
            "WHERE conversation_id = $1", cid))
        try:
            await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None, body=body,
                               grade="ask", people=addresses, conversation=cid)
        except ValueError as exc:
            return False, "That could not be sent: " + str(exc).split(",")[0] + ".", {}
        keys = [await conv.person(pool, a) for a in addresses]
        told = keys
        added = together([names.of(k) for k in dict.fromkeys(keys) if k not in before])
    else:
        asks = [] if everyone else await _open_asks(pool, cid)
        last: Any = None
        if thread is not None and not everyone:
            mine_ids = {r["id"] for r in await pool.fetch(
                "SELECT id FROM fleet_messages WHERE coalesce(thread_id, id) = $1", thread)}
            asks = [r for r in asks if r["id"] in mine_ids]
            last = await pool.fetchrow(
                "SELECT id, from_agent, to_agent FROM fleet_messages WHERE conversation_id = $1 "
                "AND coalesce(thread_id, id) = $2 AND NOT event ORDER BY id DESC LIMIT 1",
                cid, thread)
            if last is None:
                return False, "There is no such thread in this conversation.", {}
        if answers is not None and not everyone:
            # the page said which questions these words answer: no other is answered; if all of
            # those were answered meanwhile, the words are not sent as something else
            mine = [r for r in asks if r["id"] in set(answers)]
            if answers and not mine:
                said = await pool.fetchval(
                    "SELECT body FROM fleet_messages WHERE reply_to = ANY($1::bigint[]) "
                    "AND from_agent = $2 ORDER BY id LIMIT 1", answers, OPERATOR_ADDR)
                return False, "It was already answered" + (
                    ": " + " ".join(str(said).split())[:80] if said else "."), {}
            asks = mine
        newest: dict[str, int] = {}
        for r in asks:       # newest first: the first of each asker is its newest open ask
            newest.setdefault(r["from_agent"], r["id"])
        if newest:
            from src.orchestrator.agents import lineage_head
            for asker, ask_id in newest.items():
                key = await conv.person(pool, asker)    # the seat it holds, else its line
                where = key if key.startswith("seat:") else await lineage_head(pool, asker)
                try:
                    await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                       to_agent=where, body=body, reply_to=ask_id, grade="ask",
                                       conversation=cid)
                except ValueError:
                    continue
                told.append(await conv.person(pool, asker))
        elif last is not None:
            other = last["to_agent"] if last["from_agent"] == OPERATOR_ADDR else last["from_agent"]
            if other and other != OPERATOR_ADDR:
                key = await conv.person(pool, other)
                from src.orchestrator.agents import lineage_head
                where = key if key.startswith("seat:") else await lineage_head(pool, other)
                try:
                    await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                       to_agent=where, body=body, reply_to=last["id"],
                                       grade="ask", conversation=cid)
                except ValueError as exc:
                    return False, "That could not be sent: " + str(exc).split(",")[0] + ".", {}
                told.append(key)
        else:
            readers = await members_of(pool, cid)
            if readers:
                try:
                    await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                       body=body, grade="fyi", people=readers, conversation=cid)
                except ValueError as exc:
                    return False, "That could not be sent: " + str(exc).split(",")[0] + ".", {}
                told = [await conv.person(pool, a) for a in readers]
        if not told:
            return False, "Nobody is in this conversation to read it. Name who it is for.", {}
    if row is not None and row["state"] == "finished":
        await pool.execute("UPDATE conversations SET state='open', finished_at=NULL WHERE id=$1",
                           cid)
    await _settle_mine(pool, cid, set() if everyone and not addresses else set(told),
                       within=mine_ids)
    return True, "Sent.", {"told": together([names.of(k) for k in dict.fromkeys(told)]),
                           **({"added": added} if added else {})}


async def start(
    pool: asyncpg.Pool, title: str, people: list[str], text: str, project: str | None,
    everyone: bool = False, names: Names | None = None,
) -> tuple[bool, str, int | None, dict[str, Any]]:
    """The operator starts a private conversation with some people. With `everyone` the words go
    into the project's one standing conversation instead: to the people named, or with none to
    every seat of the project that has a holder, who read it and are not woken."""
    from src.orchestrator import conversations as conv
    if everyone:
        if not project or not await pool.fetchval(
                "SELECT 1 FROM agent_mounts WHERE project=$1 LIMIT 1", project):
            return False, "There is no such project.", None, {}
        cid = await conv.standing(pool, project, OPERATOR_ADDR)
        ok, detail, more = await write_into(pool, cid, text, people, names=names, everyone=True)
        return ok, detail, cid if ok else None, more
    from src.orchestrator.headline import checked
    from src.orchestrator.home_actions import _bad

    names = names or Names()
    try:
        title = checked(title) or ""
    except ValueError as exc:
        return False, str(exc), None, {}
    if not title:
        return False, "Give it a title in one plain sentence.", None, {}
    if (wrong := _bad(text)) is not None:
        return False, wrong, None, {}
    addresses, why = await resolve_names(pool, people)
    if why:
        return False, why, None, {}
    if not addresses:
        return False, "Say who it is with.", None, {}
    await names.load(pool)
    try:
        res = await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                 body=text.strip(), grade="ask", people=addresses, title=title)
    except ValueError as exc:
        return False, "That could not be sent: " + str(exc).split(",")[0] + ".", None, {}
    cid = int(res["conversation"])
    if project:
        await pool.execute("UPDATE conversations SET project=$2 WHERE id=$1", cid, project)
    told = together([names.of(await conv.person(pool, a)) for a in dict.fromkeys(addresses)])
    return True, "Started.", cid, {"told": told}


async def set_state(pool: asyncpg.Pool, cid: int, state: str) -> tuple[bool, str]:
    from src.orchestrator.conversation_reads import resolve

    if state not in ("open", "finished"):
        return False, "A conversation is open or finished."
    cid = await resolve(pool, cid) if cid >= 1_000_000_000 else cid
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
