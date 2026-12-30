"""Work: of everything still open, what needs the operator, and what can go.

Every open thread lands in exactly one pile, by rules alone (no model call, no write on a read):

  finished  it MAY be done: a decision is linked to it, or a copy of it is closed; `why` says
            which. A check of 67 found 2 that were done, so nothing may present these as finished
  yours     only a person can do or answer it: it is the operator's, or says it waits on them
  working   an agent owns it and has been seen in the last few minutes
  waiting   somebody owns it (or nobody does yet) and nobody is on it
  old       nobody owns it and nothing has touched it for 30 days

The acts (close, give, answer, keep, reopen) write through the same Actions layer as every other
thread change, signed as the operator, so each can be traced and `close` can be undone.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import asyncpg

from src.orchestrator import headline
from src.orchestrator.automatic import automatic_sql
from src.orchestrator.line_title import line_title

OLD_AFTER = timedelta(days=30)
ACTIVE_WITHIN = timedelta(minutes=10)
# An owner who is running but has not touched a thread for this long is not on it.
ON_IT_WITHIN = timedelta(days=2)
# A note nobody owns or runs, untouched this long, is old whoever it was once given to.
DORMANT_AFTER = timedelta(days=60)
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
ACT_LIMIT = 200
OWNER_LIMIT = 80
TEXT_LIMIT = 4000
OPERATOR = "analyst:operator"
NOBODY_TOLD = "Noted, but nobody could be told."

PILES = (
    ("yours", "For you"),
    ("working", "Going on"),
    ("waiting", "Waiting"),
    ("finished", "Maybe done"),
    ("old", "Waiting"),
)
_PILE_KEYS = {k for k, _ in PILES}
NO_PROJECT = "No project"

# Untouched means no person or agent changed it: housekeeping writes do not count as a touch.
_HOUSEKEEPING = ("hygiene_nudged_at", "hygiene_stage", "rot_candidate", "stale_after",
                 "derivation_abstained_in_repo", "derivation_abstained_noted_in", "source_model",
                 "reclassified_because", "is_handoff", "headline")

# Activity is what a person or an agent did. An automatic writer must not move an item (the
# landing auditor writes to its audit threads on every pass and kept them at the top of the
# newest activity): its assertions are not a touch, whatever the name they carry.
AUTOMATIC_WRITERS = ("landing-auditor", "half-heal-detect", "session-miner")
AUTOMATIC_LIKE = ("cron:%", "migration:%", "%-auditor", "%-detect", "%-heal", "%-miner",
                  "heal:%", "backfill:%")

_OPEN = (
    "COALESCE((SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
    "AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1),"
    "'open')='open'")

_ROWS = f"""
WITH op AS (
  SELECT o.id, o.created_at FROM objects o
  WHERE o.type='Thread' AND o.status='active' AND {_OPEN}),
props AS (
  SELECT DISTINCT ON (a.object_id, a.name) a.object_id, a.name, a.value #>> '{{}}' AS v
  FROM current_assertions a JOIN op ON op.id=a.object_id
  WHERE a.name IN ('summary','corrected_summary','kind','owner','deferred_until','retracted')
  ORDER BY a.object_id, a.name, a.confidence DESC, a.observed_at DESC, a.id DESC)
SELECT op.id::text AS id, op.created_at,
  (SELECT max(a.observed_at) FROM current_assertions a
    WHERE a.object_id=op.id AND a.name <> ALL($1::text[])
      AND COALESCE(a.source_id, '') <> ALL($2::text[])
      AND COALESCE(a.source_id, '') NOT LIKE ALL($3::text[])) AS touched,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='summary') AS summary,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='corrected_summary') AS corrected,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='kind') AS kind,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='owner') AS owner,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='deferred_until') AS deferred,
  (SELECT p.v FROM props p WHERE p.object_id=op.id AND p.name='retracted') AS retracted,
  (SELECT r.canonical FROM links l JOIN objects r ON r.id=l.to_id
    WHERE l.from_id=op.id AND l.type='in_repo' AND (l.valid_until IS NULL OR l.valid_until>now())
    ORDER BY l.created_at DESC LIMIT 1) AS repo,
  EXISTS (SELECT 1 FROM links l JOIN objects d ON d.id=l.from_id
    WHERE l.to_id=op.id AND l.type='answers' AND d.type='Decision'
      AND (l.valid_until IS NULL OR l.valid_until>now())) AS answered,
  EXISTS (SELECT 1 FROM links l
    JOIN objects c ON c.id = CASE WHEN l.from_id=op.id THEN l.to_id ELSE l.from_id END
    WHERE (l.from_id=op.id OR l.to_id=op.id) AND l.type='same_as' AND c.type='Thread'
      AND (l.valid_until IS NULL OR l.valid_until>now())
      AND (SELECT a.value #>> '{{}}' FROM current_assertions a WHERE a.object_id=c.id
           AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC
           LIMIT 1)='resolved') AS twin_closed,
  {automatic_sql('op.id')} AS automatic,
  ans.at AS operator_answered,
  EXISTS (SELECT 1 FROM current_assertions a WHERE a.object_id=op.id AND ans.at IS NOT NULL
    AND a.observed_at > ans.at AND COALESCE(a.source_id, '') <> $4
    AND (a.name LIKE 'note:%' OR a.name IN ('status','summary','corrected_summary','owner'))
    AND COALESCE(a.source_id, '') <> ALL($2::text[])
    AND COALESCE(a.source_id, '') NOT LIKE ALL($3::text[]))
  OR EXISTS (SELECT 1 FROM current_assertions am JOIN fleet_messages m
      ON m.reply_to = (am.value #>> '{{}}')::bigint
    WHERE am.object_id=op.id AND am.name='answer_mail' AND ans.at IS NOT NULL
      AND am.observed_at >= ans.at - interval '5 seconds') AS others_after_answer
FROM op
LEFT JOIN LATERAL (
  SELECT max(a.observed_at) AS at FROM current_assertions a
  WHERE a.object_id=op.id AND a.name LIKE 'note:%' AND a.source_id=$4
    AND (a.value #>> '{{}}') LIKE 'The operator answered:%') ans ON true
"""


async def _live(pool: asyncpg.Pool, now: datetime) -> tuple[dict[str, str], set[str]]:
    """({seat id or handle: handle}, lines seen lately). A line is an agent's id without its
    generation, so a successor counts as the same agent."""
    from src.orchestrator.agents import _generation

    seats = await pool.fetch(
        "SELECT DISTINCT ON (s.id) s.canonical AS seat, lower(h.value #>> '{}') AS handle, "
        "a.canonical AS holder FROM objects s "
        "JOIN current_assertions h ON h.object_id=s.id AND h.name='handle' "
        "JOIN links l ON l.to_id=s.id AND l.type='holds' "
        " AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "JOIN objects a ON a.id=l.from_id WHERE s.type='Seat' AND s.status='active' "
        "ORDER BY s.id, h.confidence DESC, h.observed_at DESC, h.id DESC")
    seen = {_generation(r["agent_id"])[0] for r in await pool.fetch(
        "SELECT agent_id FROM agent_mounts WHERE last_seen > $1",
        now - ACTIVE_WITHIN) if r["agent_id"]}
    names: dict[str, str] = {}
    live: set[str] = set()
    for r in seats:
        names[str(r["seat"]).lower()] = r["handle"]
        names[r["handle"]] = r["handle"]
        if _generation(r["holder"])[0] in seen:
            live.add(r["handle"])
    # an agent owner spelled as its own id
    for line in seen:
        names.setdefault(line.lower(), line)
    return names, live


def _title(row: dict[str, Any]) -> str:
    words = str(row.get("corrected") or row.get("summary") or "")
    return _title_of(words, _project(row.get("repo")).lower())


# Every open thread is read again every few seconds while somebody looks, and its words hardly ever
# change: with long texts, working the same titles out again held the server up each time.
@lru_cache(maxsize=4096)
def _title_of(words: str, project: str = "") -> str:
    # the project column stands beside the title: its name in front of a colon is not said twice
    names = frozenset({project} if project else ())
    return line_title(words.strip(), limit=140, names=names) or "A thread with no text"


_NEEDS_YOU = re.compile(
    # "Operator 2026-12-26: ...", "Operator, 29 December: ..." or a verb of reporting after the word
    # reports a wish: no call
    r"^\s*(?:operator\b(?!\s*\(\s*\d|,?\s+(?:on\s+)?(?:\d|approvals? of\s+\d|said\b|asked\b|"
    r"wrote\b|wants?\b|wished?\b|told\b|ruled\b|approved\b|chose\b|confirmed\b|agreed\b|answered\b|"
    r"reported\b|noticed\b|stopped\b))|"
    r"owed to (?:the )?operator|for the operator)|"
    r"\boperator (?:answers?|decisions?|tests?|approval|review|to decide|needs?|must|should)\b"
    r"[^.]{0,30}\b(?:owed|needed|required|pending|first)\b", re.I)


_BY_DEFAULT = "It is yours."
OPERATOR_NOTE = ("Its words call on the operator, but its owner is somebody else, so it does not "
                 "stand among what waits for the operator. To put it to them, give it "
                 "owner='operator'.")


def _login() -> str:
    """The name this computer's person logs in with: it counts as the operator when it is
    the owner of a thread or the first word of one."""
    import getpass

    try:
        return getpass.getuser().strip().lower()
    except (KeyError, OSError):
        return ""


def calls_on_operator(summary: str | None, owner: str | None) -> bool:
    """Do the words of a new thread call on the operator while somebody else owns it? Then the
    answer to its writer says how to put it to them. The word rule is the net for older ones."""
    if str(owner or "").strip().lower() in ("operator", _login()):
        return False
    return _waits_on_you(str(summary or ""), _login())


@lru_cache(maxsize=4096)
def _waits_on_you(words: str, login: str = "") -> bool:
    if login and re.match(r"\s*" + re.escape(login) + r"\b", words, re.I):
        return True
    return bool(_NEEDS_YOU.search(words))


_SET_ASIDE = re.compile(r"\b(?:deferred|parked)\b", re.I)


def _who(owner: str, names: dict[str, str]) -> str:
    if not owner:
        return "Nobody"
    if owner.lower() in ("operator", "asuramaya"):
        return "You"
    handle = names.get(owner.lower())
    return (handle or owner.removeprefix("seat:").removeprefix("agent:")).capitalize()


def _ago(then: datetime, now: datetime) -> str:
    days = (now - then).days
    return "today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"


def pile_of(
    row: dict[str, Any], names: dict[str, str], live: set[str], now: datetime,
) -> tuple[str, str]:
    """(pile, why) for one open thread, by rules alone."""
    owner = str(row.get("owner") or "").strip()
    touched = row.get("touched") or row["created_at"]
    operators = owner.lower() in ("operator", "asuramaya")
    if row.get("answered") and not operators:
        return "finished", "A decision is linked to it, which may or may not settle it."
    if row.get("twin_closed"):
        return "finished", "A copy of it was already closed."
    if str(row.get("retracted") or "").lower() == "true":
        return "finished", "It was withdrawn."
    until = str(row.get("deferred") or "")
    if until and until >= now.date().isoformat():
        return "waiting", f"Set aside until {until}."
    if _SET_ASIDE.search(str(row.get("summary") or "")):
        return "waiting", "It says it was parked or deferred."
    if row.get("operator_answered") and not row.get("others_after_answer") and not operators:
        # answered by the operator, and nobody else has said or changed anything since: it waits for
        # its owner now, and comes back to the operator's questions when the owner reacts
        return "waiting", "You answered it. It comes back when its owner reacts."
    handle = names.get(owner.lower())
    if (now - touched >= DORMANT_AFTER and str(row.get("kind") or "") not in (
            "question", "obligation") and (operators or (handle and handle not in live))):
        who = "You" if operators else handle.capitalize() if handle else owner
        return "old", (f"{who} own{'' if operators else 's'} it, nobody is running it, "
                       f"untouched for {(now - touched).days} days.")
    if operators:
        return "yours", _BY_DEFAULT
    if _waits_on_you(str(row.get("summary") or "")):
        return "yours", "It says it is waiting on you."
    if handle and handle in live:
        if now - touched <= ON_IT_WITHIN:
            return "working", (f"{handle.capitalize()} is running and touched it "
                               f"{_ago(touched, now)}.")
        return "waiting", (f"{handle.capitalize()} owns it and is running, but has not touched it "
                           f"since {_ago(touched, now)}.")
    if not owner:
        if now - touched >= OLD_AFTER:
            return "old", f"Nobody owns it, untouched for {(now - touched).days} days."
        return "waiting", "Nobody owns it yet."
    who = _who(owner, names)
    return "waiting", f"{who} owns it and is not on it, last touched {_ago(touched, now)}."


def _project(repo: str | None) -> str:
    return str(repo).removeprefix("repo:") if repo else NO_PROJECT


def _can(pile: str, kind: str | None) -> list[str]:
    acts = ["close", "give", "keep"]
    if pile == "yours" or kind == "question":
        acts.insert(0, "answer")
    return acts


def _items(
    rows: list[dict[str, Any]], names_live: tuple[dict[str, str], set[str]], now: datetime,
) -> list[dict[str, Any]]:
    names, live = names_live
    items = []
    for row in rows:
        which, why = pile_of(row, names, live, now)
        kind = str(row.get("kind") or "") or None
        items.append({
            "id": row["id"], "title": _title(row), "pile": which, "why": why,
            "project": _project(row.get("repo")), "kind": kind,
            "who": _who(str(row.get("owner") or ""), names),
            "opened": row["created_at"].isoformat(),
            "touched": (row.get("touched") or row["created_at"]).isoformat(),
            "automatic": bool(row.get("automatic")), "default_owner": why == _BY_DEFAULT,
            "can": _can(which, kind)})
    return items


async def read_items(pool: asyncpg.Pool, now: datetime | None = None) -> list[dict[str, Any]]:
    """Every open thread of every project with its pile, its owner and what can be done with it.
    The same for every filter of `read_work`, so it is read once for all of them."""
    now = now or datetime.now(UTC)
    names_live = await _live(pool, now)
    rows = [dict(r) for r in await pool.fetch(
        _ROWS, list(_HOUSEKEEPING), list(AUTOMATIC_WRITERS), list(AUTOMATIC_LIKE), OPERATOR)]
    # beside the loop: hundreds of long texts are read for their titles after a start
    return await asyncio.to_thread(_items, rows, names_live, now)


async def read_work(
    pool: asyncpg.Pool, *, project: str | None = None, pile: str | None = None,
    limit: int = DEFAULT_LIMIT, before: str | None = None, now: datetime | None = None,
    who: str | None = None, items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The Work page: pile counts, project counts, one page of items, and `older`. Read only.
    Counts of piles respect the project filter and counts of projects respect the pile filter, so
    each list shows what picking it would give. `who` keeps one owner's, by the name shown.
    `items`: what `read_items` gave, where the caller keeps one reading for every filter."""
    if items is None:
        items = await read_items(pool, now)
    if who is not None:
        items = [i for i in items if i["who"].lower() == who.lower()]
    in_project = [i for i in items if project is None or i["project"] == project]
    in_pile = [i for i in items if pile is None or i["pile"] == pile]
    piles = []
    for k, n in PILES:
        here = [i for i in in_project if i["pile"] == k]
        piles.append({"key": k, "name": n, "count": len(here),
                      "automatic": sum(1 for i in here if i["automatic"]),
                      "by_default": sum(1 for i in here
                                        if i["default_owner"] and not i["automatic"])})
    counts: dict[str, int] = {}
    for i in in_pile:
        counts[i["project"]] = counts.get(i["project"], 0) + 1
    projects = [{"name": n, "count": c} for n, c in sorted(
        counts.items(), key=lambda kv: (-kv[1], kv[0] == NO_PROJECT, kv[0]))]
    shown = [i for i in in_project if pile is None or i["pile"] == pile]
    order = {k: n for n, (k, _) in enumerate(PILES)}
    # piles in their order, the most recently touched first inside each
    shown.sort(key=lambda i: i["touched"], reverse=True)
    # what a program wrote comes last in its pile, and what is the operator's only by default
    # after what waits on them, so neither pushes a question off the page
    shown.sort(key=lambda i: (order[i["pile"]], i["automatic"], i["default_owner"]))
    try:
        start = max(0, int(before)) if before else 0
    except ValueError:
        start = 0
    size = max(1, min(limit, MAX_LIMIT))
    page = [dict(i) for i in shown[start:start + size]]   # the reading itself stays as it was
    said = await headline.of(pool, [i["id"] for i in page])
    for i in page:
        i["headline"] = said.get(i["id"])
    return {"piles": piles, "projects": projects, "items": page,
            "older": str(start + size) if start + size < len(shown) else None}


# ---- the acts ----------------------------------------------------------------------------------


def _normal(ref: str) -> str:
    """The same thread spelt another way (capitals, no dashes) is the same id."""
    try:
        return str(uuid.UUID(str(ref).strip()))
    except ValueError:
        return str(ref).strip()


async def _is_thread(pool: asyncpg.Pool, ref: str) -> bool:
    try:
        return bool(await pool.fetchval(
            "SELECT 1 FROM objects WHERE id=$1::uuid AND type='Thread'", ref))
    except (asyncpg.DataError, ValueError):
        return False


async def _owner_of(pool: asyncpg.Pool, tid: str) -> str:
    return str(await pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1::uuid "
        "AND a.name='owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1",
        tid) or "")


async def act(
    pool: asyncpg.Pool, ids: list[str], what: str, *, to: str | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Do `what` to each thread: {done: [ids], failed: [{id, why}]}. Failing one thread never
    stops the rest. Every write is signed as the operator, so it can be traced."""
    from src.actions.core import Actions
    from src.orchestrator.capture import (
        annotate_thread,
        assign_thread,
        resolve_thread,
    )

    done: list[str] = []
    notes: dict[str, str] = {}
    failed: list[dict[str, str]] = []
    text = (text or "").strip()
    to = (to or "").strip()
    if what not in ("close", "give", "answer", "keep", "reopen"):
        return {"done": [], "failed": [{"id": "", "why": "That is not something this page does."}]}
    if len(text) > TEXT_LIMIT:
        return {"done": [], "failed": [{"id": "", "why": "That text is too long."}]}
    if what == "give":
        if not to:
            return {"done": [], "failed": [{"id": "", "why": "Say who it goes to."}]}
        if (why := await _bad_owner(pool, to)) is not None:
            return {"done": [], "failed": [{"id": "", "why": why}]}
    if what == "answer" and not text:
        return {"done": [], "failed": [{"id": "", "why": "Write the answer first."}]}
    acts = Actions(pool)
    for tid in list(dict.fromkeys(_normal(i) for i in ids))[:ACT_LIMIT]:
        if not await _is_thread(pool, tid):
            failed.append({"id": tid, "why": "There is no such thread."})
            continue
        try:
            if what == "close":
                because = "Closed by the operator." + (f" {text}" if text else "")
                ok = bool(await resolve_thread(acts, tid, because=because, source=OPERATOR))
            elif what == "give":
                ok = bool(await assign_thread(acts, tid, owner=to, because=text or None,
                                              source=OPERATOR))
            elif what == "keep":
                ok = bool(await annotate_thread(acts, tid, text or "Kept open on purpose.",
                                                source=OPERATOR))
            elif what == "reopen":
                ok = await _reopen(acts, tid, text)
            else:
                ok, note = await _answer(pool, acts, tid, text)
                if ok and note:
                    notes[tid] = note
        except ValueError as exc:
            failed.append({"id": tid, "why": str(exc)})
            continue
        if ok:
            done.append(tid)
        else:
            failed.append({"id": tid, "why": "Nothing matched."})
    return {"done": done, "failed": failed, **({"notes": notes} if notes else {})}


async def _bad_owner(pool: asyncpg.Pool, to: str) -> str | None:
    """Why `to` cannot own a thread, in plain words, or None when it can: the operator, a seat
    by name, a project, or an agent that exists."""
    from src.orchestrator.capture import _resolve_repo

    if len(to) > OWNER_LIMIT or not to.isprintable():
        return "That is not a name an agent or project could have."
    if to.lower() in ("operator", "asuramaya"):
        return None
    names, _live_now = await _live(pool, datetime.now(UTC))
    if to.lower() in names or to.lower() in set(names.values()):
        return None
    if await _resolve_repo(pool, to) is not None:
        return None
    if await pool.fetchval("SELECT 1 FROM objects WHERE type='Agent' AND canonical=$1", to):
        return None
    return f"Nobody or no project is called {to!r}, so it cannot be given to them."


async def _reopen(acts: Any, tid: str, because: str) -> bool:
    """Undo a close: the thread is open again and the operator's close no longer stands anywhere
    it was written: its reason and place are blanked and its closing link is ended, so nothing
    reads the thread as closed too. The history of the close stays in the record."""
    from src.orchestrator.capture import _CONF, _EC, annotate_thread, ensure_operator_person

    observed = datetime.now(UTC)
    thread = uuid.UUID(tid)
    await acts.assert_singular_property(thread, "status", "open", OPERATOR, observed, _CONF,
                                        evidence_class=_EC)
    for name in ("resolved_because", "resolved_in", "resolved_artifact"):
        if await acts.pool.fetchval(
                "SELECT 1 FROM current_assertions WHERE object_id=$1 AND name=$2 LIMIT 1",
                thread, name):
            await acts.assert_singular_property(thread, name, "", OPERATOR, observed, _CONF,
                                                evidence_class=_EC)
    closer = await ensure_operator_person(acts, OPERATOR)
    await acts.invalidate_link(thread, closer, "closed_by", OPERATOR, observed,
                               reason="Opened again from the Work page")
    await annotate_thread(acts, tid, because or "Opened again from the Work page.",
                          source=OPERATOR)
    return True


async def _answer(pool: asyncpg.Pool, acts: Any, tid: str, text: str) -> tuple[bool, str]:
    """The operator's answer goes on the thread, and to whoever owns it. A thread the operator
    owns is closed by answering it. Returns (done, a note to show): the note says so when the
    answer was kept on the thread but nobody could be told."""
    from src.orchestrator.capture import annotate_thread, resolve_thread

    owner = await _owner_of(pool, tid)
    if owner.lower() in ("operator", "asuramaya", ""):
        return bool(await resolve_thread(acts, tid, because=f"Answered: {text}",
                                         source=OPERATOR)), ""
    if not await annotate_thread(acts, tid, f"The operator answered: {text}", source=OPERATOR):
        return False, ""
    told = await _tell_owner(pool, owner, tid, text)
    if told is not None:
        # which letter told the owner, kept on the thread: a reply to it is the owner reacting
        await acts.assert_property(uuid.UUID(tid), "answer_mail", str(told), OPERATOR,
                                   datetime.now(UTC), 1.0, evidence_class="self_declared")
        return True, ""
    return True, NOBODY_TOLD


async def _tell_owner(pool: asyncpg.Pool, owner: str, tid: str, text: str) -> int | None:
    """Mail the answer to the owner; the letter's number, or None when it could not be sent. The
    note on the thread is the record either way. A seat is addressed as the seat it is
    (`seat:<id>` is its stored address); a bare name is tried as a name.
    """
    from src.orchestrator.mailbox import OPERATOR_ADDR, send_message

    body = f"The operator answered a thread of yours ({tid[:8]}): {text}"
    for to in dict.fromkeys([owner, owner.removeprefix("seat:")]):
        try:
            sent = await send_message(pool, from_agent=OPERATOR_ADDR, from_project=None,
                                      to_agent=to, body=body, grade="fyi")
        except (ValueError, asyncpg.PostgresError):
            continue
        return int(sent["id"]) if isinstance(sent, dict) and sent.get("id") is not None else 0
    return None
