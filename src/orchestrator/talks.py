"""Talks: every message is read into exactly one talk, from the rows as they are stored.

Nothing is changed in the store: the stored conversation numbers are not used here. A talk is
decided by who wrote and who was written to, as people (every generation of one agent is one
person, a seat is the person that holds it):

- the same words from one person within a minute are ONE message with all its addressees
  (sent to several, or sent again to the next);
- to one person: the talk of these two, whichever projects they are in (a direct talk);
- to two named: the talk of the three (a group);
- to a project, or to three or more who are all of one project: that project's talk;
- to three or more of several projects: a group with exactly these people;
- what a program wrote, or a system notice: the notices of whom it was for.

The operator is a person like any other. Counts, last words and what waits for the operator all
come from this one reading. It is made once for every message and kept until a message is added;
a page reads only the few messages it shows. An old conversation number leads to the talk of its
newest message."""

from __future__ import annotations

import asyncio
import collections
import time
from bisect import insort
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import asyncpg

from src.orchestrator import commit_titles
from src.orchestrator.line_title import line_title
from src.orchestrator.mailbox import OPERATOR_ADDR
from src.orchestrator.messages import _WAITS, UNNAMED, Names, _first_line

# the same words from one writer this close to each other are one message
SAME_WORDS = timedelta(seconds=60)
# a reading kept this long is not looked at again to see whether a message came
KEPT_FOR = 4.0
# a group stands for this many people at most (more than that is a project)
PAGE = 40


@dataclass
class Msg:
    id: int  # its first row
    at: datetime
    last_at: datetime
    sender: str  # a person
    to: list[str]  # persons it was written to, in order
    projects: list[str]  # projects it was written to as a whole
    event: bool
    h: str
    row_ids: list[int] = field(default_factory=list)
    to_project: str | None = None  # the project a row of it was filed under
    unread: bool = False  # waits for the operator
    talk: str = ""


@dataclass
class Talk:
    key: str
    kind: str  # direct, group, project, notices
    people: list[str]
    project: str | None
    ids: list[int] = field(default_factory=list)  # its messages, by their first row, oldest first


def _program(person: str) -> bool:
    """A job or a system process: not an agent, a seat or the person."""
    return person != OPERATOR_ADDR and not person.startswith(("agent:", "seat:"))


def _pair(a: str, b: str) -> str:
    return "d:" + "|".join(sorted({a, b}))


def decide(
    m: Msg, project_of: Callable[[str], str | None]
) -> tuple[str, str, list[str], str | None]:
    """The talk a message belongs to: its key, kind, people and project."""
    heard = [p for p in dict.fromkeys(m.to) if p != m.sender]
    if m.event or _program(m.sender):
        who = heard[0] if heard else (m.projects[0] if m.projects else m.sender)
        return f"n:{who}", "notices", [who] if heard else [], m.projects[0] if m.projects else None
    if m.projects and not heard:
        return f"p:{m.projects[0]}", "project", [], m.projects[0]
    if len(heard) == 1:
        return _pair(m.sender, heard[0]), "direct", sorted({m.sender, heard[0]}), None
    if len(heard) == 2:
        people = sorted({m.sender, *heard})
        return "g:" + "|".join(people), "group", people, None
    if len(heard) >= 3:
        homes = {project_of(p) or m.to_project for p in heard}
        if len(homes) == 1 and (home := next(iter(homes))) and home != OPERATOR_ADDR:
            return f"p:{home}", "project", [], home
        people = sorted({m.sender, *heard})
        return "g:" + "|".join(people), "group", people, None
    # nobody but the writer: it stands by itself
    return _pair(m.sender, m.sender), "direct", [m.sender], None


class Builder:
    """Messages added oldest first, each into its talk. Adding more later costs only the new ones
    (the same words within a minute look back one minute, and a message may move to the talk of
    more people when one more addressee joins it)."""

    def __init__(self, project_of: Callable[[str], str | None]) -> None:
        self.project_of = project_of
        self.msgs: dict[int, Msg] = {}
        self.talks: dict[str, Talk] = {}
        self.recent: dict[tuple[str, str], Msg] = {}
        self.of_row: dict[int, int] = {}  # a row: the first row of the message it is part of

    def _place(self, m: Msg) -> None:
        key, kind, people, project = decide(m, self.project_of)
        if m.talk == key:
            return
        if m.talk:
            self.talks[m.talk].ids.remove(m.id)
        m.talk = key
        t = self.talks.get(key)
        if t is None:
            t = self.talks[key] = Talk(key=key, kind=kind, people=people, project=project)
        insort(t.ids, m.id)

    def feed(
        self,
        rows: list[Any],
        added: dict[int, list[str]],
        person: Callable[[str], str],
        unread: set[int],
    ) -> None:
        for r in rows:
            sender = person(r["from_agent"])
            to: list[str] = []
            projects: list[str] = []
            if r["multi"] and r["id"] in added:
                to = [person(a) for a in added[r["id"]]]
            if r["to_agent"]:
                to = [person(r["to_agent"]), *to]
            elif r["to_project"] == OPERATOR_ADDR:
                to = [OPERATOR_ADDR]
            elif r["to_project"]:
                projects = [r["to_project"]]
            prev = self.recent.get((sender, r["h"]))
            if (
                prev is not None
                and r["created_at"] - prev.last_at < SAME_WORDS
                and prev.event == r["event"]
            ):
                prev.to = list(dict.fromkeys([*prev.to, *to]))
                prev.projects = list(dict.fromkeys([*prev.projects, *projects]))
                prev.row_ids.append(r["id"])
                self.of_row[r["id"]] = prev.id
                prev.last_at = r["created_at"]
                prev.unread = prev.unread or r["id"] in unread
                self._place(prev)
                continue
            m = Msg(
                id=r["id"],
                at=r["created_at"],
                last_at=r["created_at"],
                sender=sender,
                to=list(dict.fromkeys(to)),
                projects=projects,
                event=bool(r["event"]),
                h=r["h"],
                row_ids=[r["id"]],
                to_project=r["to_project"],
                unread=r["id"] in unread,
            )
            self.msgs[m.id] = m
            self.of_row[m.id] = m.id
            self.recent[(sender, r["h"])] = m
            self._place(m)


def build(
    rows: list[Any],
    added: dict[int, list[str]],
    person: Callable[[str], str],
    project_of: Callable[[str], str | None],
    unread: set[int],
) -> tuple[dict[int, Msg], dict[str, Talk]]:
    """Every message into its talk. `rows` oldest first, with `id from_agent to_agent to_project
    multi created_at event h`; `added` the further addressees of a row that names several."""
    b = Builder(project_of)
    b.feed(rows, added, person, unread)
    return b.msgs, b.talks


# ── the reading from the store ────────────────────────────────────────────────────────────────

# a reading is made new from all the mail this often; between, only the new mail is added
FULL_EVERY = 600.0
NAMELESS = "agent:nameless"


class _Reading:
    def __init__(self, pool: Any) -> None:
        self.pool = pool  # kept, so the number of the pool is never given to another
        self.at = float("-inf")
        self.full_at = float("-inf")
        self.top = 0
        self.n = 0
        self.builder: Builder | None = None
        self.msgs: dict[int, Msg] = {}
        self.talks: dict[str, Talk] = {}
        self.of_row: dict[int, int] = {}
        self.who: dict[str, str] = {}  # an address: the person it is
        self.canon: dict[str, str] = {}  # a person: the one that all of the same name stand for
        self.info: dict[
            str, tuple[str, str]
        ] = {}  # such a one: its name and the project it lives in
        self.by_name: dict[str, set[str]] = {}
        self.rep: dict[str, str] = {}  # such a one: the person that spoke last, to write to
        self.lives: dict[str, str] = {}  # a person: the project
        self.lock = asyncio.Lock()
        self.took = 0.0
        self.hot: set[int] = set()


_kept: dict[int, _Reading] = {}


def _state(pool: Any) -> _Reading:
    got = _kept.get(id(pool))
    if got is None or got.pool is not pool:
        got = _kept[id(pool)] = _Reading(pool)
    return got


async def _unread(pool: asyncpg.Pool) -> set[int]:
    return {
        r["id"]
        for r in await pool.fetch(
            f"SELECT m.id FROM fleet_messages m WHERE {_WAITS} AND NOT m.event"
        )
    }


async def reading(pool: asyncpg.Pool, names: Names) -> _Reading:
    """The reading of every message, extended when messages were added, and for what waits for
    the operator always fresh."""
    st = _state(pool)
    if time.monotonic() - st.at > KEPT_FOR:
        async with st.lock:
            if time.monotonic() - st.at > KEPT_FOR:
                await names.load(pool)
                await _make(pool, names, st)
                st.at = time.monotonic()
    hot = {mid for rid in await _unread(pool) if (mid := st.of_row.get(rid)) is not None}
    for mid in st.hot - hot:
        st.msgs[mid].unread = False
    for mid in hot:
        st.msgs[mid].unread = True
    st.hot = hot
    return st


async def _make(pool: asyncpg.Pool, names: Names, st: _Reading) -> None:
    from src.orchestrator.conversations import keys_of

    began = time.monotonic()
    mark = await pool.fetchrow("SELECT max(id) AS top, count(*) AS n FROM fleet_messages")
    top, total = mark["top"] or 0, mark["n"]
    full = (
        st.builder is None
        or began - st.full_at > FULL_EVERY
        or total
        != st.n + await pool.fetchval("SELECT count(*) FROM fleet_messages WHERE id > $1", st.top)
        or top < st.top
    )
    if not full and top == st.top:
        return
    since = 0 if full else st.top
    rows = [
        dict(r)
        for r in await pool.fetch(
            "SELECT id, from_agent, to_agent, to_project, multi, created_at, event, "
            "left(md5(body), 12) AS h FROM fleet_messages WHERE id > $1 ORDER BY id",
            since,
        )
    ]
    added: dict[int, list[str]] = {}
    for r in await pool.fetch(
        "SELECT message_id, agent_id FROM message_addressees WHERE message_id > $1 "
        "ORDER BY message_id",
        since,
    ):
        added.setdefault(r["message_id"], []).append(r["agent_id"])
    if full:
        st.who, st.canon, st.info, st.by_name, st.rep = {}, {}, {}, {}, {}
    every = {r["from_agent"] for r in rows} | {r["to_agent"] for r in rows if r["to_agent"]}
    every |= {a for v in added.values() for a in v}
    fresh = {a for a in every if a not in st.who}
    if fresh:
        st.who.update(await keys_of(pool, fresh))
    home: dict[str, str] = {}
    for r in await pool.fetch(
        "SELECT DISTINCT ON (agent_id) agent_id, project FROM agent_mounts "
        "WHERE agent_id LIKE 'agent:%' ORDER BY agent_id, last_seen DESC"
    ):
        home[r["agent_id"]] = r["project"]
    for a, k in st.who.items():  # the project of a person: where one of its agents is mounted
        if a in home:
            st.lives.setdefault(k, home[a])

    def person(a: str) -> str:
        p = st.who.get(a, a)
        if not p.startswith(("agent:", "seat:")):
            return p
        got = st.canon.get(p)
        if got is None:
            name = names.of(p)
            if name == UNNAMED or name.startswith("An unnamed"):
                got = NAMELESS
                st.info[got] = ("", "")
            else:
                proj = st.lives.get(p, "")
                got = f"agent:{name}~{proj}"
                st.info[got] = (name, proj)
                st.by_name.setdefault(name, set()).add(proj)
            st.canon[p] = got
        st.rep[got] = p  # the last to speak is the one to write to
        return got

    def project_of(p: str) -> str | None:
        return st.info.get(p, ("", ""))[1] or None

    unread = await _unread(pool)
    if full:
        st.builder = Builder(project_of)
    assert st.builder is not None
    await asyncio.to_thread(st.builder.feed, rows, added, person, unread)
    st.msgs, st.talks = st.builder.msgs, st.builder.talks
    st.of_row = st.builder.of_row
    st.top, st.n = top, total
    if full:
        st.full_at = began
    st.took = time.monotonic() - began


# ── what a page shows ─────────────────────────────────────────────────────────────────────────


def _show(st: _Reading, p: str) -> str:
    """A person in words: the name, with the project behind it where one name lives in several."""
    if p == OPERATOR_ADDR:
        return "You"
    if p == NAMELESS:
        return "Agents without a name"
    name, proj = st.info.get(p, ("", ""))
    if not name:
        return p.split(":", 1)[-1].replace("_", " ").capitalize()
    return f"{name} ({proj})" if proj and len(st.by_name.get(name, ())) > 1 else name


def _people_names(st: _Reading, people: list[str]) -> list[str]:
    return list(dict.fromkeys(_show(st, p) for p in people))


def title_of(st: _Reading, t: Talk) -> str:
    if t.kind == "project":
        return t.project or ""
    if t.kind == "notices":
        who = [p for p in t.people if p != OPERATOR_ADDR]
        return "Notices to " + _show(st, who[0]) if who else f"Notices, {t.project or 'the system'}"
    if len(t.people) == 1 and t.kind == "direct" and t.people[0] != OPERATOR_ADDR:
        return "Notes of " + _show(st, t.people[0])  # one person's words to their own other lines
    others = [p for p in t.people if p != OPERATOR_ADDR] or t.people
    called = sorted(_people_names(st, others))
    if len(called) <= 1:
        return called[0] if called else ""
    return ", ".join(called[:-1]) + " and " + called[-1]


def _includes(st: _Reading, t: Talk, agent: str | None, project: str | None) -> bool:
    if agent and agent not in t.people:
        return False
    if project:
        if t.project == project:
            return True
        return any(st.info.get(a, ("", ""))[1] == project for a in t.people)
    return True


async def list_talks(
    pool: asyncpg.Pool,
    names: Names,
    *,
    agent: str | None = None,
    project: str | None = None,
    notices: bool = False,
    limit: int = 300,
) -> dict[str, Any]:
    """The talks, newest first, each with its people, its last words, its count and what waits
    for the operator in it. What the system wrote stands apart: only with `notices`."""
    st = await reading(pool, names)
    who = st.canon.get(st.who.get(agent or "", agent or ""), agent) if agent else None
    chosen = [
        t
        for t in st.talks.values()
        if t.ids and (t.kind == "notices") == notices and _includes(st, t, who, project)
    ]
    chosen.sort(key=lambda t: -st.msgs[t.ids[-1]].last_at.timestamp())
    chosen = chosen[:limit]
    # the last words: from the newest message that is not a notice, else the newest
    lasts: dict[str, int] = {}
    for t in chosen:
        spoken = [i for i in reversed(t.ids) if not st.msgs[i].event]
        lasts[t.key] = spoken[0] if spoken else t.ids[-1]
    bodies = {
        r["id"]: r
        for r in await pool.fetch(
            "SELECT id, body, headline FROM fleet_messages WHERE id = ANY($1::bigint[])",
            list(lasts.values()),
        )
    }
    # beside the loop: three hundred first lines and titles kept everybody waiting for a second
    said = await asyncio.to_thread(lambda: {
        i: (_first_line(b["body"]), line_title(b["body"], b["headline"]))
        for i, b in bodies.items()})
    items = []
    for t in chosen:
        last = st.msgs[lasts[t.key]]
        text, line = said.get(last.id, ("", ""))
        people = _people_names(st, [p for p in t.people if p != OPERATOR_ADDR])
        n_unread = sum(1 for i in t.ids if st.msgs[i].unread)
        items.append(
            {
                "id": t.key,
                "kind": t.kind,
                "title": title_of(st, t),
                "project": t.project,
                "people": people if t.kind in ("direct", "group") else [],
                "with_you": OPERATOR_ADDR in t.people,
                "last": {
                    "from": _show(st, last.sender),
                    "text": text,
                    "line": line,
                    "at": last.at.isoformat(),
                    "event": last.event,
                },
                "count": len(t.ids),
                "unread_for_you": n_unread,
                "waiting": [],
                "state": "open",
            }
        )
    seen = collections.Counter(str(i["title"]).lower() for i in items)
    for i in items:  # a project named as a person is told apart; no title stands twice
        if seen[str(i["title"]).lower()] > 1 and i["kind"] == "project":
            i["title"] = f"{i['title']} (project)"
    return {"items": items, "older": None, "took": round(st.took, 3)}


async def unread_count(pool: asyncpg.Pool, names: Names | None = None) -> int:
    """What waits for the operator, over all talks: the one number."""
    st = await reading(pool, names or Names())
    return sum(1 for m in st.msgs.values() if m.unread)


async def resolve_key(pool: asyncpg.Pool, names: Names, given: str) -> str | None:
    """A talk's key; or the number of an old conversation, which leads to the talk of its newest
    message."""
    st = await reading(pool, names)
    if given in st.talks:
        return given
    if given.isdigit():
        from src.orchestrator.conversation_reads import kcte

        cte, args = await kcte(pool, [int(given)])
        top = await pool.fetchval(
            f"{cte} SELECT max(id) FROM k WHERE cid = ($1::bigint[])[1]", *args
        )
        if top is None:
            return None
        mid = st.of_row.get(top)
        return st.msgs[mid].talk if mid is not None else None
    return None


async def read_talk(
    pool: asyncpg.Pool,
    names: Names,
    key: str,
    *,
    before: int | None = None,
    limit: int = PAGE,
) -> dict[str, Any] | None:
    """One talk, oldest message first, the newest `limit` before the message `before`."""
    limit = max(1, min(limit, 100))
    got = await resolve_key(pool, names, key)
    if got is None:
        return None
    st = await reading(pool, names)
    t = st.talks[got]
    ids = [i for i in t.ids if before is None or i < before]
    page = ids[-limit:]
    rows = {
        r["id"]: r
        for r in await pool.fetch(
            "SELECT id, body, headline, grade, reply_to, thread_id FROM fleet_messages "
            "WHERE id = ANY($1::bigint[])",
            page,
        )
    }
    answered = {
        r["reply_to"]
        for r in await pool.fetch(
            "SELECT DISTINCT reply_to FROM fleet_messages WHERE reply_to = ANY($1::bigint[])", page
        )
    }
    commits = await commit_titles.titles_of(
        commit_titles.hashes_in([r["body"] for r in rows.values()])
    )
    who = frozenset(n.lower() for n in _people_names(st, t.people))
    items = []
    for i in page:
        m, r = st.msgs[i], rows.get(i)
        if r is None:
            continue
        mine = m.sender == OPERATOR_ADDR
        to = [_show(st, p) for p in m.to if p != m.sender] or [
            f"Everyone in {p}" for p in m.projects
        ]
        items.append(
            {
                "id": i,
                "from": _show(st, m.sender),
                "to": to,
                "text": r["body"],
                **({"headline": r["headline"]} if r["headline"] else {}),
                "line": line_title(r["body"], r["headline"], names=who, commits=commits),
                "at": m.at.isoformat(),
                "ask": r["grade"] == "ask",
                "event": m.event,
                "you": mine,
                "reply_to": st.of_row.get(r["reply_to"], r["reply_to"]) if r["reply_to"] else None,
                "thread": r["thread_id"] or i,
                "answered": i in answered,
                **({"program": True} if _program(m.sender) else {}),
            }
        )
    return {
        "id": got,
        **({"merged_from": key} if got != key else {}),
        "kind": t.kind,
        "title": title_of(st, t),
        "project": t.project,
        "people": _people_names(st, [p for p in t.people if p != OPERATOR_ADDR]),
        "items": items,
        "older": page[0] if len(ids) > limit and page else None,
    }


async def write_talk(
    pool: asyncpg.Pool, names: Names, key: str, text: str
) -> tuple[bool, str, dict[str, Any]]:
    """The operator writes into a talk: to the people of a direct talk or a group, to everyone of
    a project in its talk. What these people waited to hear from the operator is then dealt with."""
    from src.orchestrator import conversation_writes as cw
    from src.orchestrator.agents import lineage_head
    from src.orchestrator.home_actions import _bad
    from src.orchestrator.mailbox import ack_messages, send_message

    if (wrong := _bad(text)) is not None:
        return False, wrong, {}
    got = await resolve_key(pool, names, key)
    if got is None:
        return False, "There is no such talk.", {}
    st = await reading(pool, names)
    t = st.talks[got]
    if t.kind == "notices":
        return False, "A notice of the system is not answered here.", {}
    told: set[str] | None
    if t.kind == "project":
        ok, detail, _cid, more = await cw.start(
            pool, "", [], text, t.project, everyone=True, names=names
        )
        told = None
    else:
        addresses: list[str] = []
        for p in t.people:
            if p == OPERATOR_ADDR or p == NAMELESS:
                continue
            at = st.rep.get(p, p)
            addresses.append(
                at
                if at.startswith("seat:") or not at.startswith("agent:")
                else await lineage_head(pool, at)
            )
        if not addresses:
            return False, "Nobody is in this talk to read it.", {}
        try:
            await send_message(
                pool,
                from_agent=OPERATOR_ADDR,
                from_project=None,
                body=text.strip(),
                grade="ask",
                people=addresses,
            )
        except ValueError as exc:
            return False, "That could not be sent: " + str(exc).split(",")[0] + ".", {}
        ok, detail, more = True, "Sent.", {"told": ", ".join(_people_names(st, t.people))}
        told = {p for p in t.people if p != OPERATOR_ADDR}
    if ok:
        st.at = float("-inf")  # read again, with the new words in it
        fresh = await reading(pool, names)
        ids = [
            rid
            for i in fresh.talks.get(got, t).ids
            if fresh.msgs[i].unread
            and (
                told is None
                or fresh.msgs[i].sender in told
                or not fresh.msgs[i].sender.startswith("agent:")
            )
            for rid in fresh.msgs[i].row_ids
        ]
        if ids:
            await ack_messages(pool, OPERATOR_ADDR, ids, reader_agent=OPERATOR_ADDR)
    return ok, detail, more
