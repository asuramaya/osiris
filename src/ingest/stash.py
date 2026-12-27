"""The commits git makes for itself when somebody puts work aside (`git stash`): nobody's change,
so they are not taken in, and those that were taken in before are hidden, never deleted.

Known by how git builds them, not by their title alone, since a person may call a commit
"WIP on the parser". Git writes the short hash of the commit it stood on into the title:

    index on main: 1a2b3c4 Title            its parent is that commit
    WIP on main: 1a2b3c4 Title              its parents are that commit and the "index on" one
    On main: words of one's own             the same two parents
    untracked files on main: 1a2b3c4 Title  no parent at all
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence

from src.actions.core import Actions

_OWN = re.compile(r"^(WIP on|index on|untracked files on) (?:.+?): ([0-9a-f]{4,64}) ")
_NAMED = re.compile(r"^On (?:.+?): ")
# for a question that lists what a thing is linked with: these are no neighbour of anything
SHOWN = " AND NOT ({0}.type = 'Commit' AND {0}.status = 'archived') "
WHY = "a commit git made for itself when work was put aside (git stash), nobody's change"


def _stands_on(subject: str, kind: str, parents: Sequence[tuple[str, str]]) -> bool:
    m = _OWN.match(subject)
    return m is not None and m[1] == kind and any(
        sha.startswith(m[2][:12]) or m[2].startswith(sha) for sha, _ in parents if sha)


def is_stash(subject: str, parents: Sequence[tuple[str, str]]) -> bool:
    """`parents`: each parent's hash, and its title where it is known."""
    m = _OWN.match(subject)
    if m and m[1] == "untracked files on":
        return not parents
    if m and m[1] == "index on":
        return len(parents) == 1 and _stands_on(subject, "index on", parents)
    if m or _NAMED.match(subject):
        if len(parents) < 2:
            return False
        return any(_stands_on(title, "index on", [p for p in parents if p[0] != sha])
                   for sha, title in parents)
    return False


async def hide_stashes(actions: Actions, actor: str) -> int:
    """Hide the ones taken in before the reader left them out. Each is hidden once: whoever shows
    one again on purpose is not overruled at the next reading."""
    rows = await actions.pool.fetch(
        "SELECT o.id, o.canonical, a.value #>> '{}' AS subject FROM objects o "
        "JOIN current_assertions a ON a.object_id = o.id AND a.name = 'subject' "
        "WHERE o.type = 'Commit' AND o.status = 'active' "
        "AND a.value #>> '{}' ~ '^(WIP on|index on|untracked files on|On) .+: ' "
        "AND NOT EXISTS (SELECT 1 FROM object_events e WHERE e.object_id = o.id "
        "  AND e.event_type = 'archive' AND e.payload ->> 'justification' = $1)", WHY)
    if not rows:
        return 0
    parents: dict[object, dict[str, str]] = defaultdict(dict)
    for r in await actions.pool.fetch(
            "SELECT l.from_id, p.canonical, (SELECT a.value #>> '{}' FROM current_assertions a "
            "  WHERE a.object_id = p.id AND a.name = 'subject' "
            "  ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) AS subject "
            "FROM links l JOIN objects p ON p.id = l.to_id "
            "WHERE l.type = 'follows' AND l.from_id = ANY($1::uuid[])", [r["id"] for r in rows]):
        parents[r["from_id"]][r["canonical"].removeprefix("commit:")] = r["subject"] or ""
    own = {r["id"] for r in rows if is_stash(r["subject"], list(parents[r["id"]].items()))}
    for one in own:
        await actions.set_status(one, "archived", WHY, actor)
    return len(own)
