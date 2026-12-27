"""The story of one thing: for a decision, a commit, a message or a work item, in one answer,
what was asked, what was answered or decided, what changed, how long it took, and what the same
agent did just before and just after. Read only: it writes nothing and runs no model.

The words come from the links the graph keeps for the purpose: `replies_to` between mails,
`answers` (a decision to the thread it settles), `decided_in` (a decision to its commit),
`resolved_by` and `closed_by` (a work item to what ended it), and the commit hashes a mail or a
decision names. The guesses (`possible_upstream`, by far the most numerous link) are never read
unless the caller asks for them, and then they stand apart, marked as guesses.

Every project is read the same way; nothing here names one."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any

import asyncpg

CHAIN_MAX = 24            # mails climbed to the root of one exchange, and read below it
FILES_MAX = 40            # changed files named for one commit
AROUND_EACH = 2           # what the agent did before, and after
COMMITS_MAX = 8
_HASH = re.compile(r"\b[0-9a-f]{8,12}\b")
_SHORT = re.compile(r"^[0-9a-f]{6,12}$")
_TEXT_MAX = 1500


def _text(value: Any) -> str:
    """An assertion's value as plain words: the graph keeps strings as JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return str(value)
    return str(value) if isinstance(value, str) else json.dumps(value)


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when is not None else None


def _secs(a: datetime | None, b: datetime | None) -> int | None:
    return int((b - a).total_seconds()) if a is not None and b is not None else None


async def _facts(pool: asyncpg.Pool, ids: list[Any], names: list[str]) -> dict[Any, dict[str, str]]:
    """The current assertions called `names` of each object, as words."""
    if not ids:
        return {}
    out: dict[Any, dict[str, str]] = {i: {} for i in ids}
    for r in await pool.fetch(
            "SELECT object_id, name, value::text AS v FROM assertions "
            "WHERE object_id = ANY($1::uuid[]) AND name = ANY($2::text[]) AND is_current",
            ids, names):
        out[r["object_id"]][r["name"]] = _text(r["v"])
    return out


async def _first_asserted(
    pool: asyncpg.Pool, obj: Any, name: str,
) -> tuple[str, str, datetime | None]:
    """The first words an object was given, who gave them and when (the thread's own question
    as it was first put, not as it was later reworded)."""
    r = await pool.fetchrow(
        "SELECT value::text AS v, source_id, observed_at FROM assertions "
        "WHERE object_id=$1 AND name=$2 ORDER BY observed_at, id LIMIT 1", obj, name)
    return (_text(r["v"]), str(r["source_id"] or ""), r["observed_at"]) if r else ("", "", None)


async def _links_from(pool: asyncpg.Pool, obj: Any, kinds: list[str]) -> list[asyncpg.Record]:
    return list(await pool.fetch(
        "SELECT l.type, b.id, b.type AS otype, b.canonical, b.created_at FROM links l "
        "JOIN objects b ON b.id = l.to_id WHERE l.from_id = $1 AND l.type = ANY($2::text[]) "
        "ORDER BY l.created_at", obj, kinds))


async def _links_to(pool: asyncpg.Pool, obj: Any, kinds: list[str]) -> list[asyncpg.Record]:
    return list(await pool.fetch(
        "SELECT l.type, a.id, a.type AS otype, a.canonical, a.created_at FROM links l "
        "JOIN objects a ON a.id = l.from_id WHERE l.to_id = $1 AND l.type = ANY($2::text[]) "
        "ORDER BY l.created_at", obj, kinds))


async def _resolve(pool: asyncpg.Pool, ref: str) -> asyncpg.Record | None:
    """The object a reference names: a canonical (`decision:954bb8ee31df`), a mail by number
    (`message:27171`, or the bare number), or the first letters of a decision, work item or
    commit."""
    ref = (ref or "").strip()
    if not ref:
        return None
    if ref.isdigit():
        ref = f"message:{ref}"
    sel = "SELECT id, type, canonical, created_at FROM objects "
    if ":" in ref:
        return await pool.fetchrow(sel + "WHERE canonical = $1 AND type IN "
                                   "('Decision','Thread','Commit','Message') LIMIT 1", ref)
    if _SHORT.match(ref):
        return await pool.fetchrow(
            sel + "WHERE type IN ('Decision','Thread','Commit') AND ("
            "canonical LIKE 'decision:' || $1 || '%' OR canonical LIKE 'thread:' || $1 || '%' "
            "OR canonical LIKE 'commit:' || $1 || '%') "
            "ORDER BY (type = 'Decision') DESC, (type = 'Thread') DESC LIMIT 1", ref)
    return None


async def _mail(pool: asyncpg.Pool, mail_id: int) -> dict[str, Any] | None:
    r = await pool.fetchrow(
        "SELECT id, from_agent, to_agent, from_project, to_project, body, grade, reply_to, "
        "created_at FROM fleet_messages WHERE id = $1", mail_id)
    return dict(r) if r else None


def _mail_id(canonical: str) -> int | None:
    m = re.fullmatch(r"message:(\d+)", canonical)
    return int(m.group(1)) if m else None


async def _exchange(pool: asyncpg.Pool, mail_id: int) -> list[dict[str, Any]]:
    """The mails of one exchange, oldest first: the root above this one, and what answers it."""
    chain: list[dict[str, Any]] = []
    cur = await _mail(pool, mail_id)
    seen: set[int] = set()
    up: list[dict[str, Any]] = []
    while cur is not None and cur["id"] not in seen and len(up) < CHAIN_MAX:
        seen.add(cur["id"])
        up.append(cur)
        cur = await _mail(pool, cur["reply_to"]) if cur["reply_to"] else None
    chain = list(reversed(up))
    # replies below the mail that was asked for, by the graph's own replies_to links
    frontier = [mail_id]
    below: list[dict[str, Any]] = []
    while frontier and len(below) < CHAIN_MAX:
        rows = await pool.fetch(
            "SELECT a.canonical FROM links l JOIN objects b ON b.id = l.to_id "
            "JOIN objects a ON a.id = l.from_id "
            "WHERE l.type = 'replies_to' AND b.canonical = ANY($1::text[]) ORDER BY a.created_at",
            [f"message:{i}" for i in frontier])
        frontier = []
        for r in rows:
            mid = _mail_id(r["canonical"])
            if mid is None or mid in seen:
                continue
            seen.add(mid)
            row = await _mail(pool, mid)
            if row is not None:
                below.append(row)
                frontier.append(mid)
    return chain + sorted(below, key=lambda m: (m["created_at"], m["id"]))


def _hashes(*texts: str) -> list[str]:
    found: list[str] = []
    for t in texts:
        for h in _HASH.findall(t or ""):
            if h not in found:
                found.append(h)
    return found


async def _commit_objects(pool: asyncpg.Pool, hashes: list[str]) -> list[asyncpg.Record]:
    """The commits among these words, by their first letters, in the order they were named."""
    out: list[asyncpg.Record] = []
    for h in hashes[:20]:
        r = await pool.fetchrow(
            "SELECT id, canonical, created_at FROM objects WHERE type = 'Commit' "
            "AND canonical LIKE 'commit:' || $1 || '%' LIMIT 1", h[:12])
        if r is not None and all(r["id"] != o["id"] for o in out):
            out.append(r)
    return out


async def _files_of(path: str | None, short: str) -> list[dict[str, str]] | None:
    """The files a commit changed, read from the repository on this machine; None where the
    repository is not here."""
    if not path:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", path, "diff-tree", "--no-commit-id", "--name-status", "-r", "-m",
            "--first-parent", short, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except (OSError, TimeoutError):
        return None
    if proc.returncode != 0:
        return None
    files: list[dict[str, str]] = []
    for line in out.decode("utf-8", "replace").splitlines():
        status, _, name = line.partition("\t")
        if name:
            files.append({"status": status[:1], "path": name})
    return files


async def _commits(pool: asyncpg.Pool, objs: list[asyncpg.Record],
                   files: Any) -> list[dict[str, Any]]:
    ids = [o["id"] for o in objs]
    facts = await _facts(pool, ids, ["subject", "authored_date"])
    out: list[dict[str, Any]] = []
    for o in objs[:COMMITS_MAX]:
        links = await _links_from(pool, o["id"], ["in_repo", "committed_by"])
        repo = next((r["canonical"] for r in links if r["type"] == "in_repo"), None)
        by = next((r["canonical"] for r in links if r["type"] == "committed_by"), None)
        path = None
        if repo:
            p = await pool.fetchval(
                "SELECT a.value::text FROM assertions a JOIN objects s ON s.id = a.object_id "
                "WHERE s.canonical = $1 AND a.name = 'on_disk_path' AND a.is_current LIMIT 1", repo)
            path = _text(p) or None
        short = o["canonical"].removeprefix("commit:")
        changed = await files(path, short)
        when = facts[o["id"]].get("authored_date")
        out.append({
            "hash": short[:8], "title": facts[o["id"]].get("subject", "")[:300],
            "at": when, "repo": (repo or "").removeprefix("repo:") or None,
            "by": by, "files": changed[:FILES_MAX] if changed is not None else None,
            "files_n": len(changed) if changed is not None else None})
    return out


def _when(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except ValueError:
        return None


async def _around(pool: asyncpg.Pool, agent: str | None, at: datetime | None,
                  skip: set[str]) -> dict[str, Any] | None:
    """What this one agent did next to that moment: the mails it sent, the decisions it
    recorded and the work it closed, the nearest few before and after."""
    if not agent or at is None:
        return None
    rows = await pool.fetch(
        "SELECT * FROM ("
        " SELECT 'mail' AS kind, 'message:' || id AS ref, created_at AS at, "
        "  left(body, 220) AS words, to_agent AS other FROM fleet_messages WHERE from_agent = $1"
        " UNION ALL"
        " SELECT 'decision', d.canonical, d.created_at, "
        "  (SELECT left(a.value::text, 220) FROM assertions a WHERE a.object_id = d.id "
        "   AND a.name = 'summary' AND a.is_current LIMIT 1), NULL "
        "  FROM links l JOIN objects d ON d.id = l.from_id JOIN objects g ON g.id = l.to_id "
        "  WHERE l.type = 'recorded_by' AND d.type = 'Decision' AND g.canonical = $1"
        " UNION ALL"
        " SELECT 'closed', t.canonical, l.created_at, "
        "  (SELECT left(a.value::text, 220) FROM assertions a WHERE a.object_id = t.id "
        "   AND a.name = 'summary' AND a.is_current LIMIT 1), NULL "
        "  FROM links l JOIN objects t ON t.id = l.from_id JOIN objects g ON g.id = l.to_id "
        "  WHERE l.type = 'closed_by' AND t.type = 'Thread' AND g.canonical = $1"
        ") x WHERE ref <> ALL($3::text[]) AND at BETWEEN $2::timestamptz - interval '12 hours' "
        "AND $2::timestamptz + interval '12 hours' ORDER BY at", agent, at, list(skip))
    before = [r for r in rows if r["at"] < at][-AROUND_EACH:]
    after = [r for r in rows if r["at"] >= at][:AROUND_EACH]

    def one(r: asyncpg.Record) -> dict[str, Any]:
        return {"kind": r["kind"], "ref": r["ref"], "at": _iso(r["at"]),
                "words": _text(r["words"])[:220], "to": r["other"],
                "seconds": _secs(r["at"], at) if r["at"] < at else _secs(at, r["at"])}
    return {"agent": agent, "before": [one(r) for r in before], "after": [one(r) for r in after]}


async def _guesses(pool: asyncpg.Pool, obj: Any) -> list[dict[str, Any]]:
    """The guesses, only when asked for, apart from the rest: what the graph suspects this
    thing came from. Never a source of the story itself."""
    rows = await pool.fetch(
        "SELECT b.type, b.canonical, l.created_at FROM links l JOIN objects b ON b.id = l.to_id "
        "WHERE l.from_id = $1 AND l.type = 'possible_upstream' "
        "ORDER BY l.created_at DESC LIMIT 12", obj)
    return [{"ref": r["canonical"], "type": r["type"], "guess": True} for r in rows]


async def _handles(pool: asyncpg.Pool, agents: list[str]) -> dict[str, str]:
    from src.orchestrator.seats import held_seat_handles

    agents = [a for a in dict.fromkeys(agents) if a and a.startswith("agent:")]
    return await held_seat_handles(pool, agents) if agents else {}


def _agent_of(source: str) -> str:
    return source if source.startswith("agent:") else ""


async def read_story(
    pool: asyncpg.Pool, ref: str, *, guesses: bool = False,
    files: Any = None,
) -> dict[str, Any] | None:
    """The story of one decision, commit, message or work item, or None where nothing is called
    that. `files` reads the changed files of a commit (tests hand in their own)."""
    files = files or _files_of
    anchor = await _resolve(pool, ref)
    if anchor is None:
        return None
    kind, canonical = anchor["type"], anchor["canonical"]
    asked: dict[str, Any] | None = None
    answered: dict[str, Any] | None = None
    exchange: list[dict[str, Any]] = []
    project: str | None = None
    commit_objs: list[asyncpg.Record] = []
    sources: list[str] = []
    answer_words = ""

    async def thread_ask(t: Any) -> dict[str, Any]:
        words, src, when = await _first_asserted(pool, t, "summary")
        return {"kind": "work item", "ref": None, "who": _agent_of(src), "to": None,
                "at": _iso(when or anchor["created_at"]), "text": words[:_TEXT_MAX],
                "_at": when}

    async def decision_answer(d: Any, did: str) -> dict[str, Any]:
        f = (await _facts(pool, [d], ["summary", "rationale", "kind"]))[d]
        links = await _links_from(pool, d, ["recorded_by", "in_repo"])
        who = next((r["canonical"] for r in links if r["type"] == "recorded_by"), "")
        obj = await pool.fetchrow("SELECT created_at FROM objects WHERE id=$1", d)
        return {"kind": "decision", "ref": did, "who": who, "at": _iso(obj["created_at"]),
                "text": f.get("summary", "")[:_TEXT_MAX], "why": f.get("rationale", "")[:_TEXT_MAX],
                "decision_kind": f.get("kind") or None, "_at": obj["created_at"]}

    async def project_of(o: Any) -> str | None:
        rows = await _links_from(pool, o, ["in_repo"])
        return rows[0]["canonical"].removeprefix("repo:") if rows else None

    if kind == "Message":
        mid = _mail_id(canonical)
        exchange = await _exchange(pool, mid) if mid is not None else []
        sources.append("replies_to")
        me = next((m for m in exchange if m["id"] == mid), None)
        if me is not None:
            parent = next((m for m in exchange if m["id"] == me["reply_to"]), None)
            replies = [m for m in exchange if m["reply_to"] == me["id"]]
            ans_m: dict[str, Any] | None
            if parent is not None:          # this mail answers an earlier one
                ask_m, ans_m = parent, me
            elif replies:                   # this mail was asked, and was answered
                ask_m, ans_m = me, replies[0]
            else:
                ask_m, ans_m = me, None
            asked = {"kind": "mail", "ref": f"message:{ask_m['id']}", "who": ask_m["from_agent"],
                     "to": ask_m["to_agent"] or ask_m["to_project"],
                     "at": _iso(ask_m["created_at"]),
                     "text": ask_m["body"][:_TEXT_MAX], "grade": ask_m["grade"],
                     "_at": ask_m["created_at"]}
            if ans_m is not None:
                answered = {"kind": "reply", "ref": f"message:{ans_m['id']}",
                            "who": ans_m["from_agent"], "at": _iso(ans_m["created_at"]),
                            "text": ans_m["body"][:_TEXT_MAX], "_at": ans_m["created_at"]}
                answer_words = ans_m["body"]
            project = ask_m["from_project"] or ask_m["to_project"]
    elif kind == "Decision":
        d = anchor["id"]
        answered = await decision_answer(d, canonical)
        threads = await _links_from(pool, d, ["answers"])
        sources.append("answers")
        t = next((r for r in threads if r["otype"] == "Thread"), None)
        if t is not None:
            asked = await thread_ask(t["id"])
            asked["ref"] = t["canonical"]
        commit_objs += [r for r in await _links_from(pool, d, ["decided_in"])
                        if r["otype"] == "Commit"]
        sources.append("decided_in")
        project = await project_of(d)
        answer_words = answered["text"] + " " + answered.get("why", "")
    elif kind == "Thread":
        t = anchor["id"]
        asked = await thread_ask(t)
        asked["ref"] = canonical
        decs = [r for r in await _links_to(pool, t, ["answers"]) if r["otype"] == "Decision"]
        sources.append("answers")
        if decs:
            answered = await decision_answer(decs[-1]["id"], decs[-1]["canonical"])
            answer_words = answered["text"] + " " + answered.get("why", "")
            commit_objs += [r for r in await _links_from(pool, decs[-1]["id"], ["decided_in"])
                            if r["otype"] == "Commit"]
            sources.append("decided_in")
        ended = await _links_from(pool, t, ["resolved_by", "closed_by"])
        sources += ["resolved_by", "closed_by"]
        commit_objs += [r for r in ended if r["otype"] == "Commit"]
        if answered is None:
            closer = next((r for r in ended if r["type"] == "closed_by"), None)
            by_dec = next((r for r in ended if r["otype"] == "Decision"), None)
            if by_dec is not None:
                answered = await decision_answer(by_dec["id"], by_dec["canonical"])
                answer_words = answered["text"]
            elif closer is not None:
                f = (await _facts(pool, [t], ["resolved_because", "status"]))[t]
                when = await pool.fetchval(
                    "SELECT created_at FROM links WHERE from_id=$1 AND to_id=$2 "
                    "AND type='closed_by' LIMIT 1", t, closer["id"])
                answered = {"kind": "closed", "ref": canonical, "who": closer["canonical"],
                            "at": _iso(when), "text": f.get("resolved_because", "")[:_TEXT_MAX],
                            "_at": when}
                answer_words = f.get("resolved_because", "")
        project = await project_of(t)
    else:  # a commit: the decisions and work items that name it, and the mails that cite it
        c = anchor["id"]
        commit_objs.append(anchor)
        decs = [r for r in await _links_to(pool, c, ["decided_in"]) if r["otype"] == "Decision"]
        sources.append("decided_in")
        if decs:
            answered = await decision_answer(decs[-1]["id"], decs[-1]["canonical"])
            answer_words = answered["text"]
            ts = [r for r in await _links_from(pool, decs[-1]["id"], ["answers"])
                  if r["otype"] == "Thread"]
            if ts:
                asked = await thread_ask(ts[0]["id"])
                asked["ref"] = ts[0]["canonical"]
                sources.append("answers")
        if answered is None:
            ths = [r for r in await _links_to(pool, c, ["resolved_by"]) if r["otype"] == "Thread"]
            sources.append("resolved_by")
            if ths:
                asked = await thread_ask(ths[0]["id"])
                asked["ref"] = ths[0]["canonical"]
        if answered is None:
            short = canonical.removeprefix("commit:")[:8]
            row = await pool.fetchrow(
                "SELECT id FROM fleet_messages WHERE body LIKE '%' || $1 || '%' AND "
                "created_at >= $2 ORDER BY created_at LIMIT 1", short,
                anchor["created_at"].replace(year=anchor["created_at"].year - 1))
            sources.append("commit hash named in a mail")
            if row is not None:
                ex = await _exchange(pool, row["id"])
                me = next(m for m in ex if m["id"] == row["id"])
                ask_m = next((m for m in ex if m["id"] == me["reply_to"]), {})
                answered = {"kind": "reply", "ref": f"message:{me['id']}", "who": me["from_agent"],
                            "at": _iso(me["created_at"]), "text": me["body"][:_TEXT_MAX],
                            "_at": me["created_at"]}
                answer_words = me["body"]
                if ask_m:
                    asked = {"kind": "mail", "ref": f"message:{ask_m['id']}",
                             "who": ask_m["from_agent"],
                             "to": ask_m["to_agent"] or ask_m["to_project"],
                             "at": _iso(ask_m["created_at"]), "text": ask_m["body"][:_TEXT_MAX],
                             "grade": ask_m["grade"], "_at": ask_m["created_at"]}
                project = ask_m.get("from_project") or me["from_project"]
        if project is None:
            project = await project_of(c)

    # the commits the answer names, then what each one changed
    linked_n = len(commit_objs)
    if kind != "Commit":
        named = await _commit_objects(pool, _hashes(answer_words))
        commit_objs += [n for n in named if all(n["id"] != o["id"] for o in commit_objs)]
        if named:
            sources.append("commit hash named in the answer")
    seen_ids: set[Any] = set()
    uniq = []
    for o in commit_objs:
        if o["id"] not in seen_ids:
            seen_ids.add(o["id"])
            uniq.append(o)
    changed = await _commits(pool, uniq, files)
    # A hash named in words may be the base the work started from, not what it changed: only
    # a commit made after the question was asked can be its answer. Linked ones stand as they are.
    if asked and asked.get("_at") is not None and len(uniq) > linked_n:
        linked = {o["id"] for o in commit_objs[:linked_n]}
        floor = asked["_at"]
        changed = [c for o, c in zip(uniq, changed, strict=False)
                   if o["id"] in linked or (_when(c["at"]) or floor) >= floor]
    if project is None and changed and changed[0]["repo"]:
        project = changed[0]["repo"]

    ask_at = asked.pop("_at", None) if asked else None
    ans_at = answered.pop("_at", None) if answered else None
    commit_times = [t for t in (_when(c["at"]) for c in changed) if t is not None]
    first_change = min(commit_times) if commit_times else None
    last_change = max(commit_times) if commit_times else None
    took = {
        "ask_to_answer_s": _secs(ask_at, ans_at),
        "answer_to_change_s": _secs(ans_at, first_change) if first_change else None,
        "ask_to_last_change_s": _secs(ask_at, last_change) if last_change else None}

    who_agent = (answered or {}).get("who") or ""
    skip = {str(x.get("ref")) for x in (asked, answered) if x}
    around = await _around(pool, who_agent if who_agent.startswith("agent:") else None,
                           ans_at, skip)
    names = await _handles(pool, [
        (asked or {}).get("who", ""), (answered or {}).get("who", ""),
        str((asked or {}).get("to") or ""), *[c["by"] or "" for c in changed],
        *( [around["agent"]] if around else [])])
    for part in (asked, answered):
        if part:
            part["name"] = names.get(part.get("who") or "")
    if asked and asked.get("to"):
        asked["to_name"] = names.get(str(asked["to"]))
    for c in changed:
        c["by_name"] = names.get(c["by"] or "")
    if around:
        around["name"] = names.get(around["agent"])

    story: dict[str, Any] = {
        "ref": canonical,
        "kind": {"Message": "mail", "Thread": "work item"}.get(kind, kind.lower()),
        "project": project, "asked": asked, "answered": answered, "changed": changed,
        "took": took, "around": around, "sources": sorted(set(sources)),
        "exchange": [{"ref": f"message:{m['id']}", "who": m["from_agent"], "to": m["to_agent"],
                      "at": _iso(m["created_at"])} for m in exchange] or None,
        "guesses_included": bool(guesses)}
    if guesses:
        story["guesses"] = await _guesses(pool, anchor["id"])
    return story
