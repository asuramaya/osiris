"""Everything that needs the operator, across all projects, once each.

Home and Work each answered a different question and said a different number. Home: what is
waiting right now (a running agent that needs an answer, a request mailed to the operator in the
last few days, a failed job, a seat nobody uses). Work: every open thread the operator owns (a
duty that says it is waiting on them, and the many that are theirs only by default). This puts
the two in one list. Each entry says where it came from, a plain title, the project, who asks,
since when, and which acts it allows; entries that say the same thing are joined into one.
Read only."""
from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from src.orchestrator.line_title import line_title
from src.orchestrator.mailbox import _is_automated

# how each source is answered: the acts an entry allows go to the route that source already has
VIA = {"session": "/home/send", "request": "/home/answer", "thread": "/work/act"}


def _key(title: str) -> str:
    return re.sub(r"\W+", " ", str(title).lower()).strip()[:60]


def _project_of(item: dict[str, Any]) -> str:
    return str(item.get("project") or "")


def _plain_of(item: dict[str, Any]) -> str:
    return plain_title(item["title"], _project_of(item))


def plain_title(title: str, project: str = "") -> str:
    """A title in plain words: its first whole thought, nothing in front of it (line_title.py)."""
    return line_title(title, limit=140, owed_here=True,
                      names=frozenset({project.lower()} if project else ())) or str(title)


def _home_acts(item: dict[str, Any]) -> list[str]:
    """What can be done about a Home item. A failed job or a seat problem has no reply box: the
    command to read the log, or the session to open, is the thing to do."""
    acts = list(item.get("can") or [])
    if item["kind"] == "failure" and item.get("command"):
        acts.append("copy_command")
    if item["kind"] == "seat" and (item.get("session") or item.get("command")):
        acts.append("open_conversation")
    return acts


def from_home(item: dict[str, Any]) -> dict[str, Any]:
    kind = {"session": "session", "request": "request"}.get(item["kind"], item["kind"])
    return {"source": kind, "id": str(item.get("id") or ""), "title": _plain_of(item),
            "text": item.get("text") or "", "project": item.get("project"),
            "who": item.get("from") or item.get("name"), "since": item.get("at"),
            "headline": item.get("headline"),
            "automatic": kind == "request" and _is_automated(str(item.get("from") or "")),
            "label": item.get("label"), "acts": _home_acts(item),
            "via": VIA.get(kind), "session": item.get("session"),
            "command": item.get("command")}


def from_work(item: dict[str, Any]) -> dict[str, Any]:
    return {"source": "thread", "id": item["id"], "title": _plain_of(item),
            "text": "", "project": item.get("project"), "who": item.get("who"),
            "since": item.get("opened"), "touched": item.get("touched"),
            "label": "Waiting on you" if "waiting on you" in str(item.get("why", "")) else "Yours",
            "headline": item.get("headline"), "automatic": bool(item.get("automatic")),
            "acts": list(item.get("can") or []), "via": VIA["thread"],
            "default_owner": "waiting on you" not in str(item.get("why", ""))}


def join(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries that say the same thing become one, the first kept and the others named in `also`."""
    seen: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for e in entries:
        k = _key(e["title"])
        if k and k in seen:
            seen[k].setdefault("also", []).append(
                {"source": e["source"], "id": e["id"], "acts": e["acts"]})
            seen[k]["acts"] = sorted(set(seen[k]["acts"]) | set(e["acts"]))
            seen[k]["headline"] = seen[k].get("headline") or e.get("headline")
            seen[k]["automatic"] = bool(seen[k].get("automatic") and e.get("automatic"))
            continue
        seen[k] = e
        out.append(e)
    return out


async def _job_of_agents(pool: asyncpg.Pool, senders: list[str]) -> dict[str, str]:
    """{agent id as mailed: session (job) id}, matching the sender's lineage: a request is mailed
    by `agent:f84d55be-xxiii` and the session mounted as another generation of the same agent."""
    from src.orchestrator.agents import _generation

    if not senders:
        return {}
    jobs: dict[str, str] = {}
    for r in await pool.fetch(
            "SELECT job_dir, agent_id FROM agent_mounts WHERE job_dir LIKE '%/.claude/jobs/%' "
            "ORDER BY last_seen"):
        if r["agent_id"]:
            jobs[_generation(r["agent_id"])[0]] = str(r["job_dir"]).rsplit("/", 1)[-1]
    return {x: jobs[_generation(x)[0]] for x in senders if _generation(x)[0] in jobs}


def _one_per_asker(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An agent that waits at its prompt and also mailed its question is one question, not two:
    the mail joins the agent's own line (named in `also`, so putting it off or handing it back
    takes both)."""
    waiting = {str(e["id"]): e for e in entries if e["source"] == "session"}
    out: list[dict[str, Any]] = []
    for e in entries:
        host = waiting.get(str(e.get("session"))) if e["source"] == "request" else None
        if host is None:
            out.append(e)
            continue
        host.setdefault("also", []).append(
            {"source": e["source"], "id": e["id"], "acts": e["acts"]})
        host["acts"] = sorted(set(host["acts"]) | set(e["acts"]))
        host["headline"] = host.get("headline") or e.get("headline")
        host["automatic"] = bool(host.get("automatic") and e.get("automatic"))
    return out


async def read_needs(
    pool: asyncpg.Pool, *,
    home: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    work: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    children: bool = True,
) -> dict[str, Any]:
    """`items` (newest first), and `made_of`: how many came from each source, so a count can be
    explained (Home's few live prompts, Work's many open threads)."""
    from src.orchestrator.home import read_home
    from src.orchestrator.work import read_work

    got_home = await (home or read_home)(pool)
    got_work = await (work or read_work)(pool, pile="yours", limit=500)
    entries = [from_home(i) for i in got_home.get("needs_you", [])] + \
        [from_work(i) for i in got_work.get("items", [])]
    joined = join(entries)
    # a request mailed by an agent is a flag on that agent's row too
    senders = [str(e["who"]) for e in joined if e["source"] == "request" and
               str(e.get("who") or "").startswith("agent:")]
    jobs = await _job_of_agents(pool, senders)
    for e in joined:
        if e["source"] == "request" and not e.get("session") and str(e.get("who")) in jobs:
            e["session"] = jobs[str(e["who"])]
    joined = _one_per_asker(joined)
    joined.sort(key=lambda e: str(e.get("since") or ""), reverse=True)
    duplicates = len(entries) - len(joined)
    # what the operator put off leaves the list and every count; it returns by itself
    from src.orchestrator import decide, later

    state = await later.read_state(pool) if pool is not None else {}
    now = datetime.now(UTC)
    joined, put_off = later.apply(joined, state, now)
    for e in joined:                      # the page offers You decide only where it may
        why = decide.refusal(e)
        e["decide"] = {"ok": why is None, "why": why}
    folded_rows = await _suggestion_rows(
        pool, state, now, put_off, children) if pool is not None else []
    for e in folded_rows:                 # one row each, last, so they never drown the questions
        e["decide"] = {"ok": False, "why": "These are the miner's and the matcher's, not an "
                                           "agent's question."}
        e |= {"headline": None, "automatic": True}
        joined.append(e)
    sources = Counter(e["source"] for e in joined if not e.get("automatic"))
    folded = Counter(e["source"] for e in folded_rows)
    flags = Counter(str(e["session"]) for e in joined
                    if e.get("session") and not e.get("default_owner") and not e.get("automatic"))
    default = sum(1 for e in joined if e.get("default_owner") and not e.get("automatic"))
    made_of = {"live prompts": sources["session"] + sources["request"],
               "failures and seats": sources["failure"] + sources["seat"],
               "open threads waiting on you": sources["thread"] - default,
               "open threads yours by default": default,
               "notes to file": folded["notes"], "possible duplicates": folded["duplicates"],
               "written by programs": sum(1 for e in joined if e.get("automatic"))
               - len(folded_rows),
               "joined as duplicates": duplicates}
    return {"items": joined, "count": len(joined), "needs_you": needs_count({"made_of": made_of}),
            "made_of": made_of,
            "older_requests": got_home.get("older_requests", 0), "flags": dict(flags),
            "put_off": put_off, "put_off_count": len(put_off)}



async def read_folded(pool: asyncpg.Pool, kind: str) -> dict[str, Any]:
    """One folded row WITH its children ('notes' or 'duplicates'), read when it is opened: the same
    row, children and put-off rule the full answer has, without reading anything else."""
    from src.orchestrator import later

    state = await later.read_state(pool)
    off: list[dict[str, Any]] = []
    rows = await _suggestion_rows(pool, state, datetime.now(UTC), off, True, only=kind)
    row = rows[0] if rows else None
    if row is not None:
        row |= {"headline": None, "automatic": True}
        row["decide"] = {"ok": False, "why": "These are the miner's and the matcher's, not an "
                                             "agent's question."}
    return {"kind": kind, "row": row}


async def _suggestion_rows(
    pool: asyncpg.Pool, state: dict[str, dict[str, Any]], now: datetime,
    put_off: list[dict[str, Any]], children: bool = True, only: str | None = None,
) -> list[dict[str, Any]]:
    """The two folded rows (notes to file, possible duplicates), each only when something is
    left to judge. A child put off leaves its row and is listed with the others put off. A
    failure to read either leaves its row out, never the whole list. Without `children` a row
    carries its COUNT only (children_pending), when that count can be known exactly without
    reading everybody's words; the words are read when the row is opened (GET /needs/children)."""
    import logging

    from src.orchestrator import later, suggestions

    rows: list[dict[str, Any]] = []
    for kind, read in ((suggestions.NOTE, suggestions.read_notes),
                       (suggestions.DUPLICATE, suggestions.read_duplicates)):
        if only not in (None, f"{kind}s"):      # the other row is not read to be thrown away
            continue
        if not children:
            try:
                n = await suggestions.count_waiting(pool, kind, state)
            except Exception:  # noqa: BLE001 - then the full read below says what it can
                n = None
            if n is not None:
                row = suggestions.folded_count(kind, n)
                if row is not None:
                    rows.append(row)
                continue
        try:
            kids = await read(pool)
        except Exception:  # noqa: BLE001 - one kind unreadable must not empty Needs you
            logging.getLogger("osiris.needs").exception("suggestions could not be read: %s", kind)
            continue
        shown, off = later.apply(kids, state, now, handed_requests=False)
        put_off.extend(off)
        row = suggestions.folded(kind, shown)
        if row is not None:
            rows.append(row)
    return rows


def flat(out: dict[str, Any]) -> list[dict[str, Any]]:
    """Every entry a person can act on by its key, the children of a folded row included."""
    items: list[dict[str, Any]] = []
    for e in out["items"]:
        items.append(e)
        items.extend(e.get("children") or [])
    return items


def needs_count(out: dict[str, Any]) -> int:
    """The one figure every place shows for "needs you": the live prompts, the failures and seat
    problems, and the open threads that say they are waiting on the operator. Not counted: threads
    that are the operator's only by default, and everything a program wrote (its open notes, a
    scheduled job's requests, the notes to file and the possible duplicates)."""
    made = out["made_of"]
    return int(made["live prompts"] + made["failures and seats"]
               + made["open threads waiting on you"])


async def item_text(pool: asyncpg.Pool, source: str, ident: str) -> dict[str, Any]:
    """The whole text of one entry, in one read: a thread's own words, a request's mail body."""
    if source == "thread":
        try:
            oid = uuid.UUID(ident)
        except ValueError:
            return {"ok": False, "detail": "There is no such thread."}
        rows = await pool.fetch(
            "SELECT a.name, a.value #>> '{}' AS v FROM current_assertions a "
            "WHERE a.object_id=$1 "
            "AND a.name IN ('corrected_summary','summary','title','text','notes') "
            "ORDER BY a.confidence DESC NULLS LAST, a.observed_at DESC, a.id DESC", oid)
        said = {r["name"]: r["v"] for r in reversed(rows)}
        text = (said.get("corrected_summary") or said.get("summary") or said.get("text")
                or said.get("title"))
        if not text:
            return {"ok": False, "detail": "There is no such thread."}
        return {"ok": True, "source": source, "id": ident, "text": text}
    if source == "request":
        try:
            mid = int(ident)
        except ValueError:
            return {"ok": False, "detail": "There is no such request."}
        body = await pool.fetchval("SELECT body FROM fleet_messages WHERE id=$1", mid)
        if body is None:
            return {"ok": False, "detail": "There is no such request."}
        return {"ok": True, "source": source, "id": ident, "text": str(body)}
    return {"ok": False, "detail": "Only a thread or a request has more text to read."}


async def since_looked(pool: asyncpg.Pool, since: datetime | None = None) -> dict[str, Any]:
    """What happened since `since` (a day ago by default, a week at most), per project: commits,
    decisions and threads closed. The same read Home's "since you last looked" uses."""
    from src.orchestrator.home import LOOK_BACK, happened

    now = datetime.now(UTC)
    start = max(since or now - timedelta(days=1), now - LOOK_BACK)
    from src.orchestrator.decide import decided_lines

    return {"since": start.isoformat(), "projects": await happened(pool, start),
            "decided": await decided_lines(pool, start)}
