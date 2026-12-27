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
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg

from src.ingest.commit_writers import WRITERS
from src.ingest.stash import SHOWN

CHAIN_MAX = 24            # mails climbed to the root of one exchange, and read below it
FILES_MAX = 40            # changed files named for one commit
AROUND_EACH = 2           # what the agent did before, and after
COMMITS_MAX = 8
NAMED_BEFORE_H = 12       # a hash in the words counts if the commit is at most this much older
_HASH = re.compile(r"\b[0-9a-f]{7,12}\b")
_SHORT = re.compile(r"^[0-9a-f]{6,12}$")
_WHOLE_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_TEXT_MAX = 1500
_PERSON = ("operator", "analyst:operator", "console")     # sources that are the person
_FULL = ("Decision", "Thread", "Commit", "Message")     # told here; the others in story_thing.py


def tells(kind: str) -> bool:
    """Whether there is a story of a thing of this kind, so a page offers one only then."""
    from src.orchestrator.story_thing import THINGS
    return kind in _FULL or kind in THINGS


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
        + SHOWN.format("b") +
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "ORDER BY l.created_at", obj, kinds))


async def _links_to(pool: asyncpg.Pool, obj: Any, kinds: list[str]) -> list[asyncpg.Record]:
    return list(await pool.fetch(
        "SELECT l.type, a.id, a.type AS otype, a.canonical, a.created_at FROM links l "
        "JOIN objects a ON a.id = l.from_id WHERE l.to_id = $1 AND l.type = ANY($2::text[]) "
        + SHOWN.format("a") +
        "AND (l.valid_until IS NULL OR l.valid_until > now()) "
        "ORDER BY l.created_at", obj, kinds))


async def _resolve(pool: asyncpg.Pool, ref: str) -> asyncpg.Record | None:
    """The object a reference names: a canonical (`decision:3d4e5f6a7b8c`), a mail by number
    (`message:27171`, or the bare number), or the first letters of a decision, work item or
    commit."""
    ref = (ref or "").strip()
    if not ref:
        return None
    sel = "SELECT id, type, canonical, created_at FROM objects "
    if ref.isdigit():
        mail = await pool.fetchrow(sel + "WHERE canonical = $1 LIMIT 1", f"message:{ref}")
        if mail is not None or not _SHORT.match(ref):
            return mail             # else digits only by chance: the first letters of an id
    if ":" in ref:
        found = await pool.fetchrow(
            sel + "WHERE canonical = $1 ORDER BY (type IN ('Decision','Thread','Commit',"
            "'Message')) DESC, type LIMIT 1", ref)
        short = re.fullmatch(r"(commit|decision|thread):([0-9a-f]{6,11})", ref.lower())
        if found is None and short:       # a name by its first letters, as the page writes it
            found = await pool.fetchrow(
                sel + "WHERE canonical LIKE $1 || '%' AND type = $2 ORDER BY created_at LIMIT 1",
                f"{short.group(1)}:{short.group(2)}", short.group(1).capitalize())
        return found
    if _WHOLE_ID.match(ref):         # the id the console's own lists carry
        return await pool.fetchrow(sel + "WHERE id = $1::text::uuid", ref)
    if _SHORT.match(ref):
        found = await pool.fetchrow(
            sel + "WHERE type IN ('Decision','Thread','Commit') AND ("
            "canonical LIKE 'decision:' || $1 || '%' OR canonical LIKE 'thread:' || $1 || '%' "
            "OR canonical LIKE 'commit:' || $1 || '%') "
            "ORDER BY (type = 'Decision') DESC, (type = 'Thread') DESC LIMIT 1", ref)
        if found is None and len(ref) == 8:      # the first letters of an id, as agents write it
            found = await pool.fetchrow(
                sel + "WHERE id BETWEEN ($1 || '-0000-0000-0000-000000000000')::uuid "
                "AND ($1 || '-ffff-ffff-ffff-ffffffffffff')::uuid ORDER BY created_at LIMIT 1", ref)
        return found
    return None


async def _mail(pool: asyncpg.Pool, mail_id: int) -> dict[str, Any] | None:
    r = await pool.fetchrow(
        "SELECT id, from_agent, to_agent, from_project, to_project, body, grade, reply_to, "
        "created_at, headline FROM fleet_messages WHERE id = $1", mail_id)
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


# words that make the hash after them the place the work started from, not the work
_BASE = re.compile(
    r"(\b(on top of|based? on|base:?|onto|rebased on|from|since|after|over|on the)(?!\w)"
    r"[^.;:\n]{0,24}"
    r"|\b(main|master)( is| at)?\s*[:(=]?\s*|\bon [\w./-]+\s*|\bat\s*[:(=]?\s*)$")


def _hashes(*texts: str) -> list[str]:
    """The commit hashes these words name, in order, leaving out the hash of a base ("on top of
    <hash>", "main is <hash>", "on <branch> <hash>", the start of a range) and numbers that only
    look like one."""
    found: list[str] = []
    for t in texts:
        t = t or ""
        for m in _HASH.finditer(t):
            h = m.group(0)
            if not re.search(r"[a-f]", h) or h in found:
                continue
            if _BASE.search(t[max(0, m.start() - 36):m.start()].lower()):
                continue
            if t[m.end():m.end() + 2] == "..":      # the start of a range is where it began
                continue
            found.append(h)
    return found


_GIT_SEEN: dict[str, tuple[float, dict[str, Any] | None]] = {}
_GIT_KEEP_S = 600.0      # a commit found in a repository is remembered this long
_GIT_NOT_S = 120.0       # a hash found in none is not looked for again for this long


async def _repo_paths(pool: asyncpg.Pool, first: str | None) -> list[tuple[str, str]]:
    """(project, folder) of every project whose folder is on this machine, the story's own first."""
    rows = await pool.fetch(
        "SELECT s.canonical, a.value::text AS v FROM assertions a JOIN objects s "
        "ON s.id = a.object_id WHERE s.type = 'SoftwareProject' AND a.name = 'on_disk_path' "
        "AND a.is_current")
    found = [(r["canonical"].removeprefix("repo:"), _text(r["v"])) for r in rows if _text(r["v"])]
    return sorted(found, key=lambda x: x[0] != first)


# One small shell asks every folder, twelve at a time: starting 48 programs out of a large server
# took it 1.7 s, and starting one takes a few ms. $1 the hashes, then the folders in their order.
# A hash a repository does not hold is passed over, it never hides the others.
_ASK_GIT = (
    'h=$1; shift; i=0; for p; do git -C "$p" log --no-walk=unsorted --ignore-missing '
    '--format="$i%x1f%H%x1f%cI%x1f%s" $h -- 2>/dev/null & i=$((i+1)); '
    '[ $((i%12)) -eq 0 ] && wait; done; wait')


async def _git_has(paths: list[str], hashes: list[str]) -> list[dict[str, dict[str, str]]]:
    """For each folder, which of these hashes its repository holds as a commit, with the title
    and the day it was made."""
    got: list[dict[str, dict[str, str]]] = [{} for _ in paths]
    if not paths or not hashes:
        return got
    try:
        proc = await asyncio.create_subprocess_exec(
            "sh", "-c", _ASK_GIT, "sh", " ".join(hashes), *paths,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
    except (OSError, TimeoutError):
        return got
    for line in out.decode("utf-8", "replace").splitlines():
        n, _, rest = line.partition("\x1f")
        full, _, rest = rest.partition("\x1f")
        at, _, title = rest.partition("\x1f")
        for h in hashes:
            if full.startswith(h) and n.isdigit():
                got[int(n)][h] = {"full": full, "at": at, "title": title}
    return got


async def _commit_objects(pool: asyncpg.Pool, hashes: list[str],
                          project: str | None = None) -> list[Any]:
    """The commits among these words, in the order they were named: those the graph holds, and
    for the rest (made a minute ago, or in a project the graph no longer follows) the ones the
    repositories on this machine hold."""
    out: list[Any] = []
    missing: list[str] = []
    for h in hashes[:20]:
        r = await pool.fetchrow(
            "SELECT id, canonical, created_at FROM objects WHERE type = 'Commit' "
            "AND canonical LIKE 'commit:' || $1 || '%' LIMIT 1", h[:12])
        if r is None:
            missing.append(h)
        elif all(o.get("id") != r["id"] if isinstance(o, dict) else o["id"] != r["id"]
                 for o in out):
            out.append(r)
    now = time.monotonic()
    for h in list(missing):               # what was looked for lately is not looked for again
        seen = _GIT_SEEN.get(h)
        if seen is not None and now - seen[0] < (_GIT_KEEP_S if seen[1] else _GIT_NOT_S):
            missing.remove(h)
            if seen[1]:
                out.append(seen[1])
    if missing:
        paths = await _repo_paths(pool, project)
        # the story's own project first; the others only for what it does not hold
        own = 1 if paths and paths[0][0] == project else 0
        left = set(missing)
        for part in (paths[:own], paths[own:]):
            found = await _git_has([path for _, path in part], list(missing))
            for (repo, path), hits in zip(part, found, strict=True):
                for h, info in hits.items():
                    if h in missing:
                        hit = {"id": None, "canonical": f"commit:{info['full']}",
                               "git": info, "path": path, "repo": repo}
                        out.append(hit)
                        _GIT_SEEN[h] = (now, hit)
                        missing.remove(h)
        for h in left & set(missing):             # not in any repository here, for a while
            _GIT_SEEN[h] = (now, None)
        while len(_GIT_SEEN) > 500:
            _GIT_SEEN.pop(next(iter(_GIT_SEEN)))
    return out


async def _files_of(path: str | None, short: str) -> list[dict[str, str]] | None:
    """The files a commit changed, read from the repository on this machine; None where the
    repository is not here."""
    if not path:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "-C", path, "diff-tree", "--root", "--no-commit-id", "--name-status", "-r",
            "-m", "--first-parent", short, stdout=asyncio.subprocess.PIPE,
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


# Who wrote a commit, where that is certain (src/ingest/commit_writers.py): one answer for the
# story, the moment and Before / After. The folder's holder is not taken for the writer.
_WRITERS = WRITERS


async def _commits(pool: asyncpg.Pool, objs: list[Any], files: Any) -> list[dict[str, Any]]:
    """What each commit is and the files it changed, read beside each other."""
    ids = [o["id"] for o in objs if not isinstance(o, dict)]
    facts = await _facts(pool, ids, ["subject", "authored_date"])

    def written(ref: str) -> tuple[str | None, bool | None]:
        w = _WRITERS.of.get(ref)
        return (w.agent, w.joined) if w is not None else (None, None)

    async def one(o: Any) -> dict[str, Any]:
        if isinstance(o, dict):         # not in the graph: read from the repository itself
            short = o["canonical"].removeprefix("commit:")
            changed = await files(o["path"], short)
            return {
                "hash": short[:8], "title": o["git"]["title"][:300], "at": o["git"]["at"],
                "repo": o["repo"], "by": None, "from_git": True,
                "files": changed[:FILES_MAX] if changed is not None else None,
                "files_n": len(changed) if changed is not None else None}
        links = await _links_from(pool, o["id"], ["in_repo"])
        repo = next((r["canonical"] for r in links if r["type"] == "in_repo"), None)
        path = None
        if repo:
            p = await pool.fetchval(
                "SELECT a.value::text FROM assertions a JOIN objects s ON s.id = a.object_id "
                "WHERE s.canonical = $1 AND a.name = 'on_disk_path' AND a.is_current LIMIT 1", repo)
            path = _text(p) or None
        short = o["canonical"].removeprefix("commit:")
        changed = await files(path, short)
        by, joined = written(o["canonical"])
        return {
            "hash": short[:8], "title": facts[o["id"]].get("subject", "")[:300],
            "at": facts[o["id"]].get("authored_date"),
            "repo": (repo or "").removeprefix("repo:") or None,
            "by": by, "joined": joined,
            "files": changed[:FILES_MAX] if changed is not None else None,
            "files_n": len(changed) if changed is not None else None}

    return list(await asyncio.gather(*(one(o) for o in objs[:COMMITS_MAX])))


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
    rows = [r for r in rows if not _AUTOMATIC.match(_text(r["words"]))]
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


# what a line typed into a conversation is when it was not a person: mail notices the service
# injects, hook texts, notifications, summaries of an earlier session, commands
_NOT_A_PERSON = ("┌─ osiris mail", "stop hook feedback", "[system", "<task-notification",
                 "<command-name", "<local-command", "caveat:", "this session is being continued",
                 "api error", "[request interrupted", "<pasted_content", "note: the file",
                 "the summarized conversation")
_A_TAG = re.compile(r"^<[a-z][\w-]*[ />]")        # a line that opens with a tag is not typed
_RAW_USER = re.compile(rb'"type"\s*:\s*"user"')
_RAW_TIME = re.compile(rb'"timestamp"\s*:\s*"([^"]+)"')
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
PERSON_BACK_MIN = 45   # a person's words further back than this are not taken for the request
PERSON_READ_MAX = 4 * 1024 * 1024


def _typed_words(obj: dict[str, Any]) -> str:
    """The words a person typed in this transcript line, or "" where it was a tool answer, an
    injected notice or anything else."""
    if obj.get("type") != "user" or obj.get("isMeta") or obj.get("isSidechain"):
        return ""
    content = (obj.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(b.get("type") == "tool_result" for b in content if isinstance(b, dict)):
            return ""
        content = "\n".join(str(b.get("text", "")) for b in content
                            if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(content, str):
        return ""
    text = _REMINDER.sub("", content).strip()
    if not text or text.lower().startswith(_NOT_A_PERSON) or _A_TAG.match(text):
        return ""
    return text


def _last_person_words(path: Any, before: datetime) -> dict[str, Any] | None:
    from src.orchestrator.conversation import newest_first

    read = 0
    for _start, raw in newest_first(path, path.stat().st_size):
        if raw is None:
            continue
        read += len(raw)
        if read > PERSON_READ_MAX:
            return None
        # the cheap look first: only a person's line, with the time it was written, is parsed
        if not _RAW_USER.search(raw) or b"tool_result" in raw:
            continue
        stamp = _RAW_TIME.search(raw)
        when = _when(stamp.group(1).decode().replace("Z", "+00:00")) if stamp else None
        if when is None or when > before:
            continue
        if before - when > timedelta(minutes=PERSON_BACK_MIN):
            return None
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        words = _typed_words(obj)
        if words:
            return {"text": words[:_TEXT_MAX], "at": when}
    return None


async def _person_words(pool: asyncpg.Pool, agent: str | None,
                        before: datetime | None) -> dict[str, Any] | None:
    """A request typed by a person into an agent's own conversation is not a mail. It is taken
    only where the link is certain: the conversation of the same session as the agent that did
    the work, and the last words of a person in it before that work, no notice or hook text
    between."""
    if not agent or before is None:
        return None
    job_dir = await pool.fetchval(
        "SELECT job_dir FROM agent_mounts WHERE agent_id = $1 AND job_dir IS NOT NULL "
        "ORDER BY last_seen DESC LIMIT 1", agent)
    if not job_dir:
        return None
    from src.orchestrator import conversation

    def read() -> dict[str, Any] | None:
        state = conversation.find_job(str(job_dir).rstrip("/").rsplit("/", 1)[-1])
        path = conversation.find_transcript(state) if state else None
        return _last_person_words(path, before) if path else None
    return await asyncio.to_thread(read)


async def _plain_names(pool: asyncpg.Pool, who: list[Any]) -> dict[str, str]:
    """A plain name for each address of a mail: an agent by its seat or its name, a seat by its
    handle, a program as "the system", the person as "the operator". Unknown ones are left out."""
    named: dict[str, str] = {}
    ids = [str(w) for w in dict.fromkeys(who) if w]
    named.update(await _handles(pool, [i for i in ids if i.startswith("agent:")]))
    for i in ids:
        if i.startswith(("cron:", "system:", "deploy:")):
            named[i] = "the system"
        elif i in _PERSON or i == "operator":
            named[i] = "the operator"
    seats = [i for i in ids if i.startswith("seat:")]
    if seats:
        for r in await pool.fetch(
                "SELECT o.canonical, a.value::text AS v FROM objects o JOIN assertions a "
                "ON a.object_id = o.id WHERE o.type = 'Seat' AND o.canonical = ANY($1::text[]) "
                "AND a.name = 'handle' AND a.is_current", seats):
            named[r["canonical"]] = _text(r["v"])
    return named


async def _handles(pool: asyncpg.Pool, agents: list[str]) -> dict[str, str]:
    """A person's word for each agent: the handle of the seat it held, else the name it was
    given. An agent with neither has no name here, never its id."""
    from src.orchestrator.seats import held_seat_handles

    agents = [a for a in dict.fromkeys(agents) if a and a.startswith("agent:")]
    if not agents:
        return {}
    got = dict(await held_seat_handles(pool, agents))
    rest = [a for a in agents if a not in got]
    if rest:
        for r in await pool.fetch(
                "SELECT o.canonical, a.value::text AS v FROM objects o JOIN assertions a "
                "ON a.object_id = o.id WHERE o.type = 'Agent' AND o.canonical = ANY($1::text[]) "
                "AND a.name = 'name' AND a.is_current", rest):
            name = _text(r["v"]).strip()
            if name and not name.startswith(("agent:", "claude-")):    # an id, a model: no name
                got.setdefault(r["canonical"], name)
    return got


# "From <name>, on mail <number>." in front of the words is the mail's address, not its subject
_ADDRESS_FRONT = re.compile(
    r"^\s*from [\w .'-]{1,30}?,?\s+(?:on|about|re|in reply to)\s+(?:mail|mails)\s+\d+"
    r"[^.:\n]{0,40}[.:]\s*",
    re.I)


def _titled(text: Any) -> str:
    return _ADDRESS_FRONT.sub("", str(text or ""), count=1) or str(text or "")


# what a machine wrote in the agent's name: the note a compaction leaves, the line a stop
# leaves, the notices of the system; they stand in no story of what the agent did
_AUTOMATIC = re.compile(
    r"^\s*(?:[\w.-]+ )?just compaction\b|"
    r"^\s*[\w.-]+'s (?:memory was condensed|conversation was cleared|memory was renewed);|"
    r"^\s*stopping;|^\s*not delivered yet:|"
    r"^\s*obligation (?:hygiene|stale)|^\s*deploy [0-9a-f]{6,}:|^\s*(?:mount|settle)d? by hook",
    re.I)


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
    if kind not in _FULL:
        from src.orchestrator.story_thing import THINGS, read_thing
        return await read_thing(pool, anchor, guesses=guesses) if kind in THINGS else None
    asked: dict[str, Any] | None = None
    answered: dict[str, Any] | None = None
    exchange: list[dict[str, Any]] = []
    project: str | None = None
    commit_objs: list[asyncpg.Record] = []
    sources: list[str] = []
    answer_words = ""

    async def thread_ask(t: Any) -> dict[str, Any]:
        words, src, when = await _first_asserted(pool, t, "summary")
        owner = next((r["canonical"] for r in await _links_from(pool, t, ["owned_by"])
                      if r["otype"] in ("Seat", "Agent")), None)
        return {"kind": "work item", "ref": None, "who": _agent_of(src), "to": owner,
                "at": _iso(when or anchor["created_at"]), "text": words[:_TEXT_MAX],
                "_at": when}

    async def decision_answer(d: Any, did: str) -> dict[str, Any]:
        f = (await _facts(pool, [d], ["summary", "rationale", "kind"]))[d]
        links = await _links_from(pool, d, ["recorded_by", "in_repo"])
        _, src, _ = await _first_asserted(pool, d, "summary")
        who = _agent_of(src) or next(
            (r["canonical"] for r in links if r["type"] == "recorded_by"), "")
        if not who and src in _PERSON:       # said at the console by the person
            who = src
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
                     "_at": ask_m["created_at"], "_headline": ask_m.get("headline")}
            if ask_m["from_agent"].startswith(("cron:", "system:", "deploy:")):
                asked["automated"] = True        # a notice from the system, not a request
            if ans_m is not None:
                answered = {"kind": "reply", "ref": f"message:{ans_m['id']}",
                            "who": ans_m["from_agent"], "at": _iso(ans_m["created_at"]),
                            "text": ans_m["body"][:_TEXT_MAX], "_at": ans_m["created_at"],
                            "_headline": ans_m.get("headline")}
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
        # the commits a mail asks about are context, not changes, unless it was answered
        # (a report that was received names the work it reports)
        ask_words = (asked or {}).get("text", "") if answered is not None else ""
        named = await _commit_objects(pool, _hashes(answer_words, ask_words), project)
        commit_objs += named
        if named:
            sources.append("commit hash named in the words")
    seen_ids: set[str] = set()
    uniq: list[Any] = []
    for o in commit_objs:
        if o["canonical"] not in seen_ids:
            seen_ids.add(o["canonical"])
            uniq.append(o)
    changed = await _commits(pool, uniq, files)
    # A hash named in words is a subject, not always a change: a commit a report names is shown
    # as a name beside the story, never under Changed. Only the commits the graph links to the
    # thing (decided_in, resolved_by) or the commit itself are its changes. A commit made long
    # before the question was asked is not even its subject.
    linked = {o["canonical"] for o in commit_objs[:linked_n]}
    names_in_words: list[dict[str, Any]] = []
    if len(uniq) > linked_n:
        floor = asked["_at"] - timedelta(hours=NAMED_BEFORE_H) if (
            asked and asked.get("_at") is not None) else None
        for o, c in zip(uniq, changed, strict=False):
            if o["canonical"] not in linked and (
                    floor is None or (_when(c["at"]) or floor) >= floor):
                names_in_words.append(c)
        changed = [c for o, c in zip(uniq, changed, strict=False) if o["canonical"] in linked]
    if changed or names_in_words:   # who wrote them is worked out behind the reader, and kept
        stamps = [t for t in (_when(c["at"]) for c in changed + names_in_words) if t is not None]
        _WRITERS.warm(pool, (min(stamps) if stamps else datetime.now(UTC))
                      - timedelta(days=1))
    if project is None and changed and changed[0]["repo"]:
        project = changed[0]["repo"]

    ask_for: dict[str, Any] | None = None       # the ask it was made for (the asked_by link)
    if kind in ("Decision", "Thread"):
        link = await pool.fetchrow(
            "SELECT b.canonical, l.properties FROM links l JOIN objects b ON b.id = l.to_id "
            "WHERE l.from_id = $1 AND l.type = 'asked_by' ORDER BY l.created_at LIMIT 1",
            anchor["id"])
        row = await _mail(pool, _mail_id(link["canonical"]) or 0) if link else None
        if row is not None and link is not None:
            props = link["properties"]
            how = (json.loads(props) if isinstance(props, str) else props or {}).get("how")
            ask_for = {
                "kind": "mail", "ref": f"message:{row['id']}", "who": row["from_agent"],
                "to": row["to_agent"] or row["to_project"], "at": _iso(row["created_at"]),
                "text": row["body"][:_TEXT_MAX], "grade": row["grade"],
                "relation": "asked" if how == "named" else "made while working on",
                "_at": row["created_at"], "_headline": row.get("headline")}
            sources.append("asked_by")
            if asked is None:
                asked = dict(ask_for)
    if asked is None:
        agent = (answered or {}).get("who") or next(
            (c["by"] for c in changed if c.get("by")), "")
        moment = (answered or {}).get("_at") or next(
            (t for t in (_when(c["at"]) for c in changed) if t is not None), None)
        person = await _person_words(pool, agent if agent.startswith("agent:") else None, moment)
        if person is not None:
            asked = {"kind": "person", "ref": None, "who": None, "to": agent,
                     "at": _iso(person["at"]), "text": person["text"], "_at": person["at"],
                     "before_the_work_s": _secs(person["at"], moment),
                     "via": "the last words of a person in the conversation of the same "
                            "session before the work"}
            sources.append("conversation")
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
    if not who_agent and kind == "Commit" and changed and changed[0].get("by"):
        # a commit's own story: next to what its writer did then (the one answer for who wrote it)
        who_agent, ans_at = changed[0]["by"], _when(changed[0]["at"])
    skip = {str(x.get("ref")) for x in (asked, answered) if x}
    around = await _around(pool, who_agent if who_agent.startswith("agent:") else None,
                           ans_at, skip)
    names = await _handles(pool, [
        (asked or {}).get("who", ""), (answered or {}).get("who", ""),
        str((asked or {}).get("to") or ""),
        *[c["by"] or "" for c in changed + names_in_words],
        (ask_for or {}).get("who", ""), *( [around["agent"]] if around else [])])
    for part in (asked, answered, ask_for):
        if part:
            part["name"] = names.get(part.get("who") or "") or (
                "the operator" if part.get("who") in _PERSON else None)
    if asked and asked.get("to"):
        asked["to_name"] = names.get(str(asked["to"]))
    for c in changed + names_in_words:
        c["by_name"] = names.get(c["by"] or "")
    if around:
        around["name"] = names.get(around["agent"])

    from src.orchestrator.line_title import line_title

    talkers = await _plain_names(
        pool, [x for m in exchange for x in (m["from_agent"], m["to_agent"])])

    if ask_for is not None:
        ask_for.pop("_at", None)
    for part in (asked, answered, ask_for):
        if part:
            part["line"] = line_title(_titled(part.get("text")), part.pop("_headline", None))

    story: dict[str, Any] = {
        "ref": canonical,
        "kind": {"Message": "mail", "Thread": "work item"}.get(kind, kind.lower()),
        "project": project, "asked": asked, "asked_by": ask_for, "answered": answered,
        "changed": changed, "names": names_in_words,
        "took": took, "around": around, "sources": sorted(set(sources)),
        "exchange": [{"ref": f"message:{m['id']}", "who": m["from_agent"], "to": m["to_agent"],
                      "name": talkers.get(str(m["from_agent"])),
                      "to_name": talkers.get(str(m["to_agent"])),
                      "at": _iso(m["created_at"]), "text": str(m["body"] or "")[:_TEXT_MAX],
                      "line": line_title(_titled(m["body"]), m.get("headline"))}
                     for m in exchange] or None,
        "guesses_included": bool(guesses)}
    story["id"] = str(anchor["id"])
    if kind == "Thread":
        story["state"] = (await _facts(pool, [anchor["id"]], ["status"]))[anchor["id"]].get(
            "status") or "open"
    if guesses:
        story["guesses"] = await _guesses(pool, anchor["id"])
    return story
