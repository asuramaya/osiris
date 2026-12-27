"""Which of the names a chat uses are things the graph knows, in one read.

A line of a conversation may name a decision (by its address or the first letters of its id), a
work item, a commit (its hash) or a mail (by its number). The page asks for every name
of the lines it has drawn at once, and gets back, for each name the graph really knows, what to
open its story with. A name nobody knows is left out: the page makes no link for it.
"""
from __future__ import annotations

import re
from typing import Any

import asyncpg

NAMES_MAX = 300
_FULL = re.compile(r"^(decision|thread|commit):([0-9a-f]{6,12})$")
_MAIL = re.compile(r"^(?:message:)?(\d{1,9})$")
_HEX = re.compile(r"^[0-9a-f]{7,40}$")
_EIGHT = re.compile(r"^[0-9a-f]{8}$")


def _clean(names: list[Any]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in names[:NAMES_MAX]:
        name = str(raw or "").strip().lower()
        if 0 < len(name) <= 60:
            seen[name] = None
    return list(seen)


async def known(pool: asyncpg.Pool, names: list[Any]) -> dict[str, str]:
    """{name as sent: the reference to open its story with}, for the names the graph knows."""
    wanted = _clean(names)
    out: dict[str, str] = {}
    mails: dict[str, int] = {}
    prefixes: dict[str, tuple[str | None, str]] = {}
    for name in wanted:
        if m := _MAIL.match(name):
            mails[name] = int(m.group(1))
        elif m := _FULL.match(name):
            prefixes[name] = (m.group(1), m.group(2))
        elif _HEX.match(name):
            prefixes[name] = (None, name[:12])      # a whole hash is the first twelve letters
    if mails:
        rows = await pool.fetch(
            "SELECT id FROM fleet_messages WHERE id = ANY($1::bigint[])", list(set(mails.values())))
        have = {int(r["id"]) for r in rows}
        out.update({n: f"message:{i}" for n, i in mails.items() if i in have})
        # one id in forty begins with eight digits and no letter: no mail has that number
        prefixes.update({n: (None, n) for n in mails if n not in out and _EIGHT.match(n)})
    if prefixes:
        keys = list(prefixes)
        # by range on the pattern index (type, canonical), never by a LIKE built in the query
        rows = await pool.fetch(
            "SELECT k.name, f.canonical FROM unnest($1::text[], $2::text[], $3::text[]) "
            "AS k(name, kind, pre) CROSS JOIN LATERAL ("
            " SELECT x.canonical FROM (VALUES (1, 'decision', 'Decision'), "
            "  (2, 'thread', 'Thread'), (3, 'commit', 'Commit')) AS w(rank, kind, type) "
            "  CROSS JOIN LATERAL ("
            "   SELECT o.canonical FROM objects o WHERE o.type = w.type "
            "   AND o.canonical ~>=~ (w.kind || ':' || k.pre) "
            "   AND o.canonical ~<~ (w.kind || ':' || k.pre || 'g') "
            "   AND o.status NOT IN ('archived','merged','retired') LIMIT 1) x "
            "  WHERE k.kind = '' OR k.kind = w.kind ORDER BY w.rank LIMIT 1) f",
            keys, [prefixes[k][0] or "" for k in keys], [prefixes[k][1] for k in keys])
        out.update({str(r["name"]): str(r["canonical"]) for r in rows})
        # exactly eight letters are also the first letters of the object's own id, as agents
        # write them (a kind word and eight letters): looked for by id range, for kinds with a story
        again = [k for k in keys if k not in out and _EIGHT.match(k) and prefixes[k][0] is None]
        if again:
            rows = await pool.fetch(
                "SELECT k.name, f.canonical FROM unnest($1::text[]) AS k(name) "
                "CROSS JOIN LATERAL (SELECT o.canonical FROM objects o "
                " WHERE o.id BETWEEN (k.name || '-0000-0000-0000-000000000000')::uuid "
                " AND (k.name || '-ffff-ffff-ffff-ffffffffffff')::uuid "
                " AND o.type IN ('Decision','Thread','Commit') "
                " AND o.status NOT IN ('archived','merged','retired') "
                " ORDER BY o.created_at LIMIT 1) f", again)
            out.update({str(r["name"]): str(r["canonical"]) for r in rows})
    return out
