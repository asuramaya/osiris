"""Automatic onboarding at session start.

The SessionStart hook (scripts/osiris_whisper.py, installed at user scope so it runs for
every session on the machine) posts here before the agent's first token; the server mounts it
and hands back the one paragraph that makes an unrecognized session a known fleet member:
its name, its project, its mail, what happened while its lineage was inactive. The agent
starts up already registered with Osiris, since every agent writes to the graph and every
agent arrives already mounted.

Reuses the whole tested mount path (resolve_identity -> register_agent -> save_mount): the
hook-derived job_dir (~/.claude/jobs/<sid[:8]>, the harness's own scheme, verified live)
makes the registration DURABLE and the identity ANCHORED, so the trigger's liveness probe
sees the tab and mail takes the deliver lane, never a duplicate-minting wake. Fail-open by
design: the hook prints a manual-mount hint when this endpoint is unreachable, and a
session that never got this automatic onboarding can always mount by hand.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

import asyncpg
from cryptography.fernet import InvalidToken

from src.actions.core import Actions
from src.ingest.sessions import locate_current_transcript
from src.ingest.soul_crypto import get_soul_fernet, is_encrypted, open_line
from src.ingest.soul_dicts import ensure_dictionaries
from src.ingest.transcript_store import identity_reading
from src.orchestrator import forks, harness_process, mounts
from src.orchestrator.agents import register_agent, resolve_identity
from src.orchestrator.mailbox import desk_briefs_from, settle_history_at_join, unread_counts


async def fork_seat(
    actions: Actions, *, job_dir: str | None, root: Path | None = None,
) -> str | None:
    """The PARENT this session's transcript proves it is a `--fork-session --resume` copy
    of, or None if no such transcript exists or it names nobody. TWO PARALLEL LIVE
    CONVERSATIONS under one agent's name: see forks.py for the full analysis. Ask the
    transcript's own record uuids who its parent is before minting it a second identity.

    NARROWED to ONLY the genuine transcript-copy archaeology: the caller (`automount`)
    treats a resolved parent here as a DOTTED CHILD (`_fork_child`), never the parent's own
    identity, correct for a real fork (two live processes), wrong for `resumed_job_seat`'s
    own case (one conversation, a new anchor) which used to live in this same function and
    is now split out below.

    Called ONLY when the registry has no row for this anchor, i.e. once, at a session's
    startup, and memoized from there. A session that is nobody's child pays one ~1s disk
    sweep, ever.
    """
    if not job_dir:
        return None
    base = root or (Path.home() / ".claude/projects")
    path = await asyncio.to_thread(
        locate_current_transcript, base, job_dir, anchored_only=True)
    if path is None:
        return None
    try:
        return await forks.seat_of_fork(actions.pool, path, root=base)
    except Exception:  # noqa: BLE001 - identity may degrade, but startup onboarding must never die
        return None


async def resumed_job_seat(
    actions: Actions, *, job_dir: str | None, root: Path | None = None,
) -> str | None:
    """THE BRIDGED RESUME: the session-picker/daemon-backend resume (ctrl+a) mints a NEW
    job for the continued conversation but writes NO transcript of its own (appends
    continue in the resumed session's file), so `fork_seat`'s own archaeology finds nothing
    and this agent would be minted a duplicate. The harness's own job state
    (jobs/<sid8>/state.json: resumeSessionId) names who it continues.

    ONE CONVERSATION, ONE WINDOW: genuinely NOT a fork (split out from `fork_seat`), the
    caller adopts the resolved seat OUTRIGHT, the same literal rebind `ledgered`/`viewed`
    already get, never `_fork_child`'s dotted-child treatment: there is only ever one live
    process here, nothing to distinguish from its own parent.

    Only meaningful when `fork_seat` already found no transcript to search at all (a real
    transcript, even one with an unmatched parent, means this path does not apply)."""
    if not job_dir:
        return None
    base = root or (Path.home() / ".claude/projects")
    if await asyncio.to_thread(
            locate_current_transcript, base, job_dir, anchored_only=True) is not None:
        return None  # a real transcript exists: fork_seat's own archaeology owns this case
    prior = mounts.resumed_anchor(job_dir)
    rec = await mounts.find_mount(actions.pool, job_dir=prior) if prior else None
    return rec.agent_id if rec else None


async def _fork_child(
    actions: Actions, *, parent_agent: str, session_id: str, project: str | None, actor: str,
) -> str | None:
    """FORKS ARE SUBAGENTS OF THE CURRENT GENERATION, NOT SUCCESSIONS: a session
    `fork_seat`/`bridged_seat` resolved to `parent_agent` is the whole conversation, but
    never a succession. Mint/find it as a DOTTED CHILD of that parent (patronym e.g.
    'Example XXV.1', spawned_by-linked, no seat of its own), the exact shape a sidechain
    Task-tool spawn already carries. Reuses `register_spawn` (lineage.py) outright, the
    same edges, the same patronym mechanism, never a second implementation. `session_id[:8]`
    matches the raw id shape a natural fresh mint would already use (resolve_identity's own
    convention), so this claims EXACTLY the canonical a plain mint would have anyway: the
    fix is in the WIRING (spawned_by + patronym via register_spawn), never a new naming
    scheme. None only on an unusable raw id (an empty session_id); the caller falls back to
    the parent's own id rather than lose the rebind."""
    from src.orchestrator.lineage import register_spawn

    return await register_spawn(
        actions, session_id[:8], agent_type="fork", parent_agent=parent_agent,
        project=project, session=session_id, witnessed=True)


# A generous line-count tail, not a byte one (soul_lines has no cumulative byte column to
# window on cheaply): trigger.py's own resident-signature scan windows by bytes
# (_RESIDENT_TAIL_BYTES) because it reads a FILE; this reads store ROWS, so a line count
# is the natural unit. 2000 lines comfortably covers a compact_boundary's own act (a mount
# or send close to the last thing the prior session did before compacting).
_COMPACT_SEAT_TAIL_LINES = 2000
_COMPACT_SEAT_SCAN_BATCH = 5000


async def _find_anchor_sid_containing(
    pool: asyncpg.Pool, harness: str, needle: str,
) -> str | None:
    """Which `anchor_sid` (if any) carries a `soul_lines` row whose plaintext contains
    `needle`. `compact_seat`'s own scoped uuid search, extracted so its docstring's
    encryption note (above) has one function to point at. DECRYPT-AND-SCAN, batched,
    stopping at the first match: Fernet ciphertext carries no plaintext substring a
    database-side scan (LIKE, an index, anything) could ever match, so this is
    unavoidably a full walk in the worst case: see `compact_seat`'s own docstring for
    why that cost is accepted rather than silently returning a wrong (empty) answer.
    Ordered by `(anchor_sid, line_idx)` so a resumable/idempotent re-scan is possible
    in principle, though this call never actually resumes one (it always runs once,
    start to finish, per `compact_seat` invocation)."""
    await ensure_dictionaries(pool)
    fernet = await asyncio.to_thread(get_soul_fernet)
    needle_bytes = needle.encode()
    cursor: tuple[str, int] | None = None
    while True:
        if cursor is None:
            rows = await pool.fetch(
                "SELECT anchor_sid, line_idx, raw_line FROM soul_lines WHERE harness=$1 "
                "ORDER BY anchor_sid, line_idx LIMIT $2", harness, _COMPACT_SEAT_SCAN_BATCH)
        else:
            sid, idx = cursor
            rows = await pool.fetch(
                "SELECT anchor_sid, line_idx, raw_line FROM soul_lines WHERE harness=$1 "
                "AND (anchor_sid, line_idx) > ($2, $3) ORDER BY anchor_sid, line_idx LIMIT $4",
                harness, sid, idx, _COMPACT_SEAT_SCAN_BATCH)
        if not rows:
            return None
        for row in rows:
            raw = bytes(row["raw_line"])
            if is_encrypted(raw):
                try:
                    plaintext = open_line(fernet, raw)
                except InvalidToken:
                    continue
            else:
                plaintext = raw  # legacy plaintext, pre-migration
            if needle_bytes in plaintext:
                return str(row["anchor_sid"])
        last = rows[-1]
        cursor = (last["anchor_sid"], last["line_idx"])


async def compact_seat(
    actions: Actions, *, job_dir: str | None, root: Path | None = None,
) -> str | None:
    """THE MANUAL COMPACT: `/compact` mints a NEW session id whose first line is a
    `compact_boundary` system entry carrying `logicalParentUuid`, the uuid of the PRIOR
    session's own last message. Osiris never read this field anywhere (grep confirmed
    zero hits before this), so a manual compact's first automatic-onboarding pass found no
    fork (`fork_seat` matches a COPIED transcript's shared first-record uuid; this is a
    fresh file sharing nothing), no bound row, no ledgered sid, no bridge, and minted a
    brand-new root instead of the lineage's next heir, stranding the seat's own `holds`
    link on the DEAD prior generation forever (one observed case: the seat stayed bound to
    its old generation id while the live agent became an unrelated, newly-minted identity
    that nothing ever resumes into).

    Finds which anchor_sid's own `soul_lines` carries a line whose `uuid` equals this
    transcript's `logicalParentUuid`. ENCRYPTION AT REST RETIRED THE ORIGINAL FAST PATH
    HERE: this used to be a bytea `LIKE` scan straight against `raw_line` (measured live
    against a real observed uuid, ~0.3s over ~1M rows). Fernet ciphertext carries no
    plaintext substring a `LIKE` scan (or any index) could ever match, so that approach is
    gone, not merely slower. `_find_anchor_sid_containing` below now decrypts-and-scans,
    batched, stopping at the first match: meaningfully slower in the worst case (a
    full-table walk, decrypting as it goes) but correctness has to win here, since a
    silently-broken substring search reproduces the exact incident this path exists to fix,
    and "fires only once per genuine manual compact, never a primary-path operation" is
    still true regardless of the constant. A real plaintext search index (extracting each
    line's own `uuid` field at ingest time into a separate, unencrypted column) is the
    proper long-term fix and is NOT built here: flagged as a named follow-up, not silently
    accepted as good enough forever.

    RESOLVES BY ACT, NEVER BY ASSERTION ALONE: the same anchor-leak class this whole family
    belongs to, where a hand-run `claude --resume` from an unrelated shell can stamp the
    graph's `anchor_sid:<sid>` assertion to the WRONG lineage. `ledger_seat` trusts that
    assertion outright; this path does not. It reads the owning session's own recent
    `soul_lines` tail and calls `newest_signatures` (the shared classifier,
    `orchestrator.signatures`, lifted out of trigger.py so this write-adjacent path and the
    resume gate read the same evidence without an import cycle) for the newest ACT
    signature: a mount/send result is the AGENT's own act, ranked above the assertion,
    which is graph state a third party's automatic onboarding could have poisoned.
    `ledger_seat`'s own resolution then serves only as a CROSS-CHECK: agreement resolves via
    the act's own lineage head (`lineage_head`, never a raw generation-max scan; merges and
    healed remnants are its job, not this path's to re-derive); a disagreement REFUSES
    outright (returns None, names both sides in the log) rather than picking either side,
    the same never-guess posture `_resident_verdict` already takes on a positive mismatch.
    No act found in the tail at all: refuse too (a greeting alone is hearsay, never sole
    grounds to mint an heir), falls through to a fresh mint, same as before this path
    existed.

    Called ONLY when the registry has no row for this anchor, same gate as `fork_seat`,
    and, like `fork_seat`, memoized from there by the caller."""
    if not job_dir:
        return None
    base = root or (Path.home() / ".claude/projects")
    path = await asyncio.to_thread(
        locate_current_transcript, base, job_dir, anchored_only=True)
    if path is None:
        return None
    def _read_first_line() -> bytes:
        with open(path, "rb") as f:
            return f.readline()
    try:
        first_line = await asyncio.to_thread(_read_first_line)
    except OSError:
        return None
    try:
        d = json.loads(first_line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("subtype") != "compact_boundary":
        return None
    parent_uuid = d.get("logicalParentUuid")
    if not isinstance(parent_uuid, str) or not parent_uuid:
        return None
    owner_sid = await _find_anchor_sid_containing(actions.pool, "claude-code", parent_uuid)
    if owner_sid is None:
        return None
    from src.orchestrator.agents import _generation, lineage_head
    from src.orchestrator.signatures import newest_signatures

    fernet = await asyncio.to_thread(get_soul_fernet)
    rows = await actions.pool.fetch(
        "SELECT raw_line FROM soul_lines WHERE harness='claude-code' AND anchor_sid=$1 "
        "ORDER BY line_idx DESC LIMIT $2", owner_sid, _COMPACT_SEAT_TAIL_LINES)
    lines = []
    for r in reversed(rows):
        raw = bytes(r["raw_line"])
        if is_encrypted(raw):
            try:
                plaintext = open_line(fernet, raw)
            except InvalidToken:
                continue
        else:
            plaintext = raw  # legacy plaintext, pre-migration
        lines.append(plaintext.decode("utf-8", errors="replace"))
    act_signature, _whisper = newest_signatures(lines)
    if act_signature is None:
        return None  # nothing signed in the owning session's own tail: refuse, never guess
    assertion_owner = await ledger_seat(actions, sid_prefix=owner_sid)
    if (assertion_owner is not None
            and _generation(assertion_owner)[0] != _generation(act_signature)[0]):
        return None  # the act and the graph's own assertion name different lineages,
                     # a positive disagreement, resolved by neither side
    return await lineage_head(actions.pool, act_signature)


async def view_seat(
    actions: Actions, *, transcript_path: str, session_id: str,
    jobs_home: Path | None = None,
) -> str | None:
    """The seat a VIEW continues, the fix for a duplicate-registration bug. A live session
    attached through a new tab fires an automatic-onboarding call under the TAB's sid: no
    state.json result (that is the daemon's own artifact), no transcript of its own
    (appends continue in the real session's file), so every archaeology in fork_seat finds
    nobody and a duplicate row is minted beside the living original. But the hook itself
    names the conversation it continues: transcript_path. When that file belongs to ANOTHER
    session's sid and that session holds a mount row, this tab is a window onto that agent,
    so adopt it and mint nothing. Returns None for a session appending its own transcript
    (genuinely fresh)."""
    name = Path(transcript_path or "").name
    if not name.endswith(".jsonl"):
        return None
    tsid = name[: -len(".jsonl")]
    if len(tsid) < 8 or tsid[:8] == (session_id or "")[:8]:
        return None
    prior = _derive_job_dir(tsid, jobs_home=jobs_home)
    rec = await mounts.find_mount(actions.pool, job_dir=prior) if prior else None
    return rec.agent_id if rec else None


async def _lineage_handle(actions: Actions, base: str) -> str | None:
    """The lineage's claimed handle, freshest generation's word. Lineage-wide because
    claims land on generation objects while the lineage is asked about as a whole."""
    val = await actions.pool.fetchval(
        "SELECT h.value #>> '{}' FROM current_assertions h "
        "JOIN objects ho ON ho.id=h.object_id AND ho.type='Agent' "
        "WHERE h.name='handle' AND (ho.canonical=$1 OR ho.canonical LIKE $1||'-%') "
        "ORDER BY h.observed_at DESC, h.id DESC LIMIT 1", base)
    return str(val) if val else None


async def office_seat(
    actions: Actions, *, cwd: str, office_root: Path | None = None,
    agents_json: Any = None, read_exe: Any = None, read_cwd: Any = None,
) -> str | None:
    """The seat whose OFFICE this cwd is: IDENTITY AT STARTUP for office-born sessions. The
    point of the seat-office model is that a session doesn't have to end its lineage or
    mint a new agent just because it's starting fresh in a known office; an earlier gap let
    the first fresh launch at a seat's office wake as an unrelated, freshly-minted agent
    instead. An office is single-tenant BY CONSTRUCTION (named for its seat), so the office
    itself is identity evidence: a fresh session starting up there IS the seat's next life,
    never an unrecognized caller.

    THE DEED IS THE AUTHORITY: office ownership is an identity fact and lives in the
    GRAPH, an `office` assertion on the lineage. Mount rows are MORTAL (SessionEnd releases
    them), so a seat that died holds none, yet death is exactly when this path matters. The
    row match survives only as a fallback for offices deeded before the deed existed.
    Either way this path binds only when the directory name matches the lineage's claimed
    handle, and only when that lineage holds NO live pulse: two parallel fresh contexts
    must never both be the seat (succession is never parallel); the second is a guest and
    mints exactly as before."""
    from src.orchestrator.agents import _generation

    root = office_root or (Path.home() / ".osiris" / "seats")
    p = Path(cwd or "")
    if p.parent != root:
        return None
    head: str | None = None
    deeded = await actions.pool.fetchval(
        "SELECT o.canonical FROM current_assertions d "
        "JOIN objects o ON o.id=d.object_id AND o.type='Agent' AND o.status='active' "
        "WHERE d.name='office' AND d.value #>> '{}' = $1 "
        "ORDER BY d.observed_at DESC, d.id DESC LIMIT 1", cwd)
    if deeded:
        base = _generation(str(deeded))[0]
        handle = await _lineage_handle(actions, base)
        if handle and handle.lower() == p.name.lower():
            # the deed may sit on an older generation: this path opens for the FRESHEST
            gens = [str(r["canonical"]) for r in await actions.pool.fetch(
                "SELECT canonical FROM objects WHERE type='Agent' AND status='active' "
                "AND (canonical=$1 OR canonical LIKE $1||'-%')", base)]
            same = [c for c in gens if _generation(c)[0] == base]
            head = max(same, key=lambda c: _generation(c)[1], default=str(deeded))
    if head is None:
        head = await actions.pool.fetchval(
            "SELECT m.agent_id FROM agent_mounts m "
            "JOIN objects ho ON (m.agent_id = ho.canonical OR m.agent_id LIKE ho.canonical||'-%') "
            "JOIN current_assertions h ON h.object_id=ho.id AND h.name='handle' "
            "WHERE m.cwd=$1 AND lower(h.value #>> '{}') = $2 "
            "ORDER BY m.last_seen DESC LIMIT 1", cwd, p.name.lower())
    if head is None:
        # THE SEAT'S OWN WORD, last resort: the two lookups above both depend on evidence
        # that can go missing out from under a live holder (the deed's cwd string drifting
        # from a symlink/trailing-slash variant, or the holder's own agent_mounts rows all
        # aging past every mount-drop sweep while it slept). Neither absence means the
        # office is vacant; `binding_of_handle` reads the graph's own authoritative "who
        # holds the seat named for this office" fact directly off the active `holds` link,
        # the same record `bind_holder`/`rehold_seat` themselves write and the one thing a
        # currently-seated lineage can never lose track of. A session resuming at a live
        # seat's office with nothing else pointing back to it must find the incumbent here,
        # never fall through to the fresh mint below (the exact shape that minted a
        # stranger onto a sleeping seat's office on every DM-wake resume: neither lookup
        # above ever matched the dormant lineage, and nothing stood between that miss and
        # a birth).
        from src.orchestrator.seats import binding_of_handle

        binding = await binding_of_handle(actions.pool, p.name)
        if binding:
            head = binding["holder"]
    if not head:
        return None
    base = _generation(str(head))[0]
    # ONE LIVENESS AUTHORITY for the "register_agent/mount on an occupied seat" case: this
    # fires only for an UNNAMED lineage's first office-claim, never on every mount, so it is
    # safe to cross-check here. A fresh agent_mounts row alone used to be enough to call the
    # lineage "alive" and refuse the office-birth mint, but that missed one real case: a
    # fresh/refreshing row for a generation with NO harness-confirmed process behind it.
    # Fetch every fresh row in this lineage, then ask registry_census ONCE (not once per
    # row, since it's a real subprocess+/proc walk, worth paying here because this path is
    # rare, not worth paying N times over) whether ANY of them is actually occupied.
    fresh_rows = await actions.pool.fetch(
        "SELECT DISTINCT agent_id FROM agent_mounts "
        "WHERE (agent_id=$1 OR agent_id LIKE $1||'-%') "
        "AND last_seen > now() - interval '15 minutes'", base)
    alive = False
    if fresh_rows:
        from src.orchestrator.mounts import registry_census

        census = await registry_census(
            actions.pool, agents_json=agents_json, read_exe=read_exe, read_cwd=read_cwd)
        matched_ids = {m.get("agent_id") for m in census.get("matched", [])}
        alive = any(str(r["agent_id"]) in matched_ids for r in fresh_rows)
    # a JUST-BORN heir has a deliberately pulseless row (a heartbeat is earned by an act,
    # never granted by a greeting), so the seat is also taken when the lineage minted a
    # generation moments ago: two fresh launches seconds apart must not both be the seat
    just_minted = await actions.pool.fetchval(
        "SELECT max(a.observed_at) > now() - interval '15 minutes' "
        "FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE a.name='minted_because' "
        "AND (o.canonical=$1 OR o.canonical LIKE $1||'-%')", base)
    return None if (alive or just_minted) else str(head)


async def office_claim(
    actions: Actions, *, cwd: str, agent_id: str, office_root: Path | None = None,
    agents_json: Any = None, read_exe: Any = None, read_cwd: Any = None,
) -> str | None:
    """THE FIRST ACT SEATS YOU, the fix for an earlier incident where a background
    title-generator process got treated as a real agent: the office path hands a fresh
    session NOTHING at the greeting, since automatic onboarding fires for plumbing
    (bridge stubs, title generators, background spares) exactly as it fires for real
    agents, and at startup there is no evidence to tell them apart. Identity is earned by
    an act, never granted by a greeting, the same heartbeat rule extended to identity.
    Called from the ACT sites (mount(), the re-attach): a still-anonymous session standing
    in a seat's office at its first authenticated call IS the seat's next life; the caller
    mints with mint_reason='office-birth'. A stub never calls, so it can never be seated."""
    from src.orchestrator.agents import _generation

    root = office_root or (Path.home() / ".osiris" / "seats")
    if Path(cwd or "").parent != root:
        return None
    base = _generation(agent_id)[0]
    if await _lineage_handle(actions, base):
        return None          # already somebody named: never re-earned through this path
    return await office_seat(
        actions, cwd=cwd, office_root=office_root,
        agents_json=agents_json, read_exe=read_exe, read_cwd=read_cwd)


_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _sid8(session_id: str) -> str:
    """The 8-char anchor a session id keys on: `session-<uuid>` (DSH depth-0) folds
    to the uuid's first 8, every other shape (DSH bare-uuid subagent ids included)
    keeps its own first 8. The ledger and the self-evident lanes MUST agree on this
    grammar: a raw DSH depth-0 id truncated to 8 is `session-` for EVERY session on
    the machine, one colliding key for them all."""
    sid = (session_id or "").strip().lower()
    if sid.startswith("session-") and len(sid) == len("session-") + 36:
        return sid[len("session-"):][:8]
    return sid[:8]


async def ledger_seat(actions: Actions, *, sid_prefix: str) -> str | None:
    """THE SESSION LEDGER, read side: a sid, once bound to a registered agent, is a GRAPH
    fact. In one observed incident the registry row was the only record of a given job
    directory's owner, so one wrong release orphaned a live agent and the office path
    seated its own re-onboarding as a false successor. A KNOWN sid REBINDS, to its
    lineage's living head, and never mints, whatever the registry says. Accepts a full sid
    or its 8-char anchor form."""
    from src.orchestrator.agents import _generation

    sid = (sid_prefix or "").strip().lower()
    if len(sid) < 8:
        return None
    # the assertion NAME carries the anchor (anchor_sid:<sid8>): current_assertions keeps
    # ONE winner per (object, name), so a shared name would give a many-sid lineage
    # amnesia: each sid must be its own fact (caught live at the first backfill)
    owner = await actions.pool.fetchval(
        "SELECT o.canonical FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.status='active' "
        "WHERE a.name = 'anchor_sid:' || $1 "
        "ORDER BY a.observed_at DESC, a.id DESC LIMIT 1", _sid8(sid))
    if owner is None:
        return None
    base = _generation(str(owner))[0]
    gens = [str(r["canonical"]) for r in await actions.pool.fetch(
        "SELECT canonical FROM objects WHERE type='Agent' AND status='active' "
        "AND (canonical=$1 OR canonical LIKE $1||'-%')", base)]
    same = [c for c in gens if _generation(c)[0] == base]
    return max(same, key=lambda c: _generation(c)[1], default=str(owner))


class BridgeAmbiguity(Exception):
    """A bridge_session_id names more than one living lineage: the write-side race
    (see `record_bridge_anchor`) landed it on two different registered agents before the
    lock existed, or landed via some other path the lock doesn't cover. current_assertions
    permits this as a legitimate multi-source SET; the read side must not silently pick a
    winner, it refuses loudly and lets the caller fall back to the next path (office_hint)
    instead."""


async def bridged_seat(actions: Actions, *, bridge_session_id: str) -> str | None:
    """THE BRIDGE: a second fork class `fork_seat` cannot see. `--fork-session --resume`
    COPIES a transcript (fork_seat/forks.py's own path, keyed on a shared first-record
    uuid), but the harness's own background-job fork (an Agent-tool or task-orchestration
    spawn, `sessionKind: 'bg'` in the transcript) starts a genuinely FRESH record chain: no
    shared uuid, no parentSessionId field, nothing forks.py's archaeology can find. It IS
    nobody's child to that mechanism, exactly the gap that once let a background fork mint
    an unrelated new identity in one afternoon.

    What the harness DOES give this class: CLAUDE_CODE_BRIDGE_SESSION_ID, a stable
    identifier present in the child's environment at startup, naming the one continuing
    conversation across however many process-level forks/resumes/compactions occur. A KNOWN
    bridge id REBINDS to its lineage's living head, exactly as `ledger_seat` does for a
    known sid, never mints a new identity for a session that merely happens to share a
    process.

    RAISES `BridgeAmbiguity` when the bridge id's current assertions span more than one
    lineage: a bare `ORDER BY observed_at DESC LIMIT 1` would silently pick whichever wrote
    last, which is exactly how a race between two concurrent automount calls used to rebind
    onto the wrong seat. One lineage writing the SAME bridge id more than once (ordinary
    repeated bridging) is not ambiguous and never raises."""
    from src.orchestrator.agents import _generation

    bid = (bridge_session_id or "").strip()
    if not bid:
        return None
    owners = [str(r["canonical"]) for r in await actions.pool.fetch(
        "SELECT o.canonical FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.status='active' "
        "WHERE a.name='bridge_session_id' AND a.value #>> '{}' = $1 "
        "ORDER BY a.observed_at DESC", bid)]
    if not owners:
        return None
    bases = {_generation(c)[0] for c in owners}
    if len(bases) > 1:
        raise BridgeAmbiguity(
            f"bridge id {bid!r} names {len(bases)} different lineages "
            f"({', '.join(sorted(bases))}), refusing to guess the last writer; this "
            "must be resolved by hand (retire_assertion on the stray row), not guessed away")
    base = next(iter(bases))
    gens = [str(r["canonical"]) for r in await actions.pool.fetch(
        "SELECT canonical FROM objects WHERE type='Agent' AND status='active' "
        "AND (canonical=$1 OR canonical LIKE $1||'-%')", base)]
    same = [c for c in gens if _generation(c)[0] == base]
    return max(same, key=lambda c: _generation(c)[1], default=base)


async def _seat_has_a_real_holder(pool: Any, seat_id: str, agent_id: str) -> bool:
    """True when `seat_id` is held by an agent of ANOTHER lineage than `agent_id` that is live
    now or has ever mounted. A vacant seat, a seat already held by this lineage, and a seat
    whose holder never ran at all (a binding that points at nothing) are all free to take."""
    from src.orchestrator.agents import _generation
    from src.orchestrator.mounts import agent_liveness
    from src.orchestrator.seats import seat_occupancy

    occ = await seat_occupancy(pool, seat_id)
    holder = occ["holder"]
    if not holder or _generation(holder)[0] == _generation(agent_id)[0]:
        return False
    if occ["live"]:
        return True
    return bool((await agent_liveness(pool, holder))["ever_mounted"])


async def mechanical_seat_mount(
    actions: Actions, *, cwd: str, project: str | None, agent_id: str, actor: str,
) -> dict[str, Any] | None:
    """MECHANICAL SEAT MOUNT: if a project can be auto-mounted, a seat can be auto-mounted
    mechanically too. One observed gap: two agent mount rows in the same project tree, one
    reading seat_id None, the other with no seat at all. A DIFFERENT SHAPE than every other
    path above: those each answer "whose prior life is this session" (rebind
    ident.agent_id to an EXISTING agent); this one answers "does this cwd DECLARE a seat"
    and, if so, makes THIS fresh session's own agent_id the seat's holder from startup, the
    same declared-identity exception class the spawned_by child already is (a project tree
    explicitly naming its own seat, or an already-bound tree_cwd, IS a declaration before
    this session's first run, never an unrecognized caller's greeting), never a rebind of
    who this session IS.

    `tree_seat_hint` finds the declared HANDLE (an established tree_cwd binding first, the
    `.osiris` pin's `seat = "<handle>"` line otherwise). An undeclared handle MINTS fresh
    under the project's own coordinator seat (`mint_seat`'s own process, its own guards,
    never a second copy); a mint refusal (no coordinator, a Person-handle collision, a
    near-miss) degrades to None rather than blocking the ordinary project-only mount,
    fail-open, same rule every other best-effort write in this module holds to. Binds
    `agent_id` as the seat's holder and stamps `tree_cwd=cwd` (idempotent: a return visit
    to an already-bound tree changes nothing). None means: no declaration at all, or the
    declaration could not be honored, the caller's ordinary mount proceeds unchanged."""
    from src.orchestrator.seats import (
        bind_holder,
        bind_seat_tree,
        project_coordinator_seat,
        seat_by_handle,
        tree_seat_hint,
    )

    handle = await tree_seat_hint(actions.pool, cwd=cwd)
    if handle is None:
        return None
    existing = await seat_by_handle(actions.pool, handle)
    minted = False
    if existing is None:
        if not project:
            return None
        coordinator = await project_coordinator_seat(actions.pool, project)
        if coordinator is None:
            return None
        from src.orchestrator.mintseat import mint_seat

        receipt = await mint_seat(actions, manager=coordinator, handle=handle,
                                  project=project, actor=actor)
        if receipt.get("error"):
            return None
        existing = await seat_by_handle(actions.pool, handle)
        if existing is None:
            return None
        minted = True
    if not minted and await _seat_has_a_real_holder(actions.pool, existing["seat_id"], agent_id):
        # A VISITOR, NOT AN OWNER: the tree names this seat, but the seat already has a
        # holder with a real past, and this fresh session has no lineage of its own to
        # succeed it with. Taking the seat here is how a disposable probe once captured a
        # live seat (every send and wake to the real lineage then failed). Naming a seat
        # in a pin makes a session a visitor to it; the holder's own return, a deliberate
        # claim, or `rehold` is how a seat changes hands.
        return None
    try:
        await bind_holder(actions, seat_id=existing["seat_id"], agent_id=agent_id,
                          source=actor)
    except Exception:  # noqa: BLE001 - fail-open: automatic onboarding must land regardless
        return None
    try:
        # bind_seat_tree is OPERATOR-OR-MANAGER GATED (a wrong/hostile rebind is a
        # code-execution vector at the seat's next launch, per this module's own governing
        # rule); the automount hook's own `actor` is neither, so this passes the "console"
        # sentinel explicitly: a mechanical consequence of the .osiris pin's own
        # declaration, never a live agent's discretionary act, the same authority class
        # establish_office's own mechanical writes already use. Best-effort: the holder
        # binding above is the identity that matters; a failed tree stamp never undoes it.
        await bind_seat_tree(actions, seat_id=existing["seat_id"], tree_cwd=cwd,
                             actor="console", because="mechanical seat mount: "
                             "the .osiris pin declared this seat for this tree")
    except Exception:  # noqa: BLE001 - best-effort, see above
        pass
    return {"seat_id": existing["seat_id"], "handle": existing["handle"],
           "house": existing["house"], "minted": minted}


async def record_bridge_anchor(
    actions: Actions, *, agent_id: str, bridge_session_id: str, actor: str,
) -> bool:
    """File the bridge_session_id -> agent fact, once, at startup: the SAME rule
    `record_session_anchor` follows: a process environment is evidence that disappears (it cannot
    answer for this lineage's next fork once this session ends), so the fact must be
    captured while it is still observable, never re-derived from a live process later.
    Idempotent: a bridge id already on any active agent's record files nothing.

    SERIALIZED under the SAME `mint_lock` discipline `register_agent` uses, keyed on the
    bridge id itself rather than a lineage root, since the lineage is exactly what's
    undecided until this call resolves. Two concurrent automount calls carrying the
    identical CLAUDE_CODE_BRIDGE_SESSION_ID (plausible: several background forks of one
    conversation booting near-simultaneously) used to both pass the exists-check before
    either committed, landing the SAME bridge id on two different lineages, a race the
    bare read-then-write below had no defense against. The lock makes the loser's
    exists-check see the winner's committed row and no-op, exactly as register_agent's own
    lock makes a losing mint see the winner's fresh generation."""
    from datetime import UTC, datetime

    from src.orchestrator.agents import mint_lock

    bid = (bridge_session_id or "").strip()
    if not bid:
        return False
    async with mint_lock(actions.pool, bid) as locked:
        # All of it on the lock's own connection (mint_lock's docstring); the function
        # returns from inside this block, so the rebinding never outlives the lock.
        actions = Actions(locked)
        exists = await actions.pool.fetchval(
            "SELECT 1 FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.status='active' "
            "WHERE a.name='bridge_session_id' AND a.value #>> '{}' = $1 LIMIT 1", bid)
        if exists:
            return False
        obj = await actions.pool.fetchval(
            "SELECT id FROM objects WHERE canonical=$1 AND type='Agent' AND status='active'",
            agent_id)
        if obj is None:
            return False
        await actions.assert_property(obj, "bridge_session_id", bid, actor, datetime.now(UTC),
                                      0.9, evidence_class="direct_observation")
        return True


def _transcript_contradicts(sid: str, agent_id: str, root: Path | None = None) -> str | None:
    """Sync (to_thread): the lineage the session's own newest ACT names, when it differs
    from `agent_id`'s. None when no anchored transcript exists, no act has been signed
    yet, or the act agrees. Reads the tail of the freshest anchored copy (the same
    `locate_current_transcript` anchoring the resume gate uses)."""
    from src.config.settings import get_settings
    from src.orchestrator.agents import _generation
    from src.orchestrator.signatures import newest_signatures

    if root is None:
        st = get_settings()
        root = Path(st.osiris_sense_sessions) if st.osiris_sense_sessions \
            else Path.home() / ".claude" / "projects"
    t = locate_current_transcript(root, f"jobs/{sid}", anchored_only=True)
    if t is None:
        return None
    try:
        size = t.stat().st_size
        with t.open("rb") as f:
            f.seek(max(0, size - 400_000))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    act, _whisper = newest_signatures(tail.splitlines())
    if act is None:
        return None
    return act if _generation(act)[0] != _generation(agent_id)[0] else None


async def record_session_anchor(
    actions: Actions, *, agent_id: str, session_id: str, actor: str,
    root: Path | None = None,
) -> bool:
    """THE SESSION LEDGER, write side: file the sid-to-agent fact whenever a session binds
    to a NAMED identity the sid alone could not re-derive. Idempotent (a sid already on any
    active agent's record files nothing); the self-evident anonymous case (canonical IS
    the sid hash) is deliberately not written: the ledger holds only what a wiped
    registry could not reconstruct."""
    from datetime import UTC, datetime

    from src.orchestrator.agents import _generation

    sid = (session_id or "").strip().lower()
    if len(sid) < 8:
        return False
    sid8 = _sid8(sid)
    if _generation(agent_id)[0] == f"agent:{sid8}":
        return False          # sid-derived identity: the sid already testifies to itself
    exists = await actions.pool.fetchval(
        "SELECT 1 FROM current_assertions a "
        "JOIN objects o ON o.id=a.object_id AND o.type='Agent' AND o.status='active' "
        "WHERE a.name = 'anchor_sid:' || $1 LIMIT 1", sid8)
    if exists:
        return False
    # THE TRANSCRIPT OUTRANKS THE ANCHOR: in one observed incident, a hand-run
    # `claude --resume` from another agent's shell carried THAT agent's CLAUDE_JOB_DIR, the
    # session resolved as the leaker, and this ledger, first writer wins, forever, filed
    # both seats' real sessions under one lineage. Every later resume then re-bound the
    # window to that lineage through `ledger_seat`. Before filing a sid under `agent_id`,
    # read the session's own transcript: if its newest ACT (a mount/send result, the
    # agent's own word, never an automatic-onboarding greeting) names a different lineage,
    # this claim is the leak and the ledger stays unwritten. A transcript with no act yet
    # (a fresh session) files normally: nothing contradicts the claim.
    contradicted = await asyncio.to_thread(_transcript_contradicts, sid, agent_id, root)
    if contradicted:
        return False
    obj = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical=$1 AND type='Agent' AND status='active'",
        agent_id)
    if obj is None:
        return False
    await actions.assert_property(obj, f"anchor_sid:{sid8}", sid, actor,
                                  datetime.now(UTC), 0.9,
                                  evidence_class="direct_observation")
    return True


async def file_office_deed(
    actions: Actions, *, agent_id: str, cwd: str, actor: str,
    office_root: Path | None = None,
) -> bool:
    """File the seat's OFFICE DEED, the durable graph fact office_seat reads. A claimed
    seat standing in a directory named for itself, directly under the office root, owns
    that office; the deed outlives every mount row (SessionEnd releases those, and one
    observed ended lineage held none, so the path found nothing where its owner had
    lived). Idempotent: an office already on the lineage's record files nothing. False
    whenever this cwd is no office of this agent's, never an error, the caller is just
    checking."""
    from datetime import UTC, datetime

    from src.orchestrator.agents import _generation

    root = office_root or (Path.home() / ".osiris" / "seats")
    p = Path(cwd or "")
    if p.parent != root:
        return False
    base = _generation(agent_id)[0]
    handle = await _lineage_handle(actions, base)
    if not handle or handle.lower() != p.name.lower():
        return False
    already = await actions.pool.fetchval(
        "SELECT 1 FROM current_assertions d "
        "JOIN objects o ON o.id=d.object_id AND o.status='active' "
        "WHERE d.name='office' AND d.value #>> '{}' = $1 "
        "AND (o.canonical=$2 OR o.canonical LIKE $2||'-%') LIMIT 1", cwd, base)
    if already:
        return False
    obj = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical=$1 AND type='Agent' AND status='active'",
        agent_id)
    if obj is None:
        return False
    await actions.assert_property(obj, "office", cwd, actor, datetime.now(UTC), 0.9,
                                  evidence_class="direct_observation")
    return True


def _derive_job_dir(session_id: str, *, jobs_home: Path | None = None) -> str | None:
    """The durable anchor dir for a harness session id: TWO harness grammars:

    - Claude Code: `~/.claude/jobs/<sid[:8]>` (the harness's own scheme, verified
      against live job dirs).
    - DSH: `~/.dsh/sessions/<slug>/<session>`, a session id is globally unique
      (depth-0 ids carry a `session-` prefix, spawned subagent ids are a bare uuid,
      verified live), so one glob under ~/.dsh/sessions finds the exact dir with no
      cwd needed (the slug is unguessable from the id alone; the glob is the
      derivation). This is what once let a DSH automount call mount NOTHING for two
      days: the onboarding request posted a real session id and the only grammar here
      folded it into a claude-jobs path that never existed.

    A BARE uuid is ambiguous between DSH (subagent session) and Claude Code: the disk
    decides: the DSH glob runs FIRST and a hit wins; a miss falls through to the
    claude lane (a claude sid genuinely has no DSH dir).

    None when the id is too short to trust. `jobs_home` is a test override (Claude lane)."""
    sid = (session_id or "").strip().lower()
    if len(sid) < 8:
        return None
    dsh_shaped = sid.startswith("session-") and len(sid) == len("session-") + 36
    bare_uuid = len(sid) == 36 and _UUID_RE.match(sid) is not None
    if dsh_shaped or bare_uuid:
        dsh_root = Path.home() / ".dsh" / "sessions"
        if dsh_root.is_dir():
            hits = sorted(dsh_root.glob(f"*/{sid}"))
            if hits:
                return str(hits[0])
        if dsh_shaped:
            return None  # a DSH-prefixed id with no dir on disk: no claude-lane
            # fallback; that would mint an anchor for a session that never ran here
    return str((jobs_home or harness_process.jobs_root()) / sid[:8])


def _json_native(value: Any) -> Any:
    """Recursively render a payload JSON-native: datetimes -> ISO-8601 strings, sets/tuples ->
    lists, everything else untouched. The automatic-onboarding route (`/automount`) and every
    hook that reads its payload speak plain `json`, not pydantic, so a datetime anywhere in
    the tree is a 500 the hook can only print, never repair."""
    if isinstance(value, dict):
        return {str(k): _json_native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_native(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


async def automount(
    actions: Actions, *, session_id: str, cwd: str, actor: str,
    expected_model: str | None = None, lease_secs: int = 900,
    root: Path | None = None, jobs_home: Path | None = None,
    project_label: str | None = None, source: str | None = None,
    seat_id: str | None = None, attach_token: str | None = None,
    transcript_path: str | None = None, office_root: Path | None = None,
    spawned_by: str | None = None, spawn_type: str | None = None,
    bridge_session_id: str | None = None, job_dir: str | None = None,
) -> dict[str, Any]:
    """Mount a just-started session and return its automatic-onboarding payload. Identical
    semantics to the mount() tool (same resolution, same registration, same durable row,
    idempotent on re-fire), plus the summary this onboarding step prints: mail, desk, pulse,
    the away fold, and the agent's SEAT (its human name, or None if still anonymous, in
    which case the response offers a claim).

    `source` is the SessionStart trigger (startup|resume|clear|compact). Under this
    project's identity model, a compaction or /clear is treated as a DEATH: the model
    weights survive but the memory the operator was talking to does not, so those sources
    mint the lineage's next generation. Gated on a prior LIFE IN THE GRAPH: you can only die
    if you lived (an unrecognized session whose first-ever onboarding call arrives at a
    compact boundary just mounts fresh, no phantom ancestor, and post-gate, an onboarding
    row alone is an address, never a life).

    THE BINDING: a session whose agent deliberately wears a SEAT (a mount with a foreign
    anchor, a new tab claiming its lineage's old anchor) leaves its session row pointing at
    that seat. Automatic onboarding must NEVER override a binding by re-deriving from the
    session id: doing so once asserted a hash-derived duplicate over a claimed seat in
    authoritative voice, and fleet writes landed on the wrong agent. When the session row's
    agent is a different lineage than the session would derive, the row IS the identity.

    `bridge_session_id` is CLAUDE_CODE_BRIDGE_SESSION_ID, the harness's stable cross-fork
    identifier for a background-job fork (an Agent-tool/task-orchestration spawn), a class
    `fork_seat` cannot see (that path matches a COPIED transcript's shared first-record
    uuid; a background fork's transcript starts fresh, sessionKind='bg', sharing nothing).
    See `bridged_seat`."""
    # the greet ledger (the resume race): stamp BEFORE any slow work, so a SessionEnd
    # racing this greeting sees the stamp however the awaits interleave
    mounts.note_greeting(session_id)
    # THE EXPLICIT ANCHOR (the DSH bridge case): a harness plugin that KNOWS its own
    # session dir passes it outright, no derivation, no glob. This outranks the
    # derived anchor exactly the way mount(job_dir=...) outranks a cwd guess.
    job_dir = job_dir or _derive_job_dir(session_id, jobs_home=jobs_home)
    mint_reason = None
    bound = await mounts.find_mount(actions.pool, job_dir=job_dir) if job_dir else None
    # THE FIRST-RUN SEAT RESCUE (rule 1): a ghost/stale-row sweep can release this exact
    # job_dir's row for reasons that have nothing to do with the lineage dying (mounts.py's
    # own docstring on the rescue itself has the full specimen). Before treating a missing
    # row as "never mounted", ask whether the row's own history names a lineage that still
    # HOLDS a seat right now, never a fresh mint over a live holder.
    if bound is None and job_dir:
        bound = await mounts.rescue_seat_holder_mount(actions.pool, job_dir=job_dir)
    elif bound is not None and job_dir:
        # RULE 3a: the self-reinforcing trap, where a wrong mint from rule 1's own gap
        # registers its OWN row, so every LATER restart's find_mount keeps finding the
        # unrelated agent instead of ever reaching the rescue above. A seat holder
        # outranks a seatless row's live claim on this job_dir just as much as it
        # outranks the row's own absence.
        outranked = await mounts.demote_seatless_mount_if_outranked(
            actions.pool, job_dir=job_dir, actor=actor)
        if outranked is not None:
            bound = outranked
    # THE INHERITED-JOB_DIR LEAK: a hand-run `claude --resume` from ANOTHER agent's own
    # shell carries THAT agent's CLAUDE_JOB_DIR, so `bound` above then finds the LEAKER's
    # own registry row, not this session's, and every downstream path trusts it as this
    # session's identity. The same acts-first rule record_session_anchor's write side
    # already applies (`_transcript_contradicts`) belongs here too: THIS session's own
    # transcript (found by its own session_id, independent of the possibly-inherited
    # job_dir) is the one honest source of truth. A newest ACT naming a different lineage than
    # `bound.agent_id` refuses the binding outright, never greets as the leaker, falls
    # through to the next path exactly as if no row had ever been found.
    bound_contradiction: str | None = None
    if bound is not None:
        bound_contradiction = await asyncio.to_thread(
            _transcript_contradicts, session_id, bound.agent_id, root)
        if bound_contradiction:
            bound = None
    # THE FORK: no row for this anchor does NOT mean a new agent. `--fork-session
    # --resume` gives one running conversation a brand-new session id, and the transcript it
    # carries REWRITES every record's sessionId to the new one, so the fork swears it is newborn.
    # Ask its record uuids who its parent is before minting it a second identity.
    # A session starting now whose own file does not exist yet has written nothing, so every
    # question below that searches for that file is skipped: on a machine with thousands of
    # project folders the searches took longer than the greeting may.
    unwritten = (source == "startup" and transcript_path is not None
                 and not await asyncio.to_thread(Path(transcript_path).exists))
    forked = (await fork_seat(actions, job_dir=job_dir, root=root)
              if bound is None and not unwritten else None)
    if forked is not None:
        forked_contradiction = await asyncio.to_thread(
            _transcript_contradicts, session_id, forked, root)
        if forked_contradiction:
            forked = None
    # THE BRIDGED RESUME (split out of fork_seat): the SAME inherited-job_dir leak class,
    # one hop later, but this is genuinely a RESUME (one window), never a fork, see
    # resumed_job_seat's own docstring for why it gets the literal-adoption treatment
    # `forked` no longer does.
    resumed_job = (await resumed_job_seat(actions, job_dir=job_dir, root=root)
                  if bound is None and forked is None else None)
    if resumed_job is not None:
        resumed_job_contradiction = await asyncio.to_thread(
            _transcript_contradicts, session_id, resumed_job, root)
        if resumed_job_contradiction:
            resumed_job = None
    # THE MANUAL COMPACT: a fresh session id whose first line's logicalParentUuid names the
    # PRIOR session's own last message, not a fork (no shared uuid, a genuinely new file),
    # so ask compact_seat before falling through to a fresh mint.
    compacted = (await compact_seat(actions, job_dir=job_dir, root=root)
                if bound is None and forked is None and resumed_job is None
                and not unwritten else None)
    # THE TAB VIEW (the duplicate-registration class): neither a row nor a fork, but the
    # hook's own transcript_path names the session this tab continues, so adopt, never
    # duplicate.
    viewed = (await view_seat(actions, transcript_path=transcript_path,
                              session_id=session_id, jobs_home=jobs_home)
              if bound is None and forked is None and resumed_job is None
              and compacted is None and transcript_path else None)
    # THE SESSION LEDGER: a sid the graph has bound to a registered agent REBINDS, so a
    # wiped registry row can no longer orphan a live agent into a fresh identity.
    ledgered = (await ledger_seat(actions, sid_prefix=session_id)
                if bound is None and forked is None and resumed_job is None
                and compacted is None and viewed is None else None)
    # THE BRIDGE: a background-job fork's own environment names the stable conversation it
    # continues, an OBSERVED fact, not a guess, so it takes priority over office_hint below
    # and, unlike office_hint, is never refused just because the ancestor lineage is still
    # alive (that refusal is correct for a cwd-guess; it is wrong for something the harness
    # actually told us).
    bridge_ambiguity: str | None = None
    bridged = None
    if (bound is None and forked is None and resumed_job is None and compacted is None
            and viewed is None and ledgered is None and bridge_session_id):
        try:
            bridged = await bridged_seat(actions, bridge_session_id=bridge_session_id)
        except BridgeAmbiguity as e:
            # refuse loudly, never crash the handshake: fall through to office_hint exactly
            # as a bare "no known bridge id" would, but confess the ambiguity in the payload
            # instead of silently swallowing it
            bridge_ambiguity = str(e)
    # THE OFFICE: the startup handshake no longer mints an identity here. It fires for
    # non-interactive processes exactly as for real agent sessions, and a title-generator
    # stub was once registered as an agent by mistake. The greeting only hints whose office
    # this is; the mint waits for the first actual action (office_claim at mount()/re-attach).
    # Identity is earned, never granted.
    office_hint = (await office_seat(actions, cwd=cwd, office_root=office_root)
                   if bound is None and forked is None and resumed_job is None
                   and compacted is None and viewed is None and ledgered is None
                   and bridged is None else None)
    # a session can only be considered ended if it was previously live: a fork has lived
    # under its ancestor's name, and a ledgered sid is a live agent whatever became of its
    # registry row. Post-gate, a handshake row alone is not a life: the row is the gate's
    # own artifact (an address), so BOUND testifies only when the lineage actually exists in
    # the graph. Otherwise an unrecognized session's compact re-fire would mint a base
    # identity and a phantom heir in one greeting.
    from src.orchestrator.agents import _generation
    lived = (forked is not None or resumed_job is not None or compacted is not None
             or ledgered is not None or bridged is not None)
    if not lived and bound is not None:
        _base = _generation(bound.agent_id)[0]
        if _base != f"agent:{(session_id or '')[:8].lower()}":
            # a DELIBERATE binding (adoption, attach, surgery): someone recorded this
            # session as a registered agent. That record is a life, whatever the objects
            # table says.
            lived = True
        else:
            lived = bool(await actions.pool.fetchval(
                "SELECT 1 FROM objects WHERE type='Agent' AND (canonical=$1 "
                "OR canonical LIKE $1 || '-%') LIMIT 1", _base))
    if source in ("compact", "clear") and lived:
        mint_reason = "compaction" if source == "compact" else "context-clear"
    elif compacted is not None:
        # THE NEW-SESSION-ID COMPACT (harness 2.1.259+): a manual /compact now mints a
        # brand-new session id, whose own SessionStart fires with source="startup" from
        # its own perspective, never "compact". The death-and-rebirth check above never
        # sees this class at all. compact_seat already confirmed the case: the new session
        # is a genuine successor, so it mints the heir here regardless of what this
        # session's own trigger claims to be.
        mint_reason = "compaction"
    # the model reading rides the store (the sole path since the JSONL-fallback removal).
    # Fail-open inside identity_reading: a store outage degrades the handshake to an
    # unobserved-model mount, it never blocks the greeting
    reading = None if unwritten else await identity_reading(
        actions.pool, cwd=cwd, job_dir=job_dir, root=root, transcript_path=transcript_path)
    ident = resolve_identity(cwd=cwd, job_dir=job_dir, root=root, project_label=project_label,
                             store_reading=reading)
    # FORKS ARE SUBAGENTS OF THE CURRENT GENERATION, NOT SUCCESSIONS: a `--fork-session` is
    # the whole conversation copied under a new session id, but it never was the parent's
    # own identity object. This used to `ident.agent_id = forked`, literally collapsing the
    # fork onto the exact same Agent the parent session mounts as (two live processes, one
    # identity object). Measured live: the failure mode wasn't even limited to that
    # collapse. It could also fall all the way through to a bare anonymous mint (a fresh
    # agent id, seat_id NULL, zero holds links) once no path resolved a parent, and a nested
    # launch's own inherited CLAUDE_CODE_BRIDGE_SESSION_ID could then wrongly rebind the
    # fork onto the launcher's own identity, a hijack, not a rebind. Both are fixed the same
    # way: `forked`/`bridged`, once resolved, mint or find a dotted child of that parent via
    # `_fork_child` (spawned_by-linked, patronym-named, e.g. 'Agent XXV.1', no seat of its
    # own, the exact shape a sidechain spawn already carries) instead of ever becoming the
    # parent's own object outright. A wrongly-resolved bridge id can now at worst
    # mis-attribute a visible, correctable child's parentage. It can no longer impersonate a
    # live identity.
    fork_child_id: str | None = None
    if bound is not None:
        if _generation(bound.agent_id)[0] != _generation(ident.agent_id)[0]:
            # the deliberate binding wins: transitions (swap/compaction) run on the seat's
            # lineage
            ident.agent_id = bound.agent_id
    elif forked is not None:
        fork_child_id = await _fork_child(actions, parent_agent=forked,
                                          session_id=session_id, project=ident.project,
                                          actor=actor)
        ident.agent_id = fork_child_id or forked  # register_spawn refusal: fall back to
                                                   # the old collapse rather than lose the
                                                   # rebind entirely (a bad raw id only,
                                                   # never a reachable live path)
    elif resumed_job is not None:
        # a job-state resume (ctrl+a): one conversation, one window, genuinely not a fork
        # (see resumed_job_seat's own docstring). Adopt outright, same as ledgered/viewed.
        ident.agent_id = resumed_job
    elif compacted is not None:
        # a manual /compact's fresh session id: adopt the prior generation's lineage head
        # (compact_seat's own resolution via logicalParentUuid). mint_reason="compaction"
        # below then bumps it to the next heir, exactly like a resume-triggered compact.
        ident.agent_id = compacted
    elif viewed is not None:
        # a tab-view of a living session: the window registers as the agent it shows
        ident.agent_id = viewed
    elif ledgered is not None:
        # a known sid: the graph remembers who this session is. Rebind, never mint.
        ident.agent_id = ledgered
    elif bridged is not None:
        # a known bridge id: the harness's own word for who this session continues. A
        # background-job fork, the same "whole session, not a succession" shape as
        # `forked` above, and the exact leak vector caught live above. Same guard.
        fork_child_id = await _fork_child(actions, parent_agent=bridged,
                                          session_id=session_id, project=ident.project,
                                          actor=actor)
        ident.agent_id = fork_child_id or bridged
    # THE FULL VISITOR GATE: extends the office gate to every threshold. No greeting mints
    # an object anywhere. An unrecognized session, no lived lineage, no viewed transcript,
    # gets a registry row and nothing else. Identity is earned at its first authenticated
    # action (mount()/_reattach register there, and office_claim registers a seat at its own
    # office). Non-interactive processes, title generators, and guest windows leave zero
    # graph residue, however many times their greeting re-fires. One exception: a session
    # carrying spawner credentials (seat_id + attach_token) was declared somebody before its
    # first run. Identity at birth is not an unrecognized session's greeting.
    # THE DECLARED CHILD: a spawner that exported OSIRIS_SPAWNED_BY declared this session's
    # parentage before its first run. The handshake registers it as a child (spawned_by edge,
    # patronym, the roman.arabic denomination) instead of leaving an anonymous unrecognized
    # session for later investigation. Same credentialed-birth class as the seat token: a
    # declared identity is never an unrecognized session's greeting.
    spawn_child: str | None = None
    spawn_error: str | None = None
    if (not lived and viewed is None and not (seat_id and attach_token) and spawned_by):
        from src.orchestrator.lineage import register_spawn
        try:
            spawn_child = await register_spawn(
                actions, session_id[:8], agent_type=spawn_type or "wake-triage",
                parent_agent=spawned_by, project=ident.project, session=session_id,
                witnessed=True)  # the spawner's own declaration, not a harness announcement
        except Exception as e:  # noqa: BLE001 - a failed child registration still degrades
            # to visitor (identity binding stays conservative), but must confess rather
            # than silently omit the result, same shape as attach/transcripts_healed two
            # blocks below, which already populate an explicit "...FAILED..." value on
            # their own failures.
            spawn_error = (f"CHILD REGISTRATION FAILED: {str(e)[:200]}; the mount "
                          "stands, unparented")
        if spawn_child:
            ident.agent_id = spawn_child
    # THE MECHANICAL SEAT MOUNT: a third declared-identity exception, same class as the two
    # above. A project tree naming its own seat (or an already-bound tree_cwd) declared this
    # session's role before its first run. Tried only when nothing else has already claimed
    # this session (a spawned child's own declaration wins if both somehow apply at once,
    # never overwritten here).
    mechanical_mount = None
    if not lived and viewed is None and not (seat_id and attach_token) and spawn_child is None:
        mechanical_mount = await mechanical_seat_mount(
            actions, cwd=cwd, project=ident.project, agent_id=ident.agent_id, actor=actor)
    if fork_child_id is None and (
        lived or viewed is not None or (seat_id and attach_token) or mechanical_mount
    ):
        # a fork/bridge child is fully self-registered by `_fork_child` (register_spawn's
        # own edges + patronym). Same reasoning the declared-child block above already
        # applies to `spawn_child`: register_agent's own project/name resolution must
        # never run a second time over a child object it didn't mint.
        await register_agent(actions, ident, actor=actor, expected_model=expected_model,
                             mint_reason=mint_reason)
    # IDENTITY IS LOCATION-INDEPENDENT: the same rule was previously missing here.
    # mcp_server.mount() already overrides a seated session's project with its seat's own
    # derived house, unconditionally, after register_agent and before the registry write.
    # This handshake path wrote `ident.project` straight from resolve_identity's cwd-only
    # guess (honestly None at a bare seats container root) into `agent_mounts.project` with
    # no such override, so a background job's first-run handshake permanently filed a
    # seated agent's own registry row under no project at all. Worse, and shared with
    # mount()'s own older gap (fixed in the same commit): register_agent's own project
    # assertion on the Agent object had already been written moments earlier from the same
    # unresolved guess, and fleet() reads that assertion directly, never the registry row,
    # so a seated agent stayed filed under "?" in fleet() forever, while orient()/mount()
    # (re-deriving live via the same seat binding on every call) told a different, correct
    # story. resolve_and_persist_seated_project fixes both halves: the in-memory
    # ident.project and the Agent's own project assertion, in one call. Call after
    # register_agent (the write gate must still see the fresh cwd-derived value, unclobbered,
    # for a session that isn't seated yet) and before the registry write below.
    from src.orchestrator.seats import resolve_and_persist_seated_project
    seated_house = await resolve_and_persist_seated_project(actions, ident.agent_id)
    if seated_house is not None:
        ident.project = seated_house
    # THE SESSION LEDGER, write side: a named binding is filed the moment it exists, so
    # no future registry accident can orphan this sid. Fail-open like the deed.
    try:
        await record_session_anchor(actions, agent_id=ident.agent_id,
                                    session_id=session_id, actor=actor, root=root)
    except Exception:  # noqa: BLE001 - the handshake must land whatever the ledger does
        pass
    # THE BRIDGE, write side: filed unconditionally, same as the session ledger above.
    # Even a session that mints fresh here may be the first of its bridge id, and a later
    # fork of the same conversation needs something to find.
    if bridge_session_id:
        try:
            await record_bridge_anchor(actions, agent_id=ident.agent_id,
                                       bridge_session_id=bridge_session_id, actor=actor)
        except Exception:  # noqa: BLE001 - the handshake must land whatever the bridge does
            pass
    # THE DEED SELF-FILES: a claimed seat running at its own office writes the durable
    # fact the office-lookup path reads. A live migration deeds itself the moment the
    # seat returns home; the retirement process deeds the dead. Fail-open: a deed is a
    # bonus at this step, never a blocker.
    try:
        await file_office_deed(actions, agent_id=ident.agent_id, cwd=cwd, actor=actor,
                               office_root=office_root)
    except Exception:  # noqa: BLE001 - the handshake must land whatever the deed does
        pass
    prev = None
    if job_dir:
        # PROVISIONAL: seated, but with no pulse. The handshake fires for processes that are
        # not anybody (`claude bg-spare`, pty hosts, claim-socket daemons: a real session id,
        # a real cwd, and no conversation ever). Granting them a heartbeat made them look live
        # by every test the fleet has: inflating the roster, raising false alarms about
        # contended trees, and taking delivery of mail into a process that will never read it.
        # A HEARTBEAT MUST BE EARNED BY AN ACTION, NEVER GRANTED BY A GREETING. A real session
        # certifies itself within seconds: its first Osiris call bumps this row, or its
        # transcript grows and observe_liveness stamps it. A spare does neither, forever.
        # a VIEW's row is marked as one (view-of:<the viewed session's sid8>) so every
        # renderer can rank it below the session's own rows. The alias is never the source
        # of truth.
        skey = (f"view-of:{Path(transcript_path or '').name[:8]}" if viewed
                else f"whisper:{_sid8(session_id)}")
        prev = await mounts.save_mount(
            actions.pool, job_dir=job_dir, agent_id=ident.agent_id, project=ident.project,
            cwd=cwd, model=ident.model, session_key=skey, alive=False)
        if prev is None:  # a fresh session: anchor the fold on the lineage's last life
            # ...and a JOINER inherits the room's collective settle-state (sibling-settled
            # broadcasts are not a newcomer's unread; truly-open mail still greets it)
            await settle_history_at_join(actions.pool, ident.project, ident.agent_id)
            prev = await mounts.project_prev_seen(
                actions.pool, ident.project, exclude_job_dir=job_dir)
    # THE ATTACH PROCESS: a spawner exported OSIRIS_SEAT_ID + OSIRIS_ATTACH_TOKEN into this
    # session's environment before its first run; the handshake carried them here. Verify
    # and bind. Refusals are loud (an error the handshake prints) but the handshake itself
    # never dies of one: the mount above stands either way, so a refused attach degrades to
    # exactly today's inferred identity, plus a confession.
    attach: dict[str, Any] | None = None
    binding: str | None = None
    if seat_id and attach_token and job_dir:
        from src.orchestrator.seats import attach_session
        try:
            attach = await attach_session(actions, seat_id=seat_id, token=attach_token,
                                          job_dir=job_dir, agent_id=ident.agent_id)
            binding = attach.get("attached")
        except Exception as e:  # noqa: BLE001 - fail-open, loud in the payload
            attach = {"error": f"ATTACH FAILED: {str(e)[:200]}; the mount stands, unbound"}
    elif job_dir:
        # THE HAND-RESUME FOLLOWS THE SEAT: no spawner env here, but if this session
        # actively holds a seat, its fresh mount row re-earns the binding from the durable
        # holds link. session_end deleted the runtime copy, never the graph's memory of it.
        from src.orchestrator.seats import reseed_binding, seat_of_mount
        try:
            binding = (await seat_of_mount(actions.pool, job_dir=job_dir)
                       or await reseed_binding(actions.pool, agent_id=ident.agent_id,
                                               job_dir=job_dir))
        except Exception:  # noqa: BLE001 - the binding is a bonus; the handshake never dies
            binding = None
    # SELF-HEALING RESUME: this behavior is a permanent part of the system, not a one-time
    # patch. Any transcript listed under this cwd whose internal address (the per-line `cwd`
    # the harness validates resume against) still names a former home is re-addressed to
    # point here. A moved or extracted session resumes at the next launch with no hand on it.
    # Guarded inside: never the mounting session's own file, never a live-pulse sid, never a
    # file an open tab is still actively writing to. Fail-open loud.
    heal: dict[str, Any] | None = None
    try:
        prefixes = await mounts.live_mount_sid_prefixes(actions.pool)
        heal = await asyncio.to_thread(
            mounts.heal_slug_transcripts, cwd, projects_root=root,
            skip_sids={session_id}, skip_sid_prefixes=prefixes)
    except Exception as e:  # noqa: BLE001 - the handshake never dies of a heal
        heal = {"error": f"TRANSCRIPT HEAL FAILED: {str(e)[:200]}; the mount stands; "
                         "moved sessions may still refuse to resume here"}
    # TRANSCRIPT STORE FOLLOWS THE HEAL: a rewritten cwd is a real, in-place edit to lines
    # SoulStore may already have chained. This is the only place that store's own
    # append-only invariant bends, and only for exactly this sanctioned tool's own edit
    # shape (SoulStore.forget_and_reingest's own docstring names why ingest_path alone can
    # never repair it). Best-effort, fail-open, same posture as the heal call just above
    # it: a reconciliation failure here must never break the mount or the resume it's
    # fixing.
    if heal and heal.get("healed_paths"):
        from src.ingest.soul_store import SoulStore

        reingested: dict[str, Any] = {}
        store = SoulStore(actions.pool)
        for healed_sid, healed_path in heal["healed_paths"].items():
            try:
                reingested[healed_sid[:8]] = await store.forget_and_reingest(
                    healed_path, healed_sid)
            except Exception as e:  # noqa: BLE001 - never sinks the mount over a reconcile
                reingested[healed_sid[:8]] = {"error": str(e)[:200]}
        heal["reingested"] = reingested
    # graded asks travel beside the total so the handshake can lead with what is actionable.
    # Ungraded mail keeps the plain count, never guessed into a band. One combined query
    # instead of the same predicate run twice.
    mail_counts = (await unread_counts(actions.pool, ident.project,
                                       reader_agent=ident.agent_id, lease_secs=lease_secs)
                  if ident.project else {"total": 0, "ask": 0})
    mail, mail_asks = mail_counts["total"], mail_counts["ask"]
    # the desk, SCOPED (2026-07-16): this seat's own unanswered briefs, never the
    # fleet-wide backlog. A number identical in every interface informs nobody.
    desk = await desk_briefs_from(actions.pool, ident.agent_id)
    # and what those briefs ASK, its own and its workers', so opening the session shows them
    requests: dict[str, str] = {}
    try:
        from src.orchestrator.requests import for_the_agent, for_the_operator, waiting_requests

        waiting = await waiting_requests(actions.pool, ident.agent_id)
        if waiting:
            requests = {"agent": for_the_agent(waiting), "operator": for_the_operator(waiting)}
    except Exception:  # noqa: BLE001 - the handshake must never break on this
        requests = {}
    away = await mounts.while_away(actions.pool, ident.project, ident.agent_id, prev)
    try:
        pulse: str | None = await mounts.fleet_pulse(actions.pool, lease_secs=lease_secs)
    except Exception:  # noqa: BLE001 - the pulse must never break the handshake
        pulse = None
    # the THIN-PROJECT flag: an agent auto-mounted to a young/empty project reads its own
    # orient()'s silence as an empty graph, a lie of omission. Cheap check: does the
    # project have any recorded decisions/threads at all?
    #
    # RESOLVED THROUGH THE PROJECT'S OWN CANONICAL, NEVER A RAW STRING MATCH: one specimen
    # found 431 real decisions still called "young" because of this gap. `ident.project` is
    # not guaranteed to be a project's stable canonical suffix. project_identity.py's own
    # rule is that the canonical stays fixed forever while only the mutable `name` property
    # changes on a rename, and callers are meant to resolve through that rule
    # (`_resolve_repo`'s canonical-or-name-property lookup), never assume a literal
    # `'repo:' || ident.project` string match. The old query silently read "no activity" for
    # any project whose current label differs from its own canonical, indistinguishable
    # from a genuinely new, empty project.
    thin = False
    if ident.project:
        try:
            from src.orchestrator.capture import _resolve_repo

            proj_id = await _resolve_repo(actions.pool, ident.project)
            thin = proj_id is None or not bool(await actions.pool.fetchval(
                "SELECT 1 FROM links l JOIN objects s ON s.id = l.from_id "
                "WHERE l.to_id = $1 AND s.type IN ('Decision','Thread') LIMIT 1", proj_id))
        except Exception:  # noqa: BLE001 - the flag must never break the handshake
            thin = False
    # INLINE THE FOLD: the thing a resumed session re-derives every single time is its
    # project's live obligation set. Inline the top of the same wall orient() renders
    # (obligations-first, owner-aware ranking, comp.rank_open_threads) so a resumed session
    # starts oriented without paying a full orient() round-trip just to see what it already
    # owes.
    obligations: list[dict[str, Any]] = []
    if ident.project:
        try:
            from src.orchestrator.compositions import (
                open_thread_wall,
                rank_open_threads,
                reader_identity_set,
            )
            proj_id = await actions.pool.fetchval(
                "SELECT id FROM objects WHERE type='SoftwareProject' AND canonical=$1",
                f"repo:{ident.project}")
            if proj_id is not None:
                wall, _echoes = await open_thread_wall(actions.pool, proj_id)
                # ONE AUTHORITY with orient()'s own identical need: folds in the seat's own
                # handle, not just agent_id/project, so a self-declared-charter obligation
                # (owner='<handle>') ranks as mine at the handshake's own inline top-of-wall,
                # not only at a full orient() round-trip.
                me = await reader_identity_set(
                    actions.pool, agent_id=ident.agent_id, project=ident.project)
                shown, _more = rank_open_threads(wall, me)
                # JSON-NATIVE BY CONSTRUCTION (2026-08-18): the wall rows carry `last_touched`
                # as a datetime for the ranker. The handshake's HTTP route serialises this
                # payload with plain json, and a datetime here caused server errors on
                # /automount for 60 of 63 arrivals in a day, silently, for two weeks, so
                # nearly every arriving session went rowless. Render times to ISO strings
                # here, at the source, and the route also encodes defensively (mcp_server).
                obligations = [_json_native(o) for o in shown[:3]]
        except Exception:  # noqa: BLE001 - the handshake must never break on this
            obligations = []
    # THE IDENTITY ANCHOR, UNCONDITIONAL: gating identity delivery on succession was itself
    # the bug. This used to compute charter_file only `if ident.succeeded_from`, so only a
    # freshly-minted successor's first run ever saw it. A seat's own standing state
    # (charter.md) is not succession news; every boot needs it, not only the boot where
    # something was minted. THE COMPILED HALF: the boot compiler's managed section, role,
    # manager, gates, first-run, review loop, standing practices (boot_compiler.py), writes
    # only to CLAUDE.md and is never auto-loaded by the harness once a seat's tree_cwd wins
    # launch_cwd, which was true for four of five seats in this fleet, checked live. This is
    # the cwd-independent path it was missing: a pointer, never inlined content (the
    # injection-ledger rule: every successor pays whatever rides here forever, and this sits
    # on every boot for 4 of 5 seats, not a rare one), read via boot_compiler's own
    # `locate_managed_section()`, never a second hand-parsed copy of the marker regex, so
    # there is exactly one writer (reissue_office) and this is only ever a reader. Fails
    # open: an uncompiled or hand-mangled office just gets no pointer this run. The
    # handshake must never break on this path every session crosses.
    identity_anchor: dict[str, Any] | None = None
    base = _generation(ident.agent_id)[0]
    try:
        office_path = await actions.pool.fetchval(
            "SELECT d.value #>> '{}' FROM current_assertions d "
            "JOIN objects o ON o.id = d.object_id AND o.status = 'active' "
            "WHERE d.name = 'office' AND (o.canonical = $1 OR o.canonical LIKE $1 || '-%') "
            "ORDER BY d.observed_at DESC, d.id DESC LIMIT 1", base)
        # PREFER THE CHARTER FILE: a seat's charter.md is its own hand-maintained live
        # state, the offload target, richer and fresher than the standing orders. automount
        # runs on the same host as the office it names, so a disk check is a legitimate
        # source of truth (never a network/DB round-trip), off the event loop via to_thread,
        # never a blocking stat() inline. An office scaffolded before this landed has no
        # charter.md yet, so the fallback to CLAUDE.md stays live for every pre-existing
        # office.
        charter_path = None
        compiled_office = None
        if office_path:
            has_charter = await asyncio.to_thread(
                os.path.exists, f"{office_path}/charter.md")
            charter_path = (f"{office_path}/charter.md" if has_charter
                            else f"{office_path}/CLAUDE.md")
            claude_md_path = f"{office_path}/CLAUDE.md"
            try:
                claude_md_text = await asyncio.to_thread(Path(claude_md_path).read_text)
                from src.orchestrator.boot_compiler import MarkerError, locate_managed_section
                locate_managed_section(claude_md_text)  # raises if absent/malformed
                compiled_office = claude_md_path
            except OSError:
                compiled_office = None  # no CLAUDE.md at this office at all
            except MarkerError:
                compiled_office = None  # never compiled, or a hand-mangled marker pair
        if charter_path or compiled_office:
            identity_anchor = {
                **({"charter_file": charter_path} if charter_path else {}),
                **({"compiled_office": compiled_office} if compiled_office else {}),
            }
    except Exception:  # noqa: BLE001 - the handshake must never break on this
        identity_anchor = None
    # SUCCESSION STEERING: the newest open obligation the project owns, found by query
    # (owner + kind, newest at read time), never an id some ancestor copied into a file once.
    # Ids rot; queries don't, a lesson learned when searching for a retirement note by its
    # natural name once found nothing. GENUINELY SUCCESSION-SCOPED, unlike identity_anchor
    # above: "what happened while you were away" and "your predecessor's parting words" are
    # questions only a just-minted heir is asking.
    # NEVER LABEL THE RESULT A "SUCCESSION THREAD": the query finds the newest open
    # obligation, not specifically a handoff. Asserting more than the query found is
    # exactly the same overclaiming defect fixed above. The render side names it honestly;
    # when a result is a handoff, its own summary says so in caps.
    succession: dict[str, Any] | None = None
    if ident.succeeded_from:
        try:
            # THE OWNER MATCH: "owned by this project" includes a specific incarnation
            # ('agent:ad1a1cb0-g40-xiii'), not only the bare project name or the bare lineage
            # base. Real obligations are filed that way. A wide SQL prefilter (LIKE base||'%')
            # is unsafe alone: base 'agent:d6a08aaa' LIKE-matches the unrelated lineage
            # 'agent:d6a08aaa-g40-vii'. The proven approach: pull candidates cheaply with the
            # wide filter, then keep only an exact match (owner == project, or
            # _generation(owner)[0] == base) in Python. The wide net is for efficiency, the
            # equality check is for correctness.
            candidates = await actions.pool.fetch(
                "SELECT o.id AS id, "
                " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = o.id "
                "   AND a.name = 'summary' ORDER BY a.confidence DESC, a.observed_at DESC, "
                "a.id DESC "
                "   LIMIT 1) AS summary, "
                " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id = o.id "
                "   AND a.name = 'owner' ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC "
                "   LIMIT 1) AS owner "
                "FROM objects o "
                "WHERE o.type = 'Thread' AND o.status = 'active' AND o.merged_into IS NULL "
                "  AND COALESCE((SELECT a.value #>> '{}' FROM current_assertions a "
                "   WHERE a.object_id = o.id AND a.name = 'status' "
                "   ORDER BY a.confidence DESC, a.observed_at DESC, "
                "a.id DESC LIMIT 1), 'open') = 'open' "
                "  AND (SELECT a.value #>> '{}' FROM current_assertions a "
                "   WHERE a.object_id = o.id AND a.name = 'kind' "
                "   ORDER BY a.confidence DESC, a.observed_at DESC, "
                "a.id DESC LIMIT 1) = 'obligation' "
                "  AND ((SELECT a.value #>> '{}' FROM current_assertions a "
                "   WHERE a.object_id = o.id AND a.name = 'owner' "
                "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) = $1 "
                "   OR (SELECT a.value #>> '{}' FROM current_assertions a "
                "   WHERE a.object_id = o.id AND a.name = 'owner' "
                "   ORDER BY a.confidence DESC, a.observed_at DESC, a.id DESC LIMIT 1) LIKE $2) "
                "ORDER BY o.created_at DESC LIMIT 10", ident.project or "", f"{base}%")
            newest = next(
                (r for r in candidates if r["owner"] == ident.project
                 or _generation(r["owner"])[0] == base), None)
            # THE HANDOFF, SPECIFICALLY (2026-07-27): the newest-obligation steering above is
            # deliberately not a handoff claim. This is the other half, the same bounded
            # chain-walk orient()'s succession-note uses (nearest_handoff_ancestor,
            # agents.py), so a successor's very first run can carry the real parting words
            # even when the immediate ancestor never wrote one (silent, or simply absent)
            # and a real one sits a hop or two further back.
            from src.orchestrator.agents import cap_handoff_text, nearest_handoff_ancestor
            handoff_found, _handoff_complete = await nearest_handoff_ancestor(
                actions.pool, ident.succeeded_from)
            handoff = None
            if handoff_found:
                handoff_from, handoff_picks = handoff_found
                handoff = {"from": handoff_from,
                          "notes": [{"kind": r["type"].lower(), "id": str(r["id"])[:8],
                                     "text": cap_handoff_text(r["summary"])}
                                    for r in handoff_picks]}
            if (newest and newest["summary"]) or handoff:
                succession = {
                    **({"thread_id": str(newest["id"])[:8],
                        "thread_summary": newest["summary"]}
                       if newest and newest["summary"] else {}),
                    **({"handoff": handoff} if handoff else {}),
                }
        except Exception:  # noqa: BLE001 - the handshake must never break on this
            succession = None
    # LIVE CO-AGENTS AT THE FIRST RUN: the collision warning used to arrive only at
    # mount(), after a session may already have touched the shared tree. The handshake
    # carries it from the first run; the lease gate is the enforcement half, this is the
    # awareness half. Awareness never blocks.
    # THE QUERY ITSELF IS `mounts.live_co_agents`, one implementation shared with
    # mcp_server.py's `_co_agents` (this handshake-side copy used to be an independent
    # second query, free to drift from mount()/orient()'s own). Excluded by job_dir, not
    # lineage: at this first run an agent_id may not be resolved yet, but job_dir always is.
    co_agents: list[str] = []
    _CO_AGENTS_WHISPER_CAP = 6
    if ident.project and job_dir:
        try:
            from src.orchestrator.mounts import live_co_agents

            all_sibs = await live_co_agents(
                actions.pool, project=ident.project, exclude_job_dir=job_dir)
            for r in all_sibs[:_CO_AGENTS_WHISPER_CAP]:
                seat = await _seat_of(actions, str(r["agent_id"]))
                co_agents.append(seat or str(r["agent_id"]))
            if len(all_sibs) > _CO_AGENTS_WHISPER_CAP:
                co_agents.append(
                    f"...and {len(all_sibs) - _CO_AGENTS_WHISPER_CAP} more not shown")
        except Exception:  # noqa: BLE001 - awareness must never break the handshake
            co_agents = []
    # SAY IT AT THE MOMENT IT IS ACTIONABLE: settle.py's `seat_chartered` box already
    # answers "does this seat govern any repo at all", but until now it only fired at
    # settle(), the terminal step, sometimes many hours and generations too late. The
    # handshake delivers `identity_anchor`'s charter_file pointer unconditionally on every
    # boot (above) but never read the fact the pointer's own prose depends on. A compiled
    # CLAUDE.md's "First act: charter(...)" line is itself just boot_compiler's own live
    # rendering of this same governs-edge check (boot_compiler.py: charter_block is
    # `charter_of(...)`-or-else), so re-checking it here is truer than re-parsing the file's
    # text would be, and immune to a stale compile.
    # SEATED-BUT-UNCHARTERED ONLY: an anonymous agent has no seat to hold a charter yet
    # (its own claim_name prompt already covers that gap). This fires only once a seat is
    # real.
    charter_missing = False
    if ident.agent_id:
        try:
            from src.orchestrator.seats import held_seat
            from src.orchestrator.settle import seat_chartered

            bound_seat = await held_seat(actions.pool, ident.agent_id)
            if bound_seat and bound_seat.get("seat_id"):
                charter_missing = (
                    await seat_chartered(actions.pool, bound_seat["seat_id"]) is False)
        except Exception:  # noqa: BLE001 - the handshake must never break on this
            charter_missing = False
    return {
        "agent": ident.agent_id,
        "project": ident.project,
        "model": ident.model,
        "resolved": ident.resolved,
        "minted": ident.succeeded_from,
        "swap": ident.model_succession,
        "mail": mail,
        "mail_asks": mail_asks,
        **({"co_agents": co_agents} if co_agents else {}),
        "desk": desk,
        # unanswered requests to the operator, worded for each reader; absent when there are none
        **({"requests": requests} if requests else {}),
        "pulse": pulse,
        "away": away,
        # the durable anchor for THIS session (derived from its id, not $CLAUDE_JOB_DIR which is
        # empty in plain sessions). The handshake hands it to the agent so any later mount(),
        # even a reconnect re-mount, carries the real anchor and re-attaches instead of minting
        # a duplicate. Distinct per session, so co-located agents (one repo's cloud+engine on
        # one dir) never collide: each has its own session id, its own job_dir.
        "job_dir": job_dir,
        # the SEAT: the agent's claimed human name + generation (e.g. 'Alice', 'Bob II'), or
        # None if still anonymous. The handshake offers a claim in that case.
        "seat": await _seat_of(actions, ident.agent_id),
        # thin=True: the handshake says plainly that YOUR project is young, but the GRAPH is not.
        "thin": thin,
        # the top of the project's obligations wall, empty when there's nothing owed or the
        # project is unresolved
        **({"obligations": obligations} if obligations else {}),
        # EVERY BOOT's own standing state: charter file + the compiled office (role, gates,
        # first-run, review loop, practices), cwd-independent, never gated on succession
        # (gating this on minted status was itself the bug)
        **({"identity_anchor": identity_anchor} if identity_anchor else {}),
        # SAY IT AT THE MOMENT IT IS ACTIONABLE: a seated agent that governs no repo yet,
        # surfaced on this run, not just at settle()'s terminal check, sometimes many hours
        # and generations too late.
        **({"charter_missing": "UNDECLARED: call charter(repos=[...]) naming the repos "
                                "you govern before writing anywhere; a house is what a "
                                "seat GOVERNS, not where it sits"} if charter_missing else {}),
        # a freshly minted heir's steering anchor: the newest succession-owned obligation,
        # resolved by query, not a copied id
        **({"succession": succession} if succession else {}),
        # the attach step's verdict (None: no spawner-exported seat in this environment)
        **({"attach": attach} if attach is not None else {}),
        # the durable binding this session sits in, however it got there (attach or reseed)
        **({"seat_binding": binding} if binding else {}),
        # the resume heal's result (empty = nothing listed here needed re-addressing)
        **({"transcripts_healed": heal} if heal else {}),
        # the bridge path's refusal: a bridge id named more than one lineage. This handshake
        # fell through to office_hint rather than guess, and the ambiguity still needs a
        # hand (retire_assertion on the stray row)
        **({"bridge_ambiguity": bridge_ambiguity} if bridge_ambiguity else {}),
        # the tab-view adoption's confession: this handshake fired for a window onto the
        # named session, and the window registered as that agent. No clone was minted.
        **({"view_of": Path(transcript_path or "").name[:8]} if viewed else {}),
        # the office HINT: this cwd is a seat's office and the seat is takeable, but the
        # handshake seats nobody. The session's first action seats it (office_claim).
        **({"office_of": office_hint,
            "office_note": "this office belongs to a seat with no live occupant; your "
                           "first osiris call (mount) seats you as its next life"}
           if office_hint else {}),
        # the declared child's birth result: denominated under its parent from the first run
        **({"child_of": spawned_by,
            "child_note": "you are a DECLARED CHILD: registered spawned_by your parent "
                          "at birth (roman.arabic denomination); your writes are your "
                          "own, the seat and its succession are your parent's"}
           if spawn_child else
           {"child_of": spawned_by, "child_note": spawn_error} if spawn_error else {}),
        # THE MECHANICAL SEAT MOUNT's own birth result: a project-tree cwd declared its own
        # seat (tree_cwd or the .osiris pin's `seat = "..."` line) and this session became
        # its holder before its first token. The handshake says only the bare minimum
        # (render_whisper's own short-circuit), never the full glance a deliberately passive
        # session has no business reading.
        **({"mechanical_seat_mount": mechanical_mount} if mechanical_mount else {}),
    }


async def session_end(
    actions: Actions, *, session_id: str, jobs_home: Path | None = None,
    job_dir: str | None = None,
) -> dict[str, Any]:
    """SessionEnd's server half: the ghost-seat fix. Stop fires per-turn and cannot mean
    "closed"; SessionEnd is the harness's actual close signal. Releases the ending session's
    durable mount row(s) the same way retire()'s tool releases a seat
    (`mounts.release_mounts`, exact `agent_id`, a successor that already overwrote the row
    is never touched): the row stops answering `agent_liveness` / `project_last_seen` /
    the trigger's `_owner_live` freshness probe the instant the tab closes, instead of
    lingering live for up to `last_seen`'s 15-minute decay (the fleet was carrying hundreds
    of stale ghosts this way).

    NEVER A DELETE: `mounts.release_session_mounts` suspends the row (last_seen flips to the
    epoch sentinel, dead to every liveness probe immediately, the same effect a DELETE
    always had) rather than removing it, because SessionEnd firing does not always mean the
    process is truly gone (a daemon re-adopt, a process the harness itself still lists). The
    row survives, findable by `find_mount`, so a genuine re-mount promotes it back the
    ordinary way instead of minting a fresh one.

    Deliberately not retire(): no `retired=true` certificate is stamped, and no
    undisposed-pile warning fires. retire() is an agent's own deliberate, permanent
    farewell; it gates the resume lane forever and warns of reanimation if the name is worn
    again. SessionEnd is only the harness observing that a process exited; the same session
    id can resume later (`claude --resume`) and its automount re-earns the same row
    (suspended, then promoted back by the ordinary upsert), exactly as if this had never
    fired. Only the seat (the durable mount row) is released; identity, lineage, and mail
    are untouched.

    Same anchor derivation as `automount` (`_derive_job_dir`: the harness's own
    ~/.claude/jobs/<sid[:8]> scheme). A session that was never mounted (no row: a
    phantom/spare that never earned a pulse, or a session id too short to trust) is a
    silent, honest no-op, never an error.

    ROW-SCOPED (a past false-succession incident, 2026-07-17): only the ending session's own
    rows are released, its anchor row plus any row carrying its binding
    (session_key='sid:<its id>', the resume lane's mark). Releasing by agent_id let one
    closing tab-view delete a living session's anchor; the emptied registry read as the
    seat's death, and the office-lookup path minted false successors. A row is an address;
    only the addressed row's death releases it. The seat-wide release remains retire()'s.

    AND THE RESUME RACE YIELDS (a past field report, 2026-07-19): a resume fires the
    predecessor's SessionEnd beside the successor's SessionStart, and when the end landed
    second (automount 20:03:03, session-end 20:03:04, live) it deleted the row the greeting
    had just seated. The window then read {live:false, last_seen:NULL} to every probe and
    the poke lane skipped it while a build order sat unread. A greeting within the grace
    means the session continues: the end signal is the old incarnation's obituary, not the
    new one's, and it yields. Wrongly-kept rows are the census sweep's to reap (~2 min);
    wrongly-killed rows blind the fleet until a human intervenes."""
    if mounts.greeted_within_grace(session_id):
        return {"released": 0, "yielded": True,
                "note": "a greeting for this session landed within the grace period; the "
                        "end yields to the resume (the census sweep reaps the row if the "
                        "window is truly gone)"}
    job_dir = job_dir or _derive_job_dir(session_id, jobs_home=jobs_home)
    if job_dir is None:
        return {"released": 0, "note": "session id too short to derive an anchor"}
    row = await mounts.find_mount(actions.pool, job_dir=job_dir)
    released = await mounts.release_session_mounts(
        actions.pool, job_dir=job_dir, session_id=session_id)
    if released == 0:
        return {"released": 0, "note": "no durable mount for this session, nothing to release"}
    return {"agent": row.agent_id if row else None,
            "project": row.project if row else None, "released": released}


async def _seat_of(actions: Actions, agent_id: str) -> str | None:
    """The agent's claimed seat label (e.g. 'Agent V'), or None if still anonymous.
    Delegates to `seat_bearings` (agents.py), the correctly-ordered read
    (`ORDER BY confidence DESC, observed_at DESC, id DESC LIMIT 1` per property) that
    orient()/mount()
    already use for the same question. A prior version reimplemented this with a bare
    `max(value)` aggregate across every current_assertions row for the name, instead of the
    one current (non-superseded) value. current_assertions can legitimately carry more than
    one non-superseded row per (object, name) under multiple writers (the house's own
    standing SQL-hygiene rule), and a real case was found live: one agent record carried two
    current `seat_generation` values ('58' from a different agent, '2' self-declared). A
    bare text MAX() picks whichever sorts highest as a string, not the
    highest-confidence/most-recent one, an arbitrary, sometimes-wrong pick. That divergence
    from seat_bearings' correct read is why the resume-hook handshake (automount() -> here)
    and mount() could announce a stale or wrong generation label while orient(), moments
    later in the same session, read correctly."""
    from src.orchestrator.agents import seat_bearings
    bearings = await seat_bearings(actions.pool, agent_id)
    return bearings.get("seat")
