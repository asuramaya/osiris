"""Requests to the operator, brought back to the operator.

An agent's request waits on the operator's desk, and the desk is a page that is rarely opened.
So a request is also shown wherever the operator does look: when the session that asked is
opened again, or its manager's. It stays live for `REQUEST_DAYS`; after that the agent that
asked must renew it or withdraw it. Waiting never turns a request into a yes.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import asyncpg

REQUEST_DAYS = 3
_SHOWN = 3


def headline(body: str, width: int = 140) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"[*`]+|^#+ ", "", body or "", flags=re.M)).strip()
    return text if len(text) <= width else text[:width - 1].rstrip() + "…"


async def waiting_requests(
    pool: asyncpg.Pool, agent_id: str | None, *, now: datetime | None = None,
) -> list[dict[str, Any]]:
    """What this agent, or a seat it manages, has asked the operator and not had answered,
    newest first. `own` says which; `old` says it is past `REQUEST_DAYS`."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mailbox import _DESK_BRIEF_ROW, OPERATOR_ADDR, classify_brief
    from src.orchestrator.seats import held_seat, seats_managed_by

    if not agent_id or not agent_id.startswith("agent:"):
        return []
    now = now or datetime.now(UTC)
    rows = [r for r in await pool.fetch(
        "SELECT m.id, m.from_agent, m.from_project, m.body, m.created_at, m.desk_kind, m.grade "
        "FROM fleet_messages m WHERE " + _DESK_BRIEF_ROW.replace("$op", f"'{OPERATOR_ADDR}'")
        + " AND m.from_agent LIKE 'agent:%' ORDER BY m.created_at DESC")
        if classify_brief(r["body"], r["desk_kind"], r["grade"], r["from_agent"]) != "fyi"]
    if not rows:
        return []
    me = _generation(agent_id)[0]
    others = {r["from_agent"] for r in rows if _generation(r["from_agent"])[0] != me}
    names: dict[str, str] = {}
    if others and (seat := await held_seat(pool, agent_id)):
        managed = set(await seats_managed_by(pool, seat["seat_id"]))
        for sender in others if managed else ():
            theirs = await held_seat(pool, sender)
            if theirs and theirs["seat_id"] in managed:
                names[sender] = str(theirs.get("handle") or sender)
    from src.orchestrator import later

    state = await later.read_state(pool)
    out = []
    for r in rows:
        own = r["from_agent"] not in others
        if not own and r["from_agent"] not in names:
            continue
        days = (now - r["created_at"]).days
        out.append({"id": r["id"], "own": own, "from": None if own else names[r["from_agent"]],
                    "title": headline(r["body"]), "days": days, "old": days >= REQUEST_DAYS,
                    "put_off": later.put_off_words(state.get(f"request:{r['id']}"), now)})
    return out


def for_the_agent(requests: list[dict[str, Any]]) -> str:
    """What the opening session is told: say these first, and keep its own ones honest."""
    if not requests:
        return ""

    def line(r: dict[str, Any]) -> str:
        who = "you" if r["own"] else r["from"]
        off = f", put off {r['put_off']}" if r.get("put_off") else ""
        return f"#{r['id']} from {who}, {r['days']} day(s) ago: \"{r['title']}\"{off}"

    more = len(requests) - _SHOWN
    text = (f"WAITING ON THE OPERATOR, {len(requests)} unanswered request(s): "
            + "; ".join(line(r) for r in requests[:_SHOWN])
            + (f"; and {more} more in inbox(project='operator', peek=True)" if more > 0 else "")
            + ". If the operator is here, open your next reply with these, one plain line each. "
              "When the operator answers one, act on it and clear it with "
              "inbox(project='operator', ack=[<id>]). No answer is not a yes.")
    if any(r.get("put_off") for r in requests):
        text += (" A request marked put off was put off on purpose: do not ask it again, and "
                 "expect no wake when its time comes.")
    old = [r["id"] for r in requests if r["own"] and r["old"] and not r.get("put_off")]
    if old:
        text += (f" Older than {REQUEST_DAYS} days and yours: "
                 + ", ".join(f"#{i}" for i in old[:_SHOWN])
                 + (f" and {len(old) - _SHOWN} more" if len(old) > _SHOWN else "")
                 + ". Before other work, renew each one that still holds, with today's facts, by "
                   "send(to='operator', reply_to=<id>, desk_kind='decision' or 'hands'), or "
                   "withdraw it with dismiss_brief(<id>, because=...).")
    return text


def for_the_operator(requests: list[dict[str, Any]]) -> str:
    """The same requests as the person opening the session reads them."""
    if not requests:
        return ""
    head = ("1 request is waiting for you" if len(requests) == 1
            else f"{len(requests)} requests are waiting for you")
    lines = [f"  {'' if r['own'] else r['from'] + ': '}{r['title']}"
             f" ({'today' if not r['days'] else str(r['days']) + ' d'})"
             for r in requests[:_SHOWN]]
    more = len(requests) - _SHOWN
    return "\n".join([head, *lines, *([f"  and {more} more"] if more > 0 else [])])
