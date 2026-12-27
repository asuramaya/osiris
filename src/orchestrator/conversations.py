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

import asyncio
import re
from bisect import bisect_left, bisect_right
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
    from src.orchestrator.folds import canonical_agents

    agents = [a for a in addresses if a.startswith("agent:")]
    holds = await pool.fetch(
        "SELECT h.canonical AS holder, t.canonical AS seat, l.first_seen AS since, "
        "(l.valid_until IS NULL OR l.valid_until > now()) AS now FROM links l "
        "JOIN objects h ON h.id=l.from_id AND h.type='Agent' "
        "JOIN objects t ON t.id=l.to_id AND t.type='Seat' WHERE l.type='holds'"
    ) if agents else []
    out = {a: a for a in addresses if not a.startswith("agent:")}
    # sorted by holder, so a line's holdings are found by search and not by going through all of
    # them for every agent; and who was merged into whom is asked once for everybody
    holds = sorted(holds, key=lambda r: str(r["holder"]))
    held = [str(r["holder"]) for r in holds]

    def by(holder: str) -> list[asyncpg.Record]:
        return holds[bisect_left(held, holder):bisect_right(held, holder)]

    seatless = []
    for i, a in enumerate(agents):
        if i % 200 == 199:
            await asyncio.sleep(0)      # thousands of addresses: the server answers in between
        base = _generation(a)[0]
        # every generation of the line: base + "-" and whatever follows it ("." comes after "-")
        mine = by(a) or [
            *by(base), *holds[bisect_left(held, base + "-"):bisect_left(held, base + ".")]]
        # a seat held now wins, else the seat last held: a person who lost a seat keeps it
        pick = max(mine, key=lambda r: (r["now"], r["since"], r["holder"]), default=None)
        if pick is not None:
            out[a] = str(pick["seat"])
        else:
            seatless.append(a)
    if seatless:
        living = await canonical_agents(pool, seatless)
        for i, a in enumerate(seatless):
            if i % 500 == 499:
                await asyncio.sleep(0)
            out[a] = _generation(living[a])[0]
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


async def known_project(pool: asyncpg.Pool, name: str | None) -> str | None:
    """The one spelling of a project that exists: somebody has mounted there, it is recorded as a
    project, or something was said in it. Else None. A project whose agents have not mounted
    under its name is in every list too, so it must open like the others."""
    project = _canon(name)
    if project and await pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM agent_mounts WHERE lower(project) = $1) "
            "OR EXISTS (SELECT 1 FROM objects WHERE type = 'SoftwareProject' "
            "           AND status = 'active' AND lower(canonical) = 'repo:' || $1) "
            "OR EXISTS (SELECT 1 FROM conversations WHERE kind = 'project' AND project = $1)",
            project):
        return project
    return None


async def standing_of(pool: asyncpg.Pool, project: str) -> int | None:
    """The same, only looked for: nothing is made."""
    cid = await pool.fetchval(
        "SELECT id FROM conversations WHERE project = $1 AND kind = 'project'", project)
    return int(cid) if cid is not None else None


async def standing(pool: asyncpg.Pool, project: str, who: str) -> int:
    """A project's one conversation for everyone in it. It is looked up first: the page asks for it
    at every visit, and an upsert writes the row each time and waits for whoever holds it."""
    cid = await standing_of(pool, project) or await pool.fetchval(
        "INSERT INTO conversations (project, kind, created_by) VALUES ($1,'project',$2) "
        "ON CONFLICT (project) WHERE kind = 'project' DO UPDATE SET project = excluded.project "
        "RETURNING id", project, who)
    return int(cid)


async def notices_of(pool: asyncpg.Pool, project: str | None) -> int:
    """A project's one quiet list of what programs wrote: notices never make a conversation each."""
    where = (project or "osiris").removeprefix("repo:")
    cid = await pool.fetchval(
        "SELECT id FROM conversations WHERE project = $1 AND kind = 'notices'", where)
    cid = cid or await pool.fetchval(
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


async def project_of(pool: asyncpg.Pool | asyncpg.Connection, address: str | None) -> str | None:
    """The project an agent works in (where it last mounted), or a seat's project (the one it
    governs). None when nothing says."""
    if not address or address == OPERATOR_ADDR:
        return None
    if address.startswith("seat:"):
        row = await pool.fetchval(
            "SELECT split_part(t.canonical, ':', 2) FROM objects s "
            "JOIN links g ON g.from_id = s.id AND g.type = 'governs' "
            "AND (g.valid_until IS NULL OR g.valid_until > now()) "
            "JOIN objects t ON t.id = g.to_id WHERE s.canonical = $1 LIMIT 1", address)
        return str(row) if row else None
    root = re.sub(r"-[a-z0-9]+$", "", address)
    row = await pool.fetchval(
        "SELECT project FROM agent_mounts WHERE (agent_id = $1 OR agent_id LIKE $2) "
        "AND project IS NOT NULL ORDER BY last_seen DESC LIMIT 1", address, root + "-%")
    return str(row) if row else None


async def pair_of_projects(pool: asyncpg.Pool, a: str, b: str) -> int:
    """The one conversation for good between two projects, the names always in the same order."""
    key = "|".join(sorted((a, b)))
    cid = await pool.fetchval(
        "INSERT INTO conversations (pair, kind, created_by) VALUES ($1,'pair','projects') "
        "ON CONFLICT (pair) WHERE pair IS NOT NULL DO UPDATE SET pair = excluded.pair "
        "RETURNING id", key)
    return int(cid)


def _canon(project: str | None) -> str | None:
    """A project's name as one spelling: no repo: prefix, no capitals."""
    if not project:
        return None
    return project.removeprefix("repo:").strip().lower() or None


async def destination(
    pool: asyncpg.Pool, *, me: str, sender: str, others: list[str], from_project: str | None,
    to_project: str | None, to_agent: str | None,
) -> tuple[int, str | None]:
    """Where a new message goes, by plain rules: what the operator and an agent say to each other
    is in that agent's project conversation; talk inside a project is in that project's;
    talk between two
    projects is in their pair. Returns the conversation and its project."""
    operator = OPERATOR_ADDR in (me, *others) or to_project == OPERATOR_ADDR
    sp = _canon(await project_of(pool, me) if me.startswith("seat:") else None) \
        or _canon(from_project if from_project and from_project != OPERATOR_ADDR else None) \
        or _canon(await project_of(pool, sender))
    if operator:
        mine = next((a for a in [sender, *others, to_agent] if a and a != OPERATOR_ADDR), None)
        home = sp or _canon(await project_of(pool, mine))
        project = home or "osiris"
        return await standing(pool, project, me), project
    if to_project:
        target = _canon(to_project) or to_project
        if sp and sp != target:
            return await pair_of_projects(pool, sp, target), None
        return await standing(pool, target, me), target
    rp = _canon(await project_of(pool, (others[0] if others else None) or to_agent))
    if sp and rp and sp != rp:
        return await pair_of_projects(pool, sp, rp), None
    project = sp or rp or "osiris"
    return await standing(pool, project, me), project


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
    if cid is None and event and not title:
        project = to_project if to_project and to_project != OPERATOR_ADDR else from_project
        cid = await notices_of(pool, project)       # what a program wrote: one quiet list
    if cid is None:
        cid, _ = await destination(
            pool, me=me, sender=sender, others=to_whom, from_project=from_project,
            to_project=to_project, to_agent=to_agent)
    if title:     # a topic is words on the first message, never a conversation of its own
        await pool.execute(
            "UPDATE fleet_messages SET headline = coalesce(headline, $2) WHERE id = $1",
            mid, title.strip()[:110])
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
