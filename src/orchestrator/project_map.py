"""The inside of one project as a picture: who works in it, and what each of them made lately.

Everything comes from what the graph states. A thing is in the project `filing.py` says it is in.
Who made it is a link that says so, the sender kept with the message, or else who wrote the thing
into the graph; where that was a program, the thing stands apart as nobody's. Lines between two
things are the links somebody made on purpose (`SURE`); what was only found alike is never read.

Nothing is left out in silence: the answer says how many things the project holds in all, and how
many of the span it could not carry (`left_out`), which is none until a span holds `MOST`."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from src.ontology.labels import fetch_label_props, resolve_label
from src.orchestrator.conversations import keys_of
from src.orchestrator.filing import projects_of
from src.orchestrator.global_map import Counted
from src.orchestrator.mailbox import OPERATOR_ADDR
from src.orchestrator.object_kinds import DEFINITION_KIND, GROUPS, kind_of

_log = logging.getLogger(__name__)

USUAL_DAYS = 4
MOST = 20_000
FRESH_SECS = 20.0       # a kept picture is given as it is for this long,
KEPT_SECS = 600.0       # and for this long while a new one is read behind the reader
KEPT_SPANS = 12
FILED_SECS = 900.0
FILED_MOST = 60_000
TITLE = 110
NOBODY = "nobody"           # made by a program, or not known by whom
_OPERATOR = frozenset({"operator", "analyst:operator", "console"})
NAMELESS = "nameless"       # agents that never had a name or a place of their own

# who or where, not what was made: agents are the middles of the picture, the rest is its frame
_APART = ("SoftwareProject", "Proposal", "Worktree", DEFINITION_KIND)
_MADE_BY = ("sent_by", "recorded_by", "committed_by")
SURE = ("replies_to", "answers", "decided_in", "resolved_by", "supersedes", "implements",
        "narrows", "rediscovers", "grounded_by", "noted_in", "cites", "witnesses", "refuted_by")

_THINGS = """
SELECT o.id, o.type, o.canonical, CASE WHEN c.authored ~ '^\\d{4}-\\d\\d-\\d\\dT'
    THEN c.authored::timestamptz ELSE o.created_at END AS at,
  CASE WHEN m.event THEN NULL ELSE coalesce(m.from_agent, b.canonical, e.actor) END AS maker,
  c.subject
FROM objects o
LEFT JOIN fleet_messages m ON m.id = CASE WHEN o.type = 'Message'
  AND o.canonical ~ '^message:\\d{1,18}$' THEN substr(o.canonical, 9)::bigint END
LEFT JOIN LATERAL (SELECT t.canonical FROM links l JOIN objects t ON t.id = l.to_id
  WHERE l.from_id = o.id AND l.type = ANY($2::text[]) ORDER BY l.id LIMIT 1) b ON true
LEFT JOIN LATERAL (SELECT v.actor FROM object_events v
  WHERE v.object_id = o.id AND v.event_type = 'create' ORDER BY v.id LIMIT 1) e ON true
LEFT JOIN LATERAL (SELECT
    max(a.value #>> '{}') FILTER (WHERE a.name = 'subject') AS subject,
    max(a.value #>> '{}') FILTER (WHERE a.name = 'authored_date') AS authored
  FROM current_assertions a WHERE o.type = 'Commit' AND a.object_id = o.id
    AND a.name IN ('subject', 'authored_date')) c ON true
WHERE o.id = ANY($1::uuid[])"""

_LINKS = """
SELECT DISTINCT from_id, to_id, type FROM links
WHERE from_id = ANY($1::uuid[]) AND to_id = ANY($1::uuid[]) AND from_id <> to_id
  AND type = ANY($2::text[]) AND (valid_until IS NULL OR valid_until > now())"""


def _short(words: str) -> str:
    """The first line, cut between two words."""
    line = next((s.strip() for s in words.splitlines() if s.strip()), "")
    if len(line) <= TITLE:
        return line
    cut = line.rfind(" ", 0, TITLE)
    return line[:cut if cut > 0 else TITLE].rstrip() + "…"


class Filed:
    """Which project each recent thing is in, as `filing.py` says, asked once per thing: that is
    the slow part of a picture and hardly ever changes. All of it is asked again after a while."""

    def __init__(self) -> None:
        self._of: dict[uuid.UUID, uuid.UUID | None] = {}
        self._since = 0.0
        self._task: asyncio.Task[Any] | None = None

    async def mine(
        self, pool: asyncpg.Pool, project: uuid.UUID | None, since: datetime,
    ) -> tuple[list[uuid.UUID], dict[str, int]]:
        """What was written into the graph since then and is filed to this project; and how many
        people and the like came besides."""
        rows = await pool.fetch(
            "SELECT id, type FROM objects WHERE created_at >= $1 "
            "AND status NOT IN ('archived','merged','retired') AND NOT type = ANY($2::text[])",
            since, list(_APART))
        if time.monotonic() - self._since > FILED_SECS or len(self._of) > FILED_MOST:
            self._of, self._since = {}, time.monotonic()
        filed = self._of
        if new := [r["id"] for r in rows if r["id"] not in filed]:
            found = await projects_of(pool, new)
            filed.update({i: found.get(i) for i in new})
        things: list[uuid.UUID] = []
        people: dict[str, int] = {}
        for i, r in enumerate(rows):
            if i % 3000 == 2999:
                await asyncio.sleep(0)
            if project is None or filed[r["id"]] != project:
                continue
            if kind_of(r["type"]).group == "people":
                people[r["type"]] = people.get(r["type"], 0) + 1
            else:
                things.append(r["id"])
        return things, people

    def warm(self, pool: asyncpg.Pool) -> None:
        """Somebody looks at all projects: the one they press next should not wait for this."""
        fresh = time.monotonic() - self._since <= FILED_SECS and self._of
        if not fresh and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(
                self.mine(pool, None, datetime.now(UTC) - timedelta(days=USUAL_DAYS)))
            self._task.add_done_callback(_say_failed)


def _say_failed(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        _log.warning("reading for a project's map failed", exc_info=task.exception())


async def inside(
    pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]], name: str, days: int,
    filed: Filed | None = None,
) -> dict[str, Any] | None:
    """The picture of one project over the last `days`, or None where there is no such project.
    `sessions` are Home's, each with its person (`global_map.sessions_as_people`)."""
    project = await pool.fetchval(
        "SELECT id FROM objects WHERE type = 'SoftwareProject' AND canonical = 'repo:' || $1", name)
    if project is None:
        return None
    now = datetime.now(UTC)
    since = now - timedelta(days=days)
    ids, people = await (filed or Filed()).mine(pool, project, since)
    rows, props = await asyncio.gather(
        pool.fetch(_THINGS, ids, list(_MADE_BY), timeout=60), fetch_label_props(pool, ids))
    # a commit brought in late was made when it was made, not when the graph heard of it
    rows = sorted((r for r in rows if r["at"] >= since),
                  key=lambda r: (r["at"], r["canonical"]), reverse=True)
    left_out = max(0, len(rows) - MOST)
    rows = rows[:MOST]
    links = await pool.fetch(_LINKS, [r["id"] for r in rows], list(SURE), timeout=60)

    keys = got.keys
    if new := {r["maker"] for r in rows if r["maker"]} - keys.keys():
        keys.update(await keys_of(pool, new))
    here = {s["person"]: s for s in sessions if s.get("person")}

    def who(maker: str | None) -> str:
        key = OPERATOR_ADDR if maker in _OPERATOR else keys.get(maker or "", "")
        if key == OPERATOR_ADDR or key in here or key in got.people:
            return key
        return NAMELESS if key.startswith(("agent:", "seat:")) else NOBODY

    kinds: dict[str, int] = {}
    makers: dict[str, int] = {}
    place: dict[uuid.UUID, int] = {}
    things: list[list[Any]] = []
    for i, r in enumerate(rows):
        if i % 500 == 499:
            await asyncio.sleep(0)      # the server answers others in between
        label = r["subject"] or resolve_label(
            r["type"], props.get(r["id"], {}), r["canonical"]).label
        place[r["id"]] = i
        things.append([r["canonical"], kinds.setdefault(r["type"], len(kinds)),
                       int(r["at"].timestamp()), makers.setdefault(who(r["maker"]), len(makers)),
                       _short(label)])

    low = name.lower()
    for s in sessions:                  # at work here, with nothing made in the span yet
        if s.get("person") and str(s.get("project") or "").lower() == low \
                and s["state"] not in ("finished", "stopped"):
            makers.setdefault(s["person"], len(makers))
    start, lines = since.timestamp(), []
    for (a, b), series in got.lines.items():
        if a in makers and b in makers and (
                n := series.until(now.timestamp() + 3600) - series.until(start)):
            lines.append([a, b, n])
    agents = []
    for key in makers:
        s, known = here.get(key, {}), got.people.get(key, {})
        agents.append({"id": key, "name": s.get("name") or known.get("name"),
                       "state": s.get("state"), "session": s.get("id"),
                       "project": s.get("project") or known.get("project")})
    return {
        "project": name, "days": days, "since": since.isoformat(timespec="seconds"),
        "until": now.isoformat(timespec="seconds"),
        "all": sum(x.total[-1] for x in got.projects.get(name, {}).values()),
        "people": people, "left_out": left_out, "agents": agents,
        "kinds": [{"type": t, "name": kind_of(t).plural, "group": kind_of(t).group} for t in kinds],
        "groups": [{"key": g.key, "name": g.name} for g in GROUPS],
        "things": things, "lines": lines,
        "links": [[place[r["from_id"]], place[r["to_id"]], r["type"]] for r in links]}


class Insides:
    """The last few pictures as the text that is sent, so several windows and a return to a
    project cost no waiting: a kept one is given at once and read anew behind the reader."""

    def __init__(self) -> None:
        self.filed = Filed()
        self._kept: dict[tuple[str, int], tuple[float, bytes]] = {}
        self._reading: dict[tuple[str, int], asyncio.Task[bytes | None]] = {}

    async def get(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]], name: str,
        days: int,
    ) -> bytes | None:
        key = (name, days)
        at, text = self._kept.get(key, (0.0, None))
        age = time.monotonic() - at
        if text is not None and age < FRESH_SECS:
            return text
        task = self._reading.get(key)
        if task is None:
            task = self._reading[key] = asyncio.create_task(self._read(pool, got, sessions, key))
            task.add_done_callback(lambda _t: self._reading.pop(key, None))
            task.add_done_callback(_say_failed)
        if text is not None and age < KEPT_SECS:
            return text
        return await asyncio.shield(task)

    async def _read(
        self, pool: asyncpg.Pool, got: Counted, sessions: list[dict[str, Any]],
        key: tuple[str, int],
    ) -> bytes | None:
        out = await inside(pool, got, sessions, *key, self.filed)
        self._kept.pop(key, None)
        if out is None:
            return None
        text = await asyncio.to_thread(
            lambda: json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode())
        self._kept[key] = (time.monotonic(), text)
        while len(self._kept) > KEPT_SPANS:
            del self._kept[next(iter(self._kept))]
        return text
