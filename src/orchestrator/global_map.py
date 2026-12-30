"""The whole graph as one picture: a cloud per project, the agents, and who writes to whom.

Everything is counted, nothing is inferred: a thing is in the project `filing.py` says it is in, a
line between two people is the messages one sent the other, and what is not known is left out.

The counting is one read inside the database (`filing.tally`): how many things were made in each
hour or day, by project and kind, and the same for each pair of people. It is kept here as running
totals, so any span of time a page names is answered from memory. Readers share it; a minute later
the next reader still gets the kept one at once and a new one is read behind them (`renewing`, so
the page can ask again shortly). With no reader nothing runs after the first count at the start.

Projects led from one place are a system (`object_kinds.project_systems`). Its projects are always
clouds, however small; the house its lead keeps for the agents is the system's centre and no cloud
of its own; a project two systems lead is one cloud, named by both. A project that grew out of
another is named with it (`forks`), so the page can put the two side by side."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
import weakref
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import accumulate
from typing import Any

import asyncpg

from src.orchestrator import filing, messages
from src.orchestrator.conversations import keys_of
from src.orchestrator.mailbox import OPERATOR_ADDR
from src.orchestrator.object_kinds import (
    DEFINITION_KIND,
    GROUPS,
    kind_of,
    project_systems,
)

_log = logging.getLogger(__name__)

USUAL_SPAN = timedelta(days=7)
HOURLY = timedelta(days=14)     # counted by the hour this far back, by the day before that
FRESH_SECS = 60.0

# Somebody passing through leaves an agent, a few messages and the project itself. Work is what
# is left when those are taken away; a project with hardly any was a trial or never began.
PASSING = frozenset({"Agent", "Message", "SoftwareProject", "Seat", "Reference", "Person", "Type",
                     "Proposal"})
LITTLE_WORK = 10
_ENDED = frozenset({"finished", "stopped"})


@dataclass
class Series:
    """Counts by the start of their hour or day, as running totals."""
    at: list[int]
    total: list[int]
    last: float

    @classmethod
    def of(cls, at: Iterable[int], n: Iterable[int], last: float) -> Series:
        return cls(list(at), list(accumulate(n)), last)

    def until(self, stop: float) -> int:
        """How many before `stop`."""
        i = bisect_left(self.at, stop)
        return self.total[i - 1] if i else 0

    def last_until(self, stop: float) -> float | None:
        """The newest one's time; for a span that ends earlier, the start of its hour or day."""
        i = bisect_left(self.at, stop)
        if not i:
            return None
        return self.last if i == len(self.at) else float(self.at[i - 1])


@dataclass
class Counted:
    """What one read of the database gave."""
    when: datetime
    hourly_since: datetime
    projects: dict[str, dict[str, Series]]          # name -> kind -> counts
    active: set[str]                                # projects that are not retired
    unfiled: dict[str, Series]
    upkeep: dict[str, Series]
    lines: dict[tuple[str, str], Series]            # two people, sorted -> messages
    people: dict[str, dict[str, Any]]               # who can be written to, by key
    systems: list[dict[str, Any]] = field(default_factory=list)
    forks: list[list[str]] = field(default_factory=list)    # [the later project, the earlier]
    who: dict[str, str] = field(default_factory=dict)   # an agent's object id -> person
    keys: dict[str, str] = field(default_factory=dict)  # an address -> person
    # the things of no project themselves, by whether they were made for upkeep
    apart: dict[bool, list[uuid.UUID]] = field(default_factory=dict)
    # what names no project because it is meant for all of them (filing.FOR_ALL)
    for_all: dict[str, Series] = field(default_factory=dict)

    def begins(self) -> datetime:
        """The day or hour of the first thing there ever was."""
        first = min((s.at[0] for kinds in (*self.projects.values(), self.unfiled, self.upkeep,
                                    self.for_all)
                     for s in kinds.values() if s.at), default=None)
        return self.when if first is None else datetime.fromtimestamp(first, UTC)

    def back(self, days: int) -> datetime:
        """Where the last `days` begin; 0 is everything there is."""
        return max(self.begins(), self.when - timedelta(days=days)) if days else self.begins()

    def step(self, at: datetime, *, up: bool) -> datetime:
        """`at` moved to the edge of the hour or day it lies in: the smallest span counted."""
        day = at < self.hourly_since
        floor = at.replace(hour=0 if day else at.hour, minute=0, second=0, microsecond=0)
        if floor == at or not up:
            return floor
        return floor + (timedelta(days=1) if day else timedelta(hours=1))


_LINES = """
WITH mail AS (
  SELECT m.from_agent AS a, CASE WHEN m.to_agent IS NULL AND m.to_project = $1 THEN $1
                                 ELSE m.to_agent END AS b, m.created_at
  FROM fleet_messages m WHERE NOT m.event AND NOT m.multi
  UNION ALL
  SELECT m.from_agent, d.agent_id, m.created_at
  FROM fleet_messages m JOIN message_addressees d ON d.message_id = m.id
  WHERE NOT m.event AND m.multi),
steps AS (
  SELECT a, b, date_trunc(CASE WHEN created_at >= $2 THEN 'hour' ELSE 'day' END, created_at, 'UTC')
           AS at, count(*) AS n, max(created_at) AS last
  FROM mail WHERE b IS NOT NULL AND (a = $1 OR a ~ '^(agent|seat):')
    AND (b = $1 OR b ~ '^(agent|seat):') GROUP BY 1, 2, 3)
SELECT a, b, max(last) AS last, array_agg(extract(epoch FROM at)::bigint ORDER BY at) AS at,
       array_agg(n ORDER BY at) AS n
FROM steps GROUP BY 1, 2"""


_FORKS = """
SELECT DISTINCT n.canonical AS later, o.canonical AS earlier FROM links l
JOIN objects n ON n.id = l.from_id AND n.type = 'SoftwareProject'
JOIN objects o ON o.id = l.to_id AND o.type = 'SoftwareProject'
WHERE l.type = 'forked_from' AND (l.valid_until IS NULL OR l.valid_until > now()) ORDER BY 1, 2"""


# The last count of each database, for the table of what the picture does not draw
_LAST: weakref.WeakKeyDictionary[asyncpg.Pool, Counted] = weakref.WeakKeyDictionary()
_LAST_FOR = timedelta(minutes=10)


async def count(pool: asyncpg.Pool) -> Counted:
    """The one heavy read; the database does the work and answers with a few thousand numbers."""
    now = datetime.now(UTC)
    since = (now - HOURLY).replace(hour=0, minute=0, second=0, microsecond=0)
    rows, mail, reachable, systems, forks = await asyncio.gather(
        filing.tally(pool, since), pool.fetch(_LINES, OPERATOR_ADDR, since, timeout=60),
        messages.people(pool), project_systems(pool), pool.fetch(_FORKS))
    names = {r["id"]: (r["canonical"].removeprefix("repo:"), r["status"]) for r in await pool.fetch(
        "SELECT id, canonical, status FROM objects WHERE id = ANY($1::uuid[])",
        [i for i in {r["project_id"] for r in rows} if i])}
    got = Counted(now, since, {}, set(), {}, {}, {}, {p["id"]: p for p in reachable},
                  systems, [[r[k].removeprefix("repo:") for k in ("later", "earlier")]
                             for r in forks])
    for r in rows:
        if r["type"] == DEFINITION_KIND:
            continue        # what describes the kinds is counted nowhere
        one = Series.of(r["at"], r["n"], r["last"].timestamp())
        if r["project_id"] is None and r["type"] in filing.FOR_ALL:
            got.for_all[r["type"]] = one
            continue
        if r["project_id"] is None:
            (got.upkeep if r["upkeep"] else got.unfiled)[r["type"]] = one
            got.apart.setdefault(r["upkeep"], []).extend(r["ids"])
            continue
        name, status = names[r["project_id"]]
        got.projects.setdefault(name, {})[r["type"]] = one
        if status == "active":
            got.active.add(name)
    keys = got.keys = await keys_of(pool, {r[s] for r in mail for s in ("a", "b")})
    await asyncio.sleep(0)
    # every generation of a person writes from an address of its own: one line for all of them
    steps: dict[tuple[str, str], dict[int, int]] = {}
    last: dict[tuple[str, str], float] = {}
    for i, r in enumerate(mail):
        if i % 500 == 499:
            await asyncio.sleep(0)      # the server answers others in between
        a, b = sorted((keys[r["a"]], keys[r["b"]]))
        if a == b:
            continue
        line = steps.setdefault((a, b), {})
        for at, n in zip(r["at"], r["n"], strict=True):
            line[at] = line.get(at, 0) + n
        last[a, b] = max(last.get((a, b), 0.0), r["last"].timestamp())
    for i, (pair, line) in enumerate(steps.items()):
        if i % 500 == 499:
            await asyncio.sleep(0)
        ats = sorted(line)
        got.lines[pair] = Series.of(ats, [line[at] for at in ats], last[pair])
    _LAST[pool] = got
    return got


async def apart(pool: asyncpg.Pool, *, upkeep: bool) -> list[uuid.UUID]:
    """The things that belong to no project: made for upkeep, or simply filed nowhere. The same
    ones the picture counts beside itself."""
    got = _LAST.get(pool)
    if got is None or datetime.now(UTC) - got.when > _LAST_FOR:
        got = await count(pool)
    return got.apart.get(upkeep, [])


class Kept:
    """The last count, shared by every reader."""

    def __init__(self) -> None:
        self._got: Counted | None = None
        self._read_at = 0.0
        self._task: asyncio.Task[Counted] | None = None

    async def _read(self, pool: asyncpg.Pool) -> Counted:
        got = await count(pool)
        self._got, self._read_at = got, time.monotonic()
        return got

    @property
    def renewing(self) -> bool:
        """A newer count is on its way: who reads now may ask again shortly."""
        return self._task is not None and not self._task.done()

    async def get(self, pool: asyncpg.Pool) -> Counted:
        """The kept count at once, however old; only the very first reader waits."""
        age = time.monotonic() - self._read_at
        if self._got is not None and age < FRESH_SECS:
            return self._got
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._read(pool))
            self._task.add_done_callback(_say_failed)
        if self._got is not None:
            return self._got
        return await asyncio.shield(self._task)     # a reader who goes away stops nobody's count


def _say_failed(task: asyncio.Task[Counted]) -> None:
    if not task.cancelled() and task.exception() is not None:
        _log.warning("counting the graph for its map failed", exc_info=task.exception())


async def sessions_as_people(
    pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Home's sessions, each with the person it is, asked of the database once per count."""
    new = {str(s["object"]) for s in sessions if s.get("object")} - got.who.keys()
    if new:
        found = {str(r["id"]): r["canonical"] for r in await pool.fetch(
            "SELECT id, canonical FROM objects WHERE id = ANY($1::uuid[])",
            [uuid.UUID(i) for i in new])}
        keys = await keys_of(pool, set(found.values()))
        got.who.update({i: keys[c] for i, c in found.items()})
    return [{**s, "person": got.who.get(str(s.get("object")))} for s in sessions]


def _iso(at: float | None) -> str | None:
    return None if at is None else datetime.fromtimestamp(at, UTC).isoformat(timespec="seconds")


def _cloud(kinds: dict[str, Series], start: float, stop: float) -> dict[str, Any]:
    now = {k: n for k, s in kinds.items() if (n := s.until(stop))}
    lasts = [at for s in kinds.values() if (at := s.last_until(stop)) is not None]
    return {"things": sum(now.values()),
            "new": sum(s.until(stop) - s.until(start) for s in kinds.values()),
            "last": _iso(max(lasts, default=None)),
            "kinds": dict(sorted(now.items(), key=lambda k: (-k[1], k[0])))}


def _systems(
    got: Counted, start: float, stop: float,
) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    """The systems as the page needs them, the names that are only a system's centre, and the
    projects that belong to one."""
    out, centres, led = [], set(), set()
    for f in got.systems:
        head = f["head"].removeprefix("repo:") if f["head"] else None
        projects = [p.removeprefix("repo:") for p in f["projects"]]
        led.update(projects)
        one: dict[str, Any] = {"lead": f["lead"], "projects": projects,
                               "name": got.people.get(f["lead"], {}).get("name")}
        if head and f["container"]:     # else the head is one of its projects, a cloud like them
            centres.add(head)
            one["name"] = head
            one["centre"] = {"name": head, **_cloud(got.projects.get(head, {}), start, stop)}
        out.append(one)
    return out, centres - led, led


def _groups(got: Counted, stop: float) -> list[dict[str, Any]]:
    """Which kinds belong together, for the kinds there are, and how many things of each group
    there were at the end of the span, in every project and in none."""
    there: dict[str, int] = {}
    for kinds in (*got.projects.values(), got.unfiled, got.upkeep, got.for_all):
        for k, s in kinds.items():
            there[k] = there.get(k, 0) + s.until(stop)
    out = []
    for g in GROUPS:
        mine = sorted(k for k in there if kind_of(k).group == g.key)
        out.append({"key": g.key, "name": g.name, "kinds": mine, "n": sum(there[k] for k in mine)})
    return [g for g in out if g["kinds"]]


def picture(
    got: Counted, sessions: list[dict[str, Any]], since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, Any]:
    """The picture for a span of time (the last seven days when none is named). Sizes are what
    there was at its end, `new` and the lines are what came within it."""
    current = until is None or until >= got.when
    end = got.when if until is None else until
    begin = got.step(since or end - USUAL_SPAN, up=False)
    end = got.step(end, up=True)
    start, stop = begin.timestamp(), end.timestamp()

    # a session that ended is somebody here only while its window is open, as in the list
    sessions = [{**s, "state": "idle"} if s["state"] in _ENDED else s for s in sessions
                if s["state"] not in _ENDED or s.get("open")]
    systems, centres, led = _systems(got, start, stop)
    here = {str(s["project"]).lower() for s in sessions if s.get("project")}
    clouds: list[dict[str, Any]] = []
    quiet: list[dict[str, Any]] = []
    for name, kinds in got.projects.items():
        if name in centres:
            continue
        cloud = {"name": name, **_cloud(kinds, start, stop)}
        if not cloud["things"] and not current:
            continue        # it was not there yet
        # by what there is today, whatever the span: a project does not change its place in
        # the picture while somebody moves through time
        work = sum(s.total[-1] for k, s in kinds.items() if k not in PASSING)
        small = name not in got.active or work < LITTLE_WORK
        if small and name not in led and name.lower() not in here:
            quiet.append({k: cloud[k] for k in ("name", "things", "new", "last")})
        elif cloud["things"]:
            clouds.append(cloud)

    people: dict[str, dict[str, Any]] = {}
    for s in sessions if current else ():       # what an agent did at an earlier time is not known
        key = s["person"] or f"session:{s['id']}"
        people[key] = {"id": key, "name": s.get("name"), "project": s.get("project"),
                       "state": s.get("state"), "session": s["id"]}
    lines: list[list[Any]] = []
    nameless = {"lines": 0, "messages": 0}
    for (a, b), series in got.lines.items():
        n = series.until(stop) - series.until(start)
        if not n:
            continue
        if not all(k == OPERATOR_ADDR or k in people or k in got.people for k in (a, b)):
            nameless["lines"] += 1      # an agent that never had a name or a place of its own
            nameless["messages"] += n
            continue
        lines.append([a, b, n, _iso(series.last_until(stop))])
        for k in (a, b):
            if k not in people:
                known = got.people.get(k, {})
                people[k] = {"id": k, "name": known.get("name"), "project": known.get("project")}

    def by_size(cloud: dict[str, Any]) -> tuple[int, str]:
        return -cloud["things"], cloud["name"]

    return {
        "counted": got.when.isoformat(timespec="seconds"),
        "first": got.begins().isoformat(),
        "since": begin.isoformat(), "until": end.isoformat(),
        "projects": sorted(clouds, key=by_size), "quiet": sorted(quiet, key=by_size),
        "systems": systems, "forks": got.forks, "groups": _groups(got, stop),
        "unfiled": _cloud(got.unfiled, start, stop), "upkeep": _cloud(got.upkeep, start, stop),
        "agents": sorted(people.values(), key=lambda p: (str(p["project"]), str(p["name"]))),
        "lines": sorted(lines, key=lambda x: (-x[2], x[0], x[1])), "nameless": nameless}
