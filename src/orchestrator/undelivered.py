"""Mail that was handed over and did not arrive.

`send` answers at once with what the wake did ("nudged", "queued-human", ...), but that is only
what Osiris tried: an ask that nobody reads is not delivered. This module looks again. An ask
counts as arrived when its addressee's box has read it (the message was leased or read). One
that has not arrived after five minutes is said so, once, to its sender, in the thread, with the
plain reason; the operator sees the same words under the message until it arrives. A nudge that
the harness accepted and that still brought nobody in is sent again, at most twice more, never
inside the wake grace window and never past the brakes of dispatch_dm.

An fyi is left out on purpose: it never wakes anyone, and its receipt says so."""
from __future__ import annotations

import logging
from typing import Any

import asyncpg

log = logging.getLogger(__name__)

WAIT_SECS = 300          # an ask unread for this long is "not delivered yet"
WINDOW_SECS = 24 * 3600  # older mail is the box's business, not this look's
RENUDGE_AFTER_SECS = 120
RENUDGE_LIMIT = 2        # nudges beyond the first
NOTE_SENDER = "cron:undelivered"
_OPERATOR = "operator"

# What a stamped verdict means in plain words, for the verdicts that carry no words of their own.
_WORDS = {
    "trigger-dark": "waking agents is switched off, so nobody was woken",
    "handed-to-service": "the wake service has not reached them yet",
    "queued-human": "this seat is human-attended: nobody injects into it, the mail waits until "
                    "it looks",
    "queued-paused": "the seat is paused: the mail waits until it is released",
    "queued-needs-input": "it is waiting for your word: peer mail queues behind that",
    "braked": "too many wakes have landed on it this hour: the sweep tries again later",
    "queued-wake-in-flight": "a wake for it is already under way",
    "mid-turn": "it is in the middle of a turn and reads its box at its next step",
    "nudged": "the harness took the nudge, but nobody has opened the mail yet",
    "nudged-live-holder": "the harness took the nudge, but nobody has opened the mail yet",
    "skipped-once-per-message": "it was woken once for this message and did not open it",
    "retired": "it is retired: the mail waits for the next one to take the seat",
    "deferred": "the wake could not start; the sweep is the backstop",
}


def reason_of(mode: str | None, detail: str | None) -> str:
    """The plain reason an ask has not arrived: the words the wake itself gave (a start that
    failed says why in them), else the plain words of its verdict, else that nothing was tried."""
    said = " ".join(str(detail or "").split())
    if said and mode not in _WORDS:
        return said
    return _WORDS.get(mode or "", said or "no wake has been tried for it yet")


_WAITING = (
    "SELECT m.id, m.from_agent, m.from_project, m.to_agent, m.dispatch_mode, m.dispatch_detail, "
    "m.undelivered_told_at, m.created_at FROM fleet_messages m "
    "WHERE m.grade='ask' AND m.to_agent IS NOT NULL AND m.to_agent <> $3 "
    "AND m.read_at IS NULL AND m.delivered_at IS NULL "
    "AND m.created_at < now() - make_interval(secs => $1) "
    "AND m.created_at > now() - make_interval(secs => $2) "
    "AND m.dispatch_mode IS DISTINCT FROM 'settled' "
    "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
    "  AND (r.delivered_at IS NOT NULL OR r.read_at IS NOT NULL)) ")


async def waiting(pool: asyncpg.Pool, ids: list[int] | None = None,
                  *, wait: int = WAIT_SECS) -> list[asyncpg.Record]:
    """The asks that are past the wait and have not arrived (all of them, or among `ids`)."""
    sql = _WAITING + ("AND m.id = ANY($4::bigint[]) " if ids is not None else "") + \
        "ORDER BY m.id DESC LIMIT 300"
    args: list[Any] = [wait, WINDOW_SECS, _OPERATOR] + ([ids] if ids is not None else [])
    return list(await pool.fetch(sql, *args))


async def lines(pool: asyncpg.Pool, ids: list[int]) -> dict[int, str]:
    """{message id: reason} for those among `ids` that have not arrived: the operator's line
    "Not delivered yet: reason". The line goes by itself once the mail is read."""
    if not ids:
        return {}
    return {r["id"]: reason_of(r["dispatch_mode"], r["dispatch_detail"])
            for r in await waiting(pool, ids)}


async def _tell_sender(pool: asyncpg.Pool, row: asyncpg.Record, reason: str) -> bool:
    """One note to the sender, in the thread of the message. Claimed first, so two sweeps never
    send it twice."""
    claimed = await pool.fetchval(
        "UPDATE fleet_messages SET undelivered_told_at=now() WHERE id=$1 "
        "AND undelivered_told_at IS NULL RETURNING id", row["id"])
    if claimed is None:
        return False
    sender = str(row["from_agent"] or "")
    if not sender.startswith(("agent:", "seat:")):
        return True    # a program wrote it: there is nobody to tell, the operator's line stays
    from src.orchestrator.mailbox import send_message

    try:
        await send_message(
            pool, from_agent=NOTE_SENDER, from_project=row["from_project"] or "osiris",
            to_project=None, to_agent=sender, reply_to=row["id"], grade="fyi", event=True,
            body=f"Not delivered yet: your message {row['id']} to {row['to_agent']} has not been "
                 f"opened after 5 minutes. {reason[:1].upper()}{reason[1:]}.")
    except Exception:  # noqa: BLE001 - the operator's line still shows; never fail the sweep
        log.exception("could not tell the sender of %s", row["id"])
    return True


async def sweep(pool: asyncpg.Pool, *, wait: int = WAIT_SECS) -> dict[str, int]:
    """One look: tell the sender of every ask that has not arrived and was not told yet."""
    told = 0
    for row in await waiting(pool, wait=wait):
        if row["undelivered_told_at"] is None and await _tell_sender(
                pool, row, reason_of(row["dispatch_mode"], row["dispatch_detail"])):
            told += 1
    return {"told": told}


async def renudge_candidates(pool: asyncpg.Pool) -> list[tuple[str, int, str | None]]:
    """(addressee, message id, sender) of the asks whose nudge the harness accepted and that
    nobody opened: more than two minutes since the last wake, at most two nudges beyond the
    first."""
    rows = await pool.fetch(
        "SELECT m.to_agent, m.id, m.from_agent FROM fleet_messages m "
        "WHERE m.grade='ask' AND m.to_agent IS NOT NULL AND m.to_agent <> $1 "
        "AND m.dispatch_mode IN ('nudged', 'nudged-live-holder') "
        "AND m.read_at IS NULL AND m.delivered_at IS NULL "
        "AND m.created_at > now() - make_interval(secs => $2) "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND (r.delivered_at IS NOT NULL OR r.read_at IS NOT NULL)) "
        "AND (SELECT count(*) FROM agent_wakes w WHERE w.message_id=m.id) <= $3 "
        "AND (SELECT max(w.woke_at) FROM agent_wakes w WHERE w.message_id=m.id) "
        "    < now() - make_interval(secs => $4) "
        "ORDER BY m.id LIMIT 50", _OPERATOR, 3600, RENUDGE_LIMIT, RENUDGE_AFTER_SECS)
    return [(r["to_agent"], r["id"], r["from_agent"]) for r in rows]
