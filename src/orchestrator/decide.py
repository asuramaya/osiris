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
    "those, come back with that exact question.")

# what the words of an item may suggest, each with the plain name the tooltip gives it
_AREAS: tuple[tuple[str, str], ...] = (
    (r"permission|allow (it|this|access)|grant|approve access|may i run|trust (this|the)",
     "a permission"),
    (r"secur|credential|password|secret|api key|token|encrypt|firewall|vulnerab|\bssh\b",
     "security"),
    (r"merge (the )?(two )?(people|persons|person|identit)|same person|duplicate person|"
     r"merge .{0,30}\bperson\b|is this .{0,20}\bperson\b", "merging people"),
    (r"delete|permanently|destroy|\bdrop\b|erase|wipe|purge|remove for good|irreversible|"
     r"cannot be undone|force.?push", "deleting for good"),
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


async def _deliver(pool: asyncpg.Pool, item: dict[str, Any]) -> tuple[bool, str]:
    """Hand the word to whoever asked, by the route Answer uses for that kind of item."""
    from src.actions.core import Actions
    from src.orchestrator import home_actions, work
    from src.orchestrator.capture import annotate_thread

    src, ident = item["source"], str(item["id"])
    if src == "session":
        return await home_actions.send(str(item.get("session") or ident), DECIDE_TEXT)
    if src == "request":
        return await home_actions.answer(pool, int(ident), DECIDE_TEXT)
    owner = await work._owner_of(pool, ident)
    if owner.lower() in ("operator", "asuramaya", ""):
        return False, "It is yours only by default. No agent asked."
    acts = Actions(pool)
    if not await annotate_thread(acts, ident, f"Handed back to you. {DECIDE_TEXT}",
                                 source=OPERATOR):
        return False, "The thread could not be written to."
    if await work._tell_owner(pool, owner, ident, DECIDE_TEXT):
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
