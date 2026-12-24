"""Later: put things on the Needs you list off until a time, or until they change.

An item put off leaves the list and every count (needs.needs_count is the one place that counts,
and it counts what is left), and comes back by itself, marked as back again. Nothing is deleted:
each put-off is a Postponement object and each change of mind a new assertion on it, so the
history of what was put off, undone or read is the object's own history.

The time words are the operator's own: the console sends the zone its browser is in, and
"this evening", "tomorrow morning" and "next week" are worked out there, not on the server's
clock. "When it changes" means a new message or note on the item, or its state changing. A change
also brings back an item that was put off to a date, if it became blocking.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg

from src.orchestrator.work import ACT_LIMIT, OPERATOR

WHENS = ("evening", "tomorrow", "week", "date", "change")
EVENING_AT = time(18, 0)
MORNING_AT = time(9, 0)
LATE_EVENING_AT = time(21, 0)


def zone(name: str | None) -> ZoneInfo | None:
    try:
        return ZoneInfo(str(name)) if name else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def when_instant(kind: str, now: datetime, tz: ZoneInfo, day: str | None = None,
                 ) -> tuple[datetime | None, str] | None:
    """The instant (UTC) a put-off ends and the words for it, or None when the words make no
    sense (a day in the past, a day that is not a date). 'change' has no instant."""
    local = now.astimezone(tz)
    today = local.date()

    def at(d: date, t: time) -> datetime:
        return datetime.combine(d, t, tzinfo=tz).astimezone(UTC)

    if kind == "change":
        return None, "until it changes"
    if kind == "evening":
        for t in (EVENING_AT, LATE_EVENING_AT):
            if at(today, t) > now:
                return at(today, t), f"until this evening {t.strftime('%H:%M')}"
        return at(today + timedelta(days=1), EVENING_AT), "until tomorrow evening 18:00"
    if kind == "tomorrow":
        return at(today + timedelta(days=1), MORNING_AT), "until tomorrow 9:00"
    if kind == "week":
        ahead = 7 - today.weekday()                       # the coming Monday, never today
        return at(today + timedelta(days=ahead), MORNING_AT), "until next Monday 9:00"
    if kind == "date":
        try:
            d = date.fromisoformat(str(day))
        except ValueError:
            return None
        got = at(d, MORNING_AT)
        if got <= now:
            return None
        return got, f"until {d.isoformat()} 9:00"
    return None


def is_blocking(item: dict[str, Any]) -> bool:
    """Someone is stuck until the operator answers: a running session, a request, or a thread
    that says it is waiting on them. A thread that is theirs only by default is not."""
    return item.get("source") in ("session", "request") or item.get("label") == "Waiting on you"


def fingerprint(item: dict[str, Any]) -> str:
    """Changes when the item gets a new message or note, or its state changes."""
    raw = "|".join(str(item.get(k) or "") for k in ("touched", "since", "label", "title", "text"))
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def keys_of(item: dict[str, Any]) -> list[str]:
    """Every (source, id) an entry stands for, the joined duplicates too."""
    out = [f"{item['source']}:{item['id']}"]
    out += [f"{a['source']}:{a['id']}" for a in item.get("also", [])]
    return out


def _canonical(key: str) -> str:
    return "postponement:" + key


async def read_state(pool: asyncpg.Pool) -> dict[str, dict[str, Any]]:
    """Each postponement's current words, by key ('thread:<id>')."""
    rows = await pool.fetch(
        "SELECT DISTINCT ON (o.canonical, a.name) o.canonical AS c, a.name AS n, "
        " a.value #>> '{}' AS v FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.type='Postponement' ORDER BY o.canonical, a.name, a.confidence DESC, "
        " a.observed_at DESC, a.id DESC")
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out.setdefault(r["c"][len("postponement:"):], {})[r["n"]] = r["v"]
    return out


def apply(items: list[dict[str, Any]], state: dict[str, dict[str, Any]], now: datetime,
          *, handed_requests: bool = True,
          ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(what stays on the list, what is put off now). An item that has come back stays on the
    list with `back_again` saying why. Pure: it reads nothing."""
    shown: list[dict[str, Any]] = []
    off: list[dict[str, Any]] = []
    for item in items:
        rec = next((state[k] for k in keys_of(item) if state.get(k, {}).get("state") in
                    ("put_off", "handed")), None)
        if rec is None:
            shown.append(item)
            continue
        if rec.get("act") == "you_decide":              # handed back: off until it reports
            if rec.get("fingerprint") == fingerprint(item):
                off.append({**item, "put_off": {"until": "report", "at": rec.get("handed_at"),
                                                "words": rec.get("words")}})
            else:
                shown.append({**item, "back_again": {"why": "the agent reported back",
                                                     "was": rec.get("words")}})
            continue
        until = rec.get("until")
        due = until not in (None, "", "change") and datetime.fromisoformat(str(until)) <= now
        changed = rec.get("fingerprint") != fingerprint(item)
        why = ("its time came" if due else "it changed" if changed and until == "change"
               else "it became blocking" if changed and is_blocking(item)
               and rec.get("blocking_then") != "true" else None)
        if why is None:
            off.append({**item, "put_off": {"until": until, "words": rec.get("words"),
                                            "at": rec.get("put_off_at")}})
        else:
            shown.append({**item, "back_again": {"why": why, "was": rec.get("words")}})
    # a request handed back leaves the desk the moment it is delivered (as an answer does), so
    # no live item stands for it: its own record keeps it listed until its asker settles it
    seen = {k for item in items for k in keys_of(item)}
    for key, rec in state.items():
        if (handed_requests and rec.get("state") == "handed" and key.startswith("request:")
                and key not in seen):
            off.append({"source": "request", "id": key.split(":", 1)[1],
                        "title": rec.get("title") or "A request", "label": "Handed back",
                        "put_off": {"until": "report", "at": rec.get("handed_at"),
                                    "words": rec.get("words")}})
    return shown, off


def put_off_words(rec: dict[str, Any] | None, now: datetime) -> str | None:
    """What an agent reading its own open asks is told about one put off, or None."""
    if not rec or rec.get("state") != "put_off" or rec.get("act") != "later":
        return None
    until = rec.get("until")
    if until not in (None, "", "change") and datetime.fromisoformat(str(until)) <= now:
        return None
    words = str(rec.get("words") or "until it changes")
    tz = zone(rec.get("tz"))
    if tz is not None and until not in (None, "", "change"):   # a day, so it stays true tomorrow
        words += f" ({datetime.fromisoformat(str(until)).astimezone(tz):%a %Y-%m-%d %H:%M}, " \
                 "the operator's time)"
    return words


async def put_off(pool: asyncpg.Pool, items: list[dict[str, Any]], *, kind: str,
                  tz_name: str | None, day: str | None = None,
                  now: datetime | None = None) -> dict[str, Any]:
    """Put each listed entry off. `items` are the entries of the live list (read_needs)
    the caller picked; the ones that are no longer on it are named in `failed`."""
    from src.actions.core import Actions

    now = now or datetime.now(UTC)
    if kind not in WHENS:
        return {"done": [], "failed": [{"id": "", "why": "That is not a time this page offers."}]}
    tz = zone(tz_name)
    if tz is None:
        return {"done": [], "failed": [{"id": "", "why": "The time zone was not understood."}]}
    got = when_instant(kind, now, tz, day)
    if got is None and kind != "change":
        return {"done": [], "failed": [{"id": "", "why": "Choose a day that has not passed."}]}
    until, words = got if got else (None, "until it changes")
    acts = Actions(pool)
    done: list[str] = []
    for item in items[:ACT_LIMIT]:
        for k in keys_of(item)[:1]:
            oid = await acts.create_or_find_object("Postponement", _canonical(k), k)
            for name, value in (
                    ("item_source", item["source"]), ("item_id", item["id"]), ("act", "later"),
                    ("until", until.isoformat() if until else "change"), ("words", words),
                    ("title", item["title"]), ("fingerprint", fingerprint(item)),
                    ("blocking_then", "true" if is_blocking(item) else "false"),
                    ("tz", tz_name), ("put_off_at", now.isoformat()), ("state", "put_off")):
                await acts.assert_property(oid, name, value, OPERATOR, now, 1.0,
                                           evidence_class="self_declared")
            done.append(k)
    return {"done": done, "failed": [], "words": words,
            "until": until.isoformat() if until else None}


async def bring_back(pool: asyncpg.Pool, keys: list[str], now: datetime | None = None,
                     ) -> dict[str, Any]:
    """Undo a put-off at once. Always allowed; the record stays, saying it was undone."""
    from src.actions.core import Actions

    now = now or datetime.now(UTC)
    state = await read_state(pool)
    acts = Actions(pool)
    done: list[str] = []
    failed: list[dict[str, str]] = []
    for k in list(dict.fromkeys(keys))[:ACT_LIMIT]:
        if state.get(k, {}).get("state") not in ("put_off", "handed"):
            failed.append({"id": k, "why": "That was not put off."})
            continue
        oid = await acts.create_or_find_object("Postponement", _canonical(k), k)
        await acts.assert_property(oid, "state", "undone", OPERATOR, now, 1.0,
                                   evidence_class="self_declared")
        done.append(k)
    return {"done": done, "failed": failed}
