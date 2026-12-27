"""Messages: the mail agents and the operator write to each other, as exchanges a person can read.

An exchange is every message under one first message. Each is in exactly one list:
  mine    the operator wrote or was written to by an agent, or a scheduled job asks them to act
  agents  agents writing to agents
  auto    only scheduled jobs and services wrote: reports, never a conversation
Reading here changes nothing; an exchange is settled only by an answer or by saying it is done."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import asyncpg

from src.orchestrator.mailbox import OPERATOR_ADDR, ack_messages, send_message

LISTS = ("mine", "agents", "auto")
_NAMES_FOR = 60.0
_NAMES_AT_MOST = 600.0   # older ones are not shown: nobody asked for a long time, so one waits
_AUTO = "m.from_agent !~ '^agent:' AND m.from_agent <> 'operator'"
_TO_ME = "(m.to_project = 'operator' AND m.to_agent IS NULL)"
_WAITS = (f"{_TO_ME} AND m.read_at IS NULL AND m.moot_at IS NULL AND NOT EXISTS ("
          "SELECT 1 FROM message_recipients r WHERE r.message_id = m.id AND r.read_at IS NOT NULL)")

_LIST_SQL = f"""
WITH t AS (
  SELECT coalesce(m.thread_id, m.id) AS id, max(m.id) AS last, count(*) AS count,
         bool_or(NOT ({_AUTO}) AND ({_TO_ME} OR m.from_agent = 'operator')
                 OR {_TO_ME} AND m.grade = 'ask') AS mine,
         bool_and({_AUTO}) AS auto,
         array_agg(DISTINCT m.from_agent) AS senders,
         array_agg(DISTINCT coalesce(m.to_agent, m.to_project)) AS readers,
         array_agg(DISTINCT m.from_project) FILTER (WHERE m.from_project IS NOT NULL) AS projects,
         count(*) FILTER (WHERE {_WAITS}) AS waiting,
         coalesce(bool_or({_WAITS} AND m.grade = 'ask'), false) AS asks,
         bool_or($2::text IS NULL OR m.body ILIKE $2) AS found
  FROM fleet_messages m GROUP BY 1)
SELECT t.*, l.body, l.created_at, l.from_agent FROM t JOIN fleet_messages l ON l.id = t.last
WHERE t.found AND ($3::bigint IS NULL OR t.last < $3) AND ($4::text IS NULL OR $4 = ANY(t.projects))
  AND CASE $1 WHEN 'mine' THEN t.mine WHEN 'auto' THEN t.auto AND NOT t.mine
              ELSE NOT t.mine AND NOT t.auto END
ORDER BY t.last DESC LIMIT $5"""


def _noted(task: asyncio.Task[None]) -> None:
    """A reading beside the readers that failed: the names stay as they were, the next reader
    starts another. Whoever waits for it is told by the reading itself."""
    if not task.cancelled() and (exc := task.exception()) is not None:
        logging.getLogger("osiris.messages").warning("the names could not be read: %s", exc)


def _called(rows: list[Any], mounts: list[Any]) -> tuple[dict[str, str], dict[str, str]]:
    """The name of each address and of each agent line, and what a nameless line is called."""
    by: dict[str, str] = {}
    for r in rows:
        if r["name"]:
            by[r["who"]] = r["name"]
            by[_line(r["who"])] = r["name"]
    return by, _seatless_names(mounts, by)


class Names:
    """Who an address is, in words. Handles are read together and kept a minute: there are tens of
    thousands, and a page of mail names dozens. Only the first reader ever waits for them: later
    they are read again beside the readers, who have the names as they were a minute ago."""

    def __init__(self) -> None:
        self._at = float("-inf")
        self._by: dict[str, str] = {}
        self._seatless: dict[str, str] = {}   # a seatless agent line: its session name, its project
        self._reading: asyncio.Task[None] | None = None

    async def load(self, pool: asyncpg.Pool) -> Names:
        age = time.monotonic() - self._at
        if age > _NAMES_FOR:
            if self._reading is None or self._reading.done():
                self._reading = asyncio.create_task(self._read(pool))
                self._reading.add_done_callback(_noted)
            if age > _NAMES_AT_MOST:
                await asyncio.shield(self._reading)
        return self

    async def _read(self, pool: asyncpg.Pool) -> None:
        rows = await pool.fetch(
            "SELECT o.canonical AS who, a.value #>> '{}' AS name FROM current_assertions a "
            "JOIN objects o ON o.id = a.object_id WHERE a.name = 'handle' "
            "AND o.type IN ('Agent', 'Seat') ORDER BY a.observed_at, a.id")
        # an agent is called what its seat is called, whether or not it ever named itself
        held = await pool.fetch(
            "SELECT h.canonical AS who, (SELECT a.value #>> '{}' FROM current_assertions a "
            " WHERE a.object_id = t.id AND a.name = 'handle' "
            " ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS name "
            "FROM links l JOIN objects h ON h.id = l.from_id JOIN objects t ON t.id = l.to_id "
            "WHERE l.type = 'holds' AND t.type = 'Seat' ORDER BY l.first_seen, l.id")
        mounts = await pool.fetch(
            "SELECT agent_id, project, job_dir FROM agent_mounts WHERE agent_id LIKE 'agent:%' "
            "AND job_dir LIKE '%/.claude/jobs/%' ORDER BY last_seen")
        # tens of thousands of rows and a file for each session: not on the console's one thread
        self._by, self._seatless = await asyncio.to_thread(_called, [*rows, *held], mounts)
        self._at = time.monotonic()

    def of(self, address: str | None) -> str:
        if not address:
            return "Everyone"
        if address == OPERATOR_ADDR:
            return "You"
        name = self._by.get(address) or self._by.get(_line(address))
        if name:
            return name[:1].upper() + name[1:]
        kind, _, rest = address.partition(":")
        if kind == "agent":
            return self._seatless.get(_line(address)) or UNNAMED
        if kind == "seat":
            return "An unnamed seat"
        if rest:
            return rest.replace("_heartbeat", "").replace("_", " ").replace("-", " ").capitalize()
        return f"Everyone in {address}"


UNNAMED = "An agent without a name"


def together(names: list[str], *, mid: bool = True) -> list[str]:
    """Names for saying who: those of one person each, agents that have no name at all as one
    entry at the end ("an agent without a name", "2 agents without a name"). `mid`: it stands
    inside a sentence, so it starts small."""
    known = list(dict.fromkeys(n for n in names if n != UNNAMED))
    n = sum(1 for x in names if x == UNNAMED)
    if not n:
        return known
    one = "agent without a name" if n == 1 else f"{n} agents without a name"
    phrase = ("an " if n == 1 else "") + one
    return [*known, phrase if mid else phrase[:1].upper() + phrase[1:]]


def _seatless_names(rows: list[Any], named: dict[str, str]) -> dict[str, str]:
    """What the list of agents calls an agent that has no handle: what its session is called,
    and its project ("Fixing the lists in osiris"). Without either it has no name here."""
    import json
    from pathlib import Path

    out: dict[str, str] = {}
    for r in rows:
        line = _line(r["agent_id"])
        if line in named:
            continue
        try:
            said = json.loads((Path(r["job_dir"]) / "state.json").read_text()).get("name")
        except (OSError, ValueError, AttributeError):
            said = None
        words = re.sub(r"^\[[^\]]*\]\s*", "", str(said or "")).strip()
        if not words or words == Path(r["job_dir"]).name:
            out.pop(line, None)
            continue
        words = words[:48].rsplit(" ", 1)[0] if len(words) > 48 else words
        out[line] = words[:1].upper() + words[1:] + (f" in {r['project']}" if r["project"] else "")
    return out


def _line(address: str) -> str:
    """The part of an agent's address every one of its generations shares."""
    if not address.startswith("agent:"):
        return address
    from src.orchestrator.agents import _generation

    return str(_generation(address)[0])


def _first_line(body: str, limit: int = 140) -> str:
    text = " ".join(body.replace("**", "").replace("`", "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _like(q: str | None) -> str | None:
    q = (q or "").strip()
    if not q:
        return None
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


async def unread_count(pool: asyncpg.Pool) -> int:
    """Exchanges addressed to the operator that the operator has not read: the one meaning of
    "unread" for the status bar, the "For you" tab and the Mail heading. Mail between agents and
    automatic reports are not in it, unless a scheduled job asks the operator to act."""
    n = await pool.fetchval(
        f"SELECT count(DISTINCT coalesce(m.thread_id, m.id)) FROM fleet_messages m "
        f"WHERE {_WAITS} AND (NOT ({_AUTO}) OR m.grade = 'ask')")
    return int(n or 0)


async def list_exchanges(
    pool: asyncpg.Pool, names: Names, *, which: str = "mine", project: str | None = None,
    q: str | None = None, before: int | None = None, limit: int = 40,
) -> dict[str, Any]:
    if which not in LISTS:
        raise ValueError(f"There is no list called {which!r}.")
    limit = max(1, min(limit, 100))
    rows = await pool.fetch(_LIST_SQL, which, _like(q), before, project or None, limit + 1)
    await names.load(pool)
    page = rows[:limit]
    return {
        "items": [{
            "id": r["id"], "people": _people(names, r["senders"], r["readers"]),
            "last_from": names.of(r["from_agent"]), "text": _first_line(r["body"]),
            "project": (r["projects"] or [None])[0], "at": r["created_at"].isoformat(),
            "count": r["count"], "waiting": r["waiting"], "asks": r["asks"],
        } for r in page],
        "older": page[-1]["last"] if len(rows) > limit else None,
        "waiting": await unread_count(pool),
    }


# the newest messages are read one by one; a word not met often among them is rare, and is then
# looked up in the index over all of them (see migration 0091)
_FIND_NEW = 600
_FIND_HITS = 40


async def find_exchanges(
    pool: asyncpg.Pool, names: Names, q: str, *, limit: int = 6,
) -> list[dict[str, Any]]:
    """The exchanges in which these words were written last, the one written in last first, as
    `list_exchanges` gives them. It reads the messages with the words and the exchanges those are
    in, where a list with a word adds up every exchange there is."""
    like = _like(q)
    if like is None:
        return []
    hits = await pool.fetch(
        "SELECT id, thread_id FROM (SELECT id, thread_id, body FROM fleet_messages "
        " ORDER BY id DESC LIMIT $2) m WHERE body ILIKE $1 ORDER BY id DESC LIMIT $3",
        like, _FIND_NEW, _FIND_HITS)
    if len(hits) < _FIND_HITS:
        # apart from its order, or the database reads all messages backwards in the hope of many
        hits = await pool.fetch(
            "WITH m AS MATERIALIZED (SELECT id, thread_id FROM fleet_messages "
            " WHERE body ILIKE $1) SELECT id, thread_id FROM m ORDER BY id DESC LIMIT $2",
            like, _FIND_HITS)
    of = list(dict.fromkeys(r["thread_id"] or r["id"] for r in hits))
    if not of:
        return []
    rows = await pool.fetch(
        "WITH t AS (SELECT coalesce(m.thread_id, m.id) AS id, max(m.id) AS last, "
        "  array_agg(DISTINCT m.from_agent) AS senders, "
        "  array_agg(DISTINCT coalesce(m.to_agent, m.to_project)) AS readers, "
        "  array_agg(DISTINCT m.from_project) FILTER (WHERE m.from_project IS NOT NULL) "
        "    AS projects "
        "  FROM fleet_messages m WHERE m.thread_id = ANY($1::bigint[]) "
        "    OR (m.thread_id IS NULL AND m.id = ANY($1::bigint[])) GROUP BY 1) "
        "SELECT t.*, l.body, l.created_at FROM t JOIN fleet_messages l ON l.id = t.last "
        "ORDER BY t.last DESC LIMIT $2", of, limit)
    await names.load(pool)
    return [{"id": r["id"], "people": _people(names, r["senders"], r["readers"]),
             "text": _first_line(r["body"]), "project": (r["projects"] or [None])[0],
             "at": r["created_at"].isoformat()} for r in rows]


def _people(names: Names, *addresses: list[str | None]) -> list[str]:
    """Everyone in the exchange but the operator, each once, senders first."""
    said = [names.of(a) for group in addresses for a in group if a]
    return [n for n in dict.fromkeys(said) if n != "You"] or ["You"]


async def read_exchange(
    pool: asyncpg.Pool, names: Names, exchange: int, *, before: int | None = None,
    limit: int = 40,
) -> dict[str, Any] | None:
    limit = max(1, min(limit, 100))
    # any message in it names the exchange, so a link to one message opens the whole of it
    exchange = await pool.fetchval(
        "SELECT coalesce(thread_id, id) FROM fleet_messages WHERE id = $1", exchange) or exchange
    rows = await pool.fetch(
        f"SELECT m.*, ({_WAITS}) AS waits FROM fleet_messages m "
        "WHERE (m.thread_id = $1 OR m.id = $1) AND ($2::bigint IS NULL OR m.id < $2) "
        "ORDER BY m.id DESC LIMIT $3", exchange, before, limit + 1)
    if not rows:
        return None
    await names.load(pool)
    page = rows[:limit]
    every = await pool.fetchrow(
        f"SELECT count(*) FILTER (WHERE {_WAITS}) AS waiting, "
        "array_agg(DISTINCT m.from_agent) AS senders, "
        "array_agg(DISTINCT coalesce(m.to_agent, m.to_project)) AS readers, "
        "bool_or(m.from_agent ~ '^agent:') AS people "
        "FROM fleet_messages m WHERE m.thread_id = $1 OR m.id = $1", exchange)
    assert every is not None  # the exchange has at least the row read above
    return {
        "id": exchange, "people": _people(names, every["senders"], every["readers"]),
        "waiting": every["waiting"], "can": ["reply"] if every["people"] else [],
        "items": [{
            "id": m["id"], "from": names.of(m["from_agent"]),
            "to": names.of(m["to_agent"] or m["to_project"]), "project": m["from_project"],
            "you": m["from_agent"] == OPERATOR_ADDR, "at": m["created_at"].isoformat(),
            "text": m["body"], "asks": m["grade"] == "ask", "waiting": m["waits"],
        } for m in reversed(page)],
        "older": page[-1]["id"] if len(rows) > limit else None,
    }


async def people(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Who can be written to: every seat in use, by name, with its project."""
    rows = await pool.fetch(
        "SELECT o.canonical AS id, "
        " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = o.id "
        "  AND a.name = 'handle' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
        "  LIMIT 1) AS name, "
        " (SELECT min(split_part(t.canonical, ':', 2)) FROM links l "
        "  JOIN objects t ON t.id = l.to_id WHERE l.from_id = o.id AND l.type = 'governs' "
        "  AND (l.valid_until IS NULL OR l.valid_until > now())) AS project "
        "FROM objects o WHERE o.type = 'Seat' AND o.status = 'active'")
    found = [{"id": r["id"], "name": r["name"][:1].upper() + r["name"][1:],
              "project": r["project"]} for r in rows if r["name"]]
    return sorted(found, key=lambda p: (str(p["project"] or "~"), str(p["name"]).lower()))


async def write(
    pool: asyncpg.Pool, text: str, *, to: str | None = None, exchange: int | None = None,
) -> tuple[bool, str]:
    """The operator writes: to one agent by its seat, or into an exchange, where it goes to
    whoever wrote last. It arrives even if that agent is not running now."""
    from src.orchestrator.home_actions import _bad, answer

    if (wrong := _bad(text)) is not None:
        return False, wrong
    if (to is None) == (exchange is None):
        return False, "Say who it is for."
    if to is not None:
        if to not in {p["id"] for p in await people(pool)}:
            return False, "There is no such agent."
        try:
            await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None, to_agent=to,
                               body=text.strip(), grade="ask")
        except ValueError as exc:
            return False, str(exc)
        return True, "Sent."
    last = await pool.fetchrow(
        "SELECT id, to_project, to_agent FROM fleet_messages "
        "WHERE (thread_id = $1 OR id = $1) AND from_agent ~ '^agent:' "
        "ORDER BY id DESC LIMIT 1", exchange)
    if last is None:
        return False, "Only a scheduled job wrote here, and it cannot read an answer."
    if last["to_project"] == OPERATOR_ADDR and last["to_agent"] is None:
        ok, said = await answer(pool, last["id"], text, more=True)  # settles the ask too
        return ok, "Sent." if ok else said
    try:
        await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None, body=text.strip(),
                           reply_to=last["id"], grade="ask")
    except ValueError as exc:
        return False, str(exc)
    return True, "Sent."


async def done(pool: asyncpg.Pool, exchanges: list[int]) -> int:
    """Mark everything still waiting on the operator in these exchanges as dealt with."""
    ids = [r["id"] for r in await pool.fetch(
        f"SELECT m.id FROM fleet_messages m WHERE coalesce(m.thread_id, m.id) = ANY($1::bigint[]) "
        f"AND {_WAITS}", exchanges)]
    if not ids:
        return 0
    got = await ack_messages(pool, OPERATOR_ADDR, ids, reader_agent=OPERATOR_ADDR)
    return len(got["settled"])
