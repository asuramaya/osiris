"""The story of a thing that is not a request, an answer or a change: an agent, a seat, a person,
a project, a file, a reference, a practice, a worktree, a web address, a blind spot, a
superstition, a tension, a proposal. What it is, its words, who made it and when, and its links
in words, grouped and counted, with the newest few of each. No guess is read unless asked for.

A project can hold tens of thousands of links and an agent thousands: the counts are read from
the links' own index, never by walking them, and only the first few of each group are looked at."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any

import asyncpg

from src.ingest.stash import SHOWN

EXAMPLES = 3
GROUP_MAX = 500            # one group asked for in full: its newest, and how many there are
KIND_SAMPLE = 400          # the other end of a big group is looked at in this many links

# what each kind of thing is called, and which of its facts are shown, in order, the first
# of them being its words
_KINDS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "Agent": ("agent", [("name", "name"), ("source_model", "model"), ("project", "project"),
                        ("session", "session"), ("patronym", "patronym")]),
    "Seat": ("seat", [("handle", "handle"), ("house", "house"), ("intended_model", "model"),
                      ("anchor_cwd", "folder")]),
    "Person": ("person", [("name", "name"), ("role", "role"), ("title", "title")]),
    "Organization": ("organization", [("name", "name"), ("description", "what it is"),
                                      ("headquarters", "headquarters"),
                                      ("funding_type", "funding")]),
    "SoftwareProject": ("project", [("name", "name"), ("lifecycle", "stage"),
                                    ("lifecycle_because", "why"), ("on_disk_path", "folder"),
                                    ("remote_url", "remote")]),
    "File": ("file", [("name", "name"), ("role", "role"), ("ext", "kind of file")]),
    "Reference": ("reference", [("body", "words"), ("name", "name"), ("vendor", "from"),
                                ("topic", "about"), ("source_url", "address")]),
    "Practice": ("practice", [("statement", "the practice"),
                              ("failure_prevented", "what it prevents"),
                              ("surface", "where")]),
    "Worktree": ("worktree", [("branch", "branch"), ("on_disk_path", "folder")]),
    "URL": ("web address", [("project", "project")]),
    "BlindSpot": ("blind spot", [("cannot_see", "cannot see"), ("verify_with", "check with"),
                                 ("surface", "where")]),
    "Superstition": ("superstition", [("statement", "the belief"), ("killed_at", "ended"),
                                      ("killed_by", "ended by")]),
    "Tension": ("tension", [("pole_a", "one side"), ("pole_b", "the other side"),
                            ("lean", "leans"), ("lean_why", "why")]),
    "Proposal": ("proposal", [("candidate", "proposal"), ("status", "status"),
                              ("miner", "proposed by"), ("owner", "owner"),
                              ("evidence_pointer", "evidence"), ("expires_at", "expires")]),
    "Type": ("type", [("description", "what it is"), ("name", "name"), ("kind", "kind")]),
    "SystemSource": ("source", [("role", "role"), ("project", "project")]),
}
THINGS = tuple(_KINDS)

# a link read from its own end ("out") and from the other ("in"), in words
_WORDS: dict[str, tuple[str, str]] = {
    "in_repo": ("belongs to", "holds"), "sent_by": ("sent by", "sent"),
    "addressed_to": ("addressed to", "received"), "broadcast_to": ("broadcast to", "broadcast"),
    "committed_by": ("committed by", "committed"), "authored_by": ("written by", "wrote"),
    "recorded_by": ("recorded by", "recorded"), "closed_by": ("closed by", "closed"),
    "resolved_by": ("settled by", "settled"), "answers": ("answers", "answered by"),
    "decided_in": ("decided in", "decisions made here"),
    "replies_to": ("replies to", "answered by"),
    "owned_by": ("owned by", "owns"), "holds": ("holds", "held by"),
    "follows": ("follows", "followed by"), "cites": ("cites", "cited by"),
    "grounded_by": ("rests on", "supports"), "supersedes": ("replaces", "replaced by"),
    "implements": ("implements", "implemented by"), "narrows": ("narrows", "narrowed by"),
    "same_as": ("same as", "same as"), "informs": ("informs", "informed by"),
    "mentions": ("mentions", "mentioned by"), "works_in": ("works in", "worked in by"),
    "managed_by": ("managed by", "manages"), "spawned_by": ("started by", "started"),
    "acts_for": ("acts for", "acted for by"), "in_thread": ("in the thread of", "holds mail"),
    "noted_in": ("noted in", "notes"), "ruled_by": ("ruled by", "rules"),
}


def _plural(kind: str, n: int) -> str:
    base = {"SoftwareProject": "project", "BlindSpot": "blind spot", "URL": "web address",
            "SystemSource": "source"}.get(kind, kind.lower())
    if n == 1:
        return base
    return base[:-1] + "ies" if base.endswith("y") else base + "s"


def _words(direction: str, link: str, kinds: list[tuple[str, int]], n: int) -> str:
    out, back = _WORDS.get(link, (link.replace("_", " "), link.replace("_", " ") + " (from)"))
    phrase = out if direction == "out" else back
    parts = ", ".join(f"{c:,} {_plural(k, c)}" for k, c in kinds[:3]) or f"{n:,}"
    return f"{phrase}: {parts}"


def _text(value: Any) -> str:
    import json
    if value is None:
        return ""
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        pass
    return value if isinstance(value, str) else json.dumps(value)


async def _short_words(pool: asyncpg.Pool, ids: list[Any]) -> dict[Any, str]:
    if not ids:
        return {}
    rows = await pool.fetch(
        "SELECT object_id, name, value::text AS v FROM assertions "
        "WHERE object_id = ANY($1::uuid[]) AND is_current AND name IN ('summary','subject',"
        "'statement','body','candidate','handle','name','branch','cannot_see','description') "
        "ORDER BY object_id", ids)
    order = ["summary", "subject", "statement", "candidate", "cannot_see", "description",
             "body", "handle", "name", "branch"]
    best: dict[Any, tuple[int, str]] = {}
    for r in rows:
        rank = order.index(r["name"])
        if r["object_id"] not in best or rank < best[r["object_id"]][0]:
            best[r["object_id"]] = (rank, _text(r["v"]))
    return {k: v[1][:200] for k, v in best.items()}


async def _groups(pool: asyncpg.Pool, obj: Any, direction: str) -> list[dict[str, Any]]:
    """The links of one direction, grouped by the kind of link and counted, newest few of each."""
    near, far = ("from_id", "to_id") if direction == "out" else ("to_id", "from_id")
    counts = await pool.fetch(
        f"SELECT l.type, count(*) AS n, max(l.created_at) AS last FROM links l "
        f"JOIN objects o ON o.id = l.{far} WHERE l.{near} = $1 {SHOWN.format('o')}"
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "AND l.type <> 'possible_upstream' GROUP BY l.type ORDER BY count(*) DESC", obj)
    groups: list[dict[str, Any]] = []
    for c in counts:
        rows = await pool.fetch(
            f"SELECT o.id, o.type AS otype, o.canonical, l.created_at FROM links l "
            f"JOIN objects o ON o.id = l.{far} WHERE l.{near} = $1 AND l.type = $2 "
            + SHOWN.format("o") +
            "AND (l.valid_until IS NULL OR l.valid_until > now()) "
            "ORDER BY l.created_at DESC LIMIT $3", obj, c["type"],
            KIND_SAMPLE if c["n"] > EXAMPLES else EXAMPLES)
        kinds: dict[str, int] = {}
        for r in rows:
            kinds[r["otype"]] = kinds.get(r["otype"], 0) + 1
        sampled = c["n"] > len(rows)
        if sampled:     # the kinds of a big group are scaled from its newest links
            scale = c["n"] / max(len(rows), 1)
            kinds = {k: max(1, round(v * scale)) for k, v in kinds.items()}
        ranked = sorted(kinds.items(), key=lambda kv: -kv[1])
        groups.append({
            "direction": direction, "type": c["type"], "n": int(c["n"]), "last": c["last"],
            "kinds": ranked, "sampled": sampled, "rows": rows[:EXAMPLES]})
    return groups


def _example(r: asyncpg.Record, said: dict[Any, str]) -> dict[str, Any]:
    return {"ref": r["canonical"], "kind": r["otype"], "text": said.get(r["id"], ""),
            "at": r["created_at"].isoformat()}


async def _linked(
    pool: asyncpg.Pool, obj: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The groups as they are sent, and as they were read; the biggest first."""
    out_groups, in_groups = await asyncio.gather(
        _groups(pool, obj, "out"), _groups(pool, obj, "in"))
    groups = sorted(out_groups + in_groups, key=lambda g: -g["n"])
    said = await _short_words(pool, [r["id"] for g in groups for r in g["rows"]])
    return [{
        "direction": g["direction"], "type": g["type"], "n": g["n"],
        "kinds": [{"kind": k, "n": n} for k, n in g["kinds"]], "sampled": g["sampled"],
        "words": _words(g["direction"], g["type"], g["kinds"], g["n"]),
        "last": g["last"].isoformat() if g["last"] else None,
        "examples": [_example(r, said) for r in g["rows"]]} for g in groups], groups


async def linked(pool: asyncpg.Pool, obj: Any) -> list[dict[str, Any]]:
    """What a thing is linked with, in groups, each with its number and its newest few."""
    return (await _linked(pool, obj))[0]


async def one_group(
    pool: asyncpg.Pool, obj: Any, link: str, direction: str,
) -> dict[str, Any]:
    """One group: how many there are, and the newest of them, at most `GROUP_MAX`."""
    near, far = ("from_id", "to_id") if direction == "out" else ("to_id", "from_id")
    rows = await pool.fetch(
        "SELECT o.id, o.type AS otype, o.canonical, l.created_at, count(*) OVER () AS n "
        f"FROM links l JOIN objects o ON o.id = l.{far} WHERE l.{near} = $1 AND l.type = $2 "
        + SHOWN.format("o") +
        "AND l.type <> 'possible_upstream' "
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "ORDER BY l.created_at DESC, o.id LIMIT $3", obj, link, GROUP_MAX)
    said = await _short_words(pool, [r["id"] for r in rows])
    return {"n": int(rows[0]["n"]) if rows else 0, "examples": [_example(r, said) for r in rows]}


_MARKS = re.compile(r"^[\s#>*_`\-\d.)(\[\]|~=+]+")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_INLINE = re.compile(r"\*+|`+|~~|(?<!\w)_+|_+(?!\w)")


def plain_title(text: str, limit: int = 120) -> str:
    """The first line of some words as a title, without the marks of the page they came from:
    heading hashes, list numbers, bold stars, back quotes and link brackets."""
    for line in text.splitlines():
        line = _LINK.sub(lambda m: m.group(1), line)
        line = _MARKS.sub("", line).strip()
        line = _INLINE.sub("", line).strip()
        if line:
            return line[:limit].rstrip(" .:;,") if len(line) > limit else line
    return ""


def _person_name(names: list[str], alias: list[str], canonical: str) -> str:
    """A person's name in words: a name that is not an address, else an alias, else what stands
    before the @ of the address, never the address itself."""
    for n in names + alias:
        if n in ("analyst:operator", "operator"):
            return "the operator"
        if n and "@" not in n and not n.startswith("principal:"):
            return n
    for n in names + [canonical.split(":", 1)[-1]]:
        if n.split("@")[0] in ("operator", "analyst:operator"):
            return "the operator"
        local = n.split("@")[0]
        if local:
            return local.replace(".", " ").replace("_", " ").strip()
    return canonical


async def _proposal_words(pool: asyncpg.Pool, raw: str) -> str:
    """A proposal's payload as a sentence: the objects it names by their names, not their ids."""
    import json
    try:
        p = json.loads(raw)
    except ValueError:
        return raw
    if not isinstance(p, dict):
        return raw
    names: dict[str, str] = {}
    ids = [p[k] for k in ("from_id", "to_id") if isinstance(p.get(k), str)]
    if ids:
        try:
            rows = await pool.fetch(
                "SELECT id, canonical FROM objects WHERE id::text = ANY($1)", ids)
            said = await _short_words(pool, [r["id"] for r in rows])
            for r in rows:
                kind_name, _, rest = r["canonical"].partition(":")
                words = said.get(r["id"], "")[:70]
                names[str(r["id"])] = (f"the {kind_name} \u201c{words}\u201d" if words
                                       and kind_name not in ("repo", "ref") else
                                       f"the project {rest}" if kind_name == "repo" else
                                       r["canonical"])
        except asyncpg.PostgresError:
            names = {}
    if p.get("kind") == "link":
        a = names.get(str(p.get("from_id")), "one thing")
        b = names.get(str(p.get("to_id")), "another")
        return (f"Proposes the link '{p.get('link_type', '?')}' from {a} to {b}"
                + (f"; the signal was {p['signal']}" if p.get("signal") else ""))
    return "; ".join(f"{k}: {v}" for k, v in p.items())[:600]


def _holder_words(handle: str, canonical: str) -> str:
    """An agent by its name with a capital and which holder of its seat it is, in words ("Basil,
    generation 50"), not a Roman numeral: a newcomer cannot read "L"."""
    from src.orchestrator.agents import _generation

    name = handle.strip()
    return f"{name[:1].upper()}{name[1:]}, generation {_generation(canonical)[1]}"


async def read_thing(pool: asyncpg.Pool, anchor: asyncpg.Record, *,
                     guesses: bool = False) -> dict[str, Any]:
    """The story of a thing that is not a request, an answer or a change."""
    kind, canonical, obj = anchor["type"], anchor["canonical"], anchor["id"]
    label, wanted = _KINDS[kind]
    facts = await pool.fetch(
        "SELECT name, value::text AS v, source_id, observed_at FROM assertions "
        "WHERE object_id = $1 AND is_current ORDER BY observed_at", obj)
    by_name: dict[str, tuple[str, str, datetime]] = {}
    for f in facts:
        by_name[f["name"]] = (_text(f["v"]), str(f["source_id"] or ""), f["observed_at"])
    fields = [{"label": lab, "value": by_name[name][0][:600]}
              for name, lab in wanted if name in by_name and by_name[name][0]]
    if kind == "Person":
        every: dict[str, list[str]] = {}
        for f in facts:
            every.setdefault(f["name"], []).append(_text(f["v"]))
        who = _person_name(every.get("name", []), every.get("author_alias", []), canonical)
        fields = [f for f in fields if f["label"] != "name"]
        fields.insert(0, {"label": "name", "value": who})
    elif kind == "Reference":
        body = by_name.get("body", ("", "", None))[0]
        row = next((f for f in fields if f["label"] == "words"), None)
        if row is not None:
            row["value"] = body[:600]
    fields = [f for f in fields if not (f["label"] == "ended by" and re.fullmatch(
        r"[0-9a-f]{8}(-[0-9a-f-]{27})?", f["value"]))]
    if kind == "Proposal" and fields:
        fields[0]["value"] = await _proposal_words(pool, by_name["candidate"][0])
        fields = [f for f in fields if f["label"] != "evidence"]
    if kind == "URL":                     # its words are the address itself
        fields.insert(0, {"label": "address", "value": canonical})
    first = next((by_name[n] for n, _ in wanted if n in by_name), None)
    made_by = first[1] if first else None
    changed_at = max((f["observed_at"] for f in facts), default=None)

    links, groups = await _linked(pool, obj)
    out_groups = [g for g in groups if g["direction"] == "out"]
    project = None
    for g in out_groups:
        if g["type"] == "in_repo" and g["rows"]:
            project = g["rows"][0]["canonical"].removeprefix("repo:")
    if kind == "SoftwareProject":
        project = canonical.removeprefix("repo:")
    if project is None and "project" in by_name:
        project = by_name["project"][0] or None
    made_name: str | None = None
    if made_by and made_by.startswith("agent:"):
        from src.orchestrator.story import _handles

        made_name = (await _handles(pool, [made_by])).get(made_by)
        if made_name and made_name.lower().startswith("claude-"):    # a model, not a name
            made_name = None
        if made_name:
            made_name = _holder_words(made_name, made_by)
    elif made_by:      # a system source in a person's words ("fleet-observer": the fleet observer)
        words = made_by.split(":")[-1].replace("-", " ").replace("_", " ").strip()
        made_name = words if words and not any(ch.isdigit() for ch in words) else None
    title = (plain_title(fields[0]["value"]) if fields else "") or canonical
    if kind == "Reference" and "name" in by_name and by_name["name"][0]:
        title = plain_title(by_name["name"][0]) or title
    if kind == "SoftwareProject":
        title = canonical.removeprefix("repo:").rstrip("/").rsplit("/", 1)[-1] or title
    if kind == "Agent":      # as the Map names an agent: its seat's name and which holder it was
        from src.orchestrator.agents import seat_label
        from src.orchestrator.story import _handles

        handle = (await _handles(pool, [canonical])).get(canonical)
        said_label = seat_label(canonical, handle) if handle else None
        if said_label and handle:
            title = _holder_words(handle, canonical)
        elif title.lower().startswith("claude-"):          # a model, not a name: say what it is
            title = f"an agent in {by_name.get('project', ('?',))[0]}"
        if "name" in by_name:
            fields = [f for f in fields if f["label"] != "name"]
            fields.insert(0, {"label": "named", "value": by_name["name"][0]})
    thing = {
        "title": title,
        "text": fields[0]["value"] if fields else "",
        "fields": fields,
        "made_by": made_by, "made_by_name": made_name,
        "made_at": anchor["created_at"].isoformat(),
        "changed_at": changed_at.isoformat() if changed_at else None}
    story: dict[str, Any] = {
        "ref": canonical, "kind": label, "project": project, "thing": thing,
        "links": links, "links_total": sum(g["n"] for g in groups),
        "asked": None, "answered": None, "changed": [],
        "took": {"ask_to_answer_s": None, "answer_to_change_s": None,
                 "ask_to_last_change_s": None},
        "around": None, "exchange": None, "sources": ["links"],
        "guesses_included": bool(guesses)}
    story["id"] = str(obj)
    if guesses:
        rows = await pool.fetch(
            "SELECT b.type, b.canonical FROM links l JOIN objects b ON b.id = l.to_id "
            "WHERE l.from_id = $1 AND l.type = 'possible_upstream' "
            "ORDER BY l.created_at DESC LIMIT 12", obj)
        story["guesses"] = [{"ref": r["canonical"], "type": r["type"], "guess": True}
                            for r in rows]
    return story
