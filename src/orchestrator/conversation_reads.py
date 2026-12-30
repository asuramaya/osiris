"""Reading conversations: the list at three levels, one conversation, and who is waited for.

Reading changes nothing. A number below FIRST_CONVERSATION is an old exchange (named by its
first message); a number from there up is a conversation. Both read the same way.

Who is waited for: an ask stays open until the person it asked answers, or the operator says it
is done. An answer is a message with reply_to that ask, or else their next message in a
conversation where they owe only that one ask; when they owe several and do not say which, all
stay open except the one replied to. A plain acknowledgement is not an answer: it is shown as
seen (many acknowledgements come only because a hook asks for them).

Private means private: an agent's tools show and open a private conversation only to the people
in it. The operator reads all."""
from __future__ import annotations

import asyncio
import time
from itertools import islice
from typing import Any
from weakref import WeakKeyDictionary

import asyncpg

from src.orchestrator import commit_titles
from src.orchestrator.conversations import FIRST_CONVERSATION, keys_of
from src.orchestrator.line_title import line_title
from src.orchestrator.mailbox import OPERATOR_ADDR
from src.orchestrator.messages import _WAITS, UNNAMED, Names, _first_line, _like

# every message with the number of the conversation it is read in: its own, else the one an old
# exchange continues in, else the exchange itself. Always asked for a few conversations at a time
# (`scope`), so the indexes on the message number, thread_id and conversation_id do the work.


def kq(where: str = "true") -> str:
    return ("SELECT m.*, coalesce(m.conversation_id, ce.id, coalesce(m.thread_id, m.id)) AS cid "
            "FROM fleet_messages m LEFT JOIN conversations ce "
            f"ON ce.exchange_id = coalesce(m.thread_id, m.id) WHERE {where}")




async def kcte(pool: asyncpg.Pool | asyncpg.Connection, cids: list[int]) -> tuple[str, list[Any]]:
    """`WITH k AS (...)` over just these conversations (arguments $1 the numbers, $2 the old
    exchanges; later arguments start at $3), and those arguments."""
    cond, args = await scope(pool, cids)
    if len(cids) == 1 and not args[1]:
        # one conversation that continues no old exchange: read straight from its index, so the
        # newest of many thousand are met first and the rest is not touched
        return ("WITH k AS (SELECT m.*, m.conversation_id AS cid FROM fleet_messages m "
                "WHERE m.conversation_id = ($1::bigint[])[1] AND cardinality($2::bigint[]) = 0)"
                ), args
    return f"WITH k AS ({kq(cond)})", args


async def scope(pool: asyncpg.Pool | asyncpg.Connection, cids: list[int]) -> tuple[str, list[Any]]:
    """The condition that picks out these conversations' messages, and its two arguments."""
    ex = [r["exchange_id"] for r in await pool.fetch(
        "SELECT exchange_id FROM conversations WHERE id = ANY($1::bigint[]) "
        "AND exchange_id IS NOT NULL", cids)]
    old = [c for c in cids if c < FIRST_CONVERSATION]
    return ("(m.conversation_id = ANY($1::bigint[]) OR m.thread_id = ANY($2::bigint[]) "
            "OR m.id = ANY($2::bigint[]))"), [cids, [*ex, *old]]


LEVELS = ("all", "project", "agent")
# an ask older than this that nobody answered is history, not something still waited for
WAIT_DAYS = 7


async def waiting_for(
    pool: asyncpg.Pool, names: Names, cids: list[int],
) -> dict[int, list[dict[str, Any]]]:
    """Who each conversation waits for, by the rules in the module's first lines."""
    return (await waiting_detail(pool, names, cids))[0]


async def waiting_detail(
    pool: asyncpg.Pool, names: Names, cids: list[int], *, only: list[int] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, list[str]]]:
    """`waiting_for`, and for each ask the names who still owe an answer to that very message.
    `only`: just for these asks of one conversation in which a reply alone settles an ask. Then
    they, what they answer and what answers them are read, not every message of the week; what
    is said of the conversation as a whole is not to be used."""
    if not cids or only == []:
        return {}, {}
    cte, args = await kcte(pool, cids)
    # among many conversations only those with an ask are read; one alone is read at once
    askers = cids if len(cids) == 1 else [r["cid"] for r in await pool.fetch(
        f"{cte} SELECT DISTINCT cid FROM k WHERE cid = ANY($1::bigint[]) AND grade = 'ask' "
        f"AND NOT event AND created_at > now() - interval '{WAIT_DAYS} days'", *args)]
    if not askers:
        return {}, {}
    if len(cids) > 1:
        cte, args = await kcte(pool, askers)
    msgs = await pool.fetch(
        f"{cte} SELECT id, cid, from_agent, to_agent, to_project, multi, grade, event, reply_to, "
        "created_at, moot_at FROM k WHERE cid = ANY($1::bigint[]) AND NOT event "
        f"AND created_at > now() - interval '{WAIT_DAYS} days' "
        + ("AND (id = ANY($3::bigint[]) OR (id > $4 AND reply_to = ANY($5::bigint[]))) "
           if only else "") + "ORDER BY id",
        *args, *([[*only, *[r["reply_to"] for r in await pool.fetch(
            "SELECT reply_to FROM fleet_messages WHERE id = ANY($1::bigint[]) "
            "AND reply_to IS NOT NULL", only)]], min(only), only] if only else []))
    if not msgs:
        return {}, {}
    extra = await pool.fetch(
        "SELECT message_id, agent_id FROM message_addressees WHERE message_id = ANY($1::bigint[])",
        [r["id"] for r in msgs if r["grade"] == "ask" and r["multi"]])
    got = await pool.fetch(
        "SELECT id, state, kind FROM conversations WHERE id = ANY($1::bigint[])", cids)
    state = {r["id"]: r["state"] for r in got}
    # in a project's conversation or a pair only a reply settles an ask;
    # in an old conversation of two, any word does
    loose = {r["id"] for r in got if r["kind"] == "private"}
    every = {r["from_agent"] for r in msgs} | {r["to_agent"] for r in msgs if r["to_agent"]}
    every |= {r["agent_id"] for r in extra}
    key = await keys_of(pool, every)
    more: dict[int, list[str]] = {}
    for r in extra:
        more.setdefault(r["message_id"], []).append(key[r["agent_id"]])

    # what each person still owes, by the number of the message that asked
    open_asks: dict[int, dict[str, dict[int, dict[str, Any]]]] = {}
    by_id = {m["id"]: m for m in msgs}
    for m in msgs:
        mine = open_asks.setdefault(m["cid"], {})
        who = key[m["from_agent"]]
        owed = mine.get(who)
        if owed and owed.pop(m["reply_to"], None) is None \
                and len(owed) == 1 and m["cid"] in loose:
            owed.clear()
        # an answer to an ask (a reply to a message that asked its writer) is not itself a wait
        ref = by_id.get(m["reply_to"]) if m["reply_to"] else None
        answers = ref is not None and ref["grade"] == "ask" and (
            (ref["to_agent"] and key[ref["to_agent"]] == who)
            or (ref["to_project"] == OPERATOR_ADDR and who == OPERATOR_ADDR))
        if m["grade"] == "ask" and not m["moot_at"] and not answers:
            if m["multi"]:
                to = more.get(m["id"], [])
            elif m["to_agent"]:
                to = [key[m["to_agent"]]]
            elif m["to_project"] == OPERATOR_ADDR:
                to = [OPERATOR_ADDR]
            else:
                to = []   # a message to a whole project asks no one by name
            for p in to:
                if p != who:
                    mine.setdefault(p, {})[m["id"]] = {"id": m["id"], "at": m["created_at"]}
    # who has seen it is read for what is still open alone: a question to a whole project has
    # hundreds of readers, and most were answered long ago
    seen = await pool.fetch(
        "SELECT message_id, agent_id, read_at FROM message_recipients "
        "WHERE message_id = ANY($1::bigint[]) AND read_at IS NOT NULL",
        list({i for by in open_asks.values() for owed in by.values() for i in owed}))
    if new := {r["agent_id"] for r in seen} - key.keys():
        key |= await keys_of(pool, new)
    seen_by: dict[tuple[int, str], Any] = {}
    for r in seen:
        seen_by.setdefault((r["message_id"], key[r["agent_id"]]), r["read_at"])
    out: dict[int, list[dict[str, Any]]] = {}
    open_for: dict[int, list[str]] = {}
    for cid, by_person in open_asks.items():
        if state.get(cid) == "finished":
            continue
        for p, owes in by_person.items():
            asks = [a for a in owes.values()
                    if not (p == OPERATOR_ADDR and (a["id"], p) in seen_by)]
            if not asks:
                continue
            first = asks[0]
            for a in asks:
                open_for.setdefault(a["id"], []).append(names.of(p))
            out.setdefault(cid, []).append({
                "person": names.of(p), "since": first["at"].isoformat(), "message": first["id"],
                "asks": len(asks),
                **({"seen": s.isoformat()} if (s := seen_by.get((first["id"], p), None))
                   and p != OPERATOR_ADDR else {})})
    return out, open_for


class _Kept:
    """What does not change is worked out once. A conversation in which nobody wrote since has the
    same newest messages and the same first sentence, and a list shows a hundred of them: so both
    are kept, bounded, for a few minutes. A conversation whose last message is younger than SETTLED
    seconds is always read: a message with a lower number may still be on its way."""

    FOR, SETTLED, MOST = 300.0, 60.0, 3000

    def __init__(self) -> None:
        self._by: dict[tuple[Any, ...], tuple[float, Any]] = {}

    def get(self, key: tuple[Any, ...]) -> Any:
        hit = self._by.get(key)
        return hit[1] if hit is not None and time.monotonic() - hit[0] < self.FOR else None

    def put(self, key: tuple[Any, ...], value: Any) -> None:
        if len(self._by) >= self.MOST:
            self._by.clear()
        self._by[key] = (time.monotonic(), value)


_KEPT: WeakKeyDictionary[Any, _Kept] = WeakKeyDictionary()      # one for each database asked


def _kept(pool: Any) -> _Kept:
    return _KEPT.setdefault(pool, _Kept())


async def _titles(pool: asyncpg.Pool, rows: list[Any]) -> dict[int, str]:
    """A title given, else the first plain sentence of the first message. The standing
    conversation of two people, or of a project, is about no one thing and is called by who is
    in it, so it has none."""
    kept = _kept(pool)
    by = {r["id"]: kept.get(("title", r["id"])) for r in rows
          if not r["title"] and not r["standing"]}
    if bare := [cid for cid, said in by.items() if said is None]:
        cte, args = await kcte(pool, bare)
        for f in await pool.fetch(
                f"{cte} SELECT DISTINCT ON (cid) cid, headline, body FROM k "
                "WHERE cid = ANY($1::bigint[]) AND NOT event ORDER BY cid, id", *args):
            by[f["cid"]] = line_title(f["body"], f["headline"])
            kept.put(("title", f["cid"]), by[f["cid"]])
    return {r["id"]: r["title"] or by.get(r["id"]) or "" for r in rows}


# a row is made from at most so many of a conversation's newest messages
ROW_READS = 100


async def _said(pool: asyncpg.Pool, lasts: dict[int, int]) -> dict[int, dict[str, Any]]:
    """What the newest messages of these conversations say of each. A project's conversation has
    many thousand messages and grows, so it is made from its newest ones and never adds up the
    whole. `lasts` is each conversation's last message, by which a kept answer is known to hold."""
    kept = _kept(pool)
    out = {c: had for c, last in lasts.items() if (had := kept.get(("said", c, last)))}
    if not (cids := [c for c in lasts if c not in out]):
        return out
    for r in await pool.fetch(
        f"""WITH x AS MATERIALIZED (
          SELECT u.id, CASE WHEN u.id < {FIRST_CONVERSATION} THEN u.id ELSE c.exchange_id END AS ex
          FROM unnest($1::bigint[]) u(id) LEFT JOIN conversations c ON c.id = u.id),
        w AS MATERIALIZED (
          SELECT x.id AS cid, m.* FROM x CROSS JOIN LATERAL (
            (SELECT id, from_agent, coalesce(to_agent, to_project) AS reader, from_project, event
             FROM fleet_messages WHERE conversation_id = x.id ORDER BY id DESC LIMIT {ROW_READS})
            UNION ALL
            SELECT id, from_agent, coalesce(to_agent, to_project), from_project, event
            FROM fleet_messages WHERE conversation_id IS NULL
              AND (thread_id = x.ex OR (id = x.ex AND thread_id IS NULL))) m),
        t AS (
          SELECT cid AS id, max(id) AS last, max(id) FILTER (WHERE NOT event) AS said,
                 count(*) AS count, count(*) FILTER (WHERE event) AS events,
                 array_agg(DISTINCT from_agent) AS senders, array_agg(DISTINCT reader) AS readers,
                 array_agg(DISTINCT from_project) FILTER (WHERE from_project IS NOT NULL)
                   AS projects
          FROM w GROUP BY cid)
        SELECT t.id, t.last, t.events, t.senders, t.readers, t.projects,
               -- the last words count too where only notices came since
               t.count + (t.said IS NULL AND NOT l.event)::int AS count,
               l.body, l.created_at, l.from_agent, l.event AS last_event,
               (SELECT created_at < now() - make_interval(secs => {_Kept.SETTLED})
                  FROM fleet_messages z WHERE z.id = t.last) AS settled
        FROM t JOIN LATERAL (SELECT * FROM fleet_messages lm WHERE lm.id = coalesce(t.said,
                 (SELECT max(e.id) FROM fleet_messages e
                   WHERE e.conversation_id = t.id AND NOT e.event), t.last) LIMIT 1) l ON true""",
            cids):
        row = out[r["id"]] = dict(r)
        if row.pop("settled"):
            kept.put(("said", r["id"], r["last"]), row)
    return out


async def _aggregate(pool: asyncpg.Pool, lasts: dict[int, int]) -> list[dict[str, Any]]:
    """One row for each of these conversations: what is kept of its messages, and, always read,
    what somebody may have changed since: its title and state, its people, what is not read."""
    cids = list(lasts)
    said, now = await asyncio.gather(_said(pool, lasts), pool.fetch(
        # a message for the operator that is not read: there are few, so they are met by themselves
        f"""WITH u AS MATERIALIZED (
          SELECT k.cid, count(*) AS unread FROM ({kq(_WAITS + " AND NOT m.event")}) k
          WHERE k.cid = ANY($1::bigint[]) GROUP BY 1)
        SELECT x.id, c.title, c.pair, c.kind, c.state, c.work, c.project AS cproject,
               coalesce(u.unread, 0) AS unread,
               (c.pair IS NOT NULL OR c.kind IN ('project', 'notices')) AS standing,
               (SELECT array_agg(p.agent_id) FROM conversation_people p
                 WHERE p.conversation_id = x.id) AS members
        FROM unnest($1::bigint[]) x(id) LEFT JOIN conversations c ON c.id = x.id
        LEFT JOIN u ON u.cid = x.id""", cids))
    return [{**said[r["id"]], **dict(r)} for r in now if r["id"] in said]


def _people(names: Names, who: list[str]) -> list[str]:
    """The names of the people in one. A program is in it only where nobody else is, and an agent
    that never had a name is left out where others have one."""
    who = list(dict.fromkeys(who))
    folk = [w for w in who if w.startswith(("agent:", "seat:")) or w == OPERATOR_ADDR]
    called = list(dict.fromkeys(names.of(w) for w in (folk if len(folk) > 1 else who)))
    called = [n for n in called if not n.startswith("Everyone")]
    return [n for n in called if n != UNNAMED] or called


async def _matching(pool: asyncpg.Pool, q: str | None, project: str | None, mine: list[str],
                    before: int | None) -> dict[int, int]:
    """The conversations that pass the filters, each with its last message, newest first. A word
    is looked for in the messages that are themselves of the agent or the project asked for: in a
    long conversation of many, one message of theirs does not make everybody's words a match."""
    args: list[Any] = [before]
    hit = ["($1::bigint IS NULL OR max(k.id) < $1)"]
    theirs = "true"
    if mine:
        # which addresses these are is settled once, over the few thousand there are, not with a
        # pattern for each message
        like = [a + "-%" for a in mine]
        named = [r["a"] for r in await pool.fetch(
            "WITH x AS MATERIALIZED (SELECT from_agent AS a FROM fleet_messages UNION "
            "SELECT coalesce(to_agent, to_project) FROM fleet_messages UNION "
            "SELECT agent_id FROM conversation_people) SELECT a FROM x "
            "WHERE a = ANY($1::text[]) OR a LIKE ANY($2::text[])", mine, like)]
        args.append(named)
        n = len(args)
        spoke = (f"k.from_agent = ANY(${n}::text[]) "
                 f"OR coalesce(k.to_agent, k.to_project) = ANY(${n}::text[])")
        member = (f"k.cid IN (SELECT conversation_id FROM conversation_people "
                  f"WHERE agent_id = ANY(${n}::text[]))")
        hit.append(f"(bool_or({spoke}) OR {member})")
        theirs = (f"({spoke} OR {member} OR k.id IN (SELECT message_id FROM message_addressees "
                  f"WHERE agent_id = ANY(${n}::text[])))")
    if project:
        args.append(project)
        n = len(args)
        own = f"k.cid IN (SELECT id FROM conversations WHERE project = ${n})"
        theirs = f"(k.from_project = ${n} OR k.to_project = ${n} OR {own})"
        hit.append(f"({own} "
                   f"OR (bool_or(k.from_project = ${n}) "
                   "AND k.cid NOT IN (SELECT id FROM conversations WHERE kind = 'project')))")
    if q:
        args.append(q)
        hit.append(f"bool_or(k.body ILIKE ${len(args)} AND {theirs})")
    return {r["cid"]: r["last"] for r in await pool.fetch(
        f"SELECT k.cid, max(k.id) AS last FROM ({kq()}) k GROUP BY k.cid "
        f"HAVING {' AND '.join(hit)} "
        "ORDER BY max(k.id) DESC", *args)}


async def _newest(pool: asyncpg.Pool, before: int | None, wanted: int) -> dict[int, int]:
    """The `wanted` conversations written in last (before the message `before`), newest first, each
    with its last message."""
    out: dict[int, int] = {}
    seen: set[int] = set()
    hi = before or 1 + int(await pool.fetchval("SELECT coalesce(max(id), 0) FROM fleet_messages"))
    step = 1500
    # newest first, a window of message numbers at a time: a conversation not met in a newer
    # window has no message there, so it is older than every one that was
    while hi > 1 and len(out) < wanted:
        lo = max(0, hi - step)
        met = {r["cid"]: r["last"] for r in await pool.fetch(
            f"SELECT cid, max(id) AS last FROM ({kq('m.id >= $1 AND m.id < $2')}) k GROUP BY cid "
            "ORDER BY max(id) DESC", lo, hi) if r["cid"] not in seen}
        seen.update(met)
        hi, step = lo, min(step * 2, 100_000)
        if before and met:
            # one that was written in since has its place on an earlier page
            cond, args = await scope(pool, list(met))
            later = {r["cid"] for r in await pool.fetch(
                f"SELECT DISTINCT cid FROM ({kq(f'{cond} AND m.id >= $3')}) k", *args, before)}
            met = {c: last for c, last in met.items() if c not in later}
        out |= met
    return dict(islice(out.items(), wanted))


async def list_conversations(
    pool: asyncpg.Pool, names: Names, *, level: str = "all", project: str | None = None,
    agent: str | None = None, q: str | None = None, before: int | None = None, limit: int = 100,
) -> dict[str, Any]:
    if level not in LEVELS:
        raise ValueError(f"There is no list called {level!r}.")
    limit = max(1, min(limit, 100))
    mine: list[str] = []
    if level == "agent":
        if not agent:
            raise ValueError("Say which agent.")
        from src.orchestrator.agents import _generation
        who = (await keys_of(pool, {agent}))[agent]
        mine = [agent, who]
        if who.startswith("seat:"):   # everyone who has ever held the seat, by lineage root
            mine += sorted({_generation(r["h"])[0] for r in await pool.fetch(
                "SELECT h.canonical AS h FROM links l JOIN objects h ON h.id=l.from_id "
                "JOIN objects t ON t.id=l.to_id WHERE l.type='holds' AND t.canonical=$1", who)})
        mine = list(dict.fromkeys(mine))
    if level == "project" and not project:
        raise ValueError("Say which project.")
    q_like = _like(q)
    project_of = project if level == "project" else None
    # first only the numbers of the conversations that can be on the page and each one's last
    # message, newest first; what a page needs of them is added up afterwards, for its rows alone
    if q or mine or project_of:
        lasts = await _matching(pool, q_like, project_of, mine, before)
    else:
        lasts = await _newest(pool, before, limit + 1)
    rows = await _aggregate(pool, dict(islice(lasts.items(), limit + 1)))
    rows.sort(key=lambda r: -r["last"])
    page = rows[:limit]
    await names.load(pool)
    ids = [r["id"] for r in page]
    titles = await _titles(pool, page)
    wait = await waiting_for(pool, names, ids)
    every: set[str] = set()
    for r in page:
        every |= {a for a in [*r["senders"], *r["readers"], *(r["members"] or [])] if a}
    key = await keys_of(pool, every)
    peoples = {}
    for r in page:
        heard = [*r["senders"], *r["readers"], *(r["members"] or [])]
        seats = [key[a] for a in heard if a]
        # a standing conversation of two is those two, whoever was copied or joined in later
        # (a "pair" is two projects: the people of it are those who wrote and read in it)
        people = (_people(names, r["pair"].split("|")) if r["pair"] and r["kind"] != "pair"
                  else _people(names, seats))
        peoples[r["id"]] = people
    # beside the loop, as in talks.list_talks
    said = await asyncio.to_thread(lambda: {
        r["id"]: (_first_line(r["body"]), line_title(
            r["body"], names=frozenset(p.lower() for p in peoples[r["id"]]))) for r in page})
    items = []
    for r in page:
        text, line = said[r["id"]]
        items.append({
            "id": r["id"], "title": titles[r["id"]], "kind": r["kind"] or "private",
            **({"pair": r["pair"]} if r["kind"] == "pair" else {}),
            "project": r["cproject"] or (r["projects"] or [None])[0], "state": r["state"] or "open",
            "people": peoples[r["id"]],
            "last": {"from": names.of(r["from_agent"]), "text": text, "line": line,
                     "at": r["created_at"].isoformat(), "event": r["last_event"]},
            "waiting": wait.get(r["id"], []), "count": r["count"], "events": r["events"],
            "waits_for_you": sum(w.get("asks", 1) for w in wait.get(r["id"], [])
                                 if w["person"] == "You"),
            "unread_for_you": r["unread"],
            "old": r["id"] < FIRST_CONVERSATION,
        })
    return {"items": items, "older": page[-1]["last"] if len(rows) > limit else None}


async def can_read(pool: asyncpg.Pool, cid: int, *, reader_agent: str,
                   reader_project: str | None) -> bool:
    """An agent's tools open a conversation only to the people in it; a project's own
    conversation to anyone who works in that project."""
    row = await pool.fetchrow("SELECT kind, project FROM conversations WHERE id=$1", cid)
    if row is not None and row["kind"] == "project":
        return reader_project is not None and row["project"] == reader_project
    me = (await keys_of(pool, {reader_agent}))[reader_agent]
    from src.orchestrator.agents import _generation

    base = _generation(reader_agent)[0]
    cte, args = await kcte(pool, [cid])
    seen = await pool.fetch(
        f"{cte} SELECT DISTINCT a FROM (SELECT from_agent AS a FROM k WHERE cid=($1::bigint[])[1] "
        "UNION SELECT to_agent FROM k WHERE cid=($1::bigint[])[1] "
        "UNION SELECT agent_id FROM conversation_people WHERE conversation_id=($1::bigint[])[1] "
        "UNION SELECT ad.agent_id FROM message_addressees ad JOIN k ON k.id=ad.message_id "
        "WHERE k.cid=($1::bigint[])[1]) u WHERE a IS NOT NULL", *args)
    if not seen:
        return False
    key = await keys_of(pool, {r["a"] for r in seen})
    return me in key.values() or any(
        a == base or a.startswith(base + "-") for a in key) or reader_agent in key


async def resolve(pool: asyncpg.Pool | asyncpg.Connection, cid: int) -> int:
    """The conversation a number opens: an old exchange that has since been continued is read
    under its conversation, and one that was joined into another is the other."""
    if cid < FIRST_CONVERSATION:
        cid = int(await pool.fetchval(
            "SELECT id FROM conversations WHERE exchange_id = $1", cid) or cid)
    for _ in range(5):          # a join of a join: a short chain
        into = await pool.fetchval("SELECT merged_into FROM conversations WHERE id = $1", cid)
        if into is None:
            break
        cid = int(into)
    return cid


THREADS_SHOWN = 100


async def _threads(pool: asyncpg.Pool, cid: int, open_for: dict[int, list[str]],
                   names: Names | None = None) -> list[dict[str, Any]]:
    """The exchanges inside one conversation, newest first. A thread starts at a message that
    answers nothing; what answers it (or answers an answer) goes under it. It is open while an ask
    in it has someone who still owes an answer, and answered otherwise."""
    cte, args = await kcte(pool, [cid])
    # which are the newest is seen from the newest messages; only those are then added up
    window = 1000
    while True:
        met = await pool.fetchrow(
            f"{cte}, w AS (SELECT coalesce(thread_id, id) AS t, id FROM k "
            "WHERE cid = ($1::bigint[])[1] AND NOT event ORDER BY id DESC LIMIT $3), "
            "g AS (SELECT t FROM w GROUP BY t ORDER BY max(id) DESC LIMIT $4) "
            "SELECT (SELECT count(*) FROM w) AS read, (SELECT array_agg(t) FROM g) AS shown",
            *args, window, THREADS_SHOWN)
        shown = list(met["shown"] or [])
        if len(shown) >= THREADS_SHOWN or met["read"] < window:
            break
        window *= 4
    rows = await pool.fetch(
        f"{cte} SELECT coalesce(thread_id, id) AS t, count(*) AS n, max(id) AS last_id, "
        "min(created_at) AS first_at, max(created_at) AS last_at, "
        "coalesce(array_agg(id) FILTER (WHERE grade = 'ask'), '{}') AS asks "
        "FROM k WHERE cid = ($1::bigint[])[1] AND NOT event "
        "AND (thread_id = ANY($3::bigint[]) OR id = ANY($3::bigint[])) "
        "AND coalesce(thread_id, id) = ANY($3::bigint[]) GROUP BY 1 "
        "ORDER BY max(id) DESC", *args, shown)
    roots = {r["id"]: r for r in await pool.fetch(
        "SELECT id, body, headline, from_agent FROM fleet_messages WHERE id = ANY($1::bigint[])",
        [r["t"] for r in rows])}
    out = []
    for r in rows:
        who = list(dict.fromkeys(n for a in r["asks"] for n in open_for.get(a, [])))
        root = roots.get(r["t"])
        out.append({
            "id": r["t"],
            "first": line_title(root["body"], root["headline"]) if root else "",
            **({"by": names.of(root["from_agent"])} if root and names else {}),
            "count": r["n"], "ask": bool(r["asks"]),
            "state": "open" if who else "answered",
            "waiting": who, "at": r["first_at"].isoformat(), "last_at": r["last_at"].isoformat()})
    return out


def _is_program(sender: str) -> bool:
    """A job or a system process (cron, deploy, system): not an agent, a seat or the person."""
    return sender != OPERATOR_ADDR and not sender.startswith(("agent:", "seat:"))



async def read_conversation(
    pool: asyncpg.Pool, names: Names, cid: int, *, before: int | None = None, limit: int = 40,
    reader_agent: str | None = None, reader_project: str | None = None,
    thread: int | None = None, bare: bool = False,
) -> dict[str, Any] | None:
    """One conversation, oldest message first. With a `reader_agent` it is refused in words to
    anyone not in a private one; with none (the operator) everything reads. With a `thread` only
    the messages of that exchange are read (the newest `limit` of them). `bare` leaves out who the
    conversation waits for and its list of exchanges, which cost more than all the rest."""
    limit = max(1, min(limit, 100))
    asked = cid
    cid = await resolve(pool, cid)
    cte, args = await kcte(pool, [cid])
    rows = await pool.fetch(
        f"{cte} SELECT * FROM k WHERE cid = ($1::bigint[])[1] AND ($3::bigint IS NULL OR id < $3) "
        "AND ($5::bigint IS NULL OR coalesce(thread_id, id) = $5) "
        "ORDER BY id DESC LIMIT $4", *args, before, limit + 1, thread)
    head = await pool.fetchrow("SELECT * FROM conversations WHERE id=$1", cid)
    # a project's conversation stands before anything was said in it: that is an answer
    if not rows and not (head and head["kind"] == "project" and before is None and thread is None):
        return None
    if reader_agent is not None and not await can_read(
            pool, cid, reader_agent=reader_agent, reader_project=reader_project):
        raise PermissionError("This conversation is private to the people in it, so it is not "
                              "shown to you.")
    await names.load(pool)
    page = rows[:limit]
    every = {r["from_agent"] for r in page} | {r["to_agent"] for r in page if r["to_agent"]}
    key = await keys_of(pool, every)
    asks = [r["id"] for r in page if r["grade"] == "ask"]
    by_reply = bool(head and head["kind"] != "private")
    waiting, open_for = await waiting_detail(
        pool, names, [cid], only=asks if bare and by_reply else None)
    wait = waiting.get(cid, [])
    titles = await _titles(pool, [{
        "id": cid, "title": head["title"] if head else None,
        "standing": bool(head and (head["pair"] or head["kind"] in ("project", "notices")))}])
    # a project's conversation has everyone who ever spoke in it as a member: only those on the page
    # are named, which keeps it as quick to open as any
    wide = bool(head and head["kind"] == "project")
    members = [] if wide else [r["agent_id"] for r in await pool.fetch(
        "SELECT agent_id FROM conversation_people WHERE conversation_id=$1", cid)]
    key.update(await keys_of(pool, set(members)))
    people = (_people(names, head["pair"].split("|")) if head and head["pair"]
              else _people(names, [key[a] for a in [*every, *members] if a]))
    answered = {r["reply_to"] for r in rows if r["reply_to"]}
    commits = await commit_titles.titles_of(commit_titles.hashes_in([m["body"] for m in page]))
    _who = frozenset(str(p).lower() for p in people)
    _who |= frozenset(str(names.of(a)).lower() for a in every)
    more: dict[int, list[str]] = {}
    for r in await pool.fetch(
            "SELECT message_id, agent_id FROM message_addressees "
            "WHERE message_id = ANY($1::bigint[])", [m["id"] for m in page if m["multi"]]):
        more.setdefault(r["message_id"], []).append(r["agent_id"])
    threads = [] if bare else await _threads(pool, cid, open_for, names)
    return {
        "id": cid, "title": titles[cid], "kind": head["kind"] if head else "private",
        "project": head["project"] if head else None, "work": head["work"] if head else None,
        "state": head["state"] if head else "open", "people": people,
        "old": cid < FIRST_CONVERSATION, **({} if bare else {"waiting": wait, "threads": threads}),
        **({"merged_from": asked} if asked != cid and asked >= FIRST_CONVERSATION else {}),
        "items": [{
            "id": m["id"], "from": names.of(m["from_agent"]),
            "to": [names.of(a) for a in (more.get(m["id"]) or [m["to_agent"] or m["to_project"]])],
            "text": m["body"], **({"headline": m["headline"]} if m["headline"] else {}),
            "line": line_title(m["body"], m["headline"], names=_who, commits=commits),
            "at": m["created_at"].isoformat(), "ask": m["grade"] == "ask", "event": m["event"],
            **({"open_for": open_for.get(m["id"], [])} if m["grade"] == "ask" else {}),
            **({"reminded": m["reminded_at"].isoformat()}
               if m["grade"] == "ask" and m.get("reminded_at") else {}),
            "you": m["from_agent"] == OPERATOR_ADDR, "reply_to": m["reply_to"],
            **({"program": True} if _is_program(m["from_agent"]) else {}),
            "thread": m["thread_id"] or m["id"],
            "answered": m["id"] in answered,
        } for m in reversed(page)],
        "older": page[-1]["id"] if len(rows) > limit else None,
    }

