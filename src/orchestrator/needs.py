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
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

import asyncpg

# how each source is answered: the acts an entry allows go to the route that source already has
VIA = {"session": "/home/send", "request": "/home/answer", "thread": "/work/act"}


def _key(title: str) -> str:
    return re.sub(r"\W+", " ", str(title).lower()).strip()[:60]


def plain_title(title: str) -> str:
    """A title without its shouting prefix ('OPERATOR DECISION:' and the like) and cut short."""
    shout = r"^(operator decision|operator approvals?|owner [a-z]+)[^:]*:\s*"
    t = re.sub(shout, "", str(title), flags=re.I)
    t = re.sub(r"\s+", " ", t).strip() or str(title)
    return t if len(t) <= 140 else t[:139].rsplit(" ", 1)[0] + "\u2026"


def from_home(item: dict[str, Any]) -> dict[str, Any]:
    kind = {"session": "session", "request": "request"}.get(item["kind"], item["kind"])
    return {"source": kind, "id": str(item.get("id") or ""), "title": plain_title(item["title"]),
            "text": item.get("text") or "", "project": item.get("project"),
            "who": item.get("from") or item.get("name"), "since": item.get("at"),
            "label": item.get("label"), "acts": list(item.get("can") or []),
            "via": VIA.get(kind), "session": item.get("session")}


def from_work(item: dict[str, Any]) -> dict[str, Any]:
    return {"source": "thread", "id": item["id"], "title": plain_title(item["title"]),
            "text": "", "project": item.get("project"), "who": item.get("who"),
            "since": item.get("opened"), "touched": item.get("touched"),
            "label": "Waiting on you" if "waiting on you" in str(item.get("why", "")) else "Yours",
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
            continue
        seen[k] = e
        out.append(e)
    return out


async def read_needs(
    pool: asyncpg.Pool, *,
    home: Callable[..., Awaitable[dict[str, Any]]] | None = None,
    work: Callable[..., Awaitable[dict[str, Any]]] | None = None,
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
    joined.sort(key=lambda e: str(e.get("since") or ""), reverse=True)
    sources = Counter(e["source"] for e in joined)
    default = sum(1 for e in joined if e.get("default_owner"))
    return {"items": joined, "count": len(joined),
            "made_of": {"live prompts": sources["session"] + sources["request"],
                        "failures and seats": sources["failure"] + sources["seat"],
                        "open threads waiting on you": sources["thread"] - default,
                        "open threads yours by default": default,
                        "joined as duplicates": len(entries) - len(joined)},
            "older_requests": got_home.get("older_requests", 0)}
