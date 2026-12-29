"""You decide: the operator hands the choice back to the agent that asked.

The agent gets the choice back by the same path Answer uses (a running session is spoken to,
a request is answered by mail, a thread gets a note and its owner is told): choose yourself, do
it, and report what was chosen and why. The words say what this does not cover. It is not offered
where the choice is plainly one of those things, and being wrong in the careful direction is
fine: when in doubt it is refused and the tooltip says why. Every hand-over is a Postponement
record (`act` you_decide, `state` handed) so it can be listed, and the item leaves the list until
the agent reports back (its fingerprint changes), when it returns marked as reported.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import asyncpg

from src.orchestrator import later
from src.orchestrator.work import ACT_LIMIT, OPERATOR

DECIDE_TEXT = (
    "You decide. Choose yourself, do it, and report what you chose and why. This does not "
    "cover deleting something for good, spending money, publishing or sending anything "
    "outside, permissions and security, or merging people. If your choice needs one of "
    "those, come back with that exact question. When you are done, close it yourself with what "
    "you chose and why: resolve the thread, or settle your own request with "
    "dismiss_brief(<its id>, because=<what you chose and why>, decided=True).")
TAKE_BACK_TEXT = (
    "The operator takes the decision back. Stop if you have not acted yet, and say how far "
    "you are.")

# what the words of an item may suggest, each with the plain name the tooltip gives it
_AREAS: tuple[tuple[str, str], ...] = (
    (r"permission|allow (it|this|access)|grant|approve access|may i run|trust (this|the)",
     "a permission"),
    (r"secur|credential|password|secret|api key|token|encrypt|firewall|vulnerab|\bssh\b",
     "security"),
    (r"merge (the )?(two )?(people|persons|person|identit)|same person|duplicate person|"
     r"merge .{0,30}\bperson\b|is this .{0,20}\bperson\b", "merging people"),
    (r"delet|permanently|destroy|\bdrop\b|erase|wipe|purge|remov|irreversible|"
     r"cannot be undone|force.?push|\brm\b|prune|truncat|discard|get rid|nuke|clear out|"
     r"clean ?up|reset --hard|retire|decommission|archive|uninstall|revoke|shut ?down|"
     r"take .{0,12}offline|kill\b", "deleting for good"),
    (r"\bpay\b|payment|spend|budget|\$ ?\d|\d ?(usd|eur|dollars?)|invoice|purchase|billing|"
     r"subscription|\bcost\b|refund", "spending money"),
    (r"publish|announce|tweet|\bpost (it|this|to)\b|press release|newsletter|e-?mail (them|it|"
     r"this|the)|send (it|this|them) (to|out)|go public|open.?source it|push to (the )?public|"
     r"public (repo|github)", "publishing or sending outside"),
)


def refusal(item: dict[str, Any]) -> str | None:
    """None when the choice may go back to the agent; else why not, in plain words."""
    if item.get("source") not in ("session", "request", "thread"):
        return "Nobody asked a question here, so there is nobody to hand it to."
    if item.get("default_owner"):
        return "It is yours only by default. No agent asked."
    if str(item.get("label") or "").lower().startswith("permission"):
        return "It is a permission question, so only you decide."
    haystack = " ".join(str(item.get(k) or "") for k in ("title", "text", "label")).lower()
    for pattern, name in _AREAS:
        if re.search(pattern, haystack):
            return f"Its words suggest {name}, so only you should decide."
    return None


async def _deliver(pool: asyncpg.Pool, item: dict[str, Any],
                   text: str = DECIDE_TEXT) -> tuple[bool, str]:
    """Hand the word to whoever asked, by the route Answer uses for that kind of item."""
    from src.actions.core import Actions
    from src.orchestrator import home_actions, work
    from src.orchestrator.capture import annotate_thread

    src, ident = item["source"], str(item["id"])
    # which one it is about: two hand-backs to the same agent must never read as one message
    title = str(item.get("title") or "").strip()
    about = {"request": f'About your request #{ident}, "{title}". ',
             "thread": f'About your thread "{title}". '}.get(src, "")
    text = about + text
    if src == "session":
        return await home_actions.send(str(item.get("session") or ident), text,
                                       person=True)     # their own press
    if src == "request":
        return await home_actions.answer(
            pool, int(ident), text, more=text.endswith(TAKE_BACK_TEXT))
    owner = await work._owner_of(pool, ident)
    if owner.lower() in ("operator", "asuramaya", ""):
        return False, "It is yours only by default. No agent asked."
    acts = Actions(pool)
    if not await annotate_thread(acts, ident, f"Handed back to you. {text}",
                                 source=OPERATOR):
        return False, "The thread could not be written to."
    if await work._tell_owner(pool, owner, ident, text):
        return True, "Told."
    return True, work.NOBODY_TOLD


async def decide(pool: asyncpg.Pool, items: list[dict[str, Any]],
                 now: datetime | None = None) -> dict[str, Any]:
    """{done: [keys], left: [{key, why}]}: every one that is allowed is handed back; the others
    are named with why, and nothing is done to them."""
    from src.actions.core import Actions

    now = now or datetime.now(UTC)
    acts = Actions(pool)
    done: list[str] = []
    left: list[dict[str, str]] = []
    for item in items[:ACT_LIMIT]:
        key = f"{item['source']}:{item['id']}"
        why = refusal(item)
        if why is None:
            ok, detail = await _deliver(pool, item)
            if not ok:
                why = detail
        if why is not None:
            left.append({"key": key, "why": why})
            continue
        oid = await acts.create_or_find_object("Postponement", "postponement:" + key, key)
        for name, value in (
                ("item_source", item["source"]), ("item_id", str(item["id"])),
                ("act", "you_decide"), ("title", item["title"]),
                ("fingerprint", later.fingerprint(item)), ("handed_at", now.isoformat()),
                ("words", "handed back to the agent"), ("state", "handed")):
            await acts.assert_property(oid, name, value, OPERATOR, now, 1.0,
                                       evidence_class="self_declared")
        done.append(key)
    return {"done": done, "left": left}


TAKE_BACK_WORDS = (
    "The agent is told to stop if it has not acted yet and to say how far it is. What was "
    "already sent cannot be unsent, and a request that was answered stays answered: the "
    "agent's report comes as new mail.")


async def take_back(pool: asyncpg.Pool, items: list[dict[str, Any]],
                    now: datetime | None = None) -> dict[str, Any]:
    """Bring back items that were handed to the agent. The words already went out and cannot be
    unsent, so the agent is told the operator takes the decision back. {done, failed}."""
    from src.actions.core import Actions

    now = now or datetime.now(UTC)
    acts = Actions(pool)
    done: list[str] = []
    failed: list[dict[str, str]] = []
    told: dict[str, bool] = {}
    for item in items[:ACT_LIMIT]:
        key = f"{item['source']}:{item['id']}"
        ok, detail = await _deliver(pool, item, TAKE_BACK_TEXT)
        told[key] = ok
        oid = await acts.create_or_find_object("Postponement", "postponement:" + key, key)
        for name, value in (("state", "undone"), ("taken_back_at", now.isoformat()),
                            ("taken_back_told", "true" if ok else "false")):
            await acts.assert_property(oid, name, value, OPERATOR, now, 1.0,
                                       evidence_class="self_declared")
        done.append(key)
        if not ok:
            failed.append({"id": key, "why": "It is back on your list, but the agent could "
                                             f"not be told: {detail}"})
    return {"done": done, "failed": failed, "told": told, "words": TAKE_BACK_WORDS}


async def settle_request(pool: asyncpg.Pool, message_id: int, choice: str, by: str,
                         now: datetime | None = None) -> dict[str, Any]:
    """The agent that asked closes its own request with what it chose. Only the asker (any
    generation of its line) may, and only a request that was handed back to it. The desk message
    is settled and the choice kept on the record."""
    from src.actions.core import Actions
    from src.orchestrator.agents import _generation
    from src.orchestrator.mailbox import OPERATOR_ADDR, ack_messages

    now = now or datetime.now(UTC)
    choice = (choice or "").strip()
    if not choice:
        raise ValueError("Say what you chose and why.")
    row = await pool.fetchrow(
        "SELECT from_agent FROM fleet_messages WHERE id=$1 AND to_project=$2 "
        "AND to_agent IS NULL", message_id, OPERATOR_ADDR)
    if row is None:
        raise ValueError("There is no such request.")
    if _generation(str(row["from_agent"]))[0] != _generation(by)[0]:
        raise ValueError("Only the agent that asked can close its own request.")
    key = f"request:{message_id}"
    if (await later.read_state(pool)).get(key, {}).get("state") != "handed":
        raise ValueError("The operator did not hand this one back to you.")
    await ack_messages(pool, OPERATOR_ADDR, [message_id], reader_agent=OPERATOR_ADDR)
    acts = Actions(pool)
    oid = await acts.create_or_find_object("Postponement", "postponement:" + key, key)
    for name, value in (("choice", choice[:2000]), ("decided_at", now.isoformat()),
                        ("decided_by", by), ("state", "decided")):
        await acts.assert_property(oid, name, value, by, now, 1.0,
                                   evidence_class="self_declared")
    return {"settled": message_id, "choice": choice[:2000]}


async def decided_lines(pool: asyncpg.Pool, since: datetime) -> list[dict[str, Any]]:
    """What was decided in the operator's name since `since`: a request settled by its asker,
    or a thread the asker resolved after it was handed back. [{title, choice, at, source}]."""
    state = await later.read_state(pool)
    out: list[dict[str, Any]] = []
    for key, rec in state.items():
        if rec.get("act") != "you_decide":
            continue
        if rec.get("state") == "decided" and rec.get("decided_at"):
            at = datetime.fromisoformat(str(rec["decided_at"]))
            if at >= since:
                out.append({"title": rec.get("title"), "choice": rec.get("choice"),
                            "at": at.isoformat(), "source": "request"})
        elif rec.get("state") == "handed" and key.startswith("thread:"):
            got = await pool.fetchrow(
                "SELECT s.value #>> '{}' AS status, b.value #>> '{}' AS because, "
                " s.observed_at AS at FROM objects o "
                "JOIN current_assertions s ON s.object_id=o.id AND s.name='status' "
                "LEFT JOIN current_assertions b ON b.object_id=o.id AND b.name='resolved_because' "
                "WHERE o.id=$1::uuid ORDER BY s.observed_at DESC, s.id DESC LIMIT 1",
                key[len("thread:"):])
            if got and got["status"] == "resolved" and got["at"] >= since and \
                    got["at"] >= datetime.fromisoformat(str(rec.get("handed_at"))):
                out.append({"title": rec.get("title"), "choice": got["because"] or "",
                            "at": got["at"].isoformat(), "source": "thread"})
    return sorted(out, key=lambda x: str(x["at"]), reverse=True)
